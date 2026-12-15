"""Synthetic user, isolated profile, no API credentials or live database."""
import json
from datetime import datetime

import pytest
from fastapi.encoders import jsonable_encoder
from fastapi.testclient import TestClient

from db.schema import Capture
from integrations.task_view.projection import VERSION, digest
from packages.memory_retrieval import context, selector
from services.memory_api.main import app, get_db_session, get_user_from_api_key


class Session:
    def __init__(self, sources):
        self.sources = sources

    def exec(self, _):
        return self

    def all(self):
        return self.sources


def policy(cid, content, project=None):
    return Capture(id=cid, raw_content=content, source='test', user_id='owner', revision=1,
                   memory_status='active', memory_visibility='policy',
                   policy_scope='project' if project else 'global', project_slug=project,
                   created_at=datetime(2026, 1, 1, 10, 0))


@pytest.fixture
def setup(tmp_path, monkeypatch):
    sources = [policy(8, '[coach:watson][standing-rules] recent issue'),
               policy(7, '[coach:watson][greg-vocabulary] definitions'),
               policy(6, '[coach:watson][standing-rules] universal rules'),
               policy(5, 'draft only. old incident'), policy(4, 'email ' + 'x'*800),
               policy(3, 'local rule', 'support')]
    packet = selector.render_rules(sources, {})
    profile = dict(protocol=VERSION, core=[6, 5], topics={'mail': 'email'},
                   operations={'compose': ['mail']}, links={'mail': [4]},
                   force_full='all rules', prefix_chars={'5': 11},
                   index=sorted(digest(r) for r in jsonable_encoder(packet['rules'][:-1])))
    monkeypatch.setattr(selector, 'DIRECTORY', tmp_path)
    monkeypatch.setattr(selector, 'current_cards', lambda *args: {})
    (tmp_path / 'profile.json').write_text(json.dumps(profile))
    (tmp_path / 'enabled').write_text(digest(profile))
    (tmp_path / 'owner.sha256').write_text(digest('owner'))
    hits = [dict(capture_id=i, memory_visibility='policy', content='ranked excerpt',
                 project_slug='support' if i == 3 else None) for i in (8, 6, 5, 4, 3)]
    hits.append(dict(capture_id=1, content='evidence'))
    monkeypatch.setattr(context, 'search_records', lambda *args: hits)
    packet = dict(status='ok', rules=packet, evidence=[{'content': 'unchanged'}], project_slug='support')
    return Session(sources), packet, tmp_path


def brief(setup, q='email', client='grokbot', owner='owner'):
    return context.brief_packet(setup[0], owner, q, client=client)


@pytest.mark.parametrize('client', ['grokbot', 'watson-mcp', 'memory-mcp', 'claude', 'chatgpt-desktop'])
def test_unscoped_brief_preserves_anchors_project_hit_and_exact_clauses(setup, client):
    result = brief(setup, client=client)
    assert result['status'] == 'ok' and result['mode'] == 'brief'
    assert result['standing_rules']['capture_id'] == 6 and result['vocabulary']['capture_id'] == 7
    rows = result['rules_for_task']
    assert [r['capture_id'] for r in rows] == [5, 4, 3]
    assert rows[0]['content'] == 'draft only.' and len(rows[1]['content']) > 700
    assert result['selection']['selected_digest'] == digest(rows)
    assert [r['capture_id'] for r in result['evidence']] == [1]
    assert 'task_view' not in result and 'rules' not in result


def test_core_unknown_sanitized_receipt(setup):
    result = brief(setup, 'private question', 'private client')
    assert result['selection']['outcome'] == 'core'
    assert [r['capture_id'] for r in result['rules_for_task']] == [5, 3]
    event = (setup[2] / 'events.jsonl').read_text()
    assert json.loads(event)['rendered_rows'] == 4 and json.loads(event)['global_rows'] == 3
    assert 'private' not in event and 'draft' not in event and 'brief/other' in event


def test_stale_disabled_and_cross_owner(setup):
    assert 'selection' not in brief(setup, owner='another')
    assert brief(setup, 'all rules')['selection']['outcome'] == 'fallback'
    assert brief(setup, 'all rules')['status'] == 'incomplete'
    setup[0].sources[3].revision = 2
    assert brief(setup)['selection']['outcome'] == 'fallback'
    setup[0].sources.pop(2)
    assert brief(setup)['selection']['outcome'] == 'fallback'
    (setup[2] / 'enabled').unlink()
    old = brief(setup)
    assert old['standing_rules']['capture_id'] == 8 and 'selection' not in old


def test_api_contract_and_opt_in(setup, monkeypatch):
    _, packet, directory = setup
    monkeypatch.setattr(context, 'context_packet', lambda *args: packet)
    app.dependency_overrides[get_db_session] = lambda: setup[0]
    app.dependency_overrides[get_user_from_api_key] = lambda: 'owner'
    try:
        c = TestClient(app)
        def get(**params):
            return c.get('/v1/context', params=dict(q='email', client='grokbot', **params)).json()
        full = get()
        assert full == jsonable_encoder(packet) and get(view='full') == full
        response = get(view='task')
        view = response['task_view']
        assert view['complete_packet_verified'] and view['source_digest'] == digest(full['rules']['rules'])
        assert view['clauses'][-1] == full['rules']['rules'][-1]
        assert response['evidence'] == full['evidence'] and 'rules' not in response
        assert get(view='task', operation='unsupported') == full
        assert get(view='bootstrap') == full
        assert c.get('/v1/context?view=typo').status_code == 422
        (directory / 'enabled').write_text('bad digest')
        assert get(view='task') == full
    finally:
        app.dependency_overrides.clear()


def test_bootstrap_and_unsafe_to_select(setup):
    _, packet, _ = setup
    packet.update(project_slug=None, evidence=[])
    def view(query='', mode='bootstrap', owner='owner'):
        return selector.context_view(packet, query, 'claude-spike', mode, '', owner)
    assert [r['capture_id'] for r in view()['task_view']['clauses']] == [6, 5]
    assert view('email', 'task') == jsonable_encoder(packet)
    assert view(owner='other') is packet
    packet['project_slug'] = 'support'
    assert view('unknown', 'task') == jsonable_encoder(packet)
    packet['rules']['truncated'] = True
    with pytest.raises(ValueError):
        view('email', 'task')
