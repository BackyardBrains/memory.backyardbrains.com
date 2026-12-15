"""Page and source invariants. No network or local credentials."""
import importlib.util
import json
from pathlib import Path
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location('reader', ROOT / 'watson-reader/server.py')
reader = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reader)


def project(cid, text, **kw):
    return dict(scope='project', project_slug='test', capture_id=cid, content=text, revision=1, **kw)


class PageTests(unittest.TestCase):
    def setUp(self):
        self.rows = [project(i, 'filler ' * 300) for i in range(100, 150)]
        self.packet = dict(status='ok', project_slug='test', instructions='Check current restrictions.',
                           evidence=[], mode='task-view', task_view=dict(
                               source_digest='a' * 64, verified_rows=90, clauses=self.rows))
        self.native = Mock()
        self.api = Mock()
        self.native.fetch.return_value = self.packet
        stub = patch.object(reader, 'installed', side_effect=lambda name, path:
                            self.native if name == 'watson_native' else self.api)
        stub.start()
        self.addCleanup(stub.stop)
        self.args = dict(q='review playback attachments', project_slug='test')

    def read(self, **options):
        response = reader.lookup(dict(self.args, **options))
        raw = response['content'][0]['text']
        self.assertFalse(response['isError'], raw[:80])
        self.assertLessEqual(len(raw.encode()), reader.MAX_BYTES)
        data = json.loads(raw)
        if data.get('mode') == 'progressive':
            self.assertLessEqual(reader.size(dict(jsonrpc='2.0', id='test', result=response)), reader.MAX_BYTES)
            self.assertNotIn('rules', data)
            self.assertNotIn('complete_packet_verified', data)
        return data

    def recover(self, **options):
        complete, partial = {}, {}
        position = 0
        for _ in range(100):
            page = self.read(**options)
            self.assertEqual(page['start'], position)
            self.assertTrue(page['items'])
            for item in page['items']:
                key = (item['kind'], item['index'])
                self.assertNotIn(key, complete)
                if 'record' in item:
                    complete[key] = item['record']
                else:
                    value = partial.get(key, '')
                    self.assertEqual(len(value), item['start'])
                    value += item['json_fragment']
                    if len(value) == item['total_chars']:
                        complete[key] = json.loads(value)
                        partial.pop(key, None)
                    else:
                        partial[key] = value
                position += 1
            if page['next_cursor'] is None:
                self.assertEqual(len(complete), page['records'])
                self.assertEqual(position, page['parts'])
                self.assertFalse(partial)
                self.assertEqual(page['rule_parts_remaining'], 0)
                return complete
            options['cursor'] = page['next_cursor']
        self.fail('page loop')

    def test_original_text_limit(self):
        self.rows[:] = [project(1, 'a')]
        self.rows[0]['content'] += 'a' * (48000 - reader.size(self.packet) - 1)
        for n in [47999, 48000, 48001]:
            self.assertEqual(reader.size(self.packet), n)
            if n <= 48000:
                self.assertEqual(self.read(), self.packet)
            else:
                self.assertEqual(self.read()['coverage'], 'partial')
            self.rows[0]['content'] += 'a'

    def test_full_fallback_huge_rule_and_nested_evidence_exact_recovery(self):
        self.packet.pop('mode')
        self.packet.pop('task_view')
        self.packet['rules'] = dict(rules=self.rows)
        self.rows.append(project(5, '🌱"é\\\n' * 13000))
        self.packet['evidence'].append(dict(capture_id=200, content='excerpt', decisions=['雪\t' * 20000]))
        self.assertEqual(self.read()['source_mode'], 'full')
        self.assertEqual(self.recover(), {(k, i): r for k, i, r in reader.records(self.packet)})

    def test_late_holds_releases_shared_restrictions_and_amendments(self):
        self.rows.extend([project(909, '[hold-in-force]'), project(910, '[hold-lifted]'),
                          project(911, 'shared', source_project_slug='other'),
                          project(112869, 'playback attachments'),
                          project(112983, 'playback [supersedes 112869]'),
                          project(113018, '[supersedes placement in 112869 and 112983]'),
                          dict(capture_id=22, content='standing rule')])
        ids = [x['record'].get('capture_id') for x in self.read()['items']]
        self.assertTrue({909, 910, 911, 22, 113018, 112869, 112983} <= set(ids))
        self.assertLess(ids.index(113018), ids.index(112983))
        self.assertLess(ids.index(112983), ids.index(112869))
        self.assertIn(113018, [r.get('capture_id') for r in self.recover(capture_id=112869).values()])

    def test_sibling_rules_and_linked_corrections_on_demand(self):
        self.rows.extend([project(19, 'A', rule_id='a', linked_corrections=[20]),
                          project(19, 'B', rule_id='b')])
        self.packet['evidence'] = [dict(capture_id=20, content='correct A', corrects=[19],
                                        evidence_kind='linked_correction')]
        self.assertEqual(self.read(capture_id=19)['coverage'], 'source-only')
        rows = self.recover(capture_id=19)
        self.assertEqual({r['content'] for r in rows.values()},
                         {'Check current restrictions.', 'A', 'B', 'correct A'})
        self.assertTrue(reader.lookup(dict(self.args, capture_id=999))['isError'])
        self.api.request.assert_not_called()

    def test_prefix_expansion_matches_verified_active_packet(self):
        self.rows.append(dict(capture_id=1, content='first', source_chars=[0, 5]))
        full = dict(rules=dict(rules=[dict(capture_id=1, content='first and last')]), evidence=[])
        self.native.full.return_value = full
        self.native.digest.return_value = 'a' * 64
        self.assertEqual(self.recover(capture_id=1)[('global', 0)]['content'], 'first and last')
        self.native.digest.return_value = 'b' * 64
        self.assertTrue(reader.lookup(dict(self.args, capture_id=1))['isError'])

    def test_stale_cursors_restart_without_content(self):
        cursor = self.read()['next_cursor']
        self.packet['context_id'] = 'volatile'
        self.read(cursor=cursor)
        for change in [dict(q='different'), dict(project_slug='other'), dict(capture_id=100),
                       dict(cursor='1.' + 'a' * 64)]:
            args = dict(self.args, cursor=cursor)
            args.update(change)
            self.assertTrue(reader.lookup(args)['isError'])
        with patch.object(reader, 'CLIENT', 'claude-desktop'):
            self.assertTrue(reader.lookup(dict(self.args, cursor=cursor))['isError'])
        self.rows[-1]['revision'] += 1
        self.assertTrue(reader.lookup(dict(self.args, cursor=cursor))['isError'])
        self.rows[-1]['revision'] -= 1
        self.packet['evidence'].append(dict(capture_id=10, content='private fixture'))
        response = reader.lookup(dict(self.args, cursor=cursor))
        self.assertTrue(response['isError'])
        self.assertNotIn('private fixture', str(response))

    def test_transitive_corrections_and_siblings(self):
        self.rows.extend([project(71, 'decision'),
                          project(72, 'supersedes 71'),
                          project(73, 'supersedes 72', linked_corrections=[74])])
        self.packet['evidence'] = [dict(capture_id=74, content='updated text', corrects=[73],
                                        evidence_kind='linked_correction')]
        ids = [r.get('capture_id') for r in self.recover(capture_id=71).values()]
        self.assertEqual(set(ids), {None, 71, 72, 73, 74})
        self.assertLess(ids.index(74), ids.index(73))
        self.assertLess(ids.index(73), ids.index(72))

    def test_bootstrap_is_only_an_ordering_hint(self):
        self.rows[:] = [dict(capture_id=i, content='filler ' * 300) for i in range(1, 50)]
        self.rows.extend([dict(capture_id=900, content='standing rule'),
                          project(901, '[credential-hold]'), project(902, 'playback attachments')])
        boot = dict(mode='bootstrap', task_view=dict(clauses=[dict(capture_id=900, content='wrong text')]))
        self.native.fetch.side_effect = lambda *a, **kw: boot if kw.get('bootstrap') else self.packet
        first = self.read()
        self.assertNotIn('wrong text', str(first))
        self.assertTrue({900, 901, 902} <= {x['record'].get('capture_id') for x in first['items']})
        self.native.fetch.side_effect = lambda *a, **kw: self.packet
        self.assertGreater(self.read()['priority_parts_remaining'], 0)
        self.assertEqual(len(self.recover()), len(self.rows) + 1)

    def test_priority_overflow_and_cycles(self):
        self.rows.extend([project(1, '[hold] [supersedes 2]'), project(2, '[hold] [supersedes 1]')])
        for row in self.rows:
            row['content'] = '[editing-freeze] ' + row['content']
        self.assertGreater(self.read()['priority_parts_remaining'], 0)
        self.assertEqual(len(self.recover()), len(self.rows) + 1)


if __name__ == '__main__':
    unittest.main()
