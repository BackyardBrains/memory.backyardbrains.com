from types import SimpleNamespace

import pytest

from packages.memory_retrieval.project_links import linked_evidence, shared_restrictions


def policy(content, slug='aurora', cid=901, **fields):
    return dict(capture_id=cid, scope='project', project_slug=slug,
                revision=1, content=content, **fields)


def knowledge(content, **fields):
    attrs = dict(id=910, revision=2, project_slug='aurora', memory_status='active',
                 memory_visibility='knowledge', raw_content=content)
    attrs.update(fields)
    return SimpleNamespace(**attrs)


def test_project_tags_and_restricted_resource_keep_original_fields():
    row = policy('[project: aurora] [project: Aurora][project: Borealis][coach:watson]'
                 '[decision][hold] Editor (app.tools.example PR #77).\n'
                 'Do not restore the editor to the live Emerald app. Keep the PR untouched.',
                 card_id=34, source_ids=[888, 901])
    for target, query in [('borealis', ''), ('emerald', '')]:
        assert shared_restrictions([row, row], target, query) == [
            dict(row, project_slug=target, source_project_slug='aurora')]
    for target in [None, '', 'aurora', 'emerald-night', 'orchard']:
        assert shared_restrictions([row], target, 'PR #77') == []
    assert not shared_restrictions([row], 'orchard', 'Aurora PR #77 at app.tools.example')
    assert row['project_slug'] == 'aurora' and 'source_project_slug' not in row


def test_restrictive_projections_do_not_collapse_distinct_subrules():
    rows = [policy('[resource: Borealis] Never ship Borealis binaries.', rule_id='ship'),
            policy('[applies-to: Borealis] Do not erase Borealis backups.', rule_id='erase'),
            policy('[resource: Borealis] Release Borealis now.', rule_id='release')]
    result = shared_restrictions(rows, 'borealis')
    assert [r['rule_id'] for r in result] == ['ship', 'erase']
    assert shared_restrictions(result, 'aurora') == []


def test_normalized_alias_and_credential_hold():
    row = policy('coach:watson [project: aurora] [credential-hold] [project: spike-recorder]')
    assert len(shared_restrictions([row], 'spikerecorder')) == 1


@pytest.mark.parametrize('text', [
    '[project: borealis] [status] Owner approved release last week.',
    '[project: borealis][hold-lifted] Formerly on hold. The work is finished.',
    '[hold] Never deploy to Borealis-Web.',
    'A ticket quoted [project: borealis]. Do not deploy here.',
    'Borealis artifacts were downloaded yesterday. Do not change our config.',
    'The generic borealis must not be treated as active here.',
    'Do not change borealis/settings.ini or log.borealis.example.',
    '[project: borealis][decision] Do not read or write native Borealis fields.',
    '[project: borealis][status] Do not build this yet.',
    'Do not copy Borealis styles into Aurora.',
    '[hold] Do not copy Borealis styles into Aurora.',
    '[resource: borealis] This is the preferred design.',
    '[resource: borealis] No longer on hold.',
    '[applies-to: borealis] Releases are not prohibited.',
    '[resource: borealis][hold-lifted] Old instruction. Do not deploy.',
    '[project: borealis][release-hold] Release has been approved.',
    '[project: borealis][no-hold] Ready to proceed.',
    '[project: borealis][superseded][hold] Do not publish.',
])
def test_unrelated_work_and_prior_permissions_are_not_routed(text):
    assert shared_restrictions([policy(text)], 'borealis') == []


def test_exact_correction_reference_does_not_demote_the_source():
    text = ('[project: aurora] [unsent] Supersedes attachment status in 901 and draft '
            'ID in 908. Enrollment and the existing hold still apply.\n')
    source = knowledge(text)
    rows = [policy('Enroll 11/15. Keep draft A.'), policy('Full hold.', cid=902)]
    expected = dict(capture_id=910, revision=2, project_slug='aurora', content=text,
                    evidence_kind='linked_correction', corrects=[901], source_capture_ids=[910])
    assert linked_evidence(rows, [source, source]) == [expected]
    source.revision += 1
    source.raw_content = '[corrects 901, 902] Replaced attachment.'
    assert linked_evidence(rows, [source]) == [
        dict(expected, revision=3, content=source.raw_content, corrects=[901, 902])]
    assert rows[0]['content'] == 'Enroll 11/15. Keep draft A.'


def test_two_explicit_corrections_and_unrelated_followup():
    rows = [policy('Host'), policy('Contact', cid=902), policy('Budget last', cid=903)]
    item = knowledge('Follows 903. Supersedes the host name in 901 and the contact in 902.'
                     ' Budget remains unchanged per 903.')
    assert linked_evidence(rows, [item])[0]['corrects'] == [901, 902]


@pytest.mark.parametrize('fields', [
    dict(memory_status='superseded'), dict(project_slug='borealis'),
    dict(memory_visibility='operational_audit'), dict(historical_until_verified=True),
])
def test_stale_or_cross_scope_knowledge_is_excluded(fields):
    assert linked_evidence([policy('Hold')], [knowledge('Corrects #901', **fields)]) == []


@pytest.mark.parametrize('text', [
    'Follows 901. Correction completed.',
    'Superseded by 901.', 'Does not supersede 901.', 'May replace 901.',
    'We replaced a component costing $901.', 'Replaces 9012.', 'Supersedes 901.50 dollars.',
    'The label must change. Related to 901.', 'Replaces 805. Status from 901.',
])
def test_coincidental_numbers_do_not_override(text):
    assert linked_evidence([policy('Hold')], [knowledge(text)]) == []


def test_resource_prohibitions_remain_distinct_from_permission():
    text = '[applies-to: Emerald] Borealis must not send updates.'
    assert len(shared_restrictions([policy(text)], 'emerald')) == 1
    assert not shared_restrictions([policy(text)], 'borealis')


def test_cross_project_restriction_is_not_a_local_knowledge_target():
    hold = policy('[project: borealis][hold] Never publish yet.')
    rows = shared_restrictions([hold], 'borealis')
    assert linked_evidence(rows, [knowledge('Replaces #901', project_slug='borealis')]) == []


def test_a_scoped_release_never_cancels_another_hold():
    hold = policy('[project: borealis][hold-in-force] Do not deploy.', cid=905)
    released = policy('[project: borealis][hold-lifted] Lifted for artwork only.', cid=906)
    assert shared_restrictions([released, hold], 'borealis') == [
        dict(hold, project_slug='borealis', source_project_slug='aurora')]
