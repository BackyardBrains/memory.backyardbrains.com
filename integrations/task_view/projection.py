"""Read-only, versioned projection of a complete Watson context, for opted-in clients."""
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import re
import time
import unicodedata
from datetime import datetime, timezone

VERSION = 'watson.task-view.v1'
HOME = Path(__file__).resolve().parent
CLIENTS = {'claude-server', 'codex-server', 'claude-session'}


def digest(value):
    wire = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha256(wire.encode()).hexdigest()


def checked(packet):
    rules = packet.get('rules', {})
    rows = rules.get('rules')
    if (packet.get('status') != 'ok' or rules.get('status') != 'ok'
            or rules.get('truncated') is not False or not isinstance(rows, list)
            or type(rules.get('total')) is not int or rules['total'] != len(rows)
            or not rows or not isinstance(packet.get('evidence'), list)
            or any(not isinstance(r, dict) or not r.get('capture_id')
                   or not isinstance(r.get('content'), str) or not r['content'].strip() for r in rows)):
        raise ValueError('invalid complete context')
    return rows


def normalize(text):
    return re.sub(r'[\W_]+', ' ', unicodedata.normalize('NFKC', text).casefold()).strip()


def identify(query, project, operations, profile):
    topics = profile['topics']
    found = set()
    text = normalize(query)
    for name, pattern in topics.items():
        if re.search(r'\b(?:' + pattern + r')\b', text):
            found.add(name)
    for name, weak, supporting in profile.get('qualify', []):
        rest = re.sub(r'\b(?:' + weak + r')\b', ' ', text)
        if (name in found and text != rest
                and not re.search(r'\b(?:' + topics[name] + r')\b', rest)
                and not re.search(r'\b(?:' + supporting + r')\b', text)):
            found.remove(name)
    # Adapter-supplied hints can add rules only. They never confer permission.
    for op in operations:
        if op not in profile['operations']:
            return set()
        found.update(profile['operations'][op])
    if found:
        found.update(profile.get("project_topics", {}).get(project, []))
    return found


def project_selection(packet, rows, query, project, operations):
    # Only the authenticated server computes a plan. The complete source packet
    # travels to the local validator with a binding to this exact request.
    meta = packet.get('project_plan')
    if meta is None:
        return rows
    protocol = 'watson.project-policy.v1'
    indices = meta['indices']
    if (meta['protocol'] != protocol or not isinstance(indices, list) or not indices
            or not all(type(i) is int and 0 <= i < len(rows) for i in indices)
            or indices != sorted(set(indices)) or operations
            or meta['binding'] != digest([protocol, project, query, operations,
                                          checked(packet), packet['evidence'], indices])):
        raise ValueError('invalid project plan')
    ids = {rows[i]['capture_id'] for i in indices}
    if any((i not in indices) and (r['capture_id'] in ids or r.get('source_project_slug')
                                   or r.get('linked_corrections')) for i, r in enumerate(rows)):
        raise ValueError('missing companion or restriction')
    return [rows[i] for i in indices]


def plan(packet, rows, profile, client, query, project, operations, startup, *, route='local'):
    if route not in ('local', 'brief', 'api'):
        return None, 'route'
    if route == 'local' and (client not in CLIENTS or startup != (client == 'claude-session')):
        return None, 'client'
    if project != packet.get('project_slug'):
        return None, 'scope'
    if not startup and route != 'brief' and (not project or not query.strip()):
        return None, 'missing_scope_or_request'
    if startup and (query or project or operations):
        return None, 'startup_scope'
    if (profile.get('protocol') != VERSION or not profile.get('index')
            or not profile.get('topics') or not profile.get('core')):
        return None, 'profile'
    if not startup and re.search(profile['force_full'], normalize(query)):
        return None, 'requested_complete'
    topics = set() if startup else identify(query, project, operations, profile)
    if not startup and not topics and route != 'brief':
        return None, 'unknown'
    included = set(profile['core'])
    for name in topics:
        included.update(profile['links'][name])
    sources = [r for r in rows if r.get('scope') == 'global']
    # Fingerprint all fields, including revision and the distinct reviewed projections of one source.
    # A missing or edited reviewed record forces full context pending review. A new record is not yet
    # linked to a topic, so it joins every view in full until the profile is reviewed.
    reviewed = Counter(profile['index'])
    if reviewed - Counter(digest(r) for r in sources):
        return None, 'global_change'
    unreviewed = {id(r) for r in sources if digest(r) not in reviewed}
    if not included <= {r['capture_id'] for r in sources}:
        return None, 'missing_clause'
    selected = []
    project_rows = [r for r in rows if r.get('scope') == 'project']
    retained = {id(r) for r in project_selection(packet, project_rows, query, project, operations)}
    for r in rows:
        if r.get('scope') == 'project':
            if startup:
                continue  # Bootstrap is never a task view. A task must fetch its own scope.
            if r.get('project_slug') != project:
                return None, 'project_mismatch'
            if id(r) in retained:
                selected.append(r)
        elif r.get('scope') != 'global':
            return None, 'bad_scope'
        elif id(r) in unreviewed:
            selected.append(r)
        elif r['capture_id'] in included:
            end = profile.get('prefix_chars', {}).get(str(r['capture_id']))
            if end is not None:
                if type(end) is not int or not 0 < end < len(r['content']):
                    return None, 'invalid_span'
                selected.append(dict(r, content=r['content'][:end], source_chars=[0, end]))
            else:
                selected.append(r)
    if not selected or not set(profile['core']) <= {r['capture_id'] for r in selected}:
        return None, 'incomplete'
    # Source identities, full text and revision are sufficient for the selected view.
    # Retain all project fields and distinguish multiple projections from a single source.
    selected = [r if r.get('scope') == 'project' else
                {k: r[k] for k in ('capture_id', 'revision', 'rule_id', 'content', 'source_chars') if k in r}
                for r in selected]
    view = dict(protocol=VERSION, purpose='bootstrap' if startup else 'task',
                client=client, topics=sorted(topics), policy_version=digest(profile),
                complete_packet_verified=True, verified_rows=len(rows),
                source_digest=digest(rows), selected_rows=len(selected),
                unreviewed_rows=len(unreviewed),
                selected_digest=digest(selected), clauses=selected)
    result = {k: v for k, v in packet.items() if k not in ('rules', 'project_plan')}
    if 'project_plan' in packet:
        view['project_policy'] = packet['project_plan']['protocol']
        view['verified_project_rows'] = len(project_rows)
        view['selected_project_rows'] = len(retained)
    result.update(mode='bootstrap' if startup else 'task-view', task_view=view)
    # Never present a filtered rules envelope as complete or let evidence grant permission.
    result['instructions'] = ('Startup only. Before any work fetch current task context. ' if startup else
                              'Selected instructions from a verified complete packet. Refresh on task, role, '
                              'project or operation changes. If coverage is uncertain request full context. ') + (
                              'No permission is granted by selection or retrieval. Past actions do not authorize repetition. Respect later corrections. ' + packet.get('instructions', ''))
    return result, 'bootstrap' if startup else 'selected'


def receipt(directory, client, reason, rows, result, elapsed):
    """Count-only local telemetry. Never record text, evidence, identifiers of people or request hashes."""
    view = result.get('task_view', {})
    sent = view.get('clauses', rows)
    entry = dict(at=datetime.now(timezone.utc).isoformat(), client=client, outcome=reason,
                 version=view.get('policy_version','')[:16], source_rows=len(rows), rendered_rows=len(sent),
                 global_rows=sum(r.get('scope') != 'project' for r in sent),
                 source_chars=sum(len(r['content']) for r in rows),
                 rendered_chars=sum(len(r['content']) for r in sent), selection_ms=round(elapsed*1000,2))
    fd = os.open(directory / 'events.jsonl', os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd,'a') as f:
        f.write(json.dumps(entry,sort_keys=True)+'\n')


def project_packet(packet, client, query='', project=None, operations=(), startup=False, directory=HOME,
                   *, server_label=None):
    # Reject an invalid source even if the selector is switched off.
    rows = checked(packet)
    if 'project_plan' in packet:
        # Internal transport metadata never appears in a fallback packet.
        original = {k: v for k, v in packet.items() if k != 'project_plan'}
    else:
        original = packet
    start = time.monotonic()
    try:
        switch = (directory / 'enabled').read_text().strip()
        profile = json.loads((directory / 'profile.json').read_text())
        if not switch or digest(profile) != switch:
            return original
        result, reason = plan(packet, rows, profile, client, query, project, operations, startup,
                              route='api' if server_label is not None else 'local')
        if result is None:
            result = original
        else:
            rendered = json.loads(json.dumps(result, ensure_ascii=False))
            v = rendered['task_view']
            if (len(v['clauses']) != v['selected_rows'] or digest(v['clauses']) != v['selected_digest']
                    or v['source_digest'] != digest(rows) or v['policy_version'] != switch
                    or (directory / 'enabled').read_text().strip() != switch):
                result, reason = original, 'invalid_render'
    except FileNotFoundError:
        return original
    except Exception:
        result, reason = original, 'selector_error'
    try:
        receipt(directory, server_label or client, reason, rows, result, time.monotonic()-start)
    except OSError:
        return original
    return result
