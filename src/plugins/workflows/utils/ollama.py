"""Ollama helpers for the Local provider: find, install, launch and query it."""

import asyncio
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import aiofiles
import aiohttp
import psutil

BASE_URL = 'http://localhost:11434'
DOWNLOAD_URL = 'https://ollama.com/download'
INSTALL_DIR = os.path.expanduser('~/.local/share/agentpilot/ollama')
MAC_APP = '/Applications/Ollama.app'


async def memory():
    """Return the bytes a model can use in (GPU memory, system RAM). Apple
    silicon's unified memory is all GPU memory."""
    ram = psutil.virtual_memory().total
    if sys.platform == 'darwin' and platform.machine() == 'arm64':
        return int(ram * 0.75), 0
    ram = int(ram * 0.75)
    if shutil.which('nvidia-smi'):
        proc = await asyncio.create_subprocess_exec(
            'nvidia-smi', '--query-gpu=memory.total', '--format=csv,noheader,nounits',
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
        out, _ = await proc.communicate()
        if proc.returncode == 0:
            return sum(map(int, out.split())) * 2 ** 20, ram
    amd_paths = Path('/sys/class/drm').glob('card*/device/mem_info_vram_total')
    return sum(int(p.read_text()) for p in amd_paths), ram


def find_binary():
    if sys.platform == 'win32':
        candidates = [os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Programs', 'Ollama', 'ollama.exe')]
    elif sys.platform == 'darwin':
        candidates = [os.path.join(MAC_APP, 'Contents', 'Resources', 'ollama')]
    else:
        candidates = [os.path.join(INSTALL_DIR, 'bin', 'ollama')]
    candidates.insert(0, shutil.which('ollama'))
    return next((c for c in candidates if c and os.path.isfile(c)), None)


async def is_running():
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=2)) as session:
            async with session.get(f'{BASE_URL}/api/version') as resp:
                return resp.status == 200
    except (aiohttp.ClientError, asyncio.TimeoutError):
        return False


async def wait_until(predicate, timeout, interval=1.0):
    """Poll an async `predicate` until it's true or `timeout` seconds pass."""
    for _ in range(int(timeout / interval)):
        if await predicate():
            return True
        await asyncio.sleep(interval)
    return False


def launch():
    if sys.platform == 'darwin' and os.path.isdir(MAC_APP):
        subprocess.Popen(['open', '-a', 'Ollama'])
        return
    if sys.platform == 'win32':
        detach = {'creationflags': subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        detach = {'start_new_session': True}
    subprocess.Popen(
        [find_binary(), 'serve'],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        **detach,
    )


async def install():
    """Download Ollama, yielding the fraction done. On Linux it's extracted
    into INSTALL_DIR, elsewhere its installer is opened for the user."""
    arch = 'arm64' if platform.machine().lower() in ('arm64', 'aarch64') else 'amd64'
    filename = {
        'darwin': 'Ollama.dmg',
        'win32': 'OllamaSetup.exe',
    }.get(sys.platform, f'ollama-linux-{arch}.tar.zst')
    path = os.path.join(tempfile.gettempdir(), filename)

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None)) as session:
        async with session.get(f'{DOWNLOAD_URL}/{filename}') as resp:
            resp.raise_for_status()
            total = resp.content_length or 0
            done = 0
            async with aiofiles.open(path, 'wb') as f:
                async for chunk in resp.content.iter_chunked(1 << 20):
                    await f.write(chunk)
                    done += len(chunk)
                    if total:
                        yield done / total

    if sys.platform == 'darwin':
        subprocess.Popen(['open', path])
    elif sys.platform == 'win32':
        os.startfile(path)
    else:
        os.makedirs(INSTALL_DIR, exist_ok=True)
        proc = await asyncio.create_subprocess_exec(
            'tar', '--zstd', '-xf', path, '-C', INSTALL_DIR,
            stderr=asyncio.subprocess.PIPE,
        )
        _, err = await proc.communicate()
        os.remove(path)
        if proc.returncode:
            raise RuntimeError(f'Extracting Ollama failed, is zstd installed?\n{err.decode().strip()}')


async def list_models():
    """Return the (name, kind) of each installed model, kind being CHAT or EMBEDDING."""
    async def kind(session, name):
        async with session.post(f'{BASE_URL}/api/show', json={'model': name}) as resp:
            capabilities = (await resp.json()).get('capabilities', [])
        return name, 'EMBEDDING' if 'embedding' in capabilities else 'CHAT'

    async with aiohttp.ClientSession() as session:
        async with session.get(f'{BASE_URL}/api/tags') as resp:
            tags = (await resp.json())['models']
        return await asyncio.gather(*(kind(session, tag['name']) for tag in tags))


async def pull(name):
    """Pull a model, yielding its status text and the fraction done, or None."""
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=None)) as session:
        async with session.post(f'{BASE_URL}/api/pull', json={'model': name}) as resp:
            async for line in resp.content:
                if not line.strip():
                    continue
                status = json.loads(line)
                if 'error' in status:
                    raise RuntimeError(status['error'])
                total = status.get('total')
                yield status.get('status', ''), status.get('completed', 0) / total if total else None
