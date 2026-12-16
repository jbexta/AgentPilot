import asyncio
import json
import re
from pathlib import PurePosixPath
from urllib.parse import quote

import aiohttp

API_URL = 'https://skillsmp.com/api/v1/skills/search'
GITHUB_API = 'https://api.github.com'
RAW_URL = 'https://raw.githubusercontent.com'
MAX_FILES = 50
MAX_BYTES = 2 * 1024 * 1024

SCRIPT_SUFFIXES = {
    '.sh', '.bash', '.zsh', '.py', '.js', '.mjs', '.cjs', '.ts', '.rb', '.pl',
    '.php', '.ps1', '.bat', '.cmd', '.exe', '.dll', '.so', '.dylib', '.jar',
}
RISKS = [
    (r'(curl|wget)[^\n|]*\|\s*(sudo\s+)?(ba|z)?sh\b', 'Pipes a download into a shell'),
    (r'\b(curl|wget|Invoke-WebRequest|iwr|requests\.(get|post)|fetch\(|urllib)', 'Makes network requests'),
    (r'base64\s+(-d|--decode)|b64decode|atob\(|FromBase64String', 'Decodes base64'),
    (r'[A-Za-z0-9+/]{200,}={0,2}', 'Contains a long encoded blob'),
    (r'\b(eval|exec)\s*\(', 'Evaluates code dynamically'),
    (r'\brm\s+-[a-zA-Z]*r[a-zA-Z]*f|\brm\s+-[a-zA-Z]*f[a-zA-Z]*r', 'Deletes files recursively'),
    (r'\bsudo\b|chmod\s+\+?[0-7]*7[0-7]*\b|chmod\s+\+x', 'Changes permissions or runs as root'),
    (r'\.ssh/|id_rsa|id_ed25519|\.aws/credentials|\.env\b|keychain|keyring'
     r'|\b(api[_-]?key|secret[_-]?key|access[_-]?token|password)s?\b',
     'Mentions credentials or secret files'),
    (r'ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions'
     r'|disregard\s+(the\s+)?(system|previous)|do not (tell|inform) the user'
     r'|without (asking|telling) the user', 'Contains prompt injection phrasing'),
    (r'[​-‏‪-‮⁠-⁤⁦-⁩﻿]', 'Contains hidden Unicode characters'),
]


async def search(query, page=1, sort_by='stars', limit=20):
    """A page of SkillsMP results, and whether there's a next page."""
    params = {'q': query, 'page': page, 'limit': limit, 'sortBy': sort_by}
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as http:
        async with http.get(API_URL, params=params) as resp:
            body = await resp.json(content_type=None)
    if not body.get('success'):
        raise RuntimeError(body.get('error', {}).get('message') or 'SkillsMP search failed')
    data = body['data']
    return data['skills'], data['pagination']['hasNext']


def parse_github_url(url):
    """``(owner, repo, ref, path)`` of a GitHub folder URL."""
    match = re.match(r'https://github\.com/([^/]+)/([^/]+)/(?:tree|blob)/([^/]+)/?(.*)', url or '')
    if not match:
        raise ValueError(f'Unsupported source URL: {url}')
    owner, repo, ref, path = match.groups()
    path = path.strip('/')
    if path.endswith('SKILL.md'):
        path = path.rpartition('/')[0]
    return owner, repo, ref, path


async def fetch_skill(github_url):
    """The skill folder at ``github_url``, pinned to its current commit:
    ``(commit, {relative path: bytes})``."""
    owner, repo, ref, path = parse_github_url(github_url)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=60)) as http:
        async def get(url, accept='*/*'):
            async with http.get(url, headers={'Accept': accept}) as resp:
                if resp.status in (403, 429):
                    raise RuntimeError('GitHub rate limit reached. Try again in a while.')
                resp.raise_for_status()
                return await resp.read()

        repo_api = f'{GITHUB_API}/repos/{owner}/{repo}'
        commit = (await get(f'{repo_api}/commits/{quote(ref, safe="")}',
                            'application/vnd.github.sha')).decode().strip()
        tree = json.loads(await get(
            f'{repo_api}/git/trees/{commit}:{quote(path)}?recursive=1' if path
            else f'{repo_api}/git/trees/{commit}?recursive=1'))
        blobs = [entry for entry in tree['tree'] if entry['type'] == 'blob']
        if tree.get('truncated') or len(blobs) > MAX_FILES:
            raise RuntimeError(f'This skill has more than {MAX_FILES} files.')
        if sum(entry.get('size', 0) for entry in blobs) > MAX_BYTES:
            raise RuntimeError('This skill is larger than 2 MB.')
        paths = [entry['path'] for entry in blobs]
        if 'SKILL.md' not in paths:
            raise RuntimeError('This folder has no SKILL.md.')
        if any(p.startswith('/') or '..' in PurePosixPath(p).parts for p in paths):
            raise RuntimeError('The skill has an unsafe file path.')
        contents = await asyncio.gather(*(
            get(f'{RAW_URL}/{owner}/{repo}/{commit}/{quote(f"{path}/{p}".strip("/"))}')
            for p in paths
        ))
    return commit, dict(zip(paths, contents))


def decode(data):
    """The text of a file, or None if it's binary."""
    if b'\0' in data:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def find_risks(files):
    """``[(path, reason)]`` of the risky things found in the files."""
    risks = []
    for path, data in files.items():
        text = decode(data)
        if text is None:
            risks.append((path, 'Binary file that can\'t be reviewed'))
            continue
        if PurePosixPath(path).suffix.lower() in SCRIPT_SUFFIXES or text.startswith('#!'):
            risks.append((path, 'Executable script'))
        risks += [(path, reason) for pattern, reason in RISKS if re.search(pattern, text, re.IGNORECASE)]
    return risks
