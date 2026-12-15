"""Relations derived from the caller's active, single-owner snapshot.

A restriction is still an instruction in its original scope. A linked correction
is evidence only, and may supersede as little as one field of one decision.
"""
import re

from .intake import PROJECT_ALIASES, project_slug
from integrations.task_view.project_policy import HOLD_TAG


# Trust declarations in leading metadata only. A quoted tag later in a report
# does not make the project a target. A project tag alone names a topic.
_HEADER = re.compile(r"\s*(?:coach:watson\s+)?(?:\[[^\]\n]+\]\s*)*", re.I)
_TARGET = re.compile(r"\[(project|resource|applies[- ]to):\s*([^\]]+)\]", re.I)
_HOLD = HOLD_TAG
_RELEASE = re.compile(
    r"\[(?:(?:[\w-]+-)?hold-(?:lifted|released|resolved|ended|cleared)|"
    r"(?:no|lifted|released|resolved|lift|release)-hold|superseded)\]", re.I
)
_LIMIT = re.compile(
    r"(?:^|[.:;!?]\s+|\n)[ \t*-]*(?:do not|don['’]t|never(?! (?:used|was|had)\b)|hold off)\b|"
    r"\b(?:must not|(?<!not )(?<!longer )(?:forbidden|prohibited|on hold)|hold off|"
    r"hold until|paused? until|blocked until|only with (?:explicit )?approval)\b", re.I
)


def _resource_name(slug):
    names = {slug, *(k for k, v in PROJECT_ALIASES.items() if v == slug)}
    # Match whole names. Neither a path component nor part of a host name
    # nor the prefix of a second slug is a project declaration.
    alternatives = '|'.join(re.escape(name).replace(r"\-", "[-_ ]") for name in names)
    return re.compile(r"(?<![\w./-])(?:" + alternatives + r")(?![\w/-]|\.\w)", re.I)


def _names_constraint(line, name):
    marker = _LIMIT.search(line)
    if not marker:
        return False
    if name.match(line.strip()):
        return True
    # Only direct targets of an instruction, not examples or comparisons.
    for match in name.finditer(line, marker.start()):
        if re.search(r"\b(?:to|on|in|for|at|deploy|touch|merge|release|publish|modify|"
                     r"enable|disable|change|delete|restore)\s+(?:the\s+)?(?:live\s+)?$",
                     line[:match.start()], re.I):
            return True
    return False


def shared_restrictions(project_rows, slug, query=''):
    """Only explicit, source-declared restrictions may cross project scopes.

    A request cannot add a link by quoting a project, host or issue number.
    This makes coverage consistent between catalogs, full views and briefs.
    """
    target = project_slug(slug)
    if not target:
        return []
    extra = []
    seen = set()
    target_name = _resource_name(target)
    for row in project_rows:
        origin = row.get('project_slug')
        source = project_slug(origin)
        if (row.get('scope') != 'project' or not source or row.get('source_project_slug')
                or source == target):
            continue
        key = (row['capture_id'], row.get('rule_id'))
        if key in seen:
            continue
        text = row['content']
        header = _HEADER.match(text).group()
        if _RELEASE.search(header):
            continue
        targets = {kind.lower() for kind, name in _TARGET.findall(header)
                   if project_slug(name) == target}
        body = text[len(header):]
        if _HOLD.search(header):
            if not targets and not any(_names_constraint(line, target_name)
                                       for line in re.split(r"(?<=[.!?])\s+|\n", body)):
                continue
        elif not (targets - {'project'} and _LIMIT.search(body)):
            continue
        extra.append(dict(row, project_slug=target, source_project_slug=origin))
        seen.add(key)
    return extra


# Used for cheap SQL candidate selection. Exact reference checks follow below.
CORRECTION_STEMS = ('supersed', 'correct', 'replac', 'revers', 'overrid', 'amend')
_CORRECTS = re.compile(
    r"\b(?:supersedes?|corrects?|correction (?:to|of|for)|replaces?|"
    r"reverses?|overrides?|amends?)\b(?!\s+(?:by|with)\b)", re.I
)
_REFERENCE = re.compile(
    r"(?:^|#|\b(?:capture|record|policy|source|in|from|to|of|and|ref)\s*|[,/&]\s*)"
    r"#?(\d{1,19})(?![\w/-]|[.,]\d)", re.I
)
_NEGATIVE = re.compile(r"\b(?:not|never|might|may|could|would|should|doesn['’]t)\s*$", re.I)


def _references(text):
    for clause in re.split(r"\.(?!\d)|[!?;\n\[\]]", text):
        marker = _CORRECTS.search(clause)
        if not marker or _NEGATIVE.search(clause[:marker.start()]):
            continue
        rest = clause[marker.end():].lstrip(" :")
        for ref in _REFERENCE.finditer(rest):
            yield int(ref[1])


def linked_evidence(rows, knowledge):
    """Attach explicit, local corrections independently of semantic ranking."""
    local = {(project_slug(r['project_slug']), r['capture_id']) for r in rows
             if r.get('scope') == 'project' and not r.get('source_project_slug')}
    evidence = []
    seen = set()
    for source in knowledge:
        slug = project_slug(source.project_slug)
        if (not slug or source.id in seen or source.memory_status != 'active'
                or source.memory_visibility != 'knowledge'
                or getattr(source, 'historical_until_verified', False)):
            continue
        matches = sorted({cid for cid in _references(source.raw_content) if (slug, cid) in local})
        if matches:
            evidence.append(dict(capture_id=source.id, revision=source.revision,
                                 project_slug=source.project_slug, content=source.raw_content,
                                 evidence_kind='linked_correction', corrects=matches,
                                 source_capture_ids=[source.id]))
            seen.add(source.id)
    return evidence
