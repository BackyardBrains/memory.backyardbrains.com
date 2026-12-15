"""Run with python3 -I -B test_desktop_claude.py. Uses an isolated fake home."""
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('desktop_claude', ROOT / 'desktop_claude.py')
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class ClaudeSetup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve() / 'Mac User'
        self.applications = self.home.parent / 'Applications'
        self.app = self.applications / 'Claude.app'
        self.app.mkdir(parents=True)
        self.config = self.home / 'Library/Application Support/Claude/claude_desktop_config.json'
        self.server = self.home / '.codex/plugins/watson-reader/server.py'
        self.server.parent.mkdir(parents=True)
        self.server.write_text('# fixture')

    def install(self):
        return installer.install(self.home, self.applications)

    def test_preserve_backup_and_idempotence(self):
        self.config.parent.mkdir(parents=True)
        old = b'{"other":true,"mcpServers":{"custom":{"command":"sample","env":{"id":"fixture"}}}}'
        self.config.write_bytes(old)
        outcome = self.install()
        self.assertTrue(outcome['changed'])
        backup = Path(outcome['backup'])
        self.assertEqual(backup.read_bytes(), old)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        data = json.loads(self.config.read_bytes())
        entry = data['mcpServers'].pop('watson-reader')
        self.assertEqual(data, json.loads(old))
        self.assertEqual(entry, dict(command=sys.executable,
                                    args=['-I', '-B', str(self.server), '--claude-desktop']))
        self.assertEqual(self.install(), {'changed': False})
        self.assertEqual(len(list(self.config.parent.iterdir())), 2)

    def test_no_app_and_user_app(self):
        self.app.rmdir()
        self.assertFalse(self.install()['changed'])
        self.assertFalse(self.config.parent.exists())
        (self.home / 'Applications/Claude.app').mkdir(parents=True)
        self.assertEqual(self.install(), {'changed': True})
        self.assertIn('watson-reader', json.loads(self.config.read_bytes())['mcpServers'])

    def test_missing_server(self):
        self.server.unlink()
        with self.assertRaises(ValueError):
            self.install()
        self.assertFalse(self.config.parent.exists())

    def test_conflict_and_invalid(self):
        self.config.parent.mkdir(parents=True)
        for raw in ['{"mcpServers":{"watson-reader":{"command":"custom"}}}',
                    '{"mcpServers":null}', '{"a":1,"a":2}', '[]', '{']:
            self.config.write_text(raw)
            with self.assertRaises(ValueError):
                self.install()
            self.assertEqual(self.config.read_text(), raw)
        self.assertEqual(list(self.config.parent.iterdir()), [self.config])

    def test_linked_settings(self):
        self.config.parent.mkdir(parents=True)
        self.config.symlink_to(self.home / 'other')
        with self.assertRaises(ValueError):
            self.install()
        self.assertTrue(self.config.is_symlink())


if __name__ == '__main__':
    unittest.main()
