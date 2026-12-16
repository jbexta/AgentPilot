"""Frame sources for live camera clips and optional temporary video proxies."""
import os
import subprocess
import tempfile
from collections import OrderedDict
from functools import lru_cache

from moviepy import VideoFileClip
from plugins.studio.utils.scene3d import Scene, read_scene
from utils.media import get_ffmpeg_exe


def revision(path):
    try:
        stat = os.stat(path)
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


class CameraSource:
    def __init__(self, path):
        self.scene = Scene(read_scene(path))
        self.fps = self.scene.data['fps']

    def frame_number(self, seconds):
        if not self.scene.animated:
            return 0
        return min(self.scene.data['frames'] - 1, max(0, int(seconds * self.fps + 1e-7)))

    def frame(self, camera, seconds, width, height):
        return self.scene.render(self.frame_number(seconds), camera, width, height)


class PreviewCache:
    """One per decode worker. Keep overlapping proxies open during playback."""
    def __init__(self):
        self.source = lru_cache(maxsize=4)(lambda path, version: CameraSource(path))
        self.frame = lru_cache(maxsize=24)(Scene.render)
        self.readers = OrderedDict()

    def get(self, request, seconds):
        path, version, camera, w, h, proxy = request
        if proxy:
            if proxy not in self.readers:
                if len(self.readers) >= 4:
                    self.readers.popitem(last=False)[1].close()
                self.readers[proxy] = VideoFileClip(proxy.path, audio=False, has_mask=True)
            self.readers.move_to_end(proxy)
            reader = self.readers[proxy]
            return reader.reader.get_frame(max(0, min(seconds, reader.duration - .001))).copy()
        source = self.source(path, version)
        return self.frame(source.scene, source.frame_number(seconds), camera, w, h)

    def close(self):
        for reader in self.readers.values():
            reader.close()
        self.readers.clear()
        self.frame.cache_clear()
        self.source.cache_clear()


class Proxy:
    """Lossless, seekable RGBA preview. Only kept for the current session."""
    def __init__(self):
        self.folder = tempfile.TemporaryDirectory(prefix='ap3d-')
        self.path = os.path.join(self.folder.name, 'camera.mov')

    def build(self, source, camera, width, height, progress):
        command = [get_ffmpeg_exe(), '-loglevel', 'error', '-f', 'rawvideo',
                   '-pix_fmt', 'rgba', '-s', f'{width}x{height}', '-r', str(source.fps),
                   '-i', '-', '-c:v', 'png', '-threads', '2', self.path]
        count = source.scene.data['frames']
        progress.setMaximum(count)
        with subprocess.Popen(command, stdin=subprocess.PIPE) as proc:
            for frame in range(count):
                progress.setValue(frame)
                if progress.wasCanceled():
                    return False
                proc.stdin.write(source.scene.render(frame, camera, width, height).data)
        progress.setValue(count)
        if proc.returncode:
            raise OSError('Could not encode the camera proxy')
        return True
