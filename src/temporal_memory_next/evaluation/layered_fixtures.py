"""Human-authored, text-keyed semantic inputs for domain-layer replay only."""

import json
from pathlib import Path

from temporal_memory_next.memory.models import ComparisonResult, MemoryContent, MemoryProposal, SourceQuote
from temporal_memory_next.retrieval.contracts import BoundPath, QueryBinding, QueryNeed
from temporal_memory_next.semantic.contracts import AnswerDraft, MemoryProposalBatch


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def _index(rows, key):
    index = {}
    for row in rows:
        if row[key] in index and row != index[row[key]]:
            raise ValueError(f"conflicting_fixture:{key}:{row[key]}")
        index[row[key]] = row
    return index


def _matches(view, selector):
    c = view.content
    for field, value in selector.items():
        if field == "context":
            if any(dict(c.context).get(k) != v for k, v in value):
                return False
        elif field == "object_contains":
            if value not in c.object:
                return False
        elif field == "observed_on":
            if str(c.time.observed_on) != value:
                return False
        elif getattr(c, field) != value:
            return False
    return True


class LayeredSemanticFixture:
    """No session, question ID, expected answer, or stored version is a lookup key."""

    def __init__(self, proposals, intents):
        self.proposals = _index(proposals, "text")
        self.intents = _index(intents, "question")
        self._comparisons = {}

    @classmethod
    def from_directory(cls, path):
        path = Path(path)
        return cls(read_jsonl(path / "proposals.jsonl"), read_jsonl(path / "intents.jsonl"))

    def extract(self, source):
        row = self.proposals.get(source.text)
        if row is None:
            raise LookupError(f"fixture_missing:extract:{source.text}")
        proposals = []
        for index, spec in enumerate(row["proposals"]):
            quote = spec.get("quote", source.text)
            start = source.text.index(quote)
            pid = f"{source.source_id}:p{index}"
            content = MemoryContent.model_validate_json(json.dumps(spec["content"]))
            self._comparisons[pid] = spec
            proposals.append(MemoryProposal(
                proposal_id=pid, session_id=source.session_id, source_id=source.source_id,
                content=content, explicit_intent=spec.get("intent"), raw_text=source.text,
                evidence=SourceQuote(source_id=source.source_id, start=start, end=start + len(quote), text=quote),
            ))
        return MemoryProposalBatch(proposals=tuple(proposals), warnings=tuple(row.get("warnings", ())))

    def compare(self, proposal, candidates):
        spec = self._comparisons[proposal.proposal_id]
        selector = spec.get("compare_to")
        relation = spec.get("comparison", "contradictory" if selector else "new")
        if selector is None:
            return ComparisonResult(relation=relation, reason="fixture_semantic_comparison")
        matches = [r for r in candidates if r.content.subject == proposal.content.subject
                   and r.content.relation == proposal.content.relation and _matches(r, selector)]
        if len(matches) != 1:
            return ComparisonResult(relation="uncertain", reason="fixture_target_not_uniquely_bound")
        return ComparisonResult(relation=relation, target_memory_id=matches[0].memory_id,
                                target_version_id=matches[0].current_version_id,
                                reason="fixture_visible_target")

    def _question(self, question):
        row = self.intents.get(question)
        if row is None:
            raise LookupError(f"fixture_missing:interpret:{question}")
        return row

    def interpret(self, question, *, reference_at):
        return QueryNeed.model_validate_json(json.dumps(self._question(question)["need"]))

    def bind(self, question, need, candidates):
        row = self._question(question)
        steps = row.get("steps", ())
        if len(steps) > 2:
            return QueryBinding(gaps=("path_request_exceeds_two_hops",))
        if not steps:
            ids = tuple(r.current_version_id for r in candidates if
                        any(_matches(r, selector) for selector in row["direct"]))
            return QueryBinding(direct_version_ids=ids)
        paths = [(r,) for r in candidates if _matches(r, steps[0])]
        for selector in steps[1:]:
            paths = [(*path, r) for path in paths for r in candidates
                     if path[-1].content.object == r.content.subject and _matches(r, selector)]
        return QueryBinding(paths=tuple(
            BoundPath(start=path[0].content.subject, target=path[-1].content.object,
                      version_ids=tuple(r.current_version_id for r in path)) for path in paths))

    def answer(self, question, context):
        # Render only the evidence supplied by A; this fixture has no natural-language quality score.
        lines = [f"证据状态 {context.status}。"]
        for row in context.facts:
            c = row.content
            condition = c.condition if isinstance(c.condition, str) else getattr(c.condition, "basis", None)
            fields = [c.subject, c.relation, c.object, c.modality, c.polarity, *[v for _, v in c.context]]
            if condition:
                fields.append(condition)
            lines.append(" / ".join(fields))
        if context.gaps:
            lines.append("证据缺口 " + "、".join(context.gaps))
        ids = tuple(r.current_version_id for r in (*context.facts, *context.witnesses))
        return AnswerDraft(text="\n".join(lines), version_citations=ids)
