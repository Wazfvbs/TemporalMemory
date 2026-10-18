"""V3 evaluation only: raw observations stay immutable; uncertainty is explicit."""

from __future__ import annotations

from collections import Counter
from datetime import date, datetime
import re

from pydantic import model_validator

from temporal_memory.contracts.models import StrictRecord
from temporal_memory.evaluation.scoring import answer_matches, fraction


VERSION = "phase5-reliable-evaluation-v3"


class Condition(StrictRecord):
    kind: str
    text: str | None = None

    @model_validator(mode="after")
    def check(self):
        if self.kind not in {"known", "unconditional", "unknown"}:
            raise ValueError("unrecognized condition kind")
        if (self.kind == "known") != bool(self.text and self.text.strip()):
            raise ValueError("only a known condition has nonempty text")
        return self


def condition_of(raw):
    """Legacy null cannot distinguish unconditional from unobserved condition."""
    if "condition_spec" in raw:
        return Condition.model_validate(raw["condition_spec"])
    value = raw.get("condition")
    return Condition(kind="known", text=value) if value else Condition(kind="unknown")


def compare_conditions(left, right):
    left, right = Condition.model_validate(left), Condition.model_validate(right)
    if "unknown" in {left.kind, right.kind}:
        return None
    return left == right


def conjunct(verdicts):
    values = list(verdicts)
    return False if False in values else None if None in values else True


def asserted_family(raw):
    """Subtype projection is diagnostic; it never edits a MemoryFact."""
    modality = raw.get("modality")
    if modality in {"current_plan", "future_plan", "plan"}:
        return "plan"
    if modality == "cancelled_plan":
        return "cancelled_plan"
    if modality in {"speculation", "hypothesis"}:
        return "speculation"
    if raw.get("uncertain"):
        return "unknown"  # combined pipeline uncertainty is not a speculation label
    if modality in {"current_fact", "historical_fact", "preference"}:
        return "fact"
    return "unknown"


def typed_object(predicate, value):
    # A year is an object value. It is never converted into January 1.
    if predicate == "certificate_award_year" and not isinstance(value, bool):
        match = re.fullmatch(r"([0-9]{4})(?:年)?", str(value))
        if match:
            return int(match[1])
    return value


def extraction_verdict(reference, raw, *, source_event_id, recorded_at, uncertain=False):
    family = asserted_family(dict(raw, uncertain=uncertain))
    expected_family = reference["assertion_family"]
    raw_mode = raw.get("modality")
    modes = reference.get("raw_modalities")
    values = {
        "identity": all(raw.get(k) == reference[k] for k in ("subject", "predicate")),
        "object_literal": raw.get("object") == reference["object"],
        "object_typed": typed_object(reference["predicate"], raw.get("object")) == typed_object(reference["predicate"], reference["object"]),
        "modality": None if family == "unknown" else family == expected_family,
        "raw_modality": raw_mode in modes if modes else None,
        "condition": compare_conditions(reference["condition_spec"], condition_of(raw).model_dump()),
        "source": source_event_id == reference["event_id"],
        "record_time": datetime.fromisoformat(raw["recorded_at"]) == datetime.fromisoformat(recorded_at),
    }
    # Event time (facts), target time (plans), and record time are separate axes.
    if reference["predicate"] == "certificate_award_year":
        mark = {"kind": "year", "value": typed_object(raw["predicate"], raw.get("object"))}
        event = mark if family == "fact" else {"kind": "unknown", "value": None}
        target = mark if family == "plan" else {"kind": "unknown", "value": None}
    else:
        mark = {"kind": "date", "value": raw["valid_from"]} if raw.get("valid_from") else {"kind": "unknown", "value": None}
        event = mark if family == "fact" else {"kind": "unknown", "value": None}
        target = mark if family == "plan" else {"kind": "unknown", "value": None}
    if reference["predicate"] == "project_official_deadline":
        try:
            target = {"kind": "date", "value": date.fromisoformat(str(raw["object"])).isoformat()}
        except ValueError:
            target = {"kind": "unknown", "value": None}
    values["event_time"] = None if family == "unknown" else event == reference["event_time"]
    values["target_time"] = None if family == "unknown" else target == reference["target_time"]
    values["valid_bounds"] = (raw.get("valid_from"), raw.get("valid_to")) == (reference["valid_from"], reference["valid_to"])
    required = [values[k] for k in ("identity", "object_typed", "modality", "condition", "source", "record_time", "event_time", "target_time", "valid_bounds")]
    return {"fields": values, "semantic_verified": conjunct(required),
            "strict_verified": conjunct(required + [values["object_literal"], values["raw_modality"]]), "observed_family": family,
            "comparison_object": typed_object(reference["predicate"], raw.get("object")),
            "raw_object": raw.get("object"), "raw_modality": raw_mode,
            "condition_observation": condition_of(raw).model_dump(),
            "raw_subtype_ambiguous": modes is None}


def state_verdict(reference, raw, *, source_ids, visible_source_ids, known_at, written_at):
    if raw is None:
        return {"verified": False, "fields": {"materialized": False}}
    at = datetime.fromisoformat(known_at)
    fields = {k: raw.get(k) == reference[k] for k in ("subject", "predicate", "object", "modality")}
    fields.update(condition=compare_conditions(reference["condition_spec"], condition_of(raw).model_dump()),
                  valid_from=raw.get("valid_from") == reference["expected_valid_from"],
                  valid_to=raw.get("valid_to") == reference["expected_valid_to"],
                  status=raw.get("status") == reference["expected_status"],
                  sources=set(reference["required_source_event_ids"]) <= set(source_ids),
                  source_visibility=set(source_ids) <= set(visible_source_ids),
                  known_time=datetime.fromisoformat(written_at) <= at and datetime.fromisoformat(raw["recorded_at"]) <= at)
    return {"verified": conjunct(fields.values()), "fields": fields,
            "note": "Unknown condition never verifies equality; unknown time bounds do not prove continuing validity."}


def evidence_verdict(reference, citation_ids, visible_ids, *, execution_status="ok"):
    citations, visible = set(citation_ids), set(visible_ids)
    groups = [set(group["event_ids"]) for group in reference["sufficient_groups"]]
    if not groups or any(not group or not group <= visible for group in groups):
        raise ValueError("support group is empty or contains non-visible evidence")
    relevant = set(reference["relevant_event_ids"])
    if not relevant <= visible or not set().union(*groups) <= relevant:
        raise ValueError("invalid relevant evidence scope")
    future = sorted(citations - visible)
    unrelated = sorted((citations & visible) - relevant)
    completed = execution_status == "ok"
    precision = len(citations & relevant) / len(citations) if citations and completed and not future else 0.0
    recall = max(len(citations & group) / len(group) for group in groups) if completed and not future else 0.0
    sufficient = completed and not future and any(group <= citations for group in groups)
    valid = bool(sufficient and not unrelated)
    return {"precision": precision, "group_recall": recall,
            "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
            "jointly_sufficient": sufficient, "accepted": valid, "future_or_foreign_ids": future,
            "unrelated_ids": unrelated, "status": "protocol_error" if future else "unrelated_evidence" if unrelated else "sufficient" if valid else "insufficient"}


def score_query_v3(case, expected, evidence_reference, prediction):
    visible = {e.event_id for e in case.query.available_evidence}
    status = prediction.status if prediction else "missing"
    proof = evidence_verdict(evidence_reference, prediction.evidence_event_ids if prediction else (), visible, execution_status=status)
    if proof["future_or_foreign_ids"]:
        status = "protocol_error"
    correct = bool(prediction and status == "ok" and answer_matches(expected, prediction))
    return {"query_id": case.query_id, "status": status, "answer_correct": correct,
            "supported_answer_correct": correct and proof["accepted"], "evidence": proof,
            "gold_unknown": expected["answer_kind"] == "UNKNOWN",
            "refused": bool(prediction and status == "ok" and prediction.answer_kind == "UNKNOWN"),
            "answer_kind": prediction.answer_kind if prediction else None}


def query_summary(rows):
    total = len(rows)
    return {"answer_accuracy": fraction(sum(r["answer_correct"] for r in rows), total),
            "supported_answer_accuracy_diagnostic": fraction(sum(r["supported_answer_correct"] for r in rows), total),
            "mean_evidence_precision_diagnostic": sum(r["evidence"]["precision"] for r in rows) / total if total else None,
            "mean_group_recall_diagnostic": sum(r["evidence"]["group_recall"] for r in rows) / total if total else None,
            "mean_evidence_f1_diagnostic": sum(r["evidence"]["f1"] for r in rows) / total if total else None,
            "correct_refusal_rate": fraction(sum(r["gold_unknown"] and r["refused"] for r in rows), sum(r["gold_unknown"] for r in rows)),
            "wrong_refusal_rate": fraction(sum(not r["gold_unknown"] and r["refused"] for r in rows), sum(not r["gold_unknown"] for r in rows)),
            "answer_coverage": fraction(sum(r["status"] == "ok" and not r["refused"] for r in rows), total),
            "execution_status": dict(Counter(r["status"] for r in rows)),
            "future_citation_queries": sum(bool(r["evidence"]["future_or_foreign_ids"]) for r in rows),
            "unrelated_citation_queries": sum(bool(r["evidence"]["unrelated_ids"]) for r in rows)}


def action_metrics(expected, predicted):
    from temporal_memory.contracts import UpdateAction
    if len(expected) != len(predicted):
        raise ValueError("one prediction (or explicit MISSING) is required for every frozen unit")
    labels = {a.value for a in UpdateAction}
    if not set(expected) <= labels or not set(predicted) <= labels | {"MISSING"}:
        raise ValueError("unrecognized native action; no label remapping is permitted")
    confusion = Counter(zip(expected, predicted))
    scores = {}
    for action in UpdateAction:
        label = action.value
        tp = confusion[label, label]
        gold = sum(n for (g, _), n in confusion.items() if g == label)
        got = sum(n for (_, p), n in confusion.items() if p == label)
        scores[label] = {"support": gold, "predicted": got, "f1": 2 * tp / (gold + got) if gold + got else 0.0}
    return {"controlled_fixture_macro_f1": sum(x["f1"] for x in scores.values()) / 6,
            "accuracy": fraction(sum(g == p for g, p in zip(expected, predicted)), len(expected)),
            "per_class": scores, "unit": "one frozen candidate and its complete policy input"}
