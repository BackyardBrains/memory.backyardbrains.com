"""Standalone Python 3.9 contract tests, without external services."""
from pathlib import Path
import importlib.util
import json
import shlex
import subprocess
import tempfile
import unittest
from unittest.mock import patch


def local(name):
    spec = importlib.util.spec_from_file_location('native_' + name, Path(__file__).with_name(name + '.py'))
    item = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(item)
    return item


client, installer = local('client'), local('install')
LABEL = 'codex-spike'
ROW = {'capture_id': 5, 'content': 'Café controls'}


class Fixture:
    def __init__(self, packet):
        self.packet = packet
        self.calls = []
        self.original = 0

    def request(self, path, params):
        self.calls.append((path, params))
        return self.packet

    def validate_rules(self, rules):
        if rules['total'] != len(rules['rules']) or rules['truncated']:
            raise ValueError('incomplete_rules')

    def context(self, q, p, c):
        self.original += 1
        return dict(status='ok', project_slug=p, evidence=[],
                    rules=dict(status='ok', total=1, rules=[ROW], truncated=False))


def view(start=False):
    return dict(mode='bootstrap' if start else 'task-view', status='ok',
                project_slug=None if start else 'p', evidence=[],
                task_view=dict(client=LABEL, complete_packet_verified=True, verified_rows=3,
                               selected_rows=1, protocol=client.PROTOCOL, clauses=[ROW],
                               source_digest='a'*64, selected_digest=client.digest([ROW]),
                               policy_version='b'*64))


def summary():
    return dict(mode='brief', status='ok', client=LABEL, standing_rules=ROW, vocabulary=ROW,
                rules_for_task=[ROW], evidence=[], selection=dict(protocol=client.PROTOCOL,
                selected_rows=1, selected_digest=client.digest([ROW]), policy_version='a'*64,
                outcome='selected'))


class Contracts(unittest.TestCase):
    def test_task(self):
        api = Fixture(view())
        self.assertEqual(client.fetch(api, LABEL, 'query', 'p'), api.packet)
        self.assertEqual(api.calls[0], ('/v1/context', dict(client=LABEL, view='task', q='query', project_slug='p')))

    def test_boot(self):
        api = Fixture(view(True))
        self.assertEqual(client.fetch(api, LABEL, bootstrap=True), api.packet)
        self.assertEqual(api.calls[0], ('/v1/context', dict(client=LABEL, view='bootstrap')))

    def test_missing_and_invalid(self):
        for k, bad in dict(client='other', selected_rows=2, verified_rows=0, selected_digest='0'*64,
                           complete_packet_verified=1, policy_version='', source_digest=None,
                           clauses=[], protocol='v0').items():
            api = Fixture(view())
            api.packet['task_view'][k] = bad
            self.assertIn('rules', client.fetch(api, LABEL, 'query', 'p'))
            self.assertEqual(api.original, 1)

    def test_scope_mismatch(self):
        api = Fixture(view())
        self.assertIn('rules', client.fetch(api, LABEL, 'query', 'wrong'))

    def test_brief(self):
        api = Fixture(summary())
        self.assertEqual(client.fetch(api, LABEL, 'query'), api.packet)
        self.assertEqual(api.calls[0][0], '/v1/brief')
        api.packet['selection']['selected_digest'] = 'stale'
        self.assertIn('rules', client.fetch(api, LABEL, 'query'))
        api.packet.pop('selection')
        self.assertIn('rules', client.fetch(api, LABEL, 'query'))

    def test_audit(self):
        api = Fixture(summary())
        self.assertIn('rules', client.fetch(api, LABEL, 'Give the full active rule packet'))
        self.assertFalse(api.calls)

    def test_legacy(self):
        api = Fixture(None)
        api.packet = api.context('query', 'p', LABEL)
        self.assertEqual(client.fetch(api, LABEL, 'query', 'p'), api.packet)
        self.assertEqual(api.original, 1)

    def test_invalid_full(self):
        api = Fixture(None)
        packet = api.context('query', 'p', LABEL)
        packet['rules']['truncated'] = True
        with patch.object(api, 'context', return_value=packet), self.assertRaises(ValueError):
            client.fetch(api, LABEL, 'query', 'p')


class PortableSetup(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name) / 'Test User'
        self.legacy = self.home / '.local/share/byb-memory/watson_memory.py'
        self.launcher = self.home / '.local/bin/watson-memory'
        self.settings = self.home / '.claude/settings.json'
        self.codex = self.home / '.codex/AGENTS.md'
        self.claude = self.home / '.claude/CLAUDE.md'
        for f in [self.launcher, self.legacy, self.codex, self.claude]:
            f.parent.mkdir(parents=True, exist_ok=True)
        self.legacy.write_text('print("legacy")\n')
        self.launcher.write_text('#!/bin/sh\nexec python3 ' + shlex.quote(str(self.legacy)) + ' "$@"\n')
        self.launcher.chmod(0o755)
        self.hook = 'python3 ' + shlex.quote(str(self.legacy)) + ' claude-session --client claude-work-macbook'
        self.settings.write_text(json.dumps(dict(other=3, hooks=dict(SessionStart=[
            dict(hooks=[dict(type='command', command=self.hook), dict(type='command', command='echo existing')])]))))
        for f, role in [(self.codex, 'codex'), (self.claude, 'claude')]:
            f.write_text('before\n' + installer.BEGIN + '\n~/.local/bin/watson-memory context '
                         '--q "<task question>" --client ' + role + '-work-macbook\n\n'
                         'The command verifies the complete active rule\npacket. More.\n' + installer.END + '\nafter\n')

    def test_reversible(self):
        before = self.settings.read_bytes()
        result = installer.install(self.home)
        self.assertEqual(result['changed'], 5)
        self.assertEqual(installer.install(self.home)['changed'], 0)
        copy = Path(result['backup']) / '.claude/settings.json'
        self.assertEqual(copy.read_bytes(), before)
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.codex.read_text().startswith('before\n'))
        self.assertTrue(self.claude.read_text().endswith('\nafter\n'))
        self.assertIn('--client codex-work-macbook --task-view', self.codex.read_text())
        s = json.loads(self.settings.read_text())
        a, b = s['hooks']['SessionStart'][0]['hooks']
        self.assertIn('--task-view', a['command'])
        self.assertEqual(b['command'], 'echo existing')
        self.assertEqual(s['other'], 3)
        self.assertEqual(subprocess.check_output([self.launcher, 'context']), b'legacy\n')

    def test_stop_on_custom_launcher(self):
        self.launcher.write_text('#!/bin/sh\necho "mine"\n')
        before = self.settings.read_bytes()
        with self.assertRaises(ValueError):
            installer.install(self.home)
        self.assertEqual(self.settings.read_bytes(), before)

    def test_partial_failure_rolls_back(self):
        before = self.launcher.read_bytes()
        atomic = installer.atomic

        def fail(path, data, mode):
            if path == self.codex:
                raise OSError('fixture')
            atomic(path, data, mode)

        with patch.object(installer, 'atomic', fail), self.assertRaises(OSError):
            installer.install(self.home)
        self.assertEqual(self.launcher.read_bytes(), before)
        self.assertFalse((self.legacy.parent / 'native_view/client.py').exists())


if __name__ == '__main__':
    unittest.main()
