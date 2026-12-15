"""Opt-in adapter for an installed portable client and Claude SessionStart hook."""
import argparse
import json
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
        packet = client.context(a.q, a.project, a.client)
        result = select(packet, a.client, a.q, a.project, tuple(a.operation))
        print(json.dumps(result,ensure_ascii=False))
        return 0
    except Exception as exc:
        print(json.dumps(client.error_result(exc)),file=sys.stderr)
        return 1


if __name__ == '__main__':
    sys.exit(main())
