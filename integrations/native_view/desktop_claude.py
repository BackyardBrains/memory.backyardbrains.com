"""Opt in to the already installed Watson Reader from Claude Desktop on macOS."""
import json
import os
from pathlib import Path
import sys
import tempfile

NAME = 'watson-reader'


def unique_keys(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('Duplicate keys in Claude Desktop settings. No changes made.')
    return obj


def install(home, applications=Path('/Applications')):
    home = Path(home).resolve()
    if not any((base / 'Claude.app').is_dir() for base in (applications, home / 'Applications')):
        return {'changed': False, 'reason': 'Claude Desktop not installed'}
    config = home / 'Library/Application Support/Claude/claude_desktop_config.json'
    server = home / '.codex/plugins' / NAME / 'server.py'
    if any(p.resolve() != p for p in (config, server)):
        raise ValueError('Unexpected linked settings or plugin path. No changes made.')
    if not server.is_file():
        raise ValueError('Install the Watson Reader plugin first.')
    if not sys.executable or not Path(sys.executable).is_absolute():
        raise ValueError('Run the installer with an absolute Python executable.')
    entry = {'command': sys.executable, 'args': ['-I', '-B', str(server), '--claude-desktop']}
    old = config.read_bytes() if config.exists() else None
    data = json.loads(old, object_pairs_hook=unique_keys) if old is not None else {}
    if not isinstance(data, dict) or not isinstance(data.setdefault('mcpServers', {}), dict):
        raise ValueError('Unexpected Claude Desktop settings. No changes made.')
    servers = data['mcpServers']
    if NAME in servers:
        if servers[NAME] != entry:
            raise ValueError('Conflicting Watson Reader configuration. No changes made.')
        return {'changed': False}
    servers[NAME] = entry
    content = json.dumps(data, indent=2, allow_nan=False) + '\n'
    config.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    result = {'changed': True}
    if old is not None:
        with tempfile.NamedTemporaryFile(dir=config.parent, prefix='.before-watson-', delete=False) as backup:
            backup.write(old)
            backup.flush()
            os.fsync(backup.fileno())
            result['backup'] = backup.name
    with tempfile.TemporaryDirectory(dir=config.parent) as tmp:
        stage = Path(tmp) / config.name
        with stage.open('w', encoding='utf-8') as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        if config.resolve() != config or old != (config.read_bytes() if config.exists() else None):
            raise ValueError('Claude Desktop settings changed during setup. Retry.')
        stage.replace(config)
    return result


if __name__ == '__main__':
    os.umask(0o077)
    print(json.dumps(install(Path.home())))
