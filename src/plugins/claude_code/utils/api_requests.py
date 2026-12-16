import hashlib
import json
from collections import defaultdict

from claude_agent_sdk._internal.sessions import _read_session_file

REQUEST_PREFIX = '{"type":"api-request","sessionId":"'
ID_KEY = '","id":"'


def _hash(message):
    return hashlib.sha256(json.dumps(
        message, separators=(',', ':'), ensure_ascii=False, sort_keys=True,
    ).encode()).hexdigest()


def api_request(session_id, entry_uuid):
    """The API request that produced the session's assistant entry
    ``entry_uuid``, rebuilt from the CLI's request log in the transcript.
    Each logged request keeps ``keep`` messages of its ``base`` request and
    appends the ``tail`` messages, by hash. The CLI only logs a message as
    a blob when it isn't a transcript entry: a user entry, or the assistant
    entries of one API message. None if the entry has no logged request.
    Requests are most of the file but only their chain is needed, so
    they're kept unparsed until it reaches them."""
    requests, shapes, blobs = {}, {}, {}
    # by API message id, the assistant blocks and the results of its tools
    assistant_blocks, result_blocks = defaultdict(list), defaultdict(list)
    message_ids = {}
    request_id = None
    for line in (_read_session_file(session_id, None) or '').splitlines():
        if line.startswith(REQUEST_PREFIX):
            start = line.index(ID_KEY, len(REQUEST_PREFIX)) + len(ID_KEY)
            requests[line[start:line.index('"', start)]] = line
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError:
            continue
        kind = entry.get('type')
        if kind == 'api-request':
            requests[entry['id']] = entry
        elif kind == 'api-request-shape':
            shapes[entry['shapeHash']] = entry['shape']
        elif kind == 'api-request-blob':
            blobs[entry['hash']] = entry['message']
        elif kind == 'user':
            content = entry['message']['content']
            if isinstance(content, str):
                content = [{'type': 'text', 'text': content}]
            message = {'role': 'user', 'content': content}
            blobs.setdefault(_hash(message), message)
            source = message_ids.get(entry.get('sourceToolAssistantUUID'))
            if source:
                result_blocks[source] += content
        elif kind == 'assistant':
            message_ids[entry['uuid']] = entry['message'].get('id')
            assistant_blocks[entry['message'].get('id')] += entry['message']['content']
        if entry.get('uuid') == entry_uuid:
            request_id = entry.get('requestRef')
    for role, grouped in (('assistant', assistant_blocks), ('user', result_blocks)):
        for content in grouped.values():
            message = {'role': role, 'content': content}
            blobs.setdefault(_hash(message), message)
    if request_id not in requests:
        return None

    chain = []
    request = requests[request_id]
    while request:
        if isinstance(request, str):
            request = json.loads(request)
        chain.append(request)
        request = requests.get(request.get('base'))
    messages = []
    for request in reversed(chain):
        del messages[request.get('keep', 0):]
        messages += [
            blobs.get(h, {'role': 'unknown', 'content': f'Not in transcript: {h}'})
            for h in request['tail']
        ]

    return {**request['params'], **shapes.get(request['shapeHash'], {}), 'messages': messages}


def message_context(log):
    """The API request behind a message, from its log, as readable text.
    None if the transcript has no logged request for it."""
    request = api_request(log['session_id'], log['uuid'])
    return request and format_request(request)


def _block_text(block):
    kind = block.get('type')
    if kind == 'text':
        return block['text']
    if kind == 'thinking':
        return f"[thinking]\n{block['thinking']}"
    if kind == 'tool_result':
        content = block.get('content', '')
        if isinstance(content, list):
            content = '\n'.join(_block_text(b) for b in content)
        return f"[tool_result {block.get('tool_use_id')}]\n{content}"
    return json.dumps(block, indent=2)


def format_request(request):
    """``request`` as readable text, with every prompt text verbatim."""
    params = {k: v for k, v in request.items() if k not in ('system', 'tools', 'messages')}
    parts = ['===== PARAMS =====', json.dumps(params, indent=2)]

    parts.append('\n===== SYSTEM =====')
    for block in request.get('system', []):
        parts += ['----------', _block_text(block)]

    tools = request.get('tools', [])
    parts.append(f'\n===== TOOLS ({len(tools)}) =====')
    for tool in tools:
        rest = {k: v for k, v in tool.items() if k not in ('name', 'description')}
        parts += [
            f"---------- {tool.get('name')}",
            tool.get('description', ''),
            json.dumps(rest, indent=2),
        ]

    parts.append('\n===== MESSAGES =====')
    for message in request['messages']:
        content = message['content']
        if isinstance(content, str):
            content = [{'type': 'text', 'text': content}]
        parts.append(f"---------- {message['role']}")
        parts += [_block_text(block) for block in content]
    return '\n'.join(parts)
