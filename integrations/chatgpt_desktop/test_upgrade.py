"""Exercise upgrade paths with an isolated home. Run python3 -I -B test_upgrade.py."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('reader_installer', ROOT / 'install.py')
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        client = self.home / '.local/share/byb-memory'
        (client / 'native_view').mkdir(parents=True)
        for path in ['watson_memory.py', 'native_view/client.py']:
            (client / path).touch()
        self.catalog = self.home / '.agents/plugins/marketplace.json'
        self.catalog.parent.mkdir(parents=True)
        self.old_catalog = json.dumps({'name': 'mine', 'plugins': [{'name': 'other'}, installer.ENTRY]})
        self.catalog.write_text(self.old_catalog)
        self.reader = self.home / '.codex/plugins' / installer.NAME
        self.reader.mkdir(parents=True)
        # Keep the test runnable in a standalone installer bundle without git history.
        self.previous = {name: ('previous ' + name).encode() for name in installer.FILES}
        for name, content in self.previous.items():
            (self.reader / name).write_bytes(content)
        self.assertEqual(set(installer.V1_SHA256), set(self.previous))
        hashes = {name: hashlib.sha256(data).hexdigest() for name, data in self.previous.items()}
        fixture = patch.object(installer, 'V1_SHA256', hashes)
        fixture.start()
        self.addCleanup(fixture.stop)

    def test_upgrade_preserves_catalog_and_old_reader_once(self):
        result = installer.install(self.home)
        self.assertFalse(result['catalog_changed'])
        backup = Path(result['plugin_backup'])
        self.assertEqual(backup.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(installer.installed_files(backup), self.previous)
        expected = {name: (ROOT / installer.NAME / name).read_bytes() for name in installer.FILES}
        self.assertEqual(installer.installed_files(self.reader), expected)
        self.assertEqual(installer.install(self.home), {'catalog_changed': False})
        self.assertEqual(self.catalog.read_text(), self.old_catalog)

    def test_changed_file_extra_file_and_link_rejected(self):
        for name in (*installer.FILES, 'extra'):
            path = self.reader / name
            path.write_text('custom')
            with self.assertRaises(ValueError):
                installer.install(self.home)
            self.assertEqual(path.read_text(), 'custom')
            path.unlink()
            if name in self.previous:
                path.write_bytes(self.previous[name])
        server = self.reader / 'server.py'
        saved = server.rename(self.home / 'original')
        server.symlink_to(saved)
        with self.assertRaises(ValueError):
            installer.install(self.home)
        self.assertTrue(server.is_symlink())
        self.assertEqual(saved.read_bytes(), self.previous['server.py'])
        self.assertEqual(self.catalog.read_text(), self.old_catalog)

    def test_failed_swap_restores_previous_version(self):
        rename = Path.rename

        def fail_once(source, target):
            if target == self.reader and not source.parent.name.startswith('.before-watson-'):
                raise OSError('simulated swap failure')
            return rename(source, target)

        with patch.object(Path, 'rename', fail_once), self.assertRaises(OSError):
            installer.install(self.home)
        self.assertEqual(installer.installed_files(self.reader), self.previous)
        self.assertEqual(self.catalog.read_text(), self.old_catalog)


if __name__ == '__main__':
    unittest.main()
