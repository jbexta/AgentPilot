"""Git worktrees giving chats their own checkout, as Claude Code's
`--worktree` does. A worktree is created at `<repo>/.agentpilot/<name>`
on the branch `worktree-<name>`, and the chat's `cwd` points into it."""

import asyncio
import json
import os
import re
import shutil
import sys
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox

from plugins.projects.utils import vcs
from utils import sql
from utils.helpers import mark_primary_buttons

WORKTREES_DIR = '.agentpilot'
BASES = ('Working tree', 'Last commit', 'Default branch')


def get(context_id):
    """The chat's worktree, or None."""
    value = sql.get_scalar(
        "SELECT worktree FROM contexts WHERE id = ?", (context_id,),
    ) if context_id else None
    return json.loads(value) if value else None


async def create(context_id, cwd, name, base=BASES[0]):
    """Give the chat a worktree of the repo containing `cwd`, reopening
    its branch if it has one, and point the chat's cwd into it. `base` is
    one of BASES, `Working tree` includes uncommitted changes."""
    repo = await vcs.repo_root(cwd)
    if repo is None:
        raise RuntimeError(f'{cwd} is not in a git repository')
    if not await vcs.has_commits(repo):
        raise RuntimeError('The repository needs a commit to create a worktree from')
    await exclude(repo, [f'/{WORKTREES_DIR}/'])
    await trust_worktrees(repo)
    await vcs.git(repo, 'worktree', 'prune')

    path = repo / WORKTREES_DIR / name
    branch = f'worktree-{name}'
    old = get(context_id)
    branches = (await vcs.branches(repo))[1]
    if old and branch in branches:
        commit = old['base']
        await vcs.git(repo, 'worktree', 'add', str(path), branch)
    else:
        commit = await base_commit(repo, base)
        await vcs.git(repo, 'worktree', 'add', '-b', branch, str(path), commit)

    worktree = {
        'name': name,
        'branch': branch,
        'base': commit,
        'repo': str(repo),
        'path': str(path),
        'links': await link_includes(repo, path),
    }
    chat_cwd = os.path.normpath(path / os.path.relpath(Path(cwd).resolve(), repo))
    sql.execute(
        "UPDATE contexts SET worktree = ?, cwd = ? WHERE id = ?",
        (json.dumps(worktree), chat_cwd, context_id),
    )


async def base_commit(repo, base):
    if base == 'Default branch':
        try:
            await vcs.git(repo, 'fetch', 'origin', auth=True)
            return (await vcs.git(repo, 'rev-parse', 'refs/remotes/origin/HEAD')).strip()
        except RuntimeError:
            pass  # no remote, use the current branch
    if base == 'Working tree' and await vcs.status(repo):
        return await vcs.snapshot(repo)
    return await vcs.head(repo)


async def exclude(repo, patterns):
    """Add `patterns` to the repo's info/exclude, shared by its worktrees."""
    path = Path((await vcs.git(
        repo, 'rev-parse', '--path-format=absolute', '--git-path', 'info/exclude',
    )).strip())
    lines = path.read_text().splitlines() if path.exists() else []
    new = [p for p in patterns if p not in lines]
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('\n'.join(lines + new) + '\n')


async def trust_worktrees(repo):
    """Trust the repo's worktrees in git's global `safe.directory` when the
    repo itself was trusted there."""
    safe = (await vcs.git(
        repo, 'config', '--global', '--get-all', 'safe.directory',
        ok_codes=(0, 1),
    )).splitlines()
    pattern = f'{(repo / WORKTREES_DIR).as_posix()}/*'
    if repo.as_posix() in safe and pattern not in safe:
        await vcs.git(
            repo, 'config', '--global', '--add', 'safe.directory', pattern)


async def link_includes(repo, path):
    """Link the gitignored files matching `.worktreeinclude` into the
    worktree, and ignore the links. Returns them as [path, kind]."""
    include = repo / '.worktreeinclude'
    if not include.is_file():
        return []
    listed = await vcs.git(
        repo, 'ls-files', '-z', '--others', '--ignored', '--directory',
        f'--exclude-from={include}',
    )
    ignored = await vcs.git(
        repo, 'check-ignore', '-z', '--stdin', input=listed, ok_codes=(0, 1),
    )
    links = []
    for rel in filter(None, ignored.split('\0')):
        rel = rel.rstrip('/')
        if rel.split('/')[0] == WORKTREES_DIR or os.path.lexists(path / rel):
            continue
        links.append([rel, link(repo / rel, path / rel)])
    await exclude(repo, [f'/{rel}' for rel, _ in links])
    return links


def link(src, dst):
    """Link `dst` to `src`: a junction for a folder on Windows, else a
    symlink, or a copy of a file Windows won't symlink."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == 'win32' and src.is_dir():
        import _winapi
        _winapi.CreateJunction(str(src), str(dst))
        return 'junction'
    try:
        os.symlink(src, dst, target_is_directory=src.is_dir())
        return 'symlink'
    except OSError:
        if src.is_dir():
            raise
        shutil.copy2(src, dst)
        return 'copy'


async def has_work(worktree):
    """Whether the worktree differs from where it started: changed or
    untracked files, or commits."""
    path = worktree['path']
    if not os.path.isdir(path):
        return False
    tip = await vcs.snapshot(path)
    return await vcs.tree(path, tip) != await vcs.tree(path, worktree['base'])


async def remove(worktree):
    """Delete the worktree and its branch, but not what its links point to."""
    repo, path = worktree['repo'], worktree['path']
    if os.path.isdir(path):
        for rel, kind in worktree['links']:
            target = Path(path) / rel
            if kind != 'copy' and os.path.lexists(target):
                (os.rmdir if kind == 'junction' else os.unlink)(target)
        await vcs.git(repo, 'worktree', 'remove', '--force', path)
    await vcs.git(repo, 'worktree', 'prune')
    await vcs.git(repo, 'branch', '-D', worktree['branch'], ok_codes=(0, 1))


async def remove_from_chat(context_id):
    """Remove the chat's worktree and point its cwd back at the main
    checkout."""
    worktree = get(context_id)
    await remove(worktree)
    cwd = sql.get_scalar("SELECT cwd FROM contexts WHERE id = ?", (context_id,))
    main_cwd = os.path.normpath(
        Path(worktree['repo']) / os.path.relpath(cwd, worktree['path']))
    sql.execute(
        "UPDATE contexts SET worktree = NULL, cwd = ? WHERE id = ?",
        (main_cwd, context_id),
    )


async def discard(worktree):
    """Remove a deleted chat's worktree, asking first if it holds work."""
    if await has_work(worktree):
        # Awaited, as a nested event loop would run other tasks inside this one
        box = QMessageBox(
            QMessageBox.Question, 'Remove Worktree',
            f"The worktree {worktree['path']} has changes. Remove it and "
            f"its branch {worktree['branch']}? The changes will be lost. "
            "No keeps it.",
            QMessageBox.Yes | QMessageBox.No,
        )
        box.setDefaultButton(QMessageBox.Yes)
        box.setWindowFlags(box.windowFlags() | Qt.WindowStaysOnTopHint)
        answer = asyncio.get_running_loop().create_future()
        box.finished.connect(lambda result: answer.done() or answer.set_result(result))
        box.show()
        mark_primary_buttons(box)
        if await answer != QMessageBox.Yes:
            return
    await remove(worktree)


def discard_chats(context_ids):
    """Discard the worktrees of chats about to be deleted."""
    for value in sql.get_results(
        "SELECT worktree FROM contexts WHERE worktree IS NOT NULL "
        "AND id IN (SELECT value FROM json_each(?))",
        (json.dumps(list(context_ids)),), return_type='list',
    ):
        asyncio.ensure_future(discard(json.loads(value)))


async def apply(worktree):
    """Apply the worktree's changes to the main checkout's files, merged
    three-way with the changes made there since. Nothing is staged or
    committed. Returns the paths left with conflict markers."""
    repo = worktree['repo']
    tip = await vcs.snapshot(worktree['path'])
    main = await vcs.snapshot(repo)
    output = await vcs.git(
        repo, 'merge-tree', '--write-tree', '--name-only',
        f"--merge-base={worktree['base']}", main, tip, ok_codes=(0, 1),
    )
    merged, *conflicts = filter(None, output.split('\n\n')[0].split('\n'))
    status = (await vcs.git(
        repo, 'diff', '--name-status', '--no-renames', '-z', main, merged,
    )).split('\0')
    written = []
    for code, rel in zip(status[0::2], status[1::2]):
        if code == 'D':
            (Path(repo) / rel).unlink(missing_ok=True)
        else:
            written.append(rel)
    if written:
        await vcs.git(
            repo, 'restore', f'--source={merged}', '--worktree',
            '--pathspec-from-file=-', '--pathspec-file-nul',
            input='\0'.join(written),
        )
    return list(dict.fromkeys(conflicts))


async def merge(worktree, squash=False):
    """Commit the worktree's changes to its branch and merge it into the
    main checkout's branch. A squash merge leaves the changes staged."""
    repo, path = worktree['repo'], worktree['path']
    try:
        await vcs.git(repo, 'merge-base', '--is-ancestor', worktree['base'], 'HEAD')
    except RuntimeError:
        raise RuntimeError(
            'The worktree started from uncommitted changes, so only '
            'Apply Changes can bring its work back.') from None
    if await vcs.status(path):
        await vcs.stage_all(path)
        await vcs.commit(path, f"Changes from worktree {worktree['name']}")
    await vcs.git(
        repo, 'merge', '--squash' if squash else '--no-ff', '--no-edit',
        worktree['branch'],
    )


def refusal(worktree, tool_name, tool_input, cwd=None):
    """Why a tool call would touch the main checkout instead of the
    worktree, or None."""
    repo, path = Path(worktree['repo']), Path(worktree['path'])

    def in_main(target):
        target = Path(os.path.abspath(os.path.join(cwd or path, target)))
        return target.is_relative_to(repo) and not target.is_relative_to(path)

    if tool_name != 'Bash':
        target = tool_input.get('file_path') or tool_input.get('notebook_path')
        if target and in_main(target):
            return f'{target} is in the main checkout, edit it in the worktree {path} instead.'
        return None
    command = tool_input.get('command', '')
    if re.search(r'GIT_DIR|GIT_WORK_TREE|--git-dir|--work-tree', command):
        return f'Commands may not redirect git away from the worktree {path}.'
    dirs = re.findall(r'(?:\bcd|\bgit\s+-C)\s+["\']?([^\s"\';&|)]+)', command)
    if any(map(in_main, ([cwd] if cwd else []) + dirs)):
        return f'Commands must run in the worktree {path}, not the main checkout {repo}.'
    return None
