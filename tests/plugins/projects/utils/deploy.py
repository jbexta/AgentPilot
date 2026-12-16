"""Deploying a temp repo to a temp "server" folder, over the fake ssh."""
import io
import json
import os
import tarfile
import tempfile
from pathlib import Path

from gui.tests import _load_mirror
from plugins.projects.utils import deploy
from plugins.projects.utils.deploy import Target

fx = _load_mirror('plugins.projects.utils.vcs')
tx = _load_mirror('plugins.projects.utils.deploy_transport')

SITE = {
    'index.html': '<h1>One</h1>\n',
    'css/site.css': 'body {}\n',
    'README.md': 'readme\n',
    '.gitignore': 'dist/\n',
}


def _items(plan):
    return {(i.path, i.action): (i.label, i.ticked) for i in plan.items}


def test_targets(main, ui):
    with fx._isolated_git():
        root = fx._repo()
        try:
            with ui.feature('Plugins/projects/Deploy/targets'):
                target = Target(
                    'prod', 'ssh', 'example.com', 2222, 'me', '~/.ssh/id',
                    maps=[('.', '~/public_html'), ('api', '/srv/api')],
                    include=['dist/*', '*.env'], dir_mode=0o750,
                    file_mode=0o640, marker='~/meta', post=['make', 'make reload'])
                fx._run(deploy.save_target(root, target))
                fx._run(deploy.save_target(root, Target('ftp', 'ftp', 'h', maps=[('.', '~')])))
                assert fx._run(deploy.targets(root)) == {
                    'prod': target, 'ftp': Target('ftp', 'ftp', 'h', maps=[('.', '~')])}
                assert 'deploy.prod.dir-mode' in fx._git(root, 'config', '--list', '--local')

                head = fx._git(root, 'rev-parse', 'HEAD').strip()
                assert fx._run(deploy.deployed_commit(root, 'prod')) is None
                fx._git(root, 'update-ref', 'refs/deploy/prod', head)
                renamed = Target(**{**vars(target), 'name': 'live'})
                fx._run(deploy.save_target(root, renamed, 'prod'))
                assert set(fx._run(deploy.targets(root))) == {'live', 'ftp'}
                assert fx._run(deploy.deployed_commit(root, 'live')) == head
                assert fx._run(deploy.deployed_commit(root, 'prod')) is None
                assert target.marker_path == '~/meta/.deploy-rev'
                assert Target('x', maps=[('.', '/srv')]).marker_path == '/srv/.deploy-rev'

                fx._run(deploy.delete_target(root, 'live'))
                assert set(fx._run(deploy.targets(root))) == {'ftp'}
                assert fx._run(deploy.deployed_commit(root, 'live')) is None

            with ui.feature('Plugins/projects/Deploy/passwords'):
                target = Target('prod', 'ftps', 'example.com', user='me')
                assert target.keyring_user == 'deploy:ftps:me@example.com'
                keyring = tx._fake_keyring()
                with fx._patched(deploy, keyring=keyring):
                    assert fx._run(deploy.get_password(target)) is None
                    fx._run(deploy.set_password(target, 'pw'))
                    assert keyring.store == {('agentpilot', target.keyring_user): 'pw'}
                    assert fx._run(deploy.get_password(target)) == 'pw'
                    fx._run(deploy.set_password(target, ''))
                    fx._run(deploy.set_password(target, ''))
                    assert fx._run(deploy.get_password(target)) is None
                with fx._patched(deploy, keyring=tx._fake_keyring(fail=True)):
                    assert fx._run(deploy.get_password(target)) is None
        finally:
            fx._remove(root)


def test_push_and_pull(main, ui):
    with fx._isolated_git(), tx._fake_ssh(), \
            fx._patched(deploy, keyring=tx._fake_keyring()):
        root = fx._repo(SITE)
        server = Path(tempfile.mkdtemp(prefix='zz_server_'))
        try:
            _push_and_pull(ui, root, server)
        finally:
            fx._remove(root, server)


def _push_and_pull(ui, root, server):
    target = Target('prod', 'ssh', 'localhost', maps=[('.', str(server))],
                    include=['dist/*'], post=['echo posted'])
    fx._write(root, {'dist/app.js': 'built\n'})
    output = []

    with ui.feature('Plugins/projects/Deploy/push plan'):
        for broken, error in ((Target('none'), 'has no folders'),
                              (target, 'Commit your changes first')):
            empty = fx._repo(commit=False)
            try:
                fx._run(deploy.push_plan(empty, broken))
                raise AssertionError(f"push_plan() didn't refuse: {error}")
            except RuntimeError as e:
                assert error in str(e), e
            finally:
                fx._remove(empty)

        (server / 'README.md').write_text('readme\n')
        (server / 'css').mkdir()
        (server / 'css' / 'site.css').write_text('different size\n')
        plan = fx._run(deploy.push_plan(root, target))
        assert plan.first_sync and not plan.dirty
        assert _items(plan) == {
            ('index.html', 'upload'): ('missing on server', True),
            ('.gitignore', 'upload'): ('missing on server', True),
            ('css/site.css', 'upload'): ('differs', True),
            ('dist/app.js', 'upload'): ('included', True),
        }, _items(plan)

    with ui.feature('Plugins/projects/Deploy/push and pull'):
        fx._run(deploy.push(root, plan, output.append))
        assert (server / 'index.html').read_text() == SITE['index.html']
        assert (server / 'css' / 'site.css').read_text() == SITE['css/site.css']
        assert (server / 'dist' / 'app.js').read_text() == 'built\n'
        head = fx._git(root, 'rev-parse', 'HEAD').strip()
        marker = json.loads((server / '.deploy-rev').read_text())
        assert marker['commit'] == head and 'dist/app.js' in marker['includes']
        assert fx._run(deploy.deployed_commit(root, 'prod')) == head
        assert f'Deployed {head[:7]} to prod' in output
        assert output[-2:] == ['$ echo posted', 'posted'], output
        assert fx._run(deploy.push_plan(root, target)).items == []

    with ui.feature('Plugins/projects/Deploy/later push plan'):
        fx._write(root, {'index.html': '<h1>Two, longer</h1>\n', 'new.txt': 'n\n'})
        os.remove(root / 'README.md')
        fx._git(root, 'add', '-A')
        fx._git(root, 'commit', '-q', '-m', 'Second')
        fx._write(root, {'dist/app.js': 'rebuilt\n', 'index.html': 'dirty\n'})
        (server / 'css' / 'site.css').write_text('edited on the server\n')
        plan = fx._run(deploy.push_plan(root, target))
        assert not plan.first_sync and plan.dirty
        assert _items(plan) == {
            ('index.html', 'upload'): ('modified', True),
            ('new.txt', 'upload'): ('added', True),
            ('README.md', 'delete'): ('deleted', True),
            ('css/site.css', 'upload'): ('changed on server', False),
            ('dist/app.js', 'upload'): ('included', True),
        }, _items(plan)
        fx._git(root, 'checkout', '--', 'index.html')
        fx._run(deploy.push(root, plan, output.append))
        assert not (server / 'README.md').exists()
        assert (server / 'new.txt').is_file()
        assert (server / 'css' / 'site.css').read_text() == 'edited on the server\n'

    with ui.feature('Plugins/projects/Deploy/pull plan'):
        (server / 'index.html').write_text('<h1>Edited on the server</h1>\n')
        (server / 'upload.jpg').write_text('jpg')
        (server / 'dist' / 'other.js').write_text('ignored')
        os.remove(server / 'new.txt')
        plan = fx._run(deploy.pull_plan(root, target))
        assert _items(plan) == {
            ('index.html', 'download'): ('changed on server', True),
            ('upload.jpg', 'download'): ('new on server', False),
            ('new.txt', 'delete_local'): ('missing on server', False),
            ('css/site.css', 'download'): ('changed on server', True),
        }, _items(plan)
        assert not any(i.blocked for i in plan.items)

        fx._write(root, {'index.html': 'local edit\n'})
        plan = fx._run(deploy.pull_plan(root, target))
        assert [i.path for i in plan.items if i.blocked] == ['index.html']
        try:
            fx._run(deploy.pull(root, plan))
            raise AssertionError("pull() of a file with local changes didn't refuse")
        except RuntimeError as e:
            assert 'index.html' in str(e) and 'Commit or discard' in str(e), e

    with ui.feature('Plugins/projects/Deploy/pull'):
        fx._git(root, 'checkout', '--', 'index.html')
        plan = fx._run(deploy.pull_plan(root, target))
        for item in plan.items:
            item.ticked = True
        output.clear()
        fx._run(deploy.pull(root, plan, output.append))
        assert (root / 'index.html').read_text() == '<h1>Edited on the server</h1>\n'
        assert (root / 'upload.jpg').read_text() == 'jpg'
        assert not (root / 'new.txt').exists()
        assert output == [f'{server} → .: 3 downloaded, 1 deleted'], output

    with ui.feature('Plugins/projects/Deploy/failing post-push command'):
        failing = Target(**{**vars(target), 'post': ['echo half', 'exit 3']})
        fx._git(root, 'add', '-A')
        fx._git(root, 'commit', '-q', '-m', 'Pulled')
        plan = fx._run(deploy.push_plan(root, failing))
        try:
            fx._run(deploy.push(root, plan, output.append))
            raise AssertionError("A failing post-deploy step didn't raise")
        except RuntimeError as e:
            assert 'post-deploy step 2 failed' in str(e), e
        assert fx._run(deploy.deployed_commit(root, 'prod')) == plan.commit

    with ui.feature('Plugins/projects/Deploy/unknown server commit'):
        (server / '.deploy-rev').write_text(json.dumps({'commit': 'f' * 40}))
        for make_plan in (deploy.push_plan, deploy.pull_plan):
            try:
                fx._run(make_plan(root, target))
                raise AssertionError(f"{make_plan.__name__}() didn't refuse")
            except RuntimeError as e:
                assert 'fffffff' in str(e) and 'does not have' in str(e), e


def test_archives(main, ui):
    with ui.feature('Plugins/projects/Deploy/archives'):
        folder = Path(tempfile.mkdtemp())
        try:
            raw = folder / 'raw.tar'
            with tarfile.open(raw, 'w') as tar:
                for name, mode in (('run.sh', 0o755), ('a/b.txt', 0o600), ('skip.txt', 0o644)):
                    info = tarfile.TarInfo(name)
                    info.size, info.mode = 1, mode
                    tar.addfile(info, io.BytesIO(b'x'))
            (folder / 'x.js').write_text('js')
            wanted, included = {'run.sh', 'a/b.txt'}, {'dist/x.js': folder / 'x.js'}

            def modes(out):
                with tarfile.open(out) as tar:
                    return {i.name: (i.type == tarfile.DIRTYPE, i.mode) for i in tar}
            deploy.write_archive(raw, folder / 'out.tar', wanted, included, None, None)
            assert modes(folder / 'out.tar') == {
                'run.sh': (False, 0o755), 'a/b.txt': (False, 0o644),
                'dist/x.js': (False, 0o644),
            }
            deploy.write_archive(raw, folder / 'out2.tar', wanted, included, 0o750, 0o640)
            assert modes(folder / 'out2.tar') == {
                'a': (True, 0o750), 'dist': (True, 0o750),
                'run.sh': (False, 0o640), 'a/b.txt': (False, 0o640),
                'dist/x.js': (False, 0o640),
            }

            evil = folder / 'evil.tar'
            with tarfile.open(evil, 'w') as tar:
                for name in ('keep.txt', 'extra.txt'):
                    info = tarfile.TarInfo(name)
                    info.size = 1
                    tar.addfile(info, io.BytesIO(b'k'))
                link = tarfile.TarInfo('link.txt')
                link.type, link.linkname = tarfile.SYMTYPE, '/etc/passwd'
                tar.addfile(link)
            out = folder / 'extracted'
            deploy.extract(evil, out, {'keep.txt', 'link.txt'})
            assert sorted(os.listdir(out)) == ['keep.txt']
            assert (deploy.repo_path('.', 'a.txt'), deploy.repo_path('web', 'a.txt')) \
                == ('a.txt', 'web/a.txt')
            assert deploy.pair_path('web', 'web/a.txt') == 'a.txt'
        finally:
            fx._remove(folder)
