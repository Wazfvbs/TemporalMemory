"""Select whole evidence groups, and freeze the resulting pages before answering."""

from uuid import uuid4
from collections import defaultdict

from temporal_memory_next.semantic.answer_size import answer_input_token_bound
from temporal_memory_next.semantic.tasks import declares_keyword

from .answer import answer_context, answer_options
from .contracts import EvidenceBudget, EvidencePage
from .evidence import _source_usage


def _version_ids(rows):
    return {row.current_version_id for row in rows}


def _groups(evidence):
    """A path or conflicting state needs all of its versions on the same page."""
    taken = set()
    available = _version_ids((*evidence.records, *evidence.witnesses))
    if evidence.status == "needs_clarification":
        yield available
        return
    for path in evidence.path_qualifications:
        ids = set(path.version_ids)
        if path.status in {"supported", "unknown"} and ids <= available:
            yield ids
            taken.update(ids)
    identity = {q.version_id for q in evidence.qualifications if q.reason == "project_alias_support"}
    for row in (*evidence.records, *evidence.witnesses):
        vid = row.current_version_id
        if vid in taken or vid in identity:
            continue
        yield {vid}


def _complete_group(seed, dependencies):
    required = set(seed)
    pending = list(seed)
    while pending:
        additional = dependencies.get(pending.pop(), set()) - required
        required.update(additional)
        pending.extend(additional)
    return required


def _select(evidence, ids, conflicts):
    records = tuple(r for r in evidence.records if r.current_version_id in ids)
    witnesses = tuple(r for r in evidence.witnesses if r.current_version_id in ids)
    sources, usage = _source_usage(records, witnesses, evidence.provenance_sources)
    paths = tuple(p for p in evidence.paths if set(p.version_ids) <= ids)
    qualifications = tuple(q for q in evidence.qualifications if q.version_id in ids)
    path_rows = tuple(q for q in evidence.path_qualifications if set(q.version_ids) <= ids)
    status = "unknown" if evidence.status == "unknown" else "partial"
    gaps = list(evidence.gaps)
    if evidence.status == "needs_clarification" and ids:
        status = "needs_clarification"
    if conflicts:
        if any(group <= ids for group in conflicts):
            status = "conflicting"
        else:
            gaps = [gap for gap in gaps if gap != "overlapping_state_versions"]
        if any(not group <= ids for group in conflicts):
            gaps.append("conflict_group_not_on_page")
    return evidence.model_copy(update=dict(
        records=records, witnesses=witnesses, qualifications=qualifications, paths=paths,
        path_qualifications=path_rows, provenance_sources=sources, usage=usage, status=status,
        gaps=tuple(dict.fromkeys((*gaps, "answer_budget_partial"))),
        identity_dependencies={key: deps for key, deps in evidence.identity_dependencies.items() if key in ids},
    ))


def budget_pages(question, evidence, budget: EvidenceBudget, *, semantic,
                 subject_aliases=(), pending_clarifications=()):
    protocol = getattr(semantic, "protocol", "next-semantic-v4")
    reserve = getattr(semantic, "reserved_answer_tokens", 4096)
    prompt_version = getattr(semantic, "prompt_version", None)
    with_sources = declares_keyword(semantic.answer, "sources")
    options = answer_options(semantic.answer, subject_aliases=subject_aliases,
                             pending_clarifications=pending_clarifications)

    def measure(page):
        bound = answer_input_token_bound(question, answer_context(page), protocol, prompt_version,
                                         sources=page.provenance_sources if with_sources else (), **options)
        usage = page.usage.model_copy(update={
            "version_count": len(page.records) + len(page.witnesses),
            "input_token_bound": bound, "reserved_output_tokens": reserve,
        })
        return page.model_copy(update={"usage": usage, "budget": budget})

    def fits(page):
        usage = page.usage
        return (usage.version_count <= budget.max_versions
                and usage.provenance_source_count <= budget.max_sources
                and usage.source_char_count <= budget.max_source_chars
                and usage.input_token_bound + reserve <= budget.max_model_tokens)

    full = measure(evidence)
    if fits(full):
        return (full,)

    by_memory = defaultdict(set)
    if evidence.status == "conflicting":
        for record in evidence.records:
            by_memory[record.memory_id].add(record.current_version_id)
    conflicts = tuple(ids for ids in by_memory.values() if len(ids) > 1)
    dependencies = {version: set(witnesses) for version, witnesses in evidence.identity_dependencies.items()}
    for ids in conflicts:
        for version in ids:
            dependencies.setdefault(version, set()).update(ids)

    batches, omitted, selected = [], set(), set()
    current = None
    considered = set()
    for seed in _groups(evidence):
        group = frozenset(_complete_group(seed, dependencies))
        if group in considered:
            continue
        considered.add(group)
        attempt = measure(_select(evidence, selected | group, conflicts))
        if fits(attempt):
            selected.update(group)
            current = attempt
            continue
        single = measure(_select(evidence, group, conflicts))
        if not fits(single):
            omitted.update(group)
            continue
        if current is not None:
            batches.append(current)
        selected, current = set(group), single
    if current is not None:
        batches.append(current)
    if not batches:
        batches.append(measure(_select(evidence, set(), conflicts)))
    presented = {r.current_version_id for p in batches for r in (*p.records, *p.witnesses)}
    frozen_id = uuid4().hex
    result = []
    for number, page in enumerate(batches, 1):
        meta = EvidencePage(snapshot_id=frozen_id, number=number, total_pages=len(batches),
                            eligible_facts=len(evidence.records), omitted_versions=tuple(sorted(omitted - presented)),
                            next_cursor=f"{frozen_id}-{number + 1}" if number < len(batches) else None)
        if not fits(page):
            page = measure(page.model_copy(update={"gaps": (*page.gaps, "answer_model_token_limit")}))
        result.append(page.model_copy(update={"page": meta}))
    return tuple(result)
