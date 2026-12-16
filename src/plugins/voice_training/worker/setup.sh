#!/bin/sh
# Builds the worker venv next to this script. Safe to rerun.
set -e
cd "$(dirname "$0")"
[ -f .ready ] && exit 0

PY=$(command -v python3.11 || command -v python3.12 || command -v python3.10 || command -v python3)
"$PY" -m venv venv
venv/bin/pip install -U pip wheel
if command -v nvidia-smi >/dev/null; then
    venv/bin/pip install torch==2.8.0 torchaudio==2.8.0
else
    venv/bin/pip install torch==2.8.0 torchaudio==2.8.0 \
        --index-url https://download.pytorch.org/whl/cpu
fi
[ -d F5-TTS ] || git clone --depth 1 https://github.com/SWivid/F5-TTS.git
venv/bin/pip install -e ./F5-TTS
venv/bin/pip install faster-whisper "pyannote.audio>=4" "torchcodec==0.7.*" \
    demucs yt-dlp imageio-ffmpeg soundfile safetensors
touch .ready
