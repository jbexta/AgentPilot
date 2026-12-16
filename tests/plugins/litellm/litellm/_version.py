import os
import sys
import tomllib
from pathlib import Path

SRC = Path(__file__).resolve().parents[4] / 'src'
VENDORED = SRC / 'plugins' / 'litellm'


def test_vendored_package(main, ui):
    with ui.feature('Plugins/litellm/Vendored package'):
        import litellm
        path = Path(litellm.__file__).resolve()
        assert VENDORED in path.parents, f"litellm was loaded from {path}"
        paths = [os.path.realpath(p) for p in sys.path]
        assert str(VENDORED) in paths, f"{VENDORED} isn't on sys.path"
        assert paths.index(str(VENDORED)) < min(
            (i for i, p in enumerate(paths) if 'site-packages' in p),
            default=len(paths),
        ), "The vendored copy isn't ahead of site-packages"

    with ui.feature('Plugins/litellm/Version'):
        from litellm._version import version
        assert version == '1.100.5', f"Version is {version!r}"
        source = (VENDORED / 'litellm' / '_version.py').read_text()
        assert 'importlib' not in source, "_version.py reads package metadata"


def test_dependencies(main, ui):
    with ui.feature('Plugins/litellm/Dependencies'):
        toml = SRC / 'plugins' / 'workflows' / 'plugin.toml'
        deps = tomllib.loads(toml.read_text())['dependencies']
        for name in ('tiktoken', 'tokenizers', 'pydantic-settings',
                     'aiohttp', 'openai'):
            assert name in deps, f"workflows doesn't declare {name}"
        assert 'litellm' not in deps, "workflows declares litellm"
        pyproject = tomllib.loads((SRC.parent / 'pyproject.toml').read_text())
        project_deps = str(pyproject).lower()
        assert 'litellm' not in project_deps, "pyproject depends on litellm"
