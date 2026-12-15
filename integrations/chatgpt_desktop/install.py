"""Offer Watson Reader in the Mac user's local marketplace. Does not enable it."""
import json
import os
from pathlib import Path
import tempfile

NAME = 'watson-reader'
FILES = ('plugin.json', 'mcp.json', 'server.py')
ENTRY = {
    'name': NAME, 'source': {'source': 'local', 'path': './.codex/plugins/' + NAME},
    'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
    'category': 'Productivity',
}


def install(home):
    home = Path(home).resolve()
    client = home / '.local/share/byb-memory'
    catalog = home / '.agents/plugins/marketplace.json'
    destination = home / '.codex/plugins' / NAME
    if any(path.resolve() != path for path in [catalog, destination, client]):
        raise ValueError('Unexpected linked directory or file. No changes made.')
    if not all((client / name).is_file() for name in ('watson_memory.py', 'native_view/client.py')):
        raise ValueError('Install the native Watson client first.')
    old = catalog.read_bytes() if catalog.exists() else None
    data = json.loads(old) if old is not None else {'name': 'byb-local', 'plugins': []}
    if (not isinstance(data, dict) or not data.get('name')
            or not isinstance(data.get('plugins'), list)
            or not all(isinstance(row, dict) for row in data['plugins'])):
        raise ValueError('Cannot safely extend this marketplace.')
    existing = [row for row in data['plugins'] if row.get('name') == NAME]
    if existing and existing != [ENTRY]:
        raise ValueError('Another Watson Reader entry already exists.')
    source = Path(__file__).resolve().parent / NAME
    payload = {name: (source / name).read_bytes() for name in FILES}
    if destination.exists():
        if ({p.name for p in destination.iterdir()} != set(FILES)
                or any((destination / k).is_symlink() or (destination / k).read_bytes() != v
                       for k, v in payload.items())):
            raise ValueError('Existing plugin differs. Preserved as installed.')
    else:
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
            stage = Path(tmp) / NAME
            stage.mkdir(mode=0o700)
            for name, content in payload.items():
                (stage / name).write_bytes(content)
            stage.rename(destination)
    if existing:
        return {'catalog_changed': False}
    data['plugins'].append(ENTRY)
    catalog.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    result = {'catalog_changed': True}
    if old is not None:
        with tempfile.NamedTemporaryFile(dir=catalog.parent, suffix='.before-watson', delete=False) as backup:
            backup.write(old)
            result['backup'] = backup.name
    with tempfile.TemporaryDirectory(dir=catalog.parent) as tmp:
        stage = Path(tmp) / catalog.name
        stage.write_text(json.dumps(data, indent=2) + '\n')
        if old != (catalog.read_bytes() if catalog.exists() else None):
            raise ValueError('Marketplace changed during installation. Retry.')
        stage.replace(catalog)
    return result


if __name__ == '__main__':
    os.umask(0o077)
    print(json.dumps(install(Path.home())))
    print('Relaunch ChatGPT Desktop and install watson-reader from Plugins in a local session.')
