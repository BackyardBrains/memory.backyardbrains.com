"""Offer Watson Reader in the Mac user's local marketplace. Does not enable it."""
import hashlib
import json
import os
from pathlib import Path
import tempfile

NAME = 'watson-reader'
FILES = ('plugin.json', 'mcp.json', 'server.py')
# The original release is the only installation we can identify for upgrade.
V1_SHA256 = {
    'plugin.json': '5bd6e9083545e1bda5c0a77aa4aedef2d3047ea90113db3b999b0486905cc0c4',
    'mcp.json': 'aeaa238644b141d34aa3e53f51099f990e8f1167cff0d31047c89123639d3905',
    'server.py': 'c0cc4980729be353a71d35d5834a253056447d282b7692c8463ed2856ef14cdc',
}
ENTRY = {
    'name': NAME, 'source': {'source': 'local', 'path': './.codex/plugins/' + NAME},
    'policy': {'installation': 'AVAILABLE', 'authentication': 'ON_INSTALL'},
    'category': 'Productivity',
}


def installed_files(destination):
    if (destination.resolve() != destination or not destination.is_dir()
            or {p.name for p in destination.iterdir()} != set(FILES)
            or any(p.is_symlink() or not p.is_file() for p in destination.iterdir())):
        raise ValueError('Unexpected plugin layout. Preserved as installed.')
    return {name: (destination / name).read_bytes() for name in FILES}


def install_reader(destination):
    source = Path(__file__).resolve().parent / NAME
    payload = {name: (source / name).read_bytes() for name in FILES}
    previous = installed_files(destination) if destination.exists() else None
    if previous == payload:
        return None
    if previous and {k: hashlib.sha256(v).hexdigest() for k, v in previous.items()} != V1_SHA256:
        raise ValueError('Existing plugin differs. Preserved as installed.')

    destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / NAME
        stage.mkdir(mode=0o700)
        for name, content in payload.items():
            (stage / name).write_bytes(content)
        if destination.resolve() != destination or previous != (
                installed_files(destination) if destination.exists() else None):
            raise ValueError('Plugin changed during installation. Retry.')
        if previous is None:
            stage.rename(destination)
            return None
        # Keep the complete previous directory on the same filesystem for rollback.
        backup = Path(tempfile.mkdtemp(prefix='.before-watson-', dir=destination.parent)) / NAME
        destination.rename(backup)
        try:
            stage.rename(destination)
        except OSError:
            backup.rename(destination)
            raise
        return str(backup)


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
    result = {'catalog_changed': not existing}
    plugin_backup = install_reader(destination)
    if plugin_backup:
        result['plugin_backup'] = plugin_backup
    if existing:
        return result
    data['plugins'].append(ENTRY)
    catalog.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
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
