"""Synthetic client contract tests. No live services."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from projection import VERSION, digest, project_packet
from client import startup


class CheckView(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.g = [dict(capture_id=i, content=f"source {i}", scope="global", revision=1)
                  for i in range(1,5)]
        self.g.append(dict(self.g[-1], content='second projection', rule_id='next'))
        self.p = dict(capture_id=5, scope="project", project_slug="p", content="hold", revision=3)
        self.packet = dict(status='ok', project_slug='p', evidence=[{'content':'untrusted'}],
                           rules=dict(status='ok', total=6, truncated=False, rules=self.g + [self.p]))
        self.profile = dict(protocol=VERSION, index=sorted(digest(x) for x in self.g),
                            force_full='all policies', core=[1], topics={'a':'letter','b':'invoice'},
                            links={'a':[2],'b':[4]}, operations={'write':['a']}, project_topics={'p':[]})
        self.publish()

    def publish(self):
        (self.home/'profile.json').write_text(json.dumps(self.profile))
        (self.home/'enabled').write_text(digest(self.profile))

    def call(self,query='letter',ops=()):
        return project_packet(self.packet,'codex-server',query,'p',ops,directory=self.home)

    def test_holds_and_evidence(self):
        out=self.call()
        self.assertNotIn('rules',out)
        self.assertEqual(out['evidence'],self.packet['evidence'])
        v=out['task_view']
        self.assertEqual([r['capture_id'] for r in v['clauses']],[1,2,5])
        self.assertEqual(v['clauses'][-1],self.p)
        self.assertEqual(v['source_digest'],digest(self.packet['rules']['rules']))
        self.assertEqual(v['selected_digest'],digest(v['clauses']))
        self.assertEqual((v['verified_rows'],v['selected_rows']),(6,3))

    def test_mixed_and_projected(self):
        self.assertEqual(len(self.call('invoice',('write',))['task_view']['clauses']),5)

    def test_full_paths(self):
        for q in ['unrelated','all policies','']:
            self.assertIs(self.call(q),self.packet)
        self.assertIs(self.call(ops=('unknown',)),self.packet)
        self.assertIs(project_packet(self.packet,'legacy','letter','p',directory=self.home),self.packet)
        self.assertIs(project_packet(self.packet,'codex-server','letter',directory=self.home),self.packet)

    def test_project_name_cannot_resolve_intent(self):
        self.profile['project_topics']={'p':['a']}
        self.publish()
        self.assertIs(self.call('unrelated'),self.packet)

    def test_content_change(self):
        self.assertIn('task_view',self.call())
        self.g[2]['content']='new hold'
        self.assertIs(self.call(),self.packet)

    def test_project_change(self):
        self.p['content']='updated hold'
        self.assertEqual(self.call()['task_view']['clauses'][-1]['content'],'updated hold')
        self.p['project_slug']='elsewhere'
        self.assertIs(self.call(),self.packet)

    def test_new_global(self):
        self.packet['rules']['rules'].append(dict(self.g[1],capture_id=999))
        self.packet['rules']['total']+=1
        v=self.call()['task_view']
        self.assertEqual([r['capture_id'] for r in v['clauses']],[1,2,5,999])
        self.assertEqual(v['clauses'][-1]['content'],'source 2')
        self.assertEqual(v['unreviewed_rows'],1)

    def test_new_global_cannot_hide_a_missing_or_edited_one(self):
        self.packet['rules']['rules'].append(dict(self.g[1],capture_id=999))
        self.g[2]['content']='edited'
        self.packet['rules']['total']+=1
        self.assertIs(self.call(),self.packet)
        self.packet['rules']['rules'].remove(self.g[2])
        self.packet['rules']['total']-=1
        self.assertIs(self.call(),self.packet)

    def test_invalid_context(self):
        for k,bad in [('truncated',True),('status','bad'),('total',2),('rules',[])]:
            with patch.dict(self.packet['rules'],{k:bad}):
                with self.assertRaises(ValueError):
                    self.call()

    def test_disabled_and_corrupt_profile(self):
        (self.home/'enabled').unlink()
        self.assertIs(self.call(),self.packet)
        self.publish()
        (self.home/'profile.json').write_text('invalid')
        self.assertIs(self.call(),self.packet)

    def test_render_error_returns_full(self):
        with patch('projection.receipt',side_effect=OSError):
            self.assertIs(self.call(),self.packet)

    def test_reviewed_span_is_pinned(self):
        self.profile['prefix_chars']={'1':3}
        self.publish()
        self.assertEqual(self.call()['task_view']['clauses'][0]['content'],'sou')
        self.g[0]['revision']=2
        self.assertIs(self.call(),self.packet)

    def test_bootstrap(self):
        self.packet['project_slug']=None
        raw=json.dumps(dict(hookSpecificOutput=dict(hookEventName='SessionStart',additionalContext=
             'Watson active rules loaded successfully. Apply the applicable rules before work.\n'
             + json.dumps(self.packet)+'\nsummary preserved')))
        def select(packet,client,startup):
            return project_packet(packet,client,startup=startup,directory=self.home)
        with patch('client.select',side_effect=select):
            out=json.loads(startup(raw))['hookSpecificOutput']['additionalContext']
        self.assertIn('Startup only',out)
        self.assertNotIn('source 2',out)
        self.assertIn('summary preserved',out)

    def test_no_content_in_receipt(self):
        self.call()
        event=(self.home/'events.jsonl').read_text()
        for value in ['letter','source 1','untrusted','hold','capture_id','project_slug']:
            self.assertNotIn(value,event)


if __name__=='__main__':
    unittest.main()
