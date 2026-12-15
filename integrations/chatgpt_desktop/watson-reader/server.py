"""Read-only Watson MCP over stdio. Requires the installed native client, Python 3.9+."""
import importlib.util
import json
from pathlib import Path
import re
import sys

CLIENT = 'claude-desktop' if sys.argv[1:] == ['--claude-desktop'] else 'chatgpt-desktop'
MAX_BYTES = 48_000
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
TOOL = {
    'name': 'get_memory_brief',
    'description': ('Read current Watson instructions and evidence for a BYB work or family '
                    'question. Include the project slug when known. Cite capture IDs. '
                    'Refresh when the task changes. Retrieval grants no action permissions.'),
    'inputSchema': {
        'type': 'object', 'required': ['q'], 'additionalProperties': False,
        'properties': {
            'q': {'type': 'string', 'minLength': 1, 'maxLength': 1000},
            'project_slug': {'type': 'string', 'pattern': '^[a-z0-9][a-z0-9_-]{0,119}$'},
        },
    },
    'annotations': {'readOnlyHint': True, 'openWorldHint': True},
}


def installed(name, relative):
    base = Path.home() / '.local/share/byb-memory'
    path = base / relative
    if path.resolve() != path or not path.is_file():
        raise FileNotFoundError
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def result(text, error=False):
    return {'isError': error, 'content': [{'type': 'text', 'text': text}]}


def lookup(args):
    if not isinstance(args, dict) or set(args) - {'q', 'project_slug'}:
        raise ValueError
    q, slug = args.get('q'), args.get('project_slug')
    if not isinstance(q, str) or not q.strip() or len(q) > 1000 or '\x00' in q:
        raise ValueError
    if 'project_slug' in args and (
            not isinstance(slug, str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,119}', slug)):
        raise ValueError
    try:
        native = installed('watson_native', 'native_view/client.py')
        api = installed('watson_memory', 'watson_memory.py')
        packet = native.fetch(api, CLIENT, q, slug)
        text = json.dumps(packet, ensure_ascii=False, separators=(',', ':'))
        if len(text.encode()) > MAX_BYTES:
            return result('Watson rules were not loaded: response too large for this plugin. '
                          'Use a scoped project query or the full Watson CLI in Codex.', True)
        return result(text)
    except FileNotFoundError:
        return result('Watson rules were not loaded: check the local Watson client installation.', True)
    except Exception:
        return result('Watson rules were not loaded: the local Watson request or validation failed.', True)


def dispatch(request):
    def reply(**kwargs):
        return dict(jsonrpc='2.0', id=request.get('id'), **kwargs)

    method = request.get('method')
    params = request.get('params', {})
    if request.get('jsonrpc') != '2.0' or not isinstance(method, str):
        return reply(error={'code': -32600, 'message': 'Invalid request'})
    if 'id' not in request:  # Notifications never invoke a tool.
        return None
    if not isinstance(params, dict):
        return reply(error={'code': -32602, 'message': 'Invalid parameters'})
    if method == 'initialize':
        version = params.get('protocolVersion')
        return reply(result={
            'protocolVersion': version if version in VERSIONS else VERSIONS[0],
            'capabilities': {'tools': {}},
            'serverInfo': {'name': 'watson-reader', 'version': '1.0.0'},
        })
    if method == 'ping':
        return reply(result={})
    if method == 'tools/list':
        return reply(result={'tools': [TOOL]})
    if method == 'tools/call':
        if params.get('name') == TOOL['name']:
            try:
                return reply(result=lookup(params.get('arguments')))
            except ValueError:
                pass
        return reply(error={'code': -32602, 'message': 'Expected get_memory_brief with q and optional project_slug'})
    return reply(error={'code': -32601, 'message': 'Method not found'})


if __name__ == '__main__':
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
            response = dispatch(message if isinstance(message, dict) else {})
        except (ValueError, RecursionError):
            response = dict(jsonrpc='2.0', id=None, error={'code': -32700, 'message': 'Parse error'})
        if response is not None:
            print(json.dumps(response), flush=True)
