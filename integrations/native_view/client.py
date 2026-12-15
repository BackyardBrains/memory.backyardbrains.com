"""Explicit native Watson client opt-in. Python 3.9+. Uses the installed portable client."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

PROTOCOL = 'watson.task-view.v1'


def digest(obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(data.encode()).hexdigest()


def positive_count(n):
    return type(n) is int and n > 0


def valid_hash(value):
    return isinstance(value, str) and bool(re.fullmatch('[a-f0-9]{64}', value))


def selected(packet, client, project, bootstrap):
    v = packet.get('task_view', {})
    clauses = v.get('clauses')
    return (
        packet.get('status') == 'ok'
        and packet.get('mode') == ('bootstrap' if bootstrap else 'task-view')
        and packet.get('project_slug') == project
        and 'rules' not in packet
        and isinstance(packet.get('evidence'), list)
        and v.get('protocol') == PROTOCOL
        and v.get('client') == client
        and v.get('purpose', 'bootstrap' if bootstrap else 'task') == ('bootstrap' if bootstrap else 'task')
        and v.get('complete_packet_verified') is True
        and positive_count(v.get('verified_rows'))
        and positive_count(v.get('selected_rows'))
        and isinstance(clauses, list)
        and len(clauses) == v['selected_rows'] <= v['verified_rows']
        and all(isinstance(row, dict) and row.get('capture_id')
                and isinstance(row.get('content'), str) and row['content'].strip()
                and (row.get('scope') != 'project' or
                     (not bootstrap and project and row.get('project_slug') == project))
                for row in clauses)
        and v.get('selected_digest') == digest(clauses)
        and valid_hash(v.get('source_digest'))
        and valid_hash(v.get('policy_version'))
    )


def full(api, packet, project):
    if (packet.get('status') != 'ok' or packet.get('project_slug') != project
            or not isinstance(packet.get('evidence'), list)
            or packet.get('mode') or packet.get('task_view')):
        raise ValueError('invalid_context')
    api.validate_rules(packet.get('rules'))
    return packet


def brief(packet, client):
    meta = packet.get('selection', {})
    rows = packet.get('rules_for_task')
    return (packet.get('mode') == 'brief' and packet.get('status') == 'ok'
            and packet.get('client') == client and not packet.get('project_slug')
            and not packet.get('missing')
            and all(isinstance(packet.get(k), dict) and packet[k].get('capture_id')
                    and packet[k].get('content') for k in ['standing_rules', 'vocabulary'])
            and isinstance(packet.get('rules_for_task'), list)
            and isinstance(packet.get('evidence'), list)
            and meta.get('protocol') == PROTOCOL
            and valid_hash(meta.get('policy_version'))
            and meta.get('outcome') in ('selected', 'core')
            and type(meta.get('selected_rows')) is int and meta['selected_rows'] == len(rows)
            and all(isinstance(r, dict) and r.get('capture_id') and r.get('content') for r in rows)
            and meta.get('selected_digest') == digest(rows))


def fetch(api, client, query='', project=None, bootstrap=False):
    if bootstrap and (query or project):
        raise ValueError('invalid_context')
    if re.search(r'\b(?:full|all|complete|entire)\s+(?:(?:the|current|active|applicable|global|watson|shared|memory|policy|project|standing)\s+){0,6}(?:rules?|policies|policy|instructions?|context|packet)\b', query, re.I):
        return full(api, api.context(query, project, client), project)
    params = {'client': client}
    if not bootstrap:
        params['q'] = query
    if project:
        params['project_slug'] = project
    if bootstrap or project:
        params['view'] = 'bootstrap' if bootstrap else 'task'
    try:
        if bootstrap or project:
            packet = api.request('/v1/context', params)
            if selected(packet, client, project, bootstrap):
                return packet
            if isinstance(packet, dict) and 'rules' in packet:
                return full(api, packet, project)
        elif query.strip():
            packet = api.request('/v1/brief', params)
            if brief(packet, client):
                return packet
    except Exception:
        # Only GETs. Retry through the unchanged complete-context path once.
        pass
    return full(api, api.context(query, project, client), project)


def main():
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import watson_memory as api

    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=('context', 'claude-session'))
    parser.add_argument('--task-view', action='store_true', required=True)
    parser.add_argument('--q', default='')
    parser.add_argument('--project')
    parser.add_argument('--client', required=True)
    args = parser.parse_args()
    startup = args.command == 'claude-session'
    try:
        packet = fetch(api, args.client, args.q, args.project, startup)
        text = json.dumps(packet, ensure_ascii=False)
        if not startup:
            print(text)
            return 0
        text = 'Watson startup only. Fetch task context before work.\n' + text
    except Exception as exc:
        error = json.dumps(api.error_result(exc))
        if not startup:
            print(error, file=sys.stderr)
            return 1
        text = ('Watson rules were not loaded: ' + error +
                '. Retry the complete context command before memory-dependent work.')
    print(json.dumps({'hookSpecificOutput': {'hookEventName': 'SessionStart',
                                              'additionalContext': text}}, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
