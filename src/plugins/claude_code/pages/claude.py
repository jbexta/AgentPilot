import json
import os
import re
from datetime import datetime
from pathlib import Path

import yaml
from claude_agent_sdk import project_key_for_directory
from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QMessageBox,
    QPushButton,
    QWidget,
)

from gui.gui_utils.layouts import CHBoxLayout, CVBoxLayout
from gui.widgets.config_fields import ConfigFields
from gui.widgets.config_joined import ConfigJoined
from gui.widgets.config_tabs import ConfigTabs
from plugins.files.widgets.file_tree import FileTree
from plugins.claude_code.members.conversation.claude_code import (
    agent_tool_json, format_tool_result_content)
from plugins.claude_code.utils.projects import DEFAULT_CWD, get_default_cwd
from plugins.workflows.widgets.memory_files import BODY_FIELD, MemoryFiles
from plugins.workflows.widgets.agent_context import AgentContext
from plugins.claude_code.widgets.cc_user_settings import (
    CCSettings_Advanced,
    CCSettings_General,
    CCSettings_Hooks,
    CCSettings_Permissions,
    settings_path,
)
from plugins.projects.utils import worktrees
from utils import sql
from utils.helpers import (
    display_message,
    display_message_box,
    get_text,
    set_module_type,
)

INDEX = 'MEMORY.md'
FRONTMATTER = re.compile(r'\A---\n(.*?)\n---\n?', re.S)

META_LINE_TYPES = {
    'permission-mode',
    'file-history-snapshot',
    'summary',
    'system',
}


_COMMAND_MESSAGE_PREFIXES = (
    '<command-name>',
    '<command-message>',
    '<command-args>',
    '<local-command-stdout>',
    '<local-command-caveat>',
)


def _is_command_message(text):
    """True if ``text`` is a Claude Code slash-command meta message.

    Slash commands and their stdout are stored as user lines wrapped in
    ``<command-*>`` / ``<local-command-*>`` tags; they are app plumbing,
    not conversation content, so they are skipped on import.
    """
    return text.strip().startswith(_COMMAND_MESSAGE_PREFIXES)


def _iso_to_unix(iso_str):
    if not iso_str:
        return int(datetime.now().timestamp())
    try:
        return int(datetime.fromisoformat(
            iso_str.replace('Z', '+00:00')).timestamp())
    except Exception:
        return int(datetime.now().timestamp())


def _read_jsonl(path):
    lines = []
    try:
        with open(path, 'r', encoding='utf-8') as fh:
            for raw in fh:
                raw = raw.strip()
                if not raw:
                    continue
                try:
                    lines.append(json.loads(raw))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return lines


def _session_cwd(lines):
    for ln in lines:
        cwd = ln.get('cwd')
        if cwd:
            return cwd
    return None


def _session_id(lines):
    for ln in lines:
        sid = ln.get('sessionId')
        if sid:
            return sid
    return None


def _ensure_project(cwd):
    """Find or create a project row for ``cwd``. Returns project id."""
    row = sql.get_results(
        "SELECT id FROM projects "
        "WHERE json_extract(config, '$.working_dir') = ?",
        (cwd,),
    )
    if row:
        return row[0][0]
    sql.execute(
        "INSERT INTO projects (name, config) VALUES (?, ?)",
        (os.path.basename(cwd) or cwd,
         json.dumps({'working_dir': cwd})),
    )
    return sql.get_scalar(
        "SELECT id FROM projects "
        "WHERE json_extract(config, '$.working_dir') = ?",
        (cwd,),
    )


def _existing_chain_state(source_uuids):
    """Return (context_id, set of already-imported source_uuids).

    A chain is matched by the ``source_uuid`` of its message lines, not
    by session id. When an old session file ages out of
    ``~/.claude/projects/`` the chain root changes, and a resumed
    session may replay its parent's lines verbatim; either case would
    fool a session-id match into re-importing the whole chain. Line
    uuids are stable and globally unique, so they reliably identify a
    chain that has already been imported.

    If no line of the chain has been imported yet, returns (None, set()).
    """
    uuids = [u for u in source_uuids if u]
    context_id = None
    for start in range(0, len(uuids), 500):
        chunk = uuids[start:start + 500]
        placeholders = ','.join('?' * len(chunk))
        row = sql.get_results(
            f"SELECT context_id FROM contexts_messages "
            f"WHERE json_extract(log, '$.source_uuid') IN ({placeholders}) "
            f"LIMIT 1",
            tuple(chunk),
        )
        if row:
            context_id = row[0][0]
            break
    if context_id is None:
        return None, set()
    rows = sql.get_results(
        "SELECT json_extract(log, '$.source_uuid') "
        "FROM contexts_messages WHERE context_id = ?",
        (context_id,),
    )
    return context_id, {r[0] for r in rows if r[0]}


def _build_resume_chains(sessions_by_cwd):
    """Merge resumed sessions in each cwd into chronological chains.

    A "chain" is a list of (session_id, lines) ordered oldest-first.
    Sessions are linked by ``parentUuid``: if any uuid in session A appears
    as a ``parentUuid`` reference of session B's first non-meta line, B
    resumes A.
    """
    chains_by_cwd = {}
    for cwd, sessions in sessions_by_cwd.items():
        uuid_to_session = {}
        first_parent = {}
        for sid, lines in sessions.items():
            for ln in lines:
                u = ln.get('uuid')
                if u:
                    uuid_to_session.setdefault(u, sid)
            for ln in lines:
                if ln.get('type') in META_LINE_TYPES:
                    continue
                first_parent[sid] = ln.get('parentUuid')
                break

        # parent session id for each session (None = root)
        parent_session = {}
        for sid, p_uuid in first_parent.items():
            parent_sid = uuid_to_session.get(p_uuid) if p_uuid else None
            if parent_sid == sid:
                parent_sid = None
            parent_session[sid] = parent_sid

        # children index
        children = {}
        for sid, p in parent_session.items():
            children.setdefault(p, []).append(sid)

        def _start_time(sid):
            for ln in sessions[sid]:
                if ln.get('type') in META_LINE_TYPES:
                    continue
                return _iso_to_unix(ln.get('timestamp'))
            return 0

        roots = sorted(children.get(None, []), key=_start_time)
        chains = []
        for root in roots:
            chain = []
            cur = root
            while cur is not None:
                chain.append((cur, sessions[cur]))
                kids = sorted(children.get(cur, []), key=_start_time)
                cur = kids[0] if kids else None
            chains.append(chain)
        chains_by_cwd[cwd] = chains
    return chains_by_cwd


def _extract_messages(chain):
    """Yield (role, msg, unix, source_uuid, session_id) tuples from a
    resume chain.

    Multi-block lines emit one tuple per block; ``source_uuid`` is the
    parent line's uuid in all cases (so dedupe on re-import is by line,
    not by block — re-imports won't double-count a previously-imported
    multi-block line).
    """
    write_originals = {}
    for _sid, lines in chain:
        for ln in lines:
            result = ln.get('toolUseResult')
            if isinstance(result, dict) and result.get('type') == 'update':
                for block in ln['message']['content']:
                    write_originals[block.get('tool_use_id')] = result['originalFile']

    seen_uuids = set()
    for sid, lines in chain:
        for ln in lines:
            ltype = ln.get('type')
            if ltype in META_LINE_TYPES:
                continue
            if ln.get('isSidechain'):
                continue
            uuid = ln.get('uuid')
            if uuid and uuid in seen_uuids:
                continue
            if uuid:
                seen_uuids.add(uuid)
            ts = _iso_to_unix(ln.get('timestamp'))

            if ltype == 'user':
                msg = ln.get('message') or {}
                content = msg.get('content')
                if isinstance(content, str):
                    if content.strip() and not _is_command_message(content):
                        yield 'user', content, ts, uuid, sid
                elif isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        if block.get('type') == 'tool_result':
                            yield ('agent_tool_result',
                                   format_tool_result_content(block.get('content')),
                                   ts, uuid, sid)
                        elif block.get('type') == 'text':
                            text = block.get('text', '')
                            if text.strip():
                                yield 'user', text, ts, uuid, sid
            elif ltype == 'assistant':
                msg = ln.get('message') or {}
                content = msg.get('content')
                if isinstance(content, str):
                    if content.strip():
                        yield 'assistant', content, ts, uuid, sid
                elif isinstance(content, list):
                    for block in content:
                        if not isinstance(block, dict):
                            continue
                        btype = block.get('type')
                        if btype == 'text':
                            text = block.get('text', '')
                            if text.strip():
                                yield 'assistant', text, ts, uuid, sid
                        elif btype == 'thinking':
                            think = block.get('thinking', '')
                            if think.strip():
                                yield 'thinking', think, ts, uuid, sid
                        elif btype == 'tool_use':
                            yield ('agent_tool',
                                   agent_tool_json(
                                       block.get('id'),
                                       block.get('name', ''),
                                       block.get('input'),
                                       write_originals.get(block.get('id'), '')),
                                   ts, uuid, sid)


def _chain_name(chain):
    for _sid, lines in chain:
        for ln in lines:
            slug = ln.get('slug')
            if slug:
                return slug.replace('-', ' ')
    for _sid, lines in chain:
        for ln in lines:
            if ln.get('type') != 'user':
                continue
            msg = (ln.get('message') or {}).get('content')
            if (isinstance(msg, str) and msg.strip()
                    and not _is_command_message(msg)):
                return msg.strip()[:80]
    return 'Imported chat'


def import_claude_code_sessions():
    """Scan ~/.claude/projects/ and import sessions into AgentPilot.

    Returns a summary dict with counts.
    """
    root = Path.home() / '.claude' / 'projects'
    if not root.is_dir():
        return {
            'new_chats': 0, 'updated_chats': 0, 'new_messages': 0,
            'unchanged': 0, 'projects': 0, 'errors': 0,
        }

    sessions_by_cwd = {}
    errors = 0
    for jsonl_path in root.glob('*/*.jsonl'):
        lines = _read_jsonl(jsonl_path)
        if not lines:
            continue
        cwd = _session_cwd(lines)
        sid = _session_id(lines) or jsonl_path.stem
        if not cwd:
            errors += 1
            continue
        sessions_by_cwd.setdefault(cwd, {})[sid] = lines

    chains_by_cwd = _build_resume_chains(sessions_by_cwd)

    new_chats = 0
    new_messages = 0
    updated_chats = 0
    unchanged = 0
    for cwd, chains in chains_by_cwd.items():
        if not chains:
            continue
        project_id = _ensure_project(cwd)
        kind = f'PROJECT:{project_id}'
        member_id = '2'

        for chain in chains:
            messages = list(_extract_messages(chain))
            if not messages:
                unchanged += 1
                continue

            source_uuids = [m[3] for m in messages]
            context_id, existing_uuids = _existing_chain_state(source_uuids)
            is_new = context_id is None

            if is_new:
                name = _chain_name(chain)
                sql.execute(
                    "INSERT INTO contexts (kind, name, config) "
                    "VALUES (?, ?, ?)",
                    (kind, name, '{}'),
                )
                context_id = sql.get_scalar(
                    "SELECT MAX(id) FROM contexts WHERE kind = ?", (kind,)
                )

            inserted = 0
            for role, msg, unix, source_uuid, session_id in messages:
                if source_uuid and source_uuid in existing_uuids:
                    continue
                log_obj = {
                    'context_id': context_id,
                    'member_id': member_id,
                    'session_id': session_id,
                    'source_uuid': source_uuid,
                    'uuid': source_uuid,
                }
                sql.execute(
                    "INSERT INTO contexts_messages "
                    "(unix, context_id, member_id, role, msg, log) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (unix, context_id, member_id, role, msg,
                     json.dumps(log_obj)),
                )
                inserted += 1

            new_messages += inserted
            if is_new:
                new_chats += 1
            elif inserted:
                updated_chats += 1
            else:
                unchanged += 1

    return {
        'new_chats': new_chats,
        'updated_chats': updated_chats,
        'new_messages': new_messages,
        'unchanged': unchanged,
        'projects': len(chains_by_cwd),
        'errors': errors,
    }


def delete_imported_sessions():
    """Remove every chat and message created by Claude Code import.

    Imported messages carry a ``session_id`` in their ``log`` JSON; their
    parent contexts are deleted along with them.

    Returns a summary dict with ``chats`` and ``messages`` counts.
    """
    rows = sql.get_results(
        "SELECT DISTINCT context_id FROM contexts_messages "
        "WHERE json_extract(log, '$.session_id') IS NOT NULL"
    )
    context_ids = [r[0] for r in rows if r[0] is not None]
    if not context_ids:
        return {'chats': 0, 'messages': 0}

    worktrees.discard_chats(context_ids)
    placeholders = ','.join('?' * len(context_ids))
    params = tuple(context_ids)
    msg_count = sql.get_scalar(
        f"SELECT COUNT(*) FROM contexts_messages "
        f"WHERE context_id IN ({placeholders})",
        params,
    )
    sql.execute(
        f"DELETE FROM contexts_messages "
        f"WHERE context_id IN ({placeholders})",
        params,
    )
    sql.execute(
        f"DELETE FROM contexts WHERE id IN ({placeholders})",
        params,
    )
    return {'chats': len(context_ids), 'messages': msg_count}


def auto_memory_dir(scope, project_dir=None):
    """The selected project's auto-memory folder, which may not exist yet.
    Auto-memory is per project, so ``user`` scope has none."""
    if scope == 'user' or not project_dir:
        return None
    return (Path.home() / '.claude' / 'projects'
            / project_key_for_directory(project_dir) / 'memory')


def split_frontmatter(text):
    """(frontmatter dict of strings, body) of a memory file."""
    match = FRONTMATTER.match(text)
    if not match:
        return {}, text
    meta = yaml.load(match[1], Loader=yaml.BaseLoader) or {}
    return meta, text[match.end():].lstrip('\n')


def type_holder(meta):
    """Older memories keep ``type`` at the top level."""
    return meta if 'type' in meta else meta.setdefault('metadata', {})


def claude_md_location(scope, project_dir=None):
    """(root folder, existing CLAUDE.md file or None) for ``scope``."""
    if scope == 'user' or not project_dir:
        root, names = Path.home() / '.claude', ['CLAUDE.md']
    elif scope == 'project_local':
        root, names = Path(project_dir), ['CLAUDE.local.md']
    else:
        root, names = Path(project_dir), ['CLAUDE.md', '.claude/CLAUDE.md']
    return root, next(
        (root / n for n in names if (root / n).is_file()), None)


class _ImportThread(QThread):
    finished_with = Signal(object, object)

    def run(self):
        try:
            result = import_claude_code_sessions()
            self.finished_with.emit(result, None)
        except Exception as exc:
            self.finished_with.emit(None, exc)


@set_module_type(module_type='Pages')
class Page_Claude_Settings(ConfigTabs):
    display_name = 'Claude'
    page_type = 'settings'

    def __init__(self, parent):
        super().__init__(parent=parent)
        self.conf_namespace = 'claude'
        self.propagate_config = True

        self.scope_bar = self.ScopeBar(parent=self)
        self.layout.insertWidget(0, self.scope_bar)

        self.pages = {
            'Import': self.Page_Import(parent=self),
            'Defaults': self.Page_Defaults(parent=self),
            'CLAUDE.md': self.Page_ClaudeMd(parent=self),
            'Memory': self.Page_Memory(parent=self),
            'General': CCSettings_General(parent=self),
            'Permissions': CCSettings_Permissions(parent=self),
            'Hooks': CCSettings_Hooks(parent=self),
            'MCP & Advanced': CCSettings_Advanced(parent=self),
        }

    def cc_settings_path(self):
        """Settings file for the scope selected in the scope bar.

        Picked up by the ``_FileBacked*`` widgets via their
        ``resolve_settings_path`` parent walk.
        """
        return self.scope_bar.current_path()

    class ScopeBar(QWidget):
        """Selects which settings.json the tabs edit: user (global),
        project, or project-local. Projects come from AgentPilot's
        ``projects`` table (rows with a ``working_dir``)."""

        SCOPES = (
            ('User (global)', 'user'),
            ('Project', 'project'),
            ('Project (local)', 'project_local'),
        )

        def __init__(self, parent):
            super().__init__(parent)
            self.parent = parent

            self.scope_combo = QComboBox()
            for label, scope in self.SCOPES:
                self.scope_combo.addItem(label, scope)
            self.scope_combo.currentIndexChanged.connect(self._on_changed)

            self.project_combo = QComboBox()
            self.project_combo.setMinimumWidth(220)
            self.project_combo.currentIndexChanged.connect(self._on_changed)
            self.project_combo.hide()

            self.path_lbl = QLabel('')
            self.path_lbl.setObjectName('claudePathLabel')

            layout = CHBoxLayout(self)
            layout.addWidget(QLabel('Scope:'))
            layout.addWidget(self.scope_combo)
            layout.addWidget(self.project_combo)
            layout.addWidget(self.path_lbl)
            layout.addStretch(1)

            self._refresh_projects()
            self._update_path_label()

        def _refresh_projects(self):
            rows = sql.get_results(
                "SELECT name, json_extract(config, '$.working_dir') "
                "FROM projects "
                "WHERE json_extract(config, '$.working_dir') IS NOT NULL "
                "ORDER BY name COLLATE NOCASE",
            )
            current = self.project_combo.currentData()
            self.project_combo.blockSignals(True)
            self.project_combo.clear()
            for name, working_dir in rows:
                self.project_combo.addItem(name, working_dir)
            if current is not None:
                idx = self.project_combo.findData(current)
                if idx >= 0:
                    self.project_combo.setCurrentIndex(idx)
            self.project_combo.blockSignals(False)

        def current_path(self):
            scope = self.scope_combo.currentData() or 'user'
            project_dir = self.project_combo.currentData()
            return settings_path(scope, project_dir)

        def _on_changed(self, _=None):
            scope = self.scope_combo.currentData() or 'user'
            if scope == 'user':
                self.project_combo.hide()
            else:
                self._refresh_projects()
                self.project_combo.show()
            self._update_path_label()
            self._reload_current_tab()

        def _update_path_label(self):
            self.path_lbl.setText(str(self.current_path()))

        def _reload_current_tab(self):
            tab = self.parent.content.currentWidget()
            if tab is not None and hasattr(tab, 'load'):
                tab.load()

    class Page_Defaults(ConfigJoined):
        """AgentPilot's own Claude settings, stored in the app config."""

        def __init__(self, parent):
            super().__init__(parent=parent, propagate_config=True)
            self.context = AgentContext(
                self, get_default_cwd, conf_namespace='claude.context')
            self.context.stretch = 1
            self.widgets = [self.Defaults_Fields(parent=self), self.context]

        class Defaults_Fields(ConfigFields):
            schema = [{
                'text': 'Default working dir', 'key': 'default_working_dir',
                'type': 'file_picker', 'mode': 'directory',
                'default': DEFAULT_CWD, 'stretch_x': True,
                'tooltip': 'Working dir of Claude Code chats outside a '
                           'project.',
            }]

            def __init__(self, parent):
                super().__init__(parent=parent, conf_namespace='claude',
                                 schema=self.schema)

            def update_config(self):
                super().update_config()
                self.parent.context.load()

    class Page_ClaudeMd(FileTree):
        def __init__(self, parent):
            super().__init__(parent=parent, fixed_directory=True)
            self.propagate_config = False

        def load(self):
            bar = self.parent.scope_bar
            root, claude_md = claude_md_location(
                bar.scope_combo.currentData() or 'user',
                bar.project_combo.currentData(),
            )
            root.mkdir(parents=True, exist_ok=True)
            self.set_root_directory(root)
            super().load()
            if claude_md:
                self.navigate_to(claude_md)

    class Page_Memory(MemoryFiles):
        """Claude Code's auto-memory of the selected project: a file per
        memory with name, description and type frontmatter, each listed in
        ``MEMORY.md``. Adding a memory or changing its name or description
        updates its index line, keeping the title Claude gave it."""
        fields_schema = [
            {'text': 'Name', 'key': 'name', 'type': str, 'default': '',
             'stretch_x': True, 'row_key': 0,
             'visibility_predicate': lambda fields: 'type' in fields.config},
            {'text': 'Type', 'key': 'type',
             'type': ('user', 'feedback', 'project', 'reference'),
             'default': 'project', 'row_key': 0,
             'visibility_predicate': lambda fields: 'type' in fields.config},
            {'text': 'Description', 'key': 'description', 'type': str,
             'default': '', 'stretch_x': True,
             'visibility_predicate': lambda fields: 'type' in fields.config},
            BODY_FIELD,
        ]

        def __init__(self, parent):
            super().__init__(parent=parent, columns=[
                {'text': 'Name', 'key': 'name', 'type': str, 'stretch': True},
                {'text': 'Type', 'key': 'type', 'type': str, 'width': 80},
            ])

        def directory(self):
            bar = self.parent.scope_bar
            return auto_memory_dir(
                bar.scope_combo.currentData() or 'user',
                bar.project_combo.currentData(),
            )

        def notice_text(self):
            if self.memory_dir:
                return ''
            return 'Memory is kept per project folder. Select a project above.'

        def list_files(self):
            return sorted(super().list_files(), key=lambda p: p.name != INDEX)

        def row_texts(self, path):
            config = self.read(path)
            return [config.get('name', path.name), config.get('type', '')]

        def read(self, path):
            text = path.read_text()
            if path.name == INDEX:
                return {'body': text}
            meta, body = split_frontmatter(text)
            return {
                'name': meta.get('name', path.stem),
                'type': type_holder(meta).get('type', ''),
                'description': meta.get('description', ''),
                'body': body,
            }

        def write(self, path, config):
            if path.name == INDEX:
                return super().write(path, config)
            meta, _ = split_frontmatter(
                path.read_text() if path.exists() else '')
            index_changed = (meta.get('name'), meta.get('description')) != (
                config['name'], config['description'])
            meta['name'] = config['name']
            meta['description'] = config['description']
            type_holder(meta)['type'] = config['type']
            front = yaml.safe_dump(
                meta, sort_keys=False, allow_unicode=True, width=1000)
            super().write(
                path, {'body': f'---\n{front}---\n\n{config["body"]}'})
            if index_changed:
                self.set_index_line(path, config)

        def set_index_line(self, path, config=None):
            """Update the line of *path* in ``MEMORY.md``, or remove it
            when *config* is None."""
            index = path.parent / INDEX
            lines = index.read_text().splitlines() if index.exists() else []
            pattern = re.compile(rf'^- \[(.*?)\]\({re.escape(path.name)}\)')
            at = next((i for i, line in enumerate(lines)
                       if pattern.match(line)), len(lines))
            title = (pattern.match(lines[at])[1] if at < len(lines)
                     else config and config['name'])
            lines[at:at + 1] = [
                f'- [{title}]({path.name}) — {config["description"]}'
            ] if config else []
            index.write_text(''.join(f'{line}\n' for line in lines))

        def add_item(self):
            name, ok = get_text(self, 'New memory', 'Name:')
            slug = re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')
            if not (ok and slug):
                return
            path = self.memory_dir / f'{slug}.md'
            if not path.exists():
                self.memory_dir.mkdir(parents=True, exist_ok=True)
                self.write(path, {'name': slug, 'type': 'project',
                                  'description': '', 'body': ''})
            self.load(select=path)

        def delete_item(self):
            path = self.selected_path()
            if not path or path.name == INDEX:
                return
            retval = display_message_box(
                icon=QMessageBox.Warning,
                title='Delete memory',
                text=f'Delete {path.name}?',
                buttons=QMessageBox.Yes | QMessageBox.No,
            )
            if retval != QMessageBox.Yes:
                return
            path.unlink()
            self.set_index_line(path)
            self.load()

    class Page_Import(QWidget):
        def __init__(self, parent):
            super().__init__(parent)
            self.parent = parent
            self.propagate_config = False

            self.layout = CVBoxLayout(self)
            self.import_btn = QPushButton('Import Claude Code chats')
            self.import_btn.clicked.connect(self._on_import_clicked)

            self.delete_btn = QPushButton('Delete imported chats')
            self.delete_btn.clicked.connect(self._on_delete_clicked)

            self.status_lbl = QLabel('')
            self.status_lbl.setWordWrap(True)

            row = CHBoxLayout()
            row.addWidget(self.import_btn)
            row.addWidget(self.delete_btn)
            row.addStretch(1)
            self.layout.addLayout(row)
            self.layout.addWidget(self.status_lbl)
            self.layout.addStretch(1)

            self._thread = None

        def _on_import_clicked(self):
            if self._thread and self._thread.isRunning():
                return
            self.import_btn.setEnabled(False)
            self.status_lbl.setText('Importing…')
            self._thread = _ImportThread(self)
            self._thread.finished_with.connect(self._on_import_done)
            self._thread.start()

        def _on_import_done(self, result, exc):
            self.import_btn.setEnabled(True)
            if exc is not None:
                self.status_lbl.setText(f'Import failed: {exc}')
                display_message(str(exc), 'Import failed', icon='Critical')
                return
            msg = (
                f"{result['new_chats']} new chat(s), "
                f"{result['updated_chats']} updated with "
                f"{result['new_messages']} new message(s) across "
                f"{result['projects']} project(s). "
                f"{result['unchanged']} already up-to-date."
            )
            if result.get('errors'):
                msg += (f" {result['errors']} file(s) had no cwd and "
                        "were skipped.")
            self.status_lbl.setText(msg)
            display_message(msg, 'Import complete')

        def _on_delete_clicked(self):
            if self._thread and self._thread.isRunning():
                return
            retval = display_message_box(
                icon=QMessageBox.Warning,
                title='Delete imported chats',
                text='Delete every chat and message imported from '
                     'Claude Code? This cannot be undone.',
                buttons=QMessageBox.Yes | QMessageBox.No,
            )
            if retval != QMessageBox.Yes:
                return
            try:
                result = delete_imported_sessions()
            except Exception as exc:
                self.status_lbl.setText(f'Delete failed: {exc}')
                display_message(str(exc), 'Delete failed', icon='Critical')
                return
            msg = (f"Deleted {result['chats']} chat(s) and "
                   f"{result['messages']} message(s).")
            self.status_lbl.setText(msg)
            display_message(msg, 'Delete complete')
