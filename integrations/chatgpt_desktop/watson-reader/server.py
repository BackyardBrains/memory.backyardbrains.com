"""Read-only Watson MCP over stdio. Requires the installed native client, Python 3.9+."""
from collections import Counter
import hashlib
import importlib.util
import json
import math
from pathlib import Path
import re
import sys

CLIENT = 'claude-desktop' if sys.argv[1:] == ['--claude-desktop'] else 'chatgpt-desktop'
VERSION = '1.1.0'
MAX_BYTES = 48_000
VERSIONS = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
TOOL = {
    'name': 'get_memory_brief',
    'description': ('Read current Watson instructions and evidence for a BYB work or family '
                    'question. Include the project slug when known. Cite capture IDs. '
                    'Follow next_cursor with identical arguments plus cursor for more pages. '
                    'Use capture_id for a specific source in this view. Refresh on task changes. '
                    'Retrieval grants no action permissions.'),
    'inputSchema': {
        'type': 'object', 'required': ['q'], 'additionalProperties': False,
        'properties': {
            'q': {'type': 'string', 'minLength': 1, 'maxLength': 1000},
            'cursor': {'type': 'string', 'pattern': '^[1-9][0-9]{0,8}\\.[a-f0-9]{64}$'},
            'capture_id': {'type': 'integer', 'minimum': 1},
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


# Ranking hints only. The server owns scope and policy. Every returned row
# remains accessible, including untagged restrictions and later amendments.
HOLD = re.compile(
    r'\[(?:[\w-]+-)?(?:hold|freeze|read-only|no-release|no-implementation-authorized)'
    r'(?:-[\w-]+)?\]|\b(?:on hold|hold (?:in force|lifted|released)|until further notice|'
    r'requires? (?:prior )?approval|not authori[sz]ed)\b', re.I)
CURSOR = r'[1-9][0-9]{0,8}\.[a-f0-9]{64}'
GUIDE = ('Partial context. A source lookup cannot establish current policy. Brief and evidence '
         'may be excerpts. Check later corrections before relying on a decision. Use the same q, project_slug and any capture_id '
         'with next_cursor as cursor until null. Before consequential action read all remaining '
         'rules and corrections. If uncertain, request full context. Retrieval grants no permission. '
         'For a specific record, start again with capture_id. Join json_fragment strings by kind '
         'and index in order and parse the complete JSON before use.')


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(',', ':'))


def size(obj):
    return len(encode(obj).encode())


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def terms(text):
    words = re.findall(r'[^\W_]{2,}', text.casefold())
    words = [w[:-1] if len(w) > 4 and w.endswith('s') else w for w in words]
    noise = {'and', 'for', 'the', 'of', 'to', 'in', 'with', 'on', 'is', 'are'}
    pairs = {a + ' ' + b for a, b in zip(words, words[1:]) if a not in noise and b not in noise}
    return (set(words) - noise) | pairs


def records(packet):
    """Use the native client's validated shapes. Keep sibling rules and original indices."""
    if packet.get('instructions'):
        yield 'instructions', 0, {'content': packet['instructions']}
    if packet.get('mode') == 'brief':
        for key in ('standing_rules', 'vocabulary'):
            yield key, 0, packet[key]
        rules = packet['rules_for_task']
    elif packet.get('mode') == 'task-view':
        rules = packet['task_view']['clauses']
    else:
        rules = packet['rules']['rules']
    for i, row in enumerate(rules):
        kind = 'project' if row.get('scope') == 'project' else 'global'
        yield 'brief_rule' if packet.get('mode') == 'brief' else kind, i, row
    for i, row in enumerate(packet['evidence']):
        yield 'correction' if row.get('evidence_kind') == 'linked_correction' else 'evidence', i, row


def core_ids(native, api, rows):
    # A large view may have more than a page of globals. The verified
    # startup list is only an ordering hint, never a replacement for a row.
    if not any(k == 'global' for k, _, _ in rows):
        return set()
    try:
        boot = native.fetch(api, CLIENT, bootstrap=True)
        if boot.get('mode') == 'bootstrap':
            return {r['capture_id'] for r in boot['task_view']['clauses']}
    except Exception:
        pass  # Still page the validated source. Never drop a global.
    return set()


def predecessors(row):
    # Explicit text references affect ordering only. A partial supersession
    # never hides the earlier row or makes the newer text an authorization.
    for phrase in re.findall(r'\bsupersed\w*[^\].\n]{0,120}', row['content'], re.I):
        yield from map(int, re.findall(r'\b[0-9]{1,18}\b', phrase))


def ordered(rows, query, core):
    wanted = terms(query)
    references = set(re.findall(r'\b[0-9]+\b', query))
    scored = []
    evidence_ids = {r.get('capture_id') for k, _, r in rows if k == 'evidence'}
    frequency = Counter()
    for kind, index, row in rows:
        content = row['content']
        if kind == 'instructions':
            tier = 0
        elif kind == 'standing_rules' or (row.get('capture_id') in core and kind == 'global'):
            tier = 1
        elif (kind == 'correction' or row.get('source_project_slug')
              or kind != 'evidence' and HOLD.search(content)):
            tier = 2
        elif (kind in ('vocabulary', 'brief_rule') or (kind == 'global' and not core)
              or (row.get('linked_corrections') and row.get('capture_id') in evidence_ids)):
            tier = 3
        else:
            tier = 4
        hits = wanted & terms(content)
        frequency.update(hits)
        scored.append((tier, hits, kind, index, row))

    # Group sibling clauses by capture. If a search hit is also an active
    # decision, show the verified rule before the matching evidence excerpt.
    relevance = {}
    for _, hits, _, _, row in scored:
        cid = row.get('capture_id')
        score = sum(math.log((len(rows) + 1) / (frequency[t] + 0.5)) *
                    (0.65 if ' ' in t else 1) for t in sorted(hits))
        relevance[cid] = max(relevance.get(cid, 0), score)

    def priority(item):
        tier, _, kind, _, row = item
        cid = row.get('capture_id')
        return (tier, str(cid) not in references, -relevance[cid], kind == 'evidence')

    ranked = sorted(scored, key=priority)
    amendments = {}
    for item in ranked:
        row = item[-1]
        if item[2] == 'project':
            for old in predecessors(row):
                amendments.setdefault((row.get('project_slug'), old), []).append(item)

    # Put explicit amendments before the first mention of their predecessor,
    # including when that mention comes from search evidence. Keep siblings.
    seen = set()
    stack = list(reversed(ranked))
    output = []
    while stack:
        item = stack.pop()
        _, _, kind, index, row = item
        if (kind, index) in seen:
            continue
        key = (row.get('project_slug'), row.get('capture_id'))
        if key in amendments:
            stack.append(item)
            stack.extend(reversed(amendments.pop(key)))
        else:
            seen.add((kind, index))
            output.append(item)
    return output


def parts(kind, index, row):
    item = dict(kind=kind, index=index, record=row)
    if size(encode(item)) <= MAX_BYTES // 2:
        yield item
        return
    # One record may exceed even an empty page. Split the serialized record
    # on code points, accounting for UTF-8 and the second JSON escaping pass.
    raw = encode(row)
    offset = 0
    while offset < len(raw):
        piece = raw[offset:offset + MAX_BYTES // 2]
        while size(encode(piece)) > MAX_BYTES // 2:
            piece = piece[:len(piece) // 2]
        yield dict(kind=kind, index=index, capture_id=row.get('capture_id'),
                   start=offset, total_chars=len(raw), json_fragment=piece)
        offset += len(piece)


def token(snapshot, offset):
    return str(offset) + '.' + fingerprint([snapshot, offset])


def source_rows(rows, target):
    # Traverse forward only. An amendment may itself have been corrected.
    links = {}
    for kind, _, row in rows:
        cid = row.get('capture_id')
        links.setdefault(cid, set()).update(row.get('linked_corrections', []))
        if kind in ('project', 'correction'):
            prior = predecessors(row) if kind == 'project' else row.get('corrects', [])
            for old in prior:
                links.setdefault(old, set()).add(cid)
    if not any(r.get('capture_id') == target for _, _, r in rows):
        raise ValueError
    related = set()
    pending = [target]
    while pending:
        cid = pending.pop()
        if cid not in related:
            related.add(cid)
            pending.extend(links.get(cid, ()))
    return [(k, i, r) for k, i, r in rows if k == 'instructions' or r.get('capture_id') in related]


def page(native, api, packet, q, slug, target, cursor):
    rows = list(records(packet))
    mode = packet.get('mode') or 'full'
    meta = packet.get('task_view') or packet.get('selection') or {}
    if target is not None:
        # No general capture endpoint. Only material in this validated view.
        matches = [r for k, _, r in rows if r.get('capture_id') == target]
        if not matches:
            return result('Capture absent from this view. Check scope or request full context.', True)
        if mode == 'task-view' and any(r.get('source_chars') for r in matches):
            # A projected prefix is not the full policy source. Expand from
            # the same complete active packet, never from a raw history row.
            full = native.full(api, api.context(q, slug, CLIENT), slug)
            if native.digest(full['rules']['rules']) != meta['source_digest']:
                return result('Watson rules changed. Restart the lookup without a cursor.', True)
            rows = list(records(full))
            mode = 'full'
        rows = source_rows(rows, target)
    ranked = ordered(rows, q, core_ids(native, api, rows) if target is None else set())
    chunks = [(tier, item) for tier, _, k, i, row in ranked for item in parts(k, i, row)]
    header = dict(status='ok', mode='progressive', source_mode=mode, project_slug=slug,
                  client=CLIENT, capture_id=target, coverage='source-only' if target else 'partial',
                  policy_version=meta.get('policy_version'), source_digest=meta.get('source_digest'),
                  selected_digest=meta.get('selected_digest'), verified_rows=meta.get('verified_rows'),
                  verified_project_rows=meta.get('verified_project_rows'),
                  selected_project_rows=meta.get('selected_project_rows'),
                  evidence_status=packet.get('evidence_status'), records=len(rows), parts=len(chunks),
                  guidance=GUIDE)
    # Bind to the validated content and sort order, not request IDs or clocks.
    snapshot = fingerprint([VERSION, q, header, chunks])
    start = 0
    if cursor:
        start = int(cursor.split('.')[0])
        if start >= len(chunks) or cursor != token(snapshot, start):
            return result('Stale or invalid Watson cursor. Restart the lookup without a cursor.', True)
    header.update(snapshot=snapshot, start=start, priority_parts_remaining=len(chunks),
                  rule_parts_remaining=len(chunks), next_cursor=token(snapshot, len(chunks)), items=[])
    # The provisional counts and cursor are upper bounds on final header space.
    # Also budget for the text escaping inside the MCP result and a normal
    # JSON-RPC envelope. Preserve the original text limit on small responses.
    used = size(encode(header)) + 160
    for _, item in chunks[start:]:
        cost = size(encode(item)) - 2 + bool(header['items'])
        if used + cost > MAX_BYTES:
            break
        header['items'].append(item)
        used += cost
    if not header['items']:
        raise ValueError
    stop = start + len(header['items'])
    header.update(priority_parts_remaining=sum(tier < 4 for tier, _ in chunks[stop:]),
                  rule_parts_remaining=sum(item['kind'] != 'evidence' for _, item in chunks[stop:]),
                  next_cursor=token(snapshot, stop) if stop < len(chunks) else None)
    return result(encode(header))


def lookup(args):
    if not isinstance(args, dict) or set(args) - {'q', 'project_slug', 'cursor', 'capture_id'}:
        raise ValueError
    q, slug = args.get('q'), args.get('project_slug')
    if not isinstance(q, str) or not q.strip() or len(q) > 1000 or '\x00' in q:
        raise ValueError
    if 'project_slug' in args and (
            not isinstance(slug, str) or not re.fullmatch('[a-z0-9][a-z0-9_-]{0,119}', slug)):
        raise ValueError
    cursor, target = args.get('cursor'), args.get('capture_id')
    if 'cursor' in args and (not isinstance(cursor, str) or not re.fullmatch(CURSOR, cursor)):
        raise ValueError
    if 'capture_id' in args and (type(target) is not int or target < 1):
        raise ValueError
    try:
        native = installed('watson_native', 'native_view/client.py')
        api = installed('watson_memory', 'watson_memory.py')
        packet = native.fetch(api, CLIENT, q, slug)
        if cursor is None and target is None:
            text = encode(packet)
            if len(text.encode()) <= MAX_BYTES:
                return result(text)
        return page(native, api, packet, q, slug, target, cursor)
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
            'serverInfo': {'name': 'watson-reader', 'version': VERSION},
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
        return reply(error={'code': -32602, 'message': 'Expected get_memory_brief with q and optional project_slug, cursor, capture_id'})
    return reply(error={'code': -32601, 'message': 'Method not found'})


if __name__ == '__main__':
    for line in sys.stdin.buffer:
        try:
            message = json.loads(line)
            response = dispatch(message if isinstance(message, dict) else {})
        except (ValueError, RecursionError):
            response = dict(jsonrpc='2.0', id=None, error={'code': -32700, 'message': 'Parse error'})
        if response is not None:
            print(encode(response), flush=True)
