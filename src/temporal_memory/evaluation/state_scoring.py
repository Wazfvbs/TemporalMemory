"""Independent, explicitly scoped dev action/state checks, never runner inputs."""

from collections import Counter
from datetime import datetime

from temporal_memory.contracts import UpdateAction
from temporal_memory.evaluation.scoring import fraction
from temporal_memory.temporal import resolve_date_expression


def audit_retrieval(query_trace, case, store, *, fact_budget, context_chars):
    """Recheck retrieved facts against persisted revisions and visible sources.

    Path connectivity/date assessment is recomputed from original records; the
    scorer does not trust the runner's connected/temporal_state fields.
    """
    import json
    from temporal_memory.contracts import MemoryFact
    query, visible = case.model_input()
    selected = query_trace["selected"]
    size = len(json.dumps(selected, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
    if len(selected) > fact_budget or size > context_chars:
        raise ValueError("retrieval exceeds frozen evidence budget")
    facts = {}
    for record in selected:
        fact = MemoryFact.model_validate_json(json.dumps(record["fact"]))
        if fact.fact_id in facts or not set(record["event_ids"]) <= visible.keys() or fact.source_episode_id not in record["event_ids"]:
            raise ValueError("duplicate fact or invisible provenance")
        revisions = [r for r in store.history(fact.fact_id) if r.written_at <= query.known_as_of]
        if not revisions or revisions[-1].fact != fact or revisions[-1].revision != record["revision"]:
            raise ValueError("retrieved fact is not the actual persisted known-time revision")
        facts[fact.fact_id] = fact
    assessments = []
    for path in query_trace["paths"]:
        if len(path["fact_ids"]) != 2 or len(set(path["fact_ids"])) != 2 or not set(path["fact_ids"]) <= facts.keys():
            raise ValueError("path must contain two distinct budgeted facts")
        left, right = [facts[fid] for fid in path["fact_ids"]]
        spec = query_trace["spec"]
        if ((left.subject, left.predicate, left.object) != ("user", "participates_in", spec["intermediate"])
                or (right.subject, right.predicate) != (left.object, spec["predicate"])
                or path["directions"] != ["forward", "forward"]):
            raise ValueError("disconnected or altered-direction path")
        edges = (left, right)
        starts = [f.valid_from for f in edges if f.valid_from]
        ends = [f.valid_to for f in edges if f.valid_to]
        invalid = bool(starts and ends and max(starts) > min(ends))
        if query.valid_at:
            invalid |= any((f.valid_from and query.valid_at < f.valid_from) or (f.valid_to and query.valid_at > f.valid_to) for f in edges)
        else:
            invalid |= any(f.retired_at is not None for f in edges)
        certainty = all(f.valid_from and f.valid_to and f.condition is None for f in edges)
        assessments.append({"connected": True, "temporal_state": "invalid" if invalid else "certain" if certainty else "uncertain"})
    return assessments


def native_actions(traces, annotations):
    by_event, consumed, details = {}, set(), []
    for trace in traces:
        for write in trace["writes"]:
            if "request" in write:
                by_event.setdefault(write["event_id"], []).append(write)
    confusion = Counter()
    for unit in annotations["units"]:
        signature = dict(unit["signature"])
        matches = []
        for write in by_event.get(unit["event_id"], []):
            candidate = write["request"]["candidate"]
            comparison = {key: candidate[key] for key in ("subject", "predicate", "object", "modality", "condition")}
            expected = {key: signature[key] for key in comparison}
            recorded = datetime.fromisoformat(write["request"]["episode"]["recorded_at"])
            for expression, field in (("start_expression", "valid_from"), ("end_expression", "valid_to")):
                resolved = resolve_date_expression(signature[expression], recorded_at=recorded) if signature[expression] else None
                expected[field] = resolved.earliest.isoformat() if resolved and resolved.earliest == resolved.latest else None
                comparison[field] = candidate[field]
            if comparison == expected:
                matches.append(write)
        match = next((w for w in matches if w["request"]["request_id"] not in consumed), None)
        label = match["outcome"]["event"]["action"] if match else "MISSING"
        confusion[unit["expected_native_action"], label] += 1
        if match:
            consumed.add(match["request"]["request_id"])
        details.append({"unit_id": unit["unit_id"], "expected": unit["expected_native_action"], "predicted": label})
    extras = [write for group in by_event.values() for write in group if write["request"]["request_id"] not in consumed]
    for write in extras:
        confusion["UNANNOTATED", write["outcome"]["event"]["action"]] += 1
    approved = annotations.get("formal_scoring_approved") is True and all(
        u.get("review_status") == "approved" for u in annotations["units"])
    per_class = {}
    for action in UpdateAction:
        true = confusion[action.value, action.value]
        gold = sum(n for (g, _), n in confusion.items() if g == action.value)
        predicted = sum(n for (_, p), n in confusion.items() if p == action.value)
        value = 2 * true / (gold + predicted) if gold + predicted else 0.0
        per_class[action.value] = {"support": gold, "predicted": predicted, "f1": value if approved else None}
    return {"unit": "candidate_fact_exact_normalized_signature", "annotation_status": annotations["review_status"],
        "formal_macro_f1": sum(r["f1"] for r in per_class.values()) / 6 if approved else None,
        "scoring_approved": approved,
        "note": "Until candidate modalities and ADD/COEXIST context are independently reviewed, only signature alignment/confusion is reported; no native action F1 is claimed.",
        "absent_classes_have_zero_f1": True, "annotated_units": len(annotations["units"]),
        "extra_unmatched_candidates": len(extras), "per_class": per_class,
        "confusion": [{"gold": g, "predicted": p, "count": n} for (g, p), n in sorted(confusion.items())], "details": details}


def protected_states(traces, annotations, variant):
    states, maps, earlier = {}, {}, {}
    for trace in traces:
        maps[trace["scenario_id"]] = trace["source_map"]
        for cp in trace["states"]:
            states[cp["checkpoint_id"]] = cp["B0"] if variant == "B0" else cp["versioned"]
    details, retained_links, required_links = [], 0, 0
    for unit in annotations["units"]:
        state = states[unit["checkpoint_id"]]
        mapping = maps[unit["scenario_id"]]
        same = lambda f: all(f[k] == unit[k] for k in ("subject", "predicate", "object"))
        group = [f for f in state["facts"] if same(f)]
        origin = unit["origin_event_id"]
        candidates = [f for f in group if mapping[f["source_episode_id"]] == origin]
        fact = candidates[0] if candidates else None
        original_history = [h for items in state["histories"].values() for h in items if same(h["fact"]) and mapping[h["fact"]["source_episode_id"]] == origin]
        materialized = bool(original_history) or earlier.get((unit["scenario_id"], origin, unit["predicate"], unit["object"]), False)
        earlier[unit["scenario_id"], origin, unit["predicate"], unit["object"]] = materialized
        damaged = materialized and fact is None
        if fact:
            if unit["expected_status"] == "current" and fact["retired_at"] is not None:
                damaged = True
            # Unknown bounds are not falsely called destructive overwrites.
            # A missed required update is recorded by exact view correctness.
            if unit["expected_valid_from"] and unit["expected_valid_to"]:
                damaged |= bool(fact["valid_from"] and fact["valid_from"] > unit["expected_valid_from"])
                damaged |= bool(fact["valid_to"] and fact["valid_to"] < unit["expected_valid_to"])
        links = {mapping[e] for f in group for e in state["sources"][f["fact_id"]]}
        required = set(unit["required_source_event_ids"])
        retained_links += len(links & required)
        required_links += len(required)
        exact_view = bool(fact and fact["valid_from"] == unit["expected_valid_from"]
                          and fact["valid_to"] == unit["expected_valid_to"] and fact["status"] == unit["expected_status"])
        versions = len(state["histories"].get(fact["fact_id"], [])) if fact else 0
        details.append({"unit_id": unit["unit_id"], "materialized": materialized, "actual_state_damaged": bool(damaged),
                        "snapshot_correct": exact_view, "original_revision_retained": bool(original_history),
                        "native_revision_count_complete": versions >= unit["minimum_versions"], "required_sources_retained": required <= links})
    return {"annotation_status": annotations["review_status"], "scope": "14 engineering-annotated protected dev assertion fragments; not full dataset state gold",
        "actual_wrong_overwrite_provisional": fraction(sum(d["actual_state_damaged"] for d in details), len(details)),
        "unmaterialized_assertions": sum(not d["materialized"] for d in details),
        "snapshot_correctness_provisional": fraction(sum(d["snapshot_correct"] for d in details), len(details)),
        "original_assertion_revision_retention": fraction(sum(d["original_revision_retained"] for d in details), len(details)),
        "native_revision_count_completeness": None if variant == "B0" else fraction(sum(d["native_revision_count_complete"] for d in details), len(details)),
        "source_link_completeness_provisional": fraction(retained_links, required_links), "details": details,
        "note": "Measured stored state, not an action-based overwrite proxy. Missing extraction and missed updates are reported separately; labels await human review."}


def source_retention(traces, rows, variant):
    retained, total = 0, 0
    for trace in traces:
        row = rows[trace["scenario_id"]]
        events = {e["event_id"]: e for e in row["events"]}
        ordered = [e["event_id"] for e in row["events"]]
        for cp in trace["states"]:
            visible = ordered[:ordered.index(cp["after_event_id"]) + 1]
            state = cp["B0"] if variant == "B0" else cp["versioned"]
            stored = {trace["source_map"][e["episode_id"]]: e for e in state["episodes"]}
            for eid in visible:
                total += 1
                retained += eid in stored and stored[eid]["source_text"] == events[eid]["text"]
    return fraction(retained, total)
