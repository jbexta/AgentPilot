"""Voice training worker, run from its own venv locally or on a GPU server.

    python worker.py download <job_dir> <url>
    python worker.py process <job_dir>
    python worker.py prepare <job_dir> <dataset_name>
    python worker.py prune <checkpoint> <out_file>

`process` caches every step per source, so a rerun only does what's left.
Progress is printed as `PROGRESS <label>|<done>|<total>` lines, a total of
0 meaning busy without a known amount.
"""
import glob
import json
import math
import os
import shutil
import subprocess
import sys
import time
import types

WORK_DIR = os.path.dirname(os.path.abspath(__file__))
SAMPLE_RATE = 24000  # F5-TTS
DEMUCS_CHUNK_SECONDS = 600
MERGE_GAP = 0.5
MAX_CROSSTALK = 0.2

_last_progress = (None, 0.0)


def log(message):
    print(message, flush=True)


def progress(label, done=0, total=0):
    """Print progress, at most once a second unless the label changes."""
    global _last_progress
    now = time.monotonic()
    if label == _last_progress[0] and now - _last_progress[1] < 1:
        return
    _last_progress = (label, now)
    print(f'PROGRESS {label}|{int(done)}|{int(total)}', flush=True)


def cached(path, make):
    """Run `make(tmp_path)` unless `path` exists, then move it into place,
    so an interrupted step never leaves a half-written result."""
    if os.path.exists(path):
        return
    root, ext = os.path.splitext(path)
    tmp = f'{root}.tmp{ext}'
    make(tmp)
    os.replace(tmp, path)


def write_json(path, data):
    def make(tmp):
        with open(tmp, 'w') as f:
            json.dump(data, f)
    cached(path, make)


def read_json(path):
    with open(path) as f:
        return json.load(f)


def ffmpeg():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def convert(src, dst, rate, channels):
    subprocess.run(
        [ffmpeg(), '-y', '-loglevel', 'error', '-i', src,
         '-ac', str(channels), '-ar', str(rate), dst],
        check=True)


def device():
    import torch
    return 'cuda' if torch.cuda.is_available() else 'cpu'


def download(job_dir, url):
    """Download a link's audio into raw/, printing a `SOURCE <json>` line
    for each file. Files already downloaded are skipped by yt-dlp."""
    import yt_dlp
    raw_dir = os.path.abspath(os.path.join(job_dir, 'raw'))

    def hook(d):
        if d['status'] == 'downloading':
            progress(d['info_dict'].get('title') or 'Downloading',
                     d.get('downloaded_bytes') or 0,
                     d.get('total_bytes')
                     or d.get('total_bytes_estimate') or 0)

    options = {
        'format': 'bestaudio/best',
        'outtmpl': os.path.join(raw_dir, '%(id)s.%(ext)s'),
        'ffmpeg_location': ffmpeg(),
        'quiet': True,
        'noprogress': True,
        'progress_hooks': [hook],
    }
    progress('Starting download')
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(url, download=True)
    for entry in info.get('entries') or [info]:
        if not entry:
            continue
        path = [p for p in glob.glob(os.path.join(raw_dir, f"{entry['id']}.*"))
                if not p.endswith(('.part', '.ytdl'))][0]
        print('SOURCE ' + json.dumps({
            'id': entry['id'],
            'title': entry.get('title') or entry['id'],
            'path': path,
        }), flush=True)


def isolate_vocals(model, src, dst, label):
    """Strip music and noise with Demucs, in chunks to bound memory."""
    import soundfile as sf
    import torch
    from demucs.apply import apply_model

    tmp = dst + '.in.wav'
    convert(src, tmp, model.samplerate, model.audio_channels)
    block_size = DEMUCS_CHUNK_SECONDS * model.samplerate
    blocks = math.ceil(sf.info(tmp).frames / block_size)
    vocals_index = model.sources.index('vocals')
    with sf.SoundFile(tmp) as inp, sf.SoundFile(
            dst, 'w', model.samplerate, model.audio_channels) as out:
        for i, block in enumerate(inp.blocks(
                blocksize=block_size, dtype='float32', always_2d=True)):
            progress(label, i, blocks)
            wav = torch.from_numpy(block.T.copy())
            ref = wav.mean(0)
            mean, std = ref.mean(), ref.std() + 1e-8
            with torch.no_grad():
                sources = apply_model(
                    model, ((wav - mean) / std)[None], device=device(),
                    split=True, overlap=0.25, progress=False)[0]
            vocals = sources[vocals_index] * std + mean
            out.write(vocals.T.numpy())
    os.remove(tmp)


def diarize(pipeline, audio, label):
    """[(start, end, speaker)] for a mono SAMPLE_RATE array."""
    import torch

    def hook(step_name, step_artifact, file=None, total=None,
             completed=None):
        progress(f'{label}: {step_name}', completed or 0, total or 0)

    output = pipeline({
        'waveform': torch.from_numpy(audio)[None],
        'sample_rate': SAMPLE_RATE,
    }, hook=hook)
    annotation = getattr(output, 'speaker_diarization', output)
    return [(turn.start, turn.end, speaker)
            for turn, _, speaker in annotation.itertracks(yield_label=True)]


def transcribe(whisper, path, language, label):
    segments, info = whisper.transcribe(
        path, language=language or None, vad_filter=True, beam_size=5)
    rows = []
    for seg in segments:
        progress(label, seg.end, info.duration)
        rows.append({
            'start': seg.start,
            'end': seg.end,
            'text': seg.text,
            'avg_logprob': seg.avg_logprob,
        })
    return rows


def build_clips(segments, turns, max_duration):
    """Group transcribed segments into single-speaker clips."""
    clips = []
    for seg in segments:
        text = seg.text.strip()
        length = seg.end - seg.start
        if not text or length > max_duration:
            continue

        speaker = 'SPEAKER_00'
        if turns:
            overlap = {}
            for start, end, label in turns:
                shared = min(end, seg.end) - max(start, seg.start)
                if shared > 0:
                    overlap[label] = overlap.get(label, 0) + shared
            if not overlap:
                continue
            speaker = max(overlap, key=overlap.get)
            others = sum(v for k, v in overlap.items() if k != speaker)
            if others > MAX_CROSSTALK * length:
                continue

        confidence = math.exp(seg.avg_logprob)
        prev = clips[-1] if clips else None
        if (prev and prev['speaker'] == speaker
                and seg.start - prev['end'] < MERGE_GAP
                and seg.end - prev['start'] <= max_duration):
            prev['end'] = seg.end
            prev['text'] += ' ' + text
            prev['confidence'] = min(prev['confidence'], confidence)
            continue
        clips.append({
            'speaker': speaker,
            'start': seg.start,
            'end': seg.end,
            'text': text,
            'confidence': confidence,
        })
    return clips


class Models:
    """Loads each model on first use, so cached steps cost nothing."""

    def __init__(self, options):
        self.options = options
        self.loaded = {}

    def get(self, name):
        if name not in self.loaded:
            progress(f'Loading {name} model')
            self.loaded[name] = getattr(self, f'load_{name}')()
        return self.loaded[name]

    def load_demucs(self):
        from demucs.pretrained import get_model
        return get_model('htdemucs').eval()

    def load_pyannote(self):
        import torch
        from pyannote.audio import Pipeline
        pipeline = Pipeline.from_pretrained(
            'pyannote/speaker-diarization-community-1',
            token=os.environ['HF_TOKEN'])
        pipeline.to(torch.device(device()))
        return pipeline

    def load_whisper(self):
        from faster_whisper import WhisperModel
        compute_type = 'float16' if device() == 'cuda' else 'int8'
        return WhisperModel(self.options['whisper_model'], device=device(),
                            compute_type=compute_type)


def process(job_dir):
    import soundfile as sf

    options = read_json(os.path.join(job_dir, 'options.json'))
    token_path = os.path.join(job_dir, 'hf_token')
    if os.path.exists(token_path):
        with open(token_path) as f:
            os.environ['HF_TOKEN'] = f.read().strip()
        os.remove(token_path)
    audio_dir = os.path.join(job_dir, 'audio')
    clips_dir = os.path.join(job_dir, 'clips')
    os.makedirs(audio_dir, exist_ok=True)
    shutil.rmtree(clips_dir, ignore_errors=True)
    os.makedirs(clips_dir)

    sources = options['sources']
    titles = {source['id']: source['title'] for source in sources}
    models = Models(options)
    variant = 'vocals' if options['isolate_vocals'] else 'full'
    language = options['language'] or 'auto'

    all_clips = []
    for n, source in enumerate(sources, 1):
        source_id, title = source['id'], source['title']
        count = f'{n}/{len(sources)}'
        base = os.path.join(audio_dir, source_id)
        raw = os.path.join(job_dir, source['file'])
        mono = f'{base}.{variant}.wav'
        if options['isolate_vocals'] and not os.path.exists(mono):
            log(f'Isolating vocals: {title}')
            vocals = f'{base}.vocals44k.wav'
            cached(vocals, lambda tmp: isolate_vocals(
                models.get('demucs'), raw, tmp, f'Isolating vocals {count}'))
            cached(mono, lambda tmp: convert(vocals, tmp, SAMPLE_RATE, 1))
            os.remove(vocals)
        else:
            cached(mono, lambda tmp: convert(raw, tmp, SAMPLE_RATE, 1))
        audio, _ = sf.read(mono, dtype='float32')

        turns = []
        if options['diarize']:
            turns_path = f'{base}.{variant}.turns.json'
            if not os.path.exists(turns_path):
                log(f'Separating speakers: {title}')
                write_json(turns_path, diarize(
                    models.get('pyannote'), audio,
                    f'Separating speakers {count}'))
            turns = read_json(turns_path)

        segments_path = (f"{base}.{variant}.{options['whisper_model']}"
                         f'.{language}.segments.json')
        if not os.path.exists(segments_path):
            log(f'Transcribing: {title}')
            write_json(segments_path, transcribe(
                models.get('whisper'), mono, options['language'],
                f'Transcribing {count}'))
        segments = [types.SimpleNamespace(**s)
                    for s in read_json(segments_path)]
        clips = build_clips(segments, turns, options['max_duration'])

        for i, clip in enumerate(clips):
            start = max(0, int((clip['start'] - 0.05) * SAMPLE_RATE))
            end = int((clip['end'] + 0.1) * SAMPLE_RATE)
            name = f'{source_id}_{i:04d}.wav'
            sf.write(os.path.join(clips_dir, name), audio[start:end],
                     SAMPLE_RATE)
            all_clips.append({
                'id': f'{source_id}_{i:04d}',
                'file': f'clips/{name}',
                'source': source_id,
                'speaker': f"{source_id}:{clip['speaker']}",
                'duration': round((end - start) / SAMPLE_RATE, 2),
                'confidence': round(clip['confidence'], 3),
                'text': clip['text'],
            })
        log(f'{len(clips)} clips from {title}')

    with open(os.path.join(job_dir, 'manifest.json'), 'w') as f:
        json.dump({'sources': titles, 'clips': all_clips}, f)
    log(f'Done: {len(all_clips)} clips')


def prepare(job_dir, dataset_name):
    """Build the F5-TTS dataset from the app's `file|text` metadata."""
    job_dir = os.path.abspath(job_dir)
    csv_path = os.path.join(job_dir, 'metadata_abs.csv')
    with open(os.path.join(job_dir, 'metadata.csv')) as src, \
            open(csv_path, 'w') as dst:
        dst.write('audio_file|text\n')
        for line in src:
            rel, text = line.rstrip('\n').split('|', 1)
            dst.write(f'{os.path.join(job_dir, rel)}|{text}\n')

    f5_dir = os.path.join(WORK_DIR, 'F5-TTS')
    subprocess.run([
        sys.executable,
        os.path.join(f5_dir, 'src/f5_tts/train/datasets/prepare_csv_wavs.py'),
        csv_path,
        os.path.join(f5_dir, 'data', f'{dataset_name}_pinyin'),
    ], check=True)


def prune(checkpoint, out_file):
    """Keep only the EMA weights, which inference loads."""
    import torch
    from safetensors.torch import save_file
    state = torch.load(checkpoint, map_location='cpu', weights_only=True)
    save_file(state['ema_model_state_dict'], out_file)


if __name__ == '__main__':
    command, *args = sys.argv[1:]
    {'download': download, 'process': process, 'prepare': prepare,
     'prune': prune}[command](*args)
