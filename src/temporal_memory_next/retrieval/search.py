"""Candidate recall and explicit structured scope reads; neither decides truth."""

from collections import Counter, defaultdict, OrderedDict
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from difflib import SequenceMatcher
from math import hypot, isfinite
import re
from threading import Lock

from temporal_memory_next.memory.identity import matches_context
from temporal_memory_next.memory.models import MemoryView, SourceMessage
from temporal_memory_next.memory.project_aliases import PROJECT_ALIAS
from temporal_memory_next.memory.subject_aliases import SELF_ALIAS
from .contracts import CandidateSet, Coverage, QueryNeed

try:
    from math import sumprod as _dot_product
except ImportError:  # Python 3.11
    def _dot_product(left, right):
        return sum(a * b for a, b in zip(left, right))


@dataclass
class _Candidate:
    view: MemoryView
    priority: int
    score: float
    bonus: float = 0.0

    def order(self):
        return -self.priority, -(self.score + self.bonus), self.view.memory_id, self.view.current_version_id


_NUMBERED_ITEM = re.compile(r"^\s*(?:\d+[.、)）]|[（(]\d+[）)])\s*(.+)$")
_UNSAFE_EMBED_CHARS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\ud800-\udfff]")
_QUOTED_PHRASES = re.compile(r'《([^《》]{2,30})》|“([^“”]{2,30})”|"([^"]{2,30})"|「([^「」]{2,30})」')
_ASCII_TERM = re.compile(r"(?<![A-Za-z0-9])[A-Za-z][A-Za-z0-9_+-]{1,24}(?![A-Za-z0-9])")
_CALENDAR_DAY = re.compile(
    r"(?<!\d)(?:(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)|(?:(\d{4})年)?(\d{1,2})月(\d{1,2})[日号])"
)
_CALENDAR_MONTH = re.compile(r"(?<!\d)(?:(\d{4})年)?(\d{1,2})月(?!\d+[日号])")
_CALENDAR_RANGE = re.compile(
    r"(?<!\d)(?:(?P<year>\d{4})年)?(?P<month>\d{1,2})月(?P<day>\d{1,2})[日号]?"
    r"\s*(?:至|到|-)\s*(?P<end>(?:(?P<end_year>\d{4})年)?(?:(?P<end_month>\d{1,2})月)?"
    r"(?P<end_day>\d{1,2})[日号])"
)
_CHINESE_COUNTS = dict(zip("一二三四五六七八九十", range(1, 11))) | {"两": 2}
_SCHEDULE_EVALUATION = re.compile(r"(?:计划|打算|准备|安排|想在).{0,60}(?:怎么样|合适吗|可以吗|合理吗|行不行|冲突)")
_CURRENT_STATE = re.compile(r"目前|现在|当前|最新|最近|能否|是否已经|有没有|相比")


def _offset_pattern(prefix, number):
    unit = r"天|日|个?星期|周"
    return re.compile(
        rf"{prefix}的?第?(?P<forward>{number})(?P<forward_unit>{unit})"
        rf"|的?(?P<count>{number})(?P<unit>{unit})(?P<direction>之前|之后|前|后)"
        r"|(?P<tomorrow>第二天|次日|后一天)|前一天|前一日"
    )


_LEGACY_DAY_OFFSET = _offset_pattern(r"(?P<prefix>之后|后)", r"\d+")
_DAY_OFFSET = _offset_pattern(r"(?P<prefix>之后|后|之前|前)[，,\s]*(?:过了\s*)?",
                              r"\d+|(?<![零〇一二两三四五六七八九十百千万])[一二两三四五六七八九十]")


def _numbered_subqueries(question: str) -> tuple[str, ...]:
    items = []
    for line in question.splitlines():
        match = _NUMBERED_ITEM.match(line)
        if match and (item := match[1].strip()):
            items.append(item)
            if len(items) == 12:
                break
    return tuple(items) if len(items) >= 2 else ()


def _sanitize_embed_text(text: str, *, max_chars: int = 1200) -> str:
    # Preserve paragraph and column boundaries when collapsing a whitespace run.
    def separator(match):
        whitespace = match[0]
        if "\n" in whitespace:
            return "\n"
        return "\t" if "\t" in whitespace else " "

    clean = re.sub(r"\s+", separator, _UNSAFE_EMBED_CHARS.sub("", text)).strip()
    return clean[:max(0, max_chars)].rstrip()


def _source_embedding_text(source: SourceMessage, *, max_chars: int = 1200) -> str:
    text = _sanitize_embed_text(source.text, max_chars=max_chars)
    stamp = source.message_at.date().isoformat()
    if text and stamp not in text[:40]:
        return f"[{stamp}] {text}"[:max_chars].rstrip()
    return text


def _source_channel_ids(row):
    if row.content.relation == SELF_ALIAS:
        return ()
    ids = row.supporting_source_ids
    return ids if len(ids) <= 8 else ()


def _rare_source_phrases(question, sources):
    phrases = {match[match.lastindex] for match in _QUOTED_PHRASES.finditer(question)}
    ascii_terms = {s.lower() for s in phrases if s.isascii()}
    ascii_terms.update(s.lower() for s in _ASCII_TERM.findall(question))
    phrases = {s for s in phrases if not s.isascii()}
    if not (phrases or ascii_terms):
        return {}
    matches = {}
    for source in sources:
        hits = {p for p in phrases if p in source.text}
        if ascii_terms:
            lowered = source.text.lower()
            hits.update(p for p in ascii_terms if p in lowered)
        if hits:
            matches[source.source_id] = hits
    frequency = Counter(phrase for hits in matches.values() for phrase in hits)
    limit = max(10, int(len(sources) * 0.05))
    rare = {p for p, count in frequency.items() if count <= limit}
    return {sid: hits & rare for sid, hits in matches.items() if not hits.isdisjoint(rare)}


def _offset_days(match):
    if match["forward"] or match["count"]:
        number = match["forward"] or match["count"]
        count = _CHINESE_COUNTS[number] if number in _CHINESE_COUNTS else int(number)
        unit = match["forward_unit"] or match["unit"]
        days = count * (7 if unit in ("个星期", "星期", "周") else 1)
        return -days if (match["prefix"] or match["direction"]) in ("前", "之前") else days
    return 1 if match["tomorrow"] else -1


def _date_mentions(question, reference_year, include_ranges):
    mentions = {}
    for match in _CALENDAR_DAY.finditer(question):
        year, month, day = match.groups()[:3] if match[1] else match.groups()[3:]
        try:
            span = (date(int(year or reference_year), int(month), int(day)),)
        except ValueError:
            span = ()
        mentions[match.start()] = (match.end(), span)
    ranges = _CALENDAR_RANGE.finditer(question) if include_ranges else ()
    for match in ranges:
        try:
            start = date(int(match["year"] or reference_year), int(match["month"]), int(match["day"]))
            month = int(match["end_month"] or start.month)
            year = int(match["end_year"]) if match["end_year"] else start.year + (month < start.month)
            end = date(year, month, int(match["end_day"]))
        except ValueError:
            continue
        length = (end - start).days
        if 0 <= length <= 15:
            # A cross-month interval consumes the separately recognized right endpoint too.
            mentions.pop(match.start("end"), None)
            mentions[match.start()] = (match.end(), tuple(start + timedelta(days=i) for i in range(length + 1)))
    return sorted(mentions.items())


def _question_target_dates(
    question: str, reference_at: datetime, *, extended: bool = True,
) -> tuple[tuple[date, ...], tuple[tuple[int, int], ...]]:
    """Return exact days or fallback months, retaining legacy parsing for recall without sources."""
    days = []
    mentions = _date_mentions(question, reference_at.year, include_ranges=extended)
    pattern, window = (_DAY_OFFSET, 55) if extended else (_LEGACY_DAY_OFFSET, 40)
    for index, (_, (end, span)) in enumerate(mentions):
        if not span:
            continue
        next_start = mentions[index + 1][0] if index + 1 < len(mentions) else len(question)
        offset = pattern.search(question, end, min(next_start, end + window))
        if offset:
            try:
                days.append(span[-1] + timedelta(days=_offset_days(offset)))
            except OverflowError:
                pass  # Calendar arithmetic beyond the supported date range has no target.
        days.extend(span)
    if days:
        return tuple(dict.fromkeys(days)), ()
    months = ((int(year or reference_at.year), int(month)) for year, month in _CALENDAR_MONTH.findall(question))
    return (), tuple(dict.fromkeys((year, month) for year, month in months if year and 1 <= month <= 12))


def _schedule_window_days(question: str, days: tuple[date, ...]) -> set[date]:
    if not days or not _SCHEDULE_EVALUATION.search(question):
        return set()
    window = set()
    for day in days:
        ordinal = day.toordinal()
        start = max(date.min.toordinal(), ordinal - 7)
        end = min(date.max.toordinal(), ordinal + 2)
        window.update(date.fromordinal(i) for i in range(start, end + 1))
    return window.difference(days)


def _recency_bonus(dates, as_of):
    latest = max((day for day in dates if day <= as_of), default=None)
    if latest:
        age = (as_of - latest).days
        for threshold, bonus in ((7, 0.10), (21, 0.06), (45, 0.03)):
            if age <= threshold:
                return bonus
    return 0.0


def _record_dates(row, source_days):
    time, target = row.content.time, row.content.target_time
    dates = {time.observed_on, time.valid_from, time.valid_to}
    if time.observed_at:
        dates.add(time.observed_at.date())
    if target:
        dates.update((target.earliest, target.latest))
    dates.update(source_days[sid] for sid in row.supporting_source_ids if sid in source_days)
    dates.discard(None)
    return dates


def _question_bonuses(candidates, question, reference_at, sources, subject_aliases):
    excluded_subjects = {"我", *subject_aliases}
    entity_sets = []
    frequency = Counter()
    for item in candidates:
        content = item.view.content
        entities = {content.object, *(value for _, value in content.context)}
        if content.subject not in excluded_subjects:
            entities.add(content.subject)
        mentioned = {name for name in entities if len(name) >= 2 and name in question}
        entity_sets.append(mentioned)
        frequency.update(mentioned)
    rare_limit = max(10, int(len(candidates) * 0.05))
    days, months = _question_target_dates(question, reference_at, extended=bool(sources)) if reference_at else ((), ())
    target_days = set(days)
    neighbor_ordinals = {day.toordinal() + delta for day in days for delta in (-1, 1)}
    schedule_window = _schedule_window_days(question, days) if sources else set()
    as_of = (reference_at.date() if reference_at and sources and not days and not months
             and _CURRENT_STATE.search(question) else None)
    source_days = {s.source_id: s.message_at.date() for s in sources} if days or months or as_of else {}
    source_phrases = _rare_source_phrases(question, sources) if sources else {}
    for item, entities in zip(candidates, entity_sets):
        hits = {name for name in entities if frequency[name] <= rare_limit}
        if source_phrases:
            hits = {s.lower() if s.isascii() else s for s in hits}
            for sid in _source_channel_ids(item.view):
                hits.update(source_phrases.get(sid, ()))
        item.bonus = min(0.16, 0.08 * len(hits))
        if as_of:
            item.bonus += _recency_bonus(_record_dates(item.view, source_days), as_of)
        elif days or months:
            dates = _record_dates(item.view, source_days)
            if target_days.intersection(dates):
                item.bonus += 0.22
            elif schedule_window.intersection(dates):
                item.bonus += 0.12
            elif any(day.toordinal() in neighbor_ordinals for day in dates):
                item.bonus += 0.10
            elif any((day.year, day.month) in months for day in dates):
                item.bonus += 0.08


def _round_robin(ranked, subrankings, limit):
    # The global stream covers the entire pool even after bounded shortlists run out.
    streams = [iter(order) for order in (*subrankings, ranked)]
    selected = {}
    while len(selected) < limit:
        before = len(selected)
        for stream in streams:
            for item in stream:
                version_id = item.view.current_version_id
                if version_id not in selected:
                    selected[version_id] = item
                    break
            if len(selected) == limit:
                break
        if len(selected) == before:
            break
    return sorted(selected.values(), key=_Candidate.order)


def _select_diverse(candidates: list[_Candidate], limit: int, *, max_per_source: int = 2) -> list[_Candidate]:
    """Give distinct primary sources room before filling unused slots by rank."""
    chosen, overflow = [], []
    counts = Counter()
    for item in candidates:
        if len(chosen) == limit:
            break
        sources = item.view.supporting_source_ids
        if sources:
            primary = sources[0]
            if counts[primary] >= max_per_source:
                overflow.append(item)
                continue
            counts[primary] += 1
        chosen.append(item)
    chosen.extend(overflow[:limit - len(chosen)])
    return sorted(chosen, key=_Candidate.order)


def _lexical(need, content, *, subject_aliases=()):
    subject = content.subject
    if ((need.subject == "我" and subject in subject_aliases)
            or (subject == "我" and need.subject in subject_aliases)):
        subject = need.subject
    pairs = [(a, b) for a, b in ((need.subject, subject), (need.relation, content.relation),
                                   (need.object, content.object)) if a is not None]
    score = sum(1.0 if a == b else SequenceMatcher(None, a, b).ratio() for a, b in pairs)
    if need.context:
        score += matches_context(need.context, content.context)
    return score / max(1, len(pairs) + bool(need.context))


def embedding_text(content):
    fields = [content.subject, content.relation, content.object, content.object_type,
              *(f"{name}={value}" for name, value in sorted(content.context))]
    return " | ".join(field for field in fields if field)


def _target_priority(proposal, row, alias_names):
    if proposal.target_version_id and proposal.target_version_id == row.current_version_id:
        return 4
    if (proposal.target_memory_id == row.memory_id
            or proposal.target_version_id and proposal.target_version_id in row.version_ids):
        return 3
    if row.content.relation == PROJECT_ALIAS and {row.content.subject, row.content.object} & alias_names:
        return 2
    return int(proposal.content == row.content)


def _bounded_write(proposal, ranked, limit):
    """Keep cross-name candidates with declaration context and expose literal collisions to M."""
    names = defaultdict(set)
    literal = set()
    incoming = proposal.content
    for item in ranked:
        row, content = item.view, item.view.content
        if content.relation == PROJECT_ALIAS:
            names[frozenset((content.subject, content.object))].add(row.current_version_id)
        elif ((incoming.subject, incoming.relation, incoming.object) == (content.subject, content.relation, content.object)
              and matches_context(incoming.context, content.context) and matches_context(content.context, incoming.context)):
            literal.add(row.current_version_id)
    # Splitting competing literal matches could make a duplicate appear unique.
    # This is a retrieval group, including claims with distinct times/conditions;
    # M still decides whether any of them really represent the same identity.
    if proposal.explicit_intent not in (None, "add") or len(literal) < 2:
        literal.clear()
    if len(literal) > limit:
        return []
    selected = set(literal)
    project = dict(incoming.context).get("project")
    for item in ranked:
        row, content = item.view, item.view.content
        group = {row.current_version_id}
        if content.relation != PROJECT_ALIAS:
            for left, right in ((incoming.subject, content.subject), (project, dict(content.context).get("project"))):
                if left and right and left != right:
                    group.update(names.get(frozenset((left, right)), ()))
        if len(selected | group) <= limit:
            selected.update(group)
        if len(selected) == limit:
            break
    return [item for item in ranked if item.view.current_version_id in selected]


class MemoryRetriever:
    def __init__(self, *, candidate_limit: int = 50, write_limit: int = 50, embedding=None,
                 shortlist_width: int | None = None, write_compare_limit: int | None = None,
                 list_candidate_limit: int = 200, vector_cache_size: int = 8192):
        if type(candidate_limit) is not int or candidate_limit < 1:
            raise ValueError("candidate_limit_must_be_positive")
        if type(write_limit) is not int or write_limit < 1:
            raise ValueError("write_limit_must_be_positive")
        if shortlist_width is not None and (type(shortlist_width) is not int or shortlist_width < 1):
            raise ValueError("shortlist_width_must_be_positive")
        if write_compare_limit is not None and (type(write_compare_limit) is not int or write_compare_limit < 1):
            raise ValueError("write_compare_limit_must_be_positive")
        if type(list_candidate_limit) is not int or list_candidate_limit < 1:
            raise ValueError("list_candidate_limit_must_be_positive")
        if type(vector_cache_size) is not int or vector_cache_size < 1:
            raise ValueError("vector_cache_size_must_be_positive")
        self.candidate_limit = candidate_limit
        self.write_limit = write_limit
        self.shortlist_width = shortlist_width
        self.write_compare_limit = write_compare_limit
        self.list_candidate_limit = list_candidate_limit
        self.vector_cache_size = vector_cache_size
        self.embedding = embedding
        self._vectors = OrderedDict()
        self._vector_lock = Lock()

    def find_for_write(self, proposal, records: tuple[MemoryView, ...], *, subject_aliases=()) -> CandidateSet:
        """Rank visible write references; only M decides whether they identify a target."""
        content = proposal.content
        limit = self.write_limit
        if (self.write_compare_limit is not None and proposal.explicit_intent in (None, "add")
                and content.relation != PROJECT_ALIAS):
            limit = min(limit, self.write_compare_limit)
        project = dict(content.context).get("project")
        names = {content.subject}
        if project:
            names.add(project)
        if content.relation == PROJECT_ALIAS:
            names.add(content.object)
        related = set(names)
        for row in records:
            if row.content.relation == PROJECT_ALIAS:
                pair = {row.content.subject, row.content.object}
                if pair & names:
                    related.update(pair)
        candidates = []
        reason = "write_open_recall"
        for row in records:
            priority = _target_priority(proposal, row, names)
            if len(records) > self.write_limit:
                if content.relation == PROJECT_ALIAS:
                    reason = "write_declaration_scope"
                    if row.content.relation != PROJECT_ALIAS and priority < 3:
                        continue
                elif project:
                    # Unscoped rows and declared names (including conflicting
                    # declarations) stay available to M. R does not resolve them.
                    reason = "write_project_scope"
                    other = dict(row.content.context).get("project")
                    if other and other not in related and priority < 2:
                        continue
            candidates.append(_Candidate(row, priority, _lexical(content, row.content, subject_aliases=subject_aliases)))
        if content.object not in ("我", content.subject):
            shared = [item for item in candidates if content.object in
                      (item.view.content.subject, item.view.content.object)]
            if len(shared) <= max(10, int(len(candidates) * 0.30)):
                for item in shared:
                    item.score += 0.25 * (1.0 - item.score)
        return self._rank(content, candidates, len(records), limit=limit, reason=reason, proposal=proposal)

    def recall(self, need: QueryNeed, records: tuple[MemoryView, ...], *, subject_aliases=(),
               question: str | None = None, reference_at: datetime | None = None,
               sources: tuple[SourceMessage, ...] = ()) -> CandidateSet:
        """Rank visible candidates within the query's context and binding budget."""
        candidates = [_Candidate(row, 0, _lexical(need, row.content, subject_aliases=subject_aliases)) for row in records
                      if not need.context or matches_context(need.context, row.content.context)]
        reason = "context_scoped_recall" if need.context else "open_candidate_recall"
        limit = self.list_candidate_limit if need.wants_list else self.candidate_limit
        question = question.strip() if question else ""
        subqueries, queries = (), ()
        if question and candidates:
            _question_bonuses(candidates, question, reference_at, sources, subject_aliases)
            if self.embedding is not None:
                items = (_sanitize_embed_text(text) for text in _numbered_subqueries(question))
                subqueries = tuple(dict.fromkeys(text for text in items if text))
                structured = embedding_text(need)
                views = (*subqueries, structured) if subqueries else (structured, _sanitize_embed_text(question))
                queries = tuple(dict.fromkeys(text for text in views if text))
        return self._rank(need, candidates, len(records), limit=limit, reason=reason,
                          queries=queries, balance_views=len(subqueries), sources=sources if question else ())

    def _rank(self, need, candidates, visible_count, *, limit, reason, proposal=None, queries=(),
              balance_views=0, sources=()):
        candidates.sort(key=_Candidate.order)
        subrankings = ()
        if self.embedding is not None and candidates:
            subrankings = self._rerank(need, candidates, queries, balance_views if len(candidates) > limit else 0,
                                       sources)
            candidates.sort(key=_Candidate.order)
            reason += "_hybrid_full" if self.shortlist_width is None else "_hybrid_shortlist"
        if len(candidates) <= limit:
            selected = candidates
        elif proposal is not None:
            selected = _bounded_write(proposal, candidates, limit)
        elif subrankings:
            selected = _round_robin(candidates, subrankings, limit)
        elif sources:
            selected = _select_diverse(candidates, limit)
        else:
            selected = candidates[:limit]
        truncated = len(selected) < len(candidates)
        return CandidateSet(
            candidates=tuple(item.view for item in selected),
            scores=tuple((item.view.memory_id, 2.0 * item.priority + item.score + item.bonus) for item in selected),
            coverage=Coverage(visible_count=visible_count, matched_count=None if truncated else len(candidates),
                              returned_count=len(selected), truncated=truncated,
                              enumeration_complete=not truncated, reason=reason),
        )

    def _query_similarities(self, queries, shortlist, sources):
        texts = [embedding_text(item.view.content) for item in shortlist]
        if not sources:
            return self._cosines(queries, texts)
        source_map = {s.source_id: s for s in sources}
        by_record = [_source_channel_ids(item.view) for item in shortlist]
        source_columns = {}
        for sid in dict.fromkeys(sid for ids in by_record for sid in ids):
            if sid in source_map and (text := _source_embedding_text(source_map[sid])):
                source_columns[sid] = len(texts)
                texts.append(text)

        scores = self._cosines(queries, texts)
        if not source_columns:
            return scores
        # Column i always belongs to the triple. Its own visible sources are the
        # only other columns allowed to contribute to this record for each view.
        columns = [(i, *(source_columns[sid] for sid in ids if sid in source_columns))
                   for i, ids in enumerate(by_record)]
        return [tuple(max(view_scores[j] for j in group) for group in columns) for view_scores in scores]

    def _rerank(self, need, candidates, queries, balance_views, sources):
        # The shortlist is independent of cache contents and of other sessions.
        width = self.shortlist_width or len(candidates)
        shortlist = candidates[:width]
        if queries:
            similarities = self._query_similarities(queries, shortlist, sources)
        else:
            similarities = (self.embedding_similarities(need, (item.view.content for item in shortlist)),)
        # Keep bonuses separate from the lexical component, which is scaled for fusion.
        for item in candidates:
            item.score *= 0.20
        rankings = []
        for cosine_scores in similarities[:balance_views]:
            ranked = sorted(range(len(shortlist)), key=lambda index: (
                -(shortlist[index].score + 0.40 * (1.0 + cosine_scores[index]) + shortlist[index].bonus),
                shortlist[index].view.memory_id, shortlist[index].view.current_version_id,
            ))
            rankings.append([shortlist[index] for index in ranked])
        for item, cosines in zip(shortlist, zip(*similarities)):
            item.score += 0.40 * (1.0 + max(cosines))
        return rankings

    def _embed_missing_locked(self, requested):
        missing = [text for text in requested if text not in self._vectors]
        updates = {}
        dimensions = len(next(iter(self._vectors.values()))) if self._vectors else None
        batch_size = min(32, getattr(self.embedding, "max_batch_size", 32))
        for start in range(0, len(missing), batch_size):
            batch = missing[start:start + batch_size]
            vectors = self.embedding.embed(batch)
            if len(vectors) != len(batch):
                raise ValueError("embedding_response_count")
            dimensions = dimensions or len(vectors[0])
            for text, vector in zip(batch, vectors):
                if not vector or not all(isfinite(value) for value in vector):
                    raise ValueError("embedding_invalid_vector")
                if len(vector) != dimensions:
                    raise ValueError("embedding_dimension_mismatch")
                norm = hypot(*vector) or 1.0
                if not isfinite(norm):
                    raise ValueError("embedding_invalid_vector")
                updates[text] = tuple(value / norm for value in vector)
        self._vectors.update(updates)
        for text in requested:
            self._vectors.move_to_end(text)

    def warm_embeddings(self, contents) -> None:
        if self.embedding is None:
            return
        texts = dict.fromkeys(embedding_text(content) for content in contents)
        with self._vector_lock:
            self._embed_missing_locked(texts)
            while len(self._vectors) > self.vector_cache_size:
                self._vectors.popitem(last=False)

    def embedding_similarities(self, need, contents) -> tuple[float, ...]:
        """Cosine scores in input order, sharing the validated vector cache used for recall."""
        texts = tuple(embedding_text(content) for content in contents)
        if not texts:
            return ()
        return self._cosines((embedding_text(need),), texts)[0]

    def _cosines(self, queries, texts):
        requested = dict.fromkeys((*queries, *texts))
        with self._vector_lock:
            self._embed_missing_locked(requested)
            candidates = tuple(self._vectors[text] for text in texts)
            scores = []
            for query in queries:
                query_vector = self._vectors[query]
                scores.append(tuple(_dot_product(query_vector, vector) for vector in candidates))
            # All query views must finish scoring before any vector can be evicted.
            while len(self._vectors) > self.vector_cache_size:
                self._vectors.popitem(last=False)
            return scores

    @staticmethod
    def _matches(need: QueryNeed, records: tuple[MemoryView, ...]):
        matches, unresolved = [], 0
        for item in records:
            content = item.content
            if any(expected is not None and expected != actual for expected, actual in (
                (need.relation, content.relation), (need.subject, content.subject),
                (need.object, content.object),
            )):
                continue
            if not matches_context(need.context, content.context):
                continue
            if need.object_type and content.object_type != need.object_type:
                unresolved += int(content.object_type is None)
                continue
            matches.append(item)
        return tuple(matches), unresolved

    def find_for_query(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        """Bounded exact-field lookup for structured clients and diagnostic comparisons."""
        matches, unresolved = self._matches(need, records)
        return self._result(matches, len(records), limit=self.candidate_limit,
                            unresolved=unresolved, reason="bounded_query_scope")

    def read_full_scope(self, need: QueryNeed, records: tuple[MemoryView, ...]) -> CandidateSet:
        """Enumerate explicit field matches in an already visible view, without model binding."""
        matches, unresolved = self._matches(need, records)
        return self._result(matches, len(records), limit=None, unresolved=unresolved, reason="full_scope")

    @staticmethod
    def _result(records, visible_count, *, limit, reason, unresolved=0):
        ordered = tuple(sorted(records, key=lambda item: (
            item.content.relation, item.content.object, item.memory_id, item.current_version_id,
        )))
        selected = ordered if limit is None else ordered[:limit]
        truncated = len(selected) < len(ordered)
        return CandidateSet(
            candidates=selected, scores=tuple((item.memory_id, 1.0) for item in selected),
            coverage=Coverage(visible_count=visible_count, matched_count=len(ordered),
                              returned_count=len(selected), truncated=truncated,
                              unresolved_type_count=unresolved,
                              enumeration_complete=not truncated and unresolved == 0, reason=reason),
        )
