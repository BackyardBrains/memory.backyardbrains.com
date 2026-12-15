"""Deterministic, owner-independent project routing. No model, I/O or project registry.

A row is the smallest selectable unit. For curated records that means a reviewed
clause, otherwise the entire current instruction. Never generate policy prose.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import hashlib
import json
import re
import unicodedata

VERSION = 'watson.project-policy.v1'
# Grammatical / task boilerplate is insufficient evidence for routing.
STOP = frozenset("""
a about above after again all am an and any are as at back be because been before
below both but by can check could current did do does doing done each find first
for from get give going had has have help here how i if in into is it its just
know last latest like list look make may me most my need new next now of on one
only or other our out over please previous project projects put question read
review right rule rules same see should show so some still take task tell than
that the their them then there these they this those through to today under up
us use using want was watson we were what when where which who why will with
work would write you your coach greg claude codex server status update decision
correction following follows content capture changed change file document
""".split())
FULL = re.compile(
    r'\b(?:all|entire|full|complete|every)\s+(?:(?:of|the|current|active|my|applicable|'
    r'project|global|shared|standing|memory|watson|relevant)\s+)*(?:polic\w+|rules?|'
    r'instructions?|context|packet)\b|\b(?:audit|everything)\b', re.I)
# An intent classifier is not a permission check. Escalate even quoted actions.
RISK = re.compile(
    r"\b(?:send\w*|sent|upload\w*|archiv\w*|sign off|e[- ]?mail|mail|deliver\w*|post|forward|proceed|publish|apply|change|contact|edit|schedul\w*|deploy\w*|merg\w*|publish\w*|ship\w*|"
    r"release\w*|production|live|authoriz\w*|approv\w*|payment\w*|pay|charg\w*|"
    r"refund\w*|delet\w*|overwrit\w*|remov\w*|destructive|permission\w*|"
    r"credentials?|password\w*|secrets?|grant access|revoke|execute|submit\w*|"
    r"place an order|cancel\w*|rollback|reset|drop|push|touch|lift|hold|"
    r"close|enable|disable|go ahead|do it|apply it|make it so)\b", re.I)
HOLD_TAG = re.compile(r"\[(?:[\w-]+-)?hold(?:-in-force)?\]|\[(?:freeze|read-only|no-release)\]", re.I)
CORE = re.compile(
    r"\[(?:always|core|project[- ]wide|standing[- ](?:rules?|orders?|instructions?)|hold[^\]]*|"
    r"blocker|authorization|permission[^\]]*)\]|"
    r"\b(?:on hold|hold in force|paused until|until further|only if authorized|unless approved|"
    r"requires? approval|prior approval|no permission|not authori[sz]ed|"
    r"(?:do not|don't|don’t|never|cannot|must not|no)\s+(?:\w+ ){0,3}"
    r"(?:send|releas\w*|publish\w*|ship|deploy\w*|implement\w*|merge|delete|overwrit\w*|"
    r"contact|distribut\w*|proceed|build|modify|submi\w*|upload|pay|refund|message|grant)|"
    r"all (?:agents|tasks|work|projects)|every (?:agent|task|request)|project[- ]wide)\b", re.I)
DIRECTIVE = re.compile(r"\b(?:always|never|must|do not|don['’]t|unless|only if|prohibited|forbidden)\b", re.I)
CORRECTION = re.compile(
    r"\b(?:supersed\w*|revers\w*|corrects|correction to|replaces|overrid\w*|retract\w*|"
    r"withdraw\w*|cancelled|lifted|conflicts? with)\b", re.I)
REFERENCE = re.compile(r'(?<!\w)(?:#(\d+)|(\d{5,}))(?!\w)|'
                       r'\b(?:capture|source|follows|corrects|supersedes)\s*(\d+)\b', re.I)
TAG = re.compile(r'\[(?:topic|applies[- ]to|resource):\s*([^\]]+)\]', re.I)
WORD = re.compile(r'[^\W_]+', re.UNICODE)


def normalize(value):
    return unicodedata.normalize('NFKC', value).casefold()


def terms(value):
    words = WORD.findall(normalize(value))
    return {w[:-1] if len(w) > 4 and w.endswith('s') and not w.endswith(('ss', 'is', 'us')) else w
            for w in words if w not in STOP and len(w) > 1 and not w.isdecimal()}


def fingerprint(value):
    content = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))
    return hashlib.sha256(content.encode()).hexdigest()


def references(text):
    return {int(next(v for v in match if v)) for match in REFERENCE.findall(text)}


def valid(row, project):
    return (isinstance(row, dict) and row.get('scope') == 'project'
            and row.get('project_slug') == project
            and type(row.get('capture_id')) is int and row['capture_id'] > 0
            and type(row.get('revision')) is int and row['revision'] > 0
            and isinstance(row.get('content'), str) and row['content'].strip()
            and isinstance(row.get('source_ids', []), list)
            and all(type(i) is int and i > 0 for i in row.get('source_ids', [])))


@dataclass
class ProjectIndex:
    """Build only from one verified snapshot. A new revision gets a new index."""
    rows: list
    slug: str

    def __post_init__(self):
        if not self.slug or not all(valid(row, self.slug) for row in self.rows):
            raise ValueError('incomplete or mixed project')
        self.version = fingerprint([VERSION, self.slug, self.rows])
        self.pinned = set()
        self.words = defaultdict(set)
        self.links = defaultdict(set)
        self.rules = defaultdict(list)
        self.triggers = {}
        self.corrections = set()
        self.duplicates = defaultdict(set)
        self.overrides = defaultdict(set)
        omit = terms(self.slug)
        identities = {}
        revisions = {}
        for n, row in enumerate(self.rows):
            cid = row['capture_id']
            if revisions.setdefault(cid, row['revision']) != row['revision']:
                raise ValueError('inconsistent source revision')
            key = (cid, row.get('rule_id'))
            if key in identities:
                raise ValueError('duplicate rule identity')
            identities[key] = n
            self.rules[cid].append(n)
            text = row['content']
            folded = normalize(text)
            self.duplicates[fingerprint(text)].add(cid)
            if (HOLD_TAG.search(folded) or CORE.search(folded) or row.get('source_project_slug')
                    or row.get('linked_corrections') or (not TAG.search(text) and DIRECTIVE.search(folded))):
                self.pinned.add(cid)
            if CORRECTION.search(text):
                self.corrections.add(cid)
            labels = set().union(*(terms(t) for t in TAG.findall(text)))
            self.triggers.setdefault(cid, set()).update(labels)
            # Explicit subject labels supplement, never displace, source matches.
            for token in (terms(text) - omit) | labels:
                self.words[token].add(cid)
        for row in self.rows:
            cid = row['capture_id']
            # A bare reference in a receipt or [follows ...] timeline is not an instruction.
            # Include explicit correction chains and reviewed source links without importing
            # an entire project history through the previous-entry pointer.
            explicit = set()
            for sentence in re.split(r'[.!?\n]', row['content']):
                if CORRECTION.search(sentence) or re.search(r'\b(?:depends on|requires|see capture)\b', sentence, re.I):
                    explicit.update(references(sentence))
            other = (explicit | set(row.get('source_ids', []))) & self.rules.keys()
            for target in other - {cid}:
                self.links[cid].add(target)
                # Corrective chains must resolve in both directions.
                if cid in self.corrections:
                    self.links[target].add(cid)
                    self.overrides[target].add(cid)
            if cid in self.corrections and explicit and not other - {cid}:
                self.pinned.add(cid)  # no resolvable antecedent
        # A diamond can describe two compatible field corrections or a conflict.
        # Keep the source and both successors together. Never elect one by timestamp.
        self.contested = {cid for cid, dependent in self.overrides.items() if len(dependent) > 1}
        self.pinned = self.closure(self.pinned | self.contested)

    def closure(self, ids):
        found = set(ids)
        work = list(found)
        while work:
            for cid in self.links.get(work.pop(), ()):
                if cid not in found:
                    found.add(cid)
                    work.append(cid)
        return found

    def route(self, query, operations=()):
        """Return row positions, or None to retain every row. No truncation."""
        if not isinstance(query, str) or not query.strip() or FULL.search(normalize(query)):
            return None, 'full_request'
        if RISK.search(normalize(query)) or operations:
            return None, 'consequential'
        if len(self.rules) < 2:
            return None, 'small'
        if self.version != fingerprint([VERSION, self.slug, self.rows]):
            return None, 'changed'
        return self._match(query)

    def _match(self, query):
        tokens = terms(query) - terms(self.slug)
        refs = references(query)
        if refs - self.rules.keys():
            return None, 'unknown_reference'
        support = Counter()
        # Generic vocabulary shared by most sources is a poor discriminator.
        for t in tokens:
            hits = self.words.get(t, ())
            if hits and (len(hits) * 3 <= len(self.rules) or len(hits) == 1):
                support.update(hits)
        labeled = {cid for cid, tags in self.triggers.items() if tags & tokens}
        if not refs and not labeled and (not support or max(support.values()) < 2):
            return None, 'weak_match'
        # A second unrecognized topic should not vanish behind a known one.
        for part in re.split(r'\s+(?:and also|also|plus|as well as|and then|and|then|or|alongside)\s+|[,;?+./&]\s*', normalize(query), flags=re.I):
            if terms(part) - terms(self.slug) and not (terms(part) & self.words.keys() or references(part)):
                return None, 'unresolved_intent'
        # A shared word in two different topics is weak. Keep all rare single hits and
        # sources with multiple matching terms. Nothing is dropped by rank or length.
        matches = {cid for cid, weight in support.items() if weight > 1}
        for t in tokens:
            hits = self.words.get(t, ())
            if 0 < len(hits) <= max(1, len(self.rules) // 15):
                matches.update(hits)
        selected = self.closure(matches | refs | labeled | self.pinned)
        if not selected or len(selected) == len(self.rules):
            return None, 'all_applicable'
        keep = [n for n, r in enumerate(self.rows) if r['capture_id'] in selected]
        return keep, 'selected'

    def validate(self):
        """Generated probes run against current identities, including subrules."""
        if self.version != fingerprint([VERSION, self.slug, self.rows]):
            raise ValueError('changed source')
        for cid, positions in self.rules.items():
            # A request for one source must retain every companion, override and restriction.
            keep, why = self._match('#' + str(cid))
            if keep is None:
                if why not in ('small', 'all_applicable'):
                    raise ValueError('invalid source probe')
                continue
            got = {self.rows[i]['capture_id'] for i in keep}
            if not (set(positions) <= set(keep) and self.pinned <= got and self.closure({cid}) <= got):
                raise ValueError('lost source dependency')
        # Generate additional natural-term probes from the source itself. Validate
        # both the decision and every companion of a matching source on refresh.
        self.label_probes = 0
        for cid, labels in self.triggers.items():
            for label in labels:
                if label not in terms(label):
                    continue
                self.label_probes += 1
                chosen, _ = self._match(label)
                if chosen is not None and not set(self.rules[cid]) <= set(chosen):
                    raise ValueError('lost labeled clause')
        if self.route('all project rules')[0] is not None or self.route('')[0] is not None:
            raise ValueError('invalid project fallback')
        return len(self.rules)


def select_project(rows, slug, query, operations=()):
    """Single-scope entry point for replay and consumers of already verified rows."""
    try:
        index = ProjectIndex(rows, slug)
        keep, why = index.route(query, operations)
        return (rows if keep is None else [rows[i] for i in keep]), why
    except (TypeError, ValueError, KeyError, OverflowError):
        return rows, 'invalid_project'
