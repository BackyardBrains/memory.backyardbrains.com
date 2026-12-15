"""Run with python3 -I -B test_desktop.py. Uses a fake home and fake Watson API."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent
FAKE_API = """
import hashlib, json

def request(path, params):
    assert params['client'] == 'chatgpt-desktop'
    if params['q'] == 'down':
        raise RuntimeError('secret-fixture')
    rows = [{'capture_id': 1, 'content': 'x' * (60_000 if params['q'] == 'big' else 8)}]
    digest = hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(',', ':')).encode())
    meta = dict(protocol='watson.task-view.v1', selected_rows=1, selected_digest=digest.hexdigest(),
                policy_version='a' * 64)
    base = dict(status='ok', client=params['client'], evidence=[])
    if path == '/v1/brief':
        return dict(base, mode='brief', standing_rules=rows[0], vocabulary=rows[0], rules_for_task=rows,
                    selection=dict(meta, outcome='selected'))
    assert path == '/v1/context' and params['view'] == 'task'
    return dict(base, mode='task-view', project_slug=params['project_slug'],
                task_view=dict(meta, clauses=rows, client=params['client'], complete_packet_verified=True,
                               verified_rows=2, source_digest='b'*64))

def context(*args):
    raise RuntimeError('secret-fixture')
"""


class DesktopTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.env = dict(HOME=str(self.home), PATH=os.environ['PATH'], TMPDIR=temp.name)
        client = self.home / '.local/share/byb-memory'
        (client / 'native_view').mkdir(parents=True)
        (client / 'watson_memory.py').write_text(FAKE_API)
        shutil.copyfile(ROOT.parent / 'native_view/client.py', client / 'native_view/client.py')
        self.catalog = self.home / '.agents/plugins/marketplace.json'
        self.plugin = self.home / '.codex/plugins/watson-reader'

    def install(self, success=True):
        run = subprocess.run([sys.executable, '-I', '-B', str(ROOT / 'install.py')],
                             capture_output=True, text=True, env=self.env)
        if not success:
            self.assertNotEqual(run.returncode, 0)
            return
        self.assertEqual(run.returncode, 0, run.stderr)
        return json.loads(run.stdout.splitlines()[0])

    def test_backup_idempotent_and_no_overwrite(self):
        self.catalog.parent.mkdir(parents=True)
        old = '{"name":"mine","plugins":[{"name":"other"}]}'
        self.catalog.write_text(old)
        result = self.install()
        self.assertEqual(Path(result['backup']).read_text(), old)
        catalog = json.loads(self.catalog.read_text())
        self.assertEqual(catalog['plugins'][0], {'name': 'other'})
        self.assertEqual(self.home / catalog['plugins'][1]['source']['path'], self.plugin)
        self.assertFalse(self.install()['catalog_changed'])
        (self.plugin / 'server.py').write_text('modified')
        self.install(False)
        self.assertEqual((self.plugin / 'server.py').read_text(), 'modified')

    def test_reject_conflict(self):
        self.catalog.parent.mkdir(parents=True)
        old = '{"name":"mine","plugins":[{"name":"watson-reader","source":"./different"}]}'
        self.catalog.write_text(old)
        self.install(False)
        self.assertEqual(self.catalog.read_text(), old)
        self.assertFalse(self.plugin.exists())

    def rpc(self, *requests):
        self.install()
        config = json.loads((self.plugin / 'mcp.json').read_text())['mcpServers']['watson-reader']
        argv = [arg.replace('$' + '{PLUGIN_ROOT}', str(self.plugin)) for arg in config['args']]
        raw = ''.join(json.dumps(dict(jsonrpc='2.0', **req)) + '\n' for req in requests)
        run = subprocess.run([config['command'], *argv], input=raw, text=True, env=self.env, cwd=self.plugin,
                             capture_output=True, check=True, timeout=10)
        self.assertNotIn('secret-fixture', run.stdout + run.stderr)
        return [json.loads(line) for line in run.stdout.splitlines()]

    @staticmethod
    def call(**kwargs):
        return dict(method='tools/call', id=3, params=dict(name='get_memory_brief', arguments=kwargs))

    def test_stdio_native_client(self):
        init, catalog, brief, scoped = self.rpc(
            dict(id=0, method='initialize', params=dict(protocolVersion='2025-06-18')),
            dict(method='notifications/initialized'), dict(id=2, method='tools/list'),
            self.call(q='Test brief'), self.call(q='Test project', project_slug='sample'))
        self.assertEqual(init['result']['protocolVersion'], '2025-06-18')
        self.assertEqual([tool['name'] for tool in catalog['result']['tools']], ['get_memory_brief'])
        self.assertEqual(json.loads(brief['result']['content'][0]['text'])['mode'], 'brief')
        self.assertEqual(json.loads(scoped['result']['content'][0]['text'])['project_slug'], 'sample')

    def test_only_read_tool_and_arguments(self):
        replies = self.rpc(dict(id=1, method='tools/call', params=dict(name='capture')),
                           self.call(q='x', operation='capture'), self.call(q=''), self.call(q='x' * 1001),
                           self.call(q='x', project_slug='../path'), self.call(q='x', client='another'),
                           self.call(q='x', cursor='bogus'), self.call(q='x', cursor=None),
                           self.call(q='x', capture_id=True), self.call(q='x', capture_id=-2))
        self.assertTrue(all(r['error']['code'] == -32602 for r in replies))

    def test_big_brief_and_scoped_continuation(self):
        for keys in ({}, {'project_slug': 'sample'}):
            args = dict(keys, q='big')
            first = self.rpc(self.call(**args))[0]['result']
            self.assertFalse(first['isError'])
            page = json.loads(first['content'][0]['text'])
            self.assertEqual(page['coverage'], 'partial')
            self.assertTrue(page['next_cursor'])
            self.assertGreater(page['rule_parts_remaining'], 0)
            reply = self.rpc(self.call(**args, cursor=page['next_cursor']))[0]['result']
            self.assertFalse(reply['isError'])
            second = json.loads(reply['content'][0]['text'])
            self.assertEqual(second['snapshot'], page['snapshot'])
            self.assertEqual(second['start'], len(page['items']))

    def test_closed_failure_and_no_partial_text(self):
        down = self.rpc(self.call(q='down'))[0]['result']
        self.assertTrue(down['isError'])
        self.assertNotIn('capture_id', down['content'][0]['text'])


if __name__ == '__main__':
    unittest.main()
