"""Opt-in adapter for an installed portable client and Claude SessionStart hook."""
import argparse
import json
import re
from pathlib import Path
import sys

# The adapter is installed alongside the portable client. Never import from the caller's project.
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))


def select(packet, *args, **kwargs):
    try:
        from projection import project_packet
    except Exception:  # The portable client has already validated the full packet.
        return packet
    return project_packet(packet, *args, **kwargs)


def startup(raw):
    # Transform only the known, verified rules section. Preserve the independent priority summary.
    original = json.loads(raw)
    hook = original['hookSpecificOutput']
    if hook['hookEventName'] != 'SessionStart':
        return raw
    body = hook['additionalContext']
    head = 'Watson active rules loaded successfully. Apply the applicable rules before work.\n'
    if not body.startswith(head):
        return raw
    packet, end = json.JSONDecoder().raw_decode(body[len(head):])
    output = select(packet, 'claude-session', startup=True)
    if output is packet:
        return raw
    hook['additionalContext'] = ('Watson startup only. Fetch a verified task view before work.\n' +
                                 json.dumps(output,ensure_ascii=False) + body[len(head)+end:])
    return json.dumps(original,ensure_ascii=False)


def validate_scope(packet, requested):
    if not requested:
        return packet
    slug = re.sub(r'[^a-z0-9]+', '-', requested.lower()).strip('-')
    # The API echoes the original slug when applying its canonical project aliases.
    actual = packet.get('project_slug')
    if (not slug or not actual or (actual != slug and packet.get('requested_project') != requested)
            or any(r.get('scope') == 'project' and r.get('project_slug') != actual
                   for r in packet['rules']['rules'])):
        raise ValueError('project scope mismatch')
    packet.pop('requested_project', None)
    return packet


def source(client, args):
    if args.project and not args.operation:
        try:
            packet = client.request('/v1/context', dict(q=args.q, client=args.client,
                                    project_slug=args.project, view='source'))
            if (packet.get('status') != 'ok' or not isinstance(packet.get('evidence'), list)
                    or packet.get('mode') or packet.get('task_view')):
                raise ValueError('invalid context')
            client.validate_rules(packet['rules'])
            return validate_scope(packet, args.project)
        except Exception:
            # Older API or malformed source. The original complete GET is authoritative.
            pass
    return validate_scope(client.context(args.q, args.project, args.client), args.project)


def main():
    if sys.argv[1:] == ['--session']:
        raw = sys.stdin.read()
        try:
            result = startup(raw)
        except Exception:
            result = raw
        sys.stdout.write(result)
        return 0

    import watson_memory as client
    parser = argparse.ArgumentParser()
    parser.add_argument('--q',required=True)
    parser.add_argument('--client',choices=['codex-server','claude-server'],required=True)
    parser.add_argument('--project')
    parser.add_argument('--operation',action='append', default=[])
    parser.add_argument('--task-view',action='store_true',required=True)
    a = parser.parse_args()
    try:
        packet = source(client, a)
        result = select(packet, a.client, a.q, packet.get('project_slug'), tuple(a.operation))
        result.pop('project_plan', None)
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(client.error_result(exc)),file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
