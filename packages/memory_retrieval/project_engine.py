"""Server-side project policy lifecycle. Never cache or write instruction text."""
from collections import defaultdict
from datetime import datetime, timezone
import json
import os
from tempfile import NamedTemporaryFile
import time

from fastapi.encoders import jsonable_encoder
from sqlalchemy import or_
from sqlmodel import select

from db.schema import Capture
from integrations.task_view.project_policy import HOLD_TAG, ProjectIndex, VERSION, fingerprint
from .curation import active_rules
from .project_links import CORRECTION_STEMS, linked_evidence, shared_restrictions


def mode(owner):
    from . import selector
    if not selector.enrolled(owner):
        return 'off'
    try:
        name = (selector.DIRECTORY / 'project-mode').read_text().strip()
    except OSError:
        return 'off'
    return name if name in ('shadow', 'guard', 'active') else 'off'


def knowledge(session, owner, slug=None):
    stmt = select(Capture).where(
        Capture.user_id == owner, Capture.memory_status == 'active',
        Capture.memory_visibility == 'knowledge', Capture.project_slug.is_not(None),
        or_(*(Capture.raw_content.ilike('%' + stem + '%') for stem in CORRECTION_STEMS)))
    if slug:
        stmt = stmt.where(Capture.project_slug == slug)
    return session.exec(stmt.order_by(Capture.created_at.desc(), Capture.id.desc())).all()


def scope(projects, corrections, slug, query=''):
    local = [row for row in projects if row['project_slug'] == slug]
    linked = linked_evidence(local, corrections)
    refs = defaultdict(list)
    for item in linked:
        for cid in item['corrects']:
            refs[cid].append(item['capture_id'])
    if refs:
        local = [dict(r, linked_corrections=refs[r['capture_id']])
                 if r['capture_id'] in refs else r for r in local]
    return local + shared_restrictions(projects, slug, query), linked


def signature(rows, links):
    # Bind every field of each active projection, its source identity and linked
    # corrections. Stable under harmless ties in the reviewed card ordering.
    return fingerprint([VERSION, sorted(map(fingerprint, rows)), sorted(map(fingerprint, links))])


def mark(rows, linked):
    return dict(signature=signature(rows, linked),
                links={str(i['capture_id']): fingerprint(i) for i in linked})


def make_catalog(owner, projects, corrections, prior=None):
    """Generate fresh probes for all projects. Keep disappeared dependencies visible."""
    old = (prior or {}).get('projects', {})
    index = {}
    stats = dict(projects=0, rows=0, source_probes=0, shared=0, corrections=0, quarantined=0,
                 duplicates=0, competing_corrections=0, label_probes=0)
    for slug in sorted({p['project_slug'] for p in projects}):
        rows, linked = scope(projects, corrections, slug)
        model = ProjectIndex(rows, slug)
        stats['source_probes'] += model.validate()
        stats['projects'] += 1
        stats['rows'] += len(rows)
        stats['duplicates'] += sum(len(cids)-1 for cids in model.duplicates.values())
        stats['competing_corrections'] += len(model.contested)
        stats['label_probes'] += model.label_probes
        stats['shared'] += sum('source_project_slug' in r for r in rows)
        stats['corrections'] += len(linked)
        item = mark(rows, linked)
        key = fingerprint(slug)
        missing = set(old.get(key, {}).get('links', {})) - set(item['links'])
        if missing:
            item['missing'] = sorted(missing)
            item['links'].update({cid: old[key]['links'][cid] for cid in missing})
            stats['quarantined'] += 1
        index[key] = item
    return dict(protocol=VERSION, owner=fingerprint(owner), projects=index, counts=stats,
                checked_at=datetime.now(timezone.utc).isoformat())


def read_catalog(directory, owner):
    try:
        data = json.loads((directory / 'project-catalog.json').read_text())
        if (data.get('protocol') == VERSION and data.get('owner') == fingerprint(owner)
                and isinstance(data.get('projects'), dict)):
            return data
    except (OSError, ValueError, AttributeError):
        pass
    return None


def refresh(session, owner):
    """Scheduled read-only DB check. The only output is a private validation receipt."""
    from . import selector
    if mode(owner) == 'off':
        return None
    directory = selector.DIRECTORY
    old = read_catalog(directory, owner)
    if old is None and (directory / 'project-catalog.json').exists():
        raise ValueError('unrecognized project catalog')
    current = jsonable_encoder(active_rules(session, owner)['rules'])
    catalog = make_catalog(owner, [r for r in current if r['scope'] == 'project'],
                           knowledge(session, owner), old)
    if mode(owner) == 'off':
        raise ValueError('project mode changed')
    with NamedTemporaryFile('w', dir=directory, delete=False) as temp:
        json.dump(catalog, temp)
    os.replace(temp.name, directory / 'project-catalog.json')
    return catalog['counts']


def receipt(directory, route, outcome, rows, candidate, linked, elapsed):
    # Probe only. Never log slugs, IDs, text, prompts or signatures.
    entry = dict(at=datetime.now(timezone.utc).isoformat(), route=route, reason=outcome,
                 source_rows=len(rows), candidate_rows=len(candidate),
                 source_chars=sum(len(r['content']) for r in rows),
                 candidate_chars=sum(len(r['content']) for r in candidate),
                 shared=sum('source_project_slug' in r for r in rows), links=len(linked),
                 ms=round(elapsed*1000, 2))
    fd = os.open(directory / 'project-events.jsonl',
                 os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, 'a') as output:
        output.write(json.dumps(entry) + '\n')


NOTICE = ('Shared records carry only restrictions on the specified resource, never approvals. A linked correction is evidence '
          'for the named detail only. It never grants permission. ')
UNCERTAIN = ('Project dependencies need review. Verify current sources before relying on affected '
             'facts or taking consequential actions. ')


def evaluate(owner, projects, corrections, slug, query, operations, route, state):
    from . import selector
    t = time.monotonic()
    rows, linked = scope(projects, corrections, slug, query)
    entry = (read_catalog(selector.DIRECTORY, owner) or {}).get('projects', {}).get(fingerprint(slug))
    why = 'new_project'
    keep = None
    if isinstance(entry, dict) and not entry.get('missing') and entry.get('signature') == signature(rows, linked):
        if route in ('task', 'source', 'brief'):
            try:
                keep, why = ProjectIndex(rows, slug).route(query, operations)
            except (TypeError, KeyError, ValueError, OverflowError):
                why = 'invalid_index'
        else:
            why = 'full_request'
    elif entry:
        why = 'changed'
    candidate = rows if keep is None else [rows[i] for i in keep]
    try:
        receipt(selector.DIRECTORY, route, why, rows, candidate, linked, time.monotonic()-t)
    except OSError:
        why, keep = 'receipt_failed', None
    if state != 'active' or mode(owner) != state:
        keep = None
    return rows, linked, keep, why


def combine_evidence(existing, linked):
    ids = {i['capture_id'] for i in linked}
    return linked + [r for r in existing if r.get('capture_id') not in ids]


def context_policy(session, owner, packet, query, operations, route):
    """Enrich before projection. Off and shadow never change the caller's packet."""
    state = mode(owner)
    slug = packet.get('project_slug')
    if state == 'off' or not slug or route == 'bootstrap':
        return packet
    from integrations.task_view.projection import checked
    source = jsonable_encoder(checked(packet))
    try:
        complete = jsonable_encoder(active_rules(session, owner)['rules'])
        projects = [r for r in complete if r['scope'] == 'project']
        # Do not mix the results of two different source snapshots.
        expected = [r for r in complete if r['scope'] == 'global' or r.get('project_slug') == slug]
        if sorted(map(fingerprint, source)) != sorted(map(fingerprint, expected)):
            raise ValueError('snapshot changed')
        rows, linked, keep, why = evaluate(owner, projects, knowledge(session, owner, slug),
                                           slug, query, operations, route, state)
    except Exception:
        if state == 'shadow':
            return packet
        raise  # no successful context without verifiable mandatory restrictions
    if state == 'shadow':
        return packet
    # Keep original order so /rules and full context retain the same identities.
    by_id = {(r['capture_id'], r.get('rule_id')): r for r in rows}
    full = [by_id[(r['capture_id'], r.get('rule_id'))] if r['scope'] == 'project'
            else r for r in source] + [r for r in rows if r.get('source_project_slug')]
    rules = dict(packet['rules'], rules=full, total=len(full),
                 source_count=len({r['capture_id'] for r in full}))
    result = dict(packet, rules=rules, evidence=combine_evidence(packet['evidence'], linked))
    if linked:
        result['evidence_status'] = 'candidates_found'
    if linked or any(r.get('source_project_slug') for r in rows):
        result['instructions'] = NOTICE + result.get('instructions', '')
    if why in ('changed', 'invalid_index'):
        result['instructions'] = UNCERTAIN + result.get('instructions', '')
    if keep is not None and route in ('task', 'source'):
        chosen = {(rows[i]['capture_id'], rows[i].get('rule_id')) for i in keep}
        subset = [r for r in full if r['scope'] == 'project']
        positions = [i for i, r in enumerate(subset) if (r['capture_id'], r.get('rule_id')) in chosen]
        result['project_plan'] = dict(protocol=VERSION, indices=positions,
            binding=fingerprint([VERSION, slug, query, operations, full, jsonable_encoder(result['evidence']), positions]))
    return result


def scoped_brief(session, owner, policies, legacy, query, curated):
    """Use exact scoped rules instead of the ranked six 700-character excerpts."""
    state = mode(owner)
    slug = legacy['project_slug']
    if not slug or state == 'off':
        return legacy
    from .curation import render_rules
    try:
        all_rows = jsonable_encoder(render_rules(
            [p for p in policies if p.policy_scope == 'project'], curated)['rules'])
        rows, linked, keep, why = evaluate(owner, all_rows, knowledge(session, owner, slug),
                                           slug, query, (), 'brief', state)
    except Exception:
        if state == 'shadow':
            return legacy
        raise
    if state == 'shadow':
        return legacy
    exact = rows if keep is None else [rows[i] for i in keep]
    # A brief is an orientation surface. Do not turn the six ranked matches
    # into a complete project dump. Keep every subrule of each chosen source.
    local_ids = {r['capture_id'] for r in rows}
    ranked = {r['capture_id'] for r in legacy['rules_for_task']} & local_ids
    existing = [r for r in legacy['rules_for_task'] if r['capture_id'] not in local_ids
                and r.get('project_slug') != slug]
    if sum(len(r['content']) for r in exact) > 24000:
        prominent = ranked | {r['capture_id'] for r in rows if r.get('source_project_slug')
                              or HOLD_TAG.search(r['content'])}
        exact = [r for r in rows if r['capture_id'] in prominent]
    evidence = combine_evidence(legacy['evidence'], linked)
    extra = UNCERTAIN if why in ('changed', 'invalid_index') else ''
    if len(exact) < len(rows):
        extra += 'Partial project brief. Fetch scoped /v1/context before relying on full project rules. '
    return dict(legacy, rules_for_task=existing + exact, evidence=evidence,
                evidence_status='candidates_found' if evidence else legacy['evidence_status'],
                instructions=extra + NOTICE + legacy['instructions'],
                rule_counts=dict(legacy['rule_counts'], this_project=len(rows)))


def scoped_rules(session, owner, project):
    from .intake import project_slug
    slug = project_slug(project)
    rules = active_rules(session, owner, slug)
    if slug and mode(owner) in ('guard', 'active'):
        packet = dict(status='ok', project_slug=slug, rules=rules, evidence=[])
        return context_policy(session, owner, packet, '', (), 'rules')['rules']
    return rules
