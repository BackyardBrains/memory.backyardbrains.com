"""Optional, authenticated server views. Keep the existing full-context wire format."""
import json
import os
import time
from pathlib import Path

from fastapi.encoders import jsonable_encoder

from integrations.task_view.projection import (
    VERSION, checked, digest, plan, project_packet, receipt,
)
from .curation import current_cards, render_rules

DIRECTORY = Path(os.getenv('MEMORY_TASK_VIEW_DIR', '/var/lib/byb-memory-health/task-view'))
LABELS = frozenset(('grokbot', 'fable-email', 'claude', 'codex-spike', 'claude-spike',
                    'chatgpt-desktop', 'claude-desktop', 'watson-mcp', 'watson-rest', 'memory-mcp',
                    'codex-server', 'claude-server', 'codex-work-macbook',
                    'claude-work-macbook', 'rollout-test'))


def label(route, client):
    # An untrusted client string is never an identity, an authorization or a log field.
    return route + '/' + (client if client in LABELS else 'other')


def enrolled(user_id):
    try:
        return (DIRECTORY / 'owner.sha256').read_text().strip() == digest(user_id)
    except OSError:
        return False


def context_view(packet, query, client, view, operation, user_id):
    if view in ('full', 'source') or not enrolled(user_id):
        return packet
    operations = tuple(s.strip() for s in operation.split(',')) if operation else ()
    return project_packet(jsonable_encoder(packet), client, query, packet['project_slug'],
                          operations, view == 'bootstrap', DIRECTORY, server_label=label(view, client))


def fallback(legacy):
    return dict(legacy, status='incomplete', selection=dict(protocol=VERSION, outcome='fallback'),
                instructions='Selection unavailable. Fetch complete context before acting. '
                             + legacy['instructions'])


def assemble(legacy, sources, profile, view, tag):
    # A correction can open with the same tag as the general instructions.
    # Prefer the first *reviewed core* standing source, never the newest incident.
    standing = next(sources[cid] for cid in profile['core']
                    if tag.match(sources[cid].raw_content or ''))
    vocab = legacy['vocabulary']['capture_id']
    if vocab not in sources or legacy['status'] != 'ok':
        raise ValueError('missing brief anchors')
    selected = []
    shown = {standing.id, vocab}
    for clause in view['clauses']:
        cid = clause['capture_id']
        if cid in (standing.id, vocab):
            continue
        source = sources[cid]
        # Preserve every reviewed projection, even if several share a capture ID.
        selected.append(dict(clause, project_slug=source.project_slug,
                             created_at=source.created_at, source=source.source))
        shown.add(cid)
    # Keep independent project matches. Global matches must come from the reviewed
    # clauses above, never from a stale, unrelated or truncated semantic excerpt.
    local = set()
    for row in legacy['rules_for_task']:
        cid = row['capture_id']
        identity = (cid, row.get('rule_id'))
        if cid not in sources and identity not in local:
            selected.append(row)
            local.add(identity)
            shown.add(cid)
    rows = jsonable_encoder(selected)
    evidence = [r for r in legacy['evidence'] if r['capture_id'] not in sources
                and r['capture_id'] not in shown]
    return dict(legacy,
                standing_rules=dict(capture_id=standing.id, created_at=standing.created_at,
                                    content=standing.raw_content),
                rules_for_task=rows, evidence=evidence,
                evidence_status=('candidates_found' if evidence else 'not_requested'
                                 if legacy['evidence_status'] == 'not_requested' else 'no_evidence'),
                instructions='Selection grants no permission. For uncertain coverage or consequential '
                             'actions load complete context and check current authorization. '
                             + legacy['instructions'],
                selection=dict(protocol=VERSION, policy_version=view['policy_version'],
                               outcome='selected' if view['topics'] else 'core',
                               selected_rows=len(rows), selected_digest=digest(rows)))


def routed_brief(session, user_id, policies, legacy, query, tag):
    if not enrolled(user_id):
        return legacy
    started = time.monotonic()
    try:
        switch = (DIRECTORY / 'enabled').read_text().strip()
    except FileNotFoundError:
        from .project_engine import mode
        if legacy.get('project_slug') and mode(user_id) in ('guard', 'active'):
            return fallback(legacy)
        return legacy
    except OSError:
        return fallback(legacy)
    try:
        profile = json.loads((DIRECTORY / 'profile.json').read_text())
        if not switch or digest(profile) != switch:
            return fallback(legacy)
        # All inputs have already been restricted to the authenticated owner.
        sources = {c.id: c for c in policies if c.policy_scope == 'global'}
        from .project_engine import scoped_brief
        curated = current_cards(session, user_id)
        rules = render_rules(list(sources.values()), curated)
        legacy = scoped_brief(session, user_id, policies, legacy, query, curated)
        packet = dict(status='ok', rules=jsonable_encoder(rules), evidence=[],
                      project_slug=legacy['project_slug'])
        rows = checked(packet)
        routed, reason = plan(packet, rows, profile, legacy['client'], query,
                              legacy['project_slug'], (), False, route='brief')
        result = fallback(legacy)
        if routed is not None:
            view = routed['task_view']
            if digest(view['clauses']) != view['selected_digest'] or view['policy_version'] != switch:
                return result
            result = assemble(legacy, sources, profile, view, tag)
            reason = result['selection']['outcome']
        if (DIRECTORY / 'enabled').read_text().strip() != switch:
            return fallback(legacy)
        # Count the final rule payload, including vocabulary and local excerpts.
        sent = [r for r in (result['standing_rules'], result['vocabulary']) if r]
        for r in result['rules_for_task']:
            sent.append(r if r['capture_id'] in sources else dict(r, scope='project'))
        measured = dict(task_view=dict(clauses=sent, policy_version=switch))
        receipt(DIRECTORY, label('brief', legacy['client']), reason, rows,
                measured, time.monotonic() - started)
        return result
    except Exception:
        # Native adapters retry the original complete path. Legacy brief callers
        # retain their original keys and get an explicit escalation instruction.
        return fallback(legacy)
