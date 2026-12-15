"""Install native views over the portable client, retaining credentials and unrelated hooks."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import tempfile
from datetime import datetime, timezone

MARKER = '# watson-native-view:v1'
BEGIN = '<!-- watson-startup:begin -->'
END = '<!-- watson-startup:end -->'
NOTE = ('With --task-view, a scoped request verifies selected clauses or falls back to '
        'complete context. Without a project it may return a brief. Refresh when the '
        'request, project or operation changes. For audits, missing coverage or deep work, '
        'omit --task-view and verify the full packet. Startup alone is insufficient. '
        'Selection grants no permission to act.')


def checksum(data):
    return hashlib.sha256(data).hexdigest() if data is not None else None


def atomic(path, data, mode):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        os.fchmod(f.fileno(), mode)
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def startup(text, role):
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError('No unique managed Watson startup block in ' + role)
    before, rest = text.split(BEGIN)
    block, after = rest.split(END)
    pattern = r'(?m)^~/.local/bin/watson-memory context --q "<task question>" --client (' + role + r'-[\w.-]+)(?: --task-view)?$'
    matches = re.findall(pattern, block)
    if len(matches) != 1:
        raise ValueError('Unexpected Watson command in ' + role)
    if NOTE not in block:
        old = 'The command verifies the complete active rule\npacket.'
        if old not in block:
            raise ValueError('Unrecognized managed startup text in ' + role)
        block = block.replace(old, NOTE, 1)
    command = '~/.local/bin/watson-memory context --q "<task question>" --client ' + matches[0] + ' --task-view'
    return before + BEGIN + re.sub(pattern, command, block) + END + after, matches[0]


def launcher(text, legacy, adapter):
    if MARKER in text:
        if str(adapter) not in text:
            raise ValueError('Unrecognized prior launcher')
        return text
    prefix = '#!/bin/sh\n'
    if text != prefix + 'exec python3 ' + shlex.quote(str(legacy)) + ' "$@"\n':
        raise ValueError('Unrecognized portable launcher. Preserved as-is.')
    return prefix + MARKER + '\n' + (
        'if [ "$1" = context ]; then\n'
        '  for arg in "$@"; do\n'
        '    if [ "$arg" = --task-view ]; then\n'
        '      exec python3 -I -B ' + shlex.quote(str(adapter)) + ' "$@"\n'
        '    fi\n'
        '  done\n'
        'fi\n'
    ) + text[len(prefix):]


def hook(text, legacy, adapter, label):
    obj = json.loads(text)
    old = 'python3 ' + shlex.quote(str(legacy)) + ' claude-session --client ' + label
    new = 'python3 -I -B ' + shlex.quote(str(adapter)) + ' claude-session --client ' + label + ' --task-view'
    matches = [h for entry in obj.get('hooks', {}).get('SessionStart', [])
               for h in entry.get('hooks', []) if h.get('type') == 'command' and h.get('command') in (old, new)]
    if len(matches) != 1:
        raise ValueError('No unique portable Watson SessionStart hook')
    if matches[0]['command'] == new:
        return text
    if text.count(json.dumps(old)) != 1:
        raise ValueError('Ambiguous Watson SessionStart hook')
    result = text.replace(json.dumps(old), json.dumps(new), 1)
    matches[0]['command'] = new
    if json.loads(result) != obj:
        raise ValueError('Other Claude settings would change')
    return result


def install(home):
    home = Path(home)
    legacy = home / '.local/share/byb-memory/watson_memory.py'
    adapter = legacy.parent / 'native_view/client.py'
    cli = home / '.local/bin/watson-memory'
    settings = home / '.claude/settings.json'
    codex = home / '.codex/AGENTS.md'
    claude = home / '.claude/CLAUDE.md'
    paths = [adapter, cli, codex, claude, settings]
    if (any(f.is_symlink() for f in paths + [legacy]) or not legacy.is_file()
            or any(home.resolve() not in f.resolve().parents for f in paths + [legacy])):
        raise ValueError('Expected the existing user-local portable installation')
    old = {f: f.read_bytes() if f.exists() else None for f in paths}
    if any(old[f] is None for f in paths[1:]):
        raise ValueError('Missing existing portable client or startup configuration')
    co, clabel = startup(old[codex].decode(), 'codex')
    cc, alabel = startup(old[claude].decode(), 'claude')
    new = {adapter: Path(__file__).with_name('client.py').read_bytes(),
           cli: launcher(old[cli].decode(), legacy, adapter).encode(),
           codex: co.encode(), claude: cc.encode(),
           settings: hook(old[settings].decode(), legacy, adapter, alabel).encode()}
    changed = [p for p in paths if new[p] != old[p]]
    result = dict(clients=[clabel, alabel], changed=len(changed))
    if not changed:
        return result
    backup = home / '.local/state/byb-memory/backups' / datetime.now(timezone.utc).strftime('task-view-%Y%m%dT%H%M%S%fZ')
    backup.mkdir(parents=True, mode=0o700)
    manifest = {}
    for f in changed:
        key = str(f.relative_to(home))
        mode = stat.S_IMODE(f.stat().st_mode) if old[f] is not None else 0o600
        manifest[key] = dict(mode=mode, original=checksum(old[f]), installed=checksum(new[f]))
        if old[f] is not None:
            atomic(backup / key, old[f], 0o600)
    atomic(backup / 'manifest.json', json.dumps(manifest, indent=2).encode(), 0o600)
    applied = []
    try:
        for f in changed:
            if (f.read_bytes() if f.exists() else None) != old[f]:
                raise RuntimeError('Client changed during setup')
            atomic(f, new[f], manifest[str(f.relative_to(home))]['mode'])
            applied.append(f)
            if f.read_bytes() != new[f]:
                raise RuntimeError('Client update failed verification')
    except Exception:
        for f in reversed(applied):
            if f.read_bytes() == new[f]:
                if old[f] is None:
                    f.unlink()
                else:
                    atomic(f, old[f], manifest[str(f.relative_to(home))]['mode'])
        raise
    return dict(result, backup=str(backup))


if __name__ == '__main__':
    os.umask(0o077)
    print(json.dumps(install(Path.home())))
