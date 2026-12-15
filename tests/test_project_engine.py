"""No configured owners, real credentials, external calls or writes to Watson."""
from datetime import datetime
import json
import re

import pytest

from db.schema import Capture
from integrations.task_view.project_policy import ProjectIndex, select_project
from integrations.task_view.projection import VERSION, digest, project_packet
from integrations.native_view.client import selected
from packages.memory_retrieval import project_engine as policy, selector


def rule(cid, content, slug='nebula', **kw):
    return dict(scope='project', project_slug=slug, capture_id=cid, content=content, revision=1, **kw)


def sample():
    return [
        rule(100, '[core] Stage changes locally.'),
        rule(101, 'Honors fieldwork now runs from January to March.'),
        rule(102, 'Archive color for copper bottle is blue.'),
        rule(103, 'Forecast alert cutoff is midnight.'),
        rule(104, 'Cafeteria vouchers are per person.'),
        rule(105, 'Solar design specification is tall.'),
    ]


def ids(rows):
    return [r['capture_id'] for r in rows]


def test_dynamic_onboarding_without_templates_and_exact_text():
    for slug in ('museum', 'novel-2028', 'a-different-name'):
        rows = [dict(x, project_slug=slug) for x in sample()]
        result, why = select_project(rows, slug, 'Which months for the honors fieldwork?')
        assert why == 'selected' and result == rows[:2]
        assert 'January to March' in result[-1]['content']
        assert ProjectIndex(rows, slug).validate() == len(rows)


@pytest.mark.parametrize('query', [
    '', 'go ahead', 'do it', 'and this?', 'all current project instructions', 'policy audit',
    'Unknown label', 'honors fieldwork and warranty', 'honors fieldwork. what about warranty?',
    'honors fieldwork + warranty', 'honors fieldwork alongside warranty',
    'honors fieldwork / warranty', 'honors fieldwork & warranty', 'honors fieldwork or warranty',
    'honors fieldwork + #999', 'deploy honors fieldwork', 'upload honors fieldwork',
    'archive honors fieldwork', 'ｓｅｎｄ the honors fieldwork', 'e-mail honors fieldwork',
])
def test_uncertain_or_consequential_keeps_everything(query):
    rows = sample()
    assert select_project(rows, 'nebula', query)[0] == rows


def test_corrections_siblings_dependency_chain_stays_exact():
    rows = sample() + [rule(106, 'Corrects #101. Lectures are postponed.', rule_id='duration'),
                       rule(106, 'The Friday exception still applies.', rule_id='exception'),
                       rule(107, 'Supersedes #106. The correction is for spring only.')]
    result, _ = select_project(rows, 'nebula', 'honors fieldwork')
    assert result == rows[:2] + rows[-3:]
    assert select_project(rows, 'nebula', 'honors fieldwork', ('write',))[0] == rows
    assert select_project(rows, 'nebula', 'honors fieldwork and copper bottle')[0] == rows[:3] + rows[-3:]
    assert ProjectIndex(rows, 'nebula').validate() == 8


def test_short_and_long_prohibitions_are_pinned():
    rows = sample() + [rule(106, 'Do not archive anything without permission. ' + 'Old note. '*99)]
    assert select_project(rows, 'nebula', 'honors fieldwork')[0] == rows[:2] + rows[-1:]


def test_mutation_missing_scope_duplicates_and_drift_disable_selection():
    rows = sample()
    idx = ProjectIndex(rows, 'nebula')
    rows[-1]['revision'] += 1
    assert idx.route('honors fieldwork') == (None, 'changed')
    with pytest.raises(ValueError):
        idx.validate()
    for broken in (rows + [rows[-1]], rows + [rule(500, 'A', 'different')],
                   rows + [rule(99, ' ')], rows + [dict(rows[1], revision=2, rule_id='alt')]):
        assert select_project(broken, 'nebula', 'honors fieldwork') == (broken, 'invalid_project')


def knowledge():
    return Capture(id=300, raw_content='Supersedes the cutoff in 103. Now noon.',
                   project_slug='nebula', user_id='owner', memory_visibility='knowledge',
                   memory_status='active', source='test', revision=1, created_at=datetime(2026,1,1))


@pytest.fixture
def engine(monkeypatch, tmp_path):
    monkeypatch.setattr(selector, 'DIRECTORY', tmp_path)
    (tmp_path / 'owner.sha256').write_text(digest('owner'))
    (tmp_path / 'project-mode').write_text('active')
    global_rule = dict(capture_id=1, scope='global', content='Draft only.', revision=2)
    rows = sample()
    all_rows = [global_rule, *rows, rule(200, '[project: arts][project: nebula][hold] Do not merge.', 'arts')]
    catalog = [knowledge()]
    monkeypatch.setattr(policy, 'active_rules', lambda session, owner: dict(rules=all_rows))
    monkeypatch.setattr(policy, 'knowledge', lambda *args: catalog)
    packet = dict(project_slug='nebula', status='ok', instructions='contract',
                  evidence=[dict(capture_id=300, content='truncated'), dict(capture_id=501, content='prior')],
                  rules=dict(total=7, status='ok', truncated=False, rules=[global_rule, *rows]))
    profile = dict(protocol=VERSION, core=[1], topics={'lecture': 'fieldwork'}, operations={},
                   links={'lecture': []}, force_full='all rules', index=[digest(global_rule)])
    (tmp_path / 'profile.json').write_text(json.dumps(profile))
    (tmp_path / 'enabled').write_text(digest(profile))
    return tmp_path, packet, catalog, all_rows


def request(packet, route='task', owner='owner', query='honors fieldwork'):
    enriched = policy.context_policy(None, owner, packet, query, (), route)
    return selector.context_view(enriched, query, 'codex-server', route, '', owner)


def test_owner_gating_and_shadow_equivalence(engine):
    directory, packet, _, _ = engine
    assert request(packet, 'full', owner='other') is packet
    for state in ['off', 'shadow', 'bad']:
        (directory / 'project-mode').write_text(state)
        assert request(packet, 'full') is packet
        assert ids(request(packet)['task_view']['clauses']) == [1, *ids(sample())]
    log = (directory / 'project-events.jsonl').read_text()
    assert 'fieldwork' not in log and 'nebula' not in log and 'owner' not in log


def test_new_changed_missing_link_and_guard_preserve_full_project(engine):
    directory, packet, catalog, all_rows = engine
    before = [1, *ids(sample()), 200]
    assert ids(request(packet)['task_view']['clauses']) == before
    stats = policy.refresh(None, 'owner')
    assert stats['projects'] == 2 and stats['shared'] == stats['corrections'] == 1
    assert ids(request(packet)['task_view']['clauses']) == [1, 100, 101, 103, 200]
    catalog[0].raw_content += ' Another qualification.'
    result = request(packet)
    assert ids(result['task_view']['clauses']) == before and 'need review' in result['instructions']
    policy.refresh(None, 'owner')
    assert len(request(packet)['task_view']['clauses']) == 5
    catalog.clear()
    assert policy.refresh(None, 'owner')['quarantined'] == 1
    assert policy.refresh(None, 'owner')['quarantined'] == 1
    assert ids(request(packet)['task_view']['clauses']) == before
    catalog.append(knowledge())
    policy.refresh(None, 'owner')
    packet['rules']['rules'][2]['revision'] += 1
    assert ids(request(packet)['task_view']['clauses']) == before
    policy.refresh(None, 'owner')
    (directory / 'project-mode').write_text('guard')
    assert ids(request(packet)['task_view']['clauses']) == before


def test_full_api_native_client_and_tamper_resistance(engine):
    directory, packet, _, _ = engine
    policy.refresh(None, 'owner')
    full = request(packet, 'full')
    assert full['rules']['total'] == 8 and full['rules']['rules'][-1]['source_project_slug'] == 'arts'
    assert full['evidence'][0]['content'] == knowledge().raw_content and ids(full['evidence']) == [300,501]
    assert 'project_plan' not in full
    result = request(packet)
    assert selected(result, 'codex-server', 'nebula', False)
    assert result['task_view']['source_digest'] == digest(full['rules']['rules'])
    assert result['evidence'] == full['evidence']
    source = request(packet, 'source')
    assert source['rules'] == full['rules']
    def local():
        return project_packet(source, 'codex-server', 'honors fieldwork', 'nebula', directory=directory)
    assert local()['task_view'] == result['task_view']
    source['project_plan']['indices'] = [0]
    assert local() == full
    source = request(packet, 'source')
    source['evidence'][0]['revision'] += 1
    assert 'task_view' not in local()
    assert request(packet, query='all rules') == full
    assert request(packet, query='unknown') == full

@pytest.mark.parametrize('tag', ['read-only','freeze','credential-hold','no-release','hold-in-force'])
def test_protected_tags_survive_topic_switch(tag):
    rows = sample() + [rule(106, '[topic: unrelated][' + tag + '] Waiting for review.')]
    assert select_project(rows, 'nebula', 'honors fieldwork')[0] == rows[:2] + rows[-1:]


def test_multiple_reviewed_brief_clauses_keep_identity():
    tag = re.compile('standing')
    src = Capture(id=1, raw_content='standing', created_at=datetime(2026, 1, 1), source='test')
    vocab = Capture(id=2, raw_content='vocabulary', created_at=datetime(2026, 1, 1), source='test')
    legacy = dict(status='ok', vocabulary=dict(capture_id=2), instructions='', evidence=[],
                  evidence_status='no_evidence', rules_for_task=[
                      rule(300, 'Plant', rule_id='plant'), rule(300,'Water',rule_id='water'),
                      rule(300,'Water',rule_id='water')])
    view = dict(clauses=[], topics=[], policy_version='hash')
    result = selector.assemble(legacy,{1:src,2:vocab},dict(core=[1]),view,tag)
    assert [x['rule_id'] for x in result['rules_for_task']] == ['plant','water']


def test_wrong_scope_is_never_an_acceptable_local_fallback(engine):
    from integrations.task_view.client import validate_scope
    packet = engine[1]
    with pytest.raises(ValueError):
        validate_scope(packet, 'unknown')
    with pytest.raises(ValueError):
        validate_scope(dict(packet, project_slug='other'), 'other')
    assert validate_scope(packet, 'Nebula') is packet


def test_http_route_uses_local_verified_packet_and_can_roll_back(engine, monkeypatch):
    from fastapi.testclient import TestClient
    from services.memory_api.main import app, get_db_session, get_user_from_api_key
    from packages.memory_retrieval import context
    directory, packet, _, _ = engine
    policy.refresh(None, 'owner')
    monkeypatch.setattr(context, 'context_packet', lambda *a: packet)
    monkeypatch.setitem(app.dependency_overrides, get_db_session, lambda: None)
    monkeypatch.setitem(app.dependency_overrides, get_user_from_api_key, lambda: 'owner')
    client = TestClient(app)
    def get(view, operation=''):
        r = client.get('/v1/context', params=dict(view=view, q='honors fieldwork', project_slug='nebula',
                                                  client='codex-server', operation=operation))
        assert r.status_code == 200
        return r.json()
    assert get('full')['rules'] == get('source')['rules']
    assert get('source')['project_plan']['indices'] == [0, 1, 3, 6]
    assert get('task')['task_view']['selected_project_rows'] == 4
    assert get('task', 'unsupported')['rules'] == get('full')['rules']
    (directory / 'project-mode').unlink()
    assert get('full') == packet and get('source') == packet
    assert ids(get('task')['task_view']['clauses']) == [1, *ids(sample())]

def test_large_brief_never_splits_subrules_or_dumps_project(engine,monkeypatch):
    directory, _, _, _ = engine
    (directory / 'project-mode').write_text('guard')
    from packages.memory_retrieval import curation
    group = sample() + [rule(400,'First',rule_id='one'),rule(400,'Second',rule_id='two'),
                        rule(401,'[freeze] Do not change'),
                        rule(402,'x'*30000)]
    monkeypatch.setattr(curation,'render_rules',lambda *a:dict(rules=group))
    legacy = dict(project_slug='nebula', rules_for_task=[dict(capture_id=400,project_slug='nebula')],
                  evidence=[],evidence_status='no_evidence',instructions='',rule_counts={})
    small = policy.scoped_brief(None,'owner',[],legacy,'unknown',{})
    assert ids(small['rules_for_task']) == [400,400,401]
    assert 'Partial project brief' in small['instructions']

def test_competing_corrections_do_not_silently_choose_winner():
    rows = sample() + [rule(700, '[topic: spring] Corrects #101. March only.'),
                       rule(701, '[topic: dates] Corrects #101. February only.'),
                       rule(702, 'A tentative related fact.'), rule(703, 'A tentative related fact.')]
    model = ProjectIndex(rows, 'nebula')
    assert model.contested == {101}
    assert {101, 700, 701} <= set(ids(select_project(rows, 'nebula', 'copper bottle')[0]))
    counts = policy.make_catalog('owner', rows, [])['counts']
    assert counts['duplicates'] == counts['competing_corrections'] == 1
    assert counts['label_probes'] == 2
