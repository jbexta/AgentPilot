"""Download one audio or video file, including post-processing."""
import os


def download_stream(url, output_dir, format_selector, merge_format=None):
    import yt_dlp

    os.makedirs(output_dir, exist_ok=True)
    options = {
        'format': format_selector,
        'outtmpl': os.path.join(output_dir, '%(title)s [%(id)s].%(ext)s'),
        'noplaylist': True,
        'quiet': True,
        'no_warnings': True,
        'extractor_args': {'youtube': {'player_client': ['android', 'web']}},
    }
    if merge_format:
        options['merge_output_format'] = merge_format
    with yt_dlp.YoutubeDL(options) as downloader:
        info = downloader.extract_info(url, download=True)
        if info and info.get('_type') != 'playlist':
            path = info.get('filepath') or downloader.prepare_filename(info)
            if path and os.path.isfile(path) and os.path.getsize(path):
                return path
    raise ValueError('The media download produced no file')
