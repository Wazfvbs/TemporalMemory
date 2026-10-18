"""Freeze source-only V3 annotations before replaying any saved predictions."""

from copy import deepcopy
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path

from temporal_memory.evaluation.adjudication import AI_REPORT, load_ratification
from temporal_memory.evaluation.data import ArchiveDataset, blind_projection, strict_loads
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.reliable import VERSION


ROOT = Path(__file__).resolve().parents[1]
TARGET = ROOT / "experiments/annotations/dev_protocol_v3.json"
CASES = ROOT / "experiments/annotations/dev_policy_cases_v3.json"


def read(name):
    return strict_loads((ROOT / name).read_bytes())


def save(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def policy_cases():
    at = "2026-05-25T10:00:00+08:00"
    config = read("configs/phase5.runtime.json")["policy"]
    def fact(fid, obj, predicate="likes_language", modality="preference", start=None, condition=None):
        return {"fact_id": fid, "subject": "user", "predicate": predicate, "object": obj,
                "modality": modality, "condition": condition, "valid_from": start, "valid_to": None,
                "recorded_at": at, "status": "current", "source_episode_id": "fixed-episode"}
    old = fact("old-python", "Python")
    city = fact("old-city", "北京", "primary_office_city", "current_fact", "2026-01-01")
    rows = []
    def case(name, candidate, candidates, action, *, relations=(), intent="assert", target=None, retain=True, uncertain=False, reason):
        text = "从2026-05-10起，主要办公城市由北京变为上海。我喜欢Python和Go。"
        request = {"request_id": name, "episode": {"episode_id": "fixed-episode", "user_id": "fixture-user",
            "source_type": "controlled-fixture", "source_text": text, "recorded_at": at, "created_at": at}, "candidate": candidate,
            "analysis": {"intent": intent, "target_fact_id": target, "retain": retain, "uncertain": uncertain,
                         "evidence_text": text if intent in {"replace", "cancel"} else None,
                         "relations": [{"fact_id": fid, "relation": rel} for fid, rel in relations]}, "processed_at": at}
        rows.append({"unit_id": name, "request": request, "candidates": deepcopy(candidates), "policy_config": config,
                     "expected_action": action, "reason": reason,
                     "condition_scope": "conditions in these controlled fixtures are explicit or explicitly unconditional; legacy unknown-null is not a known-equal condition"})
    case("add-empty", fact("new", "Go"), [], "ADD", reason="完整候选集合为空，接纳新事实。")
    case("coexist-different", fact("new", "Go"), [old], "COEXIST", relations=[("old-python", "different")], reason="同槽多值喜好、明确不同但兼容，有相关候选。")
    case("complementary-confirm", fact("new", "Go"), [old], "CONFIRM", relations=[("old-python", "complementary")], reason="按既有规则互补但非精确重复先确认，不改动作语义。")
    case("merge-exact", fact("new", "Python"), [old], "MERGE", relations=[("old-python", "equivalent")], reason="唯一、同内容同日期同已明确条件，只追加来源。")
    new_city = fact("new", "上海", "primary_office_city", "current_fact", "2026-05-10")
    case("supersede-explicit", new_city, [city], "SUPERSEDE", relations=[("old-city", "contradictory")], intent="replace", target="old-city", reason="互斥槽唯一目标、明确取代和较晚精确起点。")
    case("plan-cannot-replace-fact", dict(new_city, modality="current_plan"), [city], "CONFIRM", relations=[("old-city", "contradictory")], intent="replace", target="old-city", reason="目标事实与新计划模态不同，不能覆盖。")
    case("same-day-confirm", dict(new_city, valid_from="2026-01-01"), [city], "CONFIRM", relations=[("old-city", "contradictory")], intent="replace", target="old-city", reason="同日冲突不能按新起点减一天截断。")
    case("ignore-explicit", fact("new", "Go"), [old], "IGNORE", retain=False, relations=[("old-python", "different")], reason="retain=false 仅留审计。")
    case("uncertain-confirm", fact("new", "Go"), [old], "CONFIRM", uncertain=True, relations=[("old-python", "different")], reason="无法确认不接纳事实。")
    case("correction-confirm", new_city, [city], "CONFIRM", intent="correct", relations=[("old-city", "contradictory")], reason="现有历史纠错边界保留 CONFIRM，不伪造 REVISE。")
    case("missing-target-confirm", new_city, [city], "CONFIRM", intent="replace", target="absent", relations=[("old-city", "contradictory")], reason="缺失目标不能自动取代。")
    conditioned = fact("old-python", "Python", condition="工作日")
    case("distinct-conditions-coexist", fact("new", "Go", condition="周末"), [conditioned], "COEXIST", relations=[("old-python", "different")], reason="已明确不同条件独立保留，不视为相同条件。")
    return {"protocol_version": VERSION, "scope": "12 independent controlled policy fixtures; not relabelled dataset actions", "cases": rows}


def main():
    if TARGET.exists() or CASES.exists():
        raise FileExistsError("V3 annotations exist; use a new version rather than overwrite")
    dataset = ArchiveDataset(ROOT / "data/TemporalMemory-Eval-v0.1.0.zip")
    ai = read(AI_REPORT)
    accepted = load_ratification(ROOT, ai, sha256((ROOT / AI_REPORT).read_bytes()).hexdigest())
    if accepted is None:
        raise ValueError("user-ratified scope is required")
    approved = accepted["adjudication"]["approved_query_ids"]
    reviews = read("experiments/annotations/dev_review_v2.json")
    assert set(approved) == {q["query_id"] for q in reviews["queries"] if q["track_a_eligible"]} and len(approved) == 19
    selected = {qid.rsplit("-Q", 1)[0] for qid in approved}
    rows = {r["scenario_id"]: r for r in dataset.rows("data", "dev") if r["scenario_id"] in selected}
    cases = {c.query_id: c for r in rows.values() for c in requests_from_scenario(blind_projection(r))}
    # Manual proof groups from original visible statements, not model results.
    groups = {
        "S1-001-Q1": [[1]], "S1-001-Q2": [[2], [1, 2]], "S1-001-Q3": [[2], [1, 2, 3]], "S1-001-Q4": [[4]],
        "S2-001-Q1": [[1]], "S2-001-Q2": [[1, 2]], "S2-001-Q3": [[2]], "S2-001-Q5": [[4]],
        "S3-001-Q1": [[1]], "S3-001-Q2": [[1], [2]], "S4-001-Q2": [[2]], "S5-001-Q1": [[1]],
        "S6-001-Q1": [[1]], "S6-001-Q2": [[1, 2]], "S6-001-Q4": [[1, 2]],
        "S7-001-Q1": [[1]], "S7-001-Q2": [[1, 2]], "S7-001-Q5": [[1, 2]], "S7-001-Q7": [[4]],
    }
    queries = []
    originals = {q["query_id"]: q for r in rows.values() for cp in r["checkpoints"] for q in cp["queries"]}
    for qid in approved:
        sid = qid.rsplit("-Q", 1)[0]
        support = [[f"{sid}-E{n}" for n in group] for group in groups[qid.removeprefix("TM-")]]
        visible = {e.event_id for e in cases[qid].query.available_evidence}
        relevant = set().union(*map(set, support))
        assert relevant <= visible
        proof = "按问题截止前的原始陈述共同支持该答案；每个组内部 AND，不同组 OR。"
        if qid in {"TM-S1-001-Q2", "TM-S1-001-Q3"}:
            proof = "E2 同时说依然喜欢 Python 且也喜欢 Go，单条已支持两种；其他已见喜好确认是相关佐证，不能要求引用全部重复事件。"
        if qid == "TM-S3-001-Q2":
            proof = "E1 或 E2 各自明确获证年份2023，二者是替代支持，不要求同时引用。"
        if originals[qid]["expected"]["answer_kind"] == "UNKNOWN":
            proof = "完整可见前缀仅含两次观察，缺少中间迁移依据；组内两条共同审计该未知结论，不能借用后来的迁移证据。"
        queries.append({"query_id": qid, "public_query_sha256": next(q["public_query_sha256"] for q in reviews["queries"] if q["query_id"] == qid),
                        "answer_reference": originals[qid]["expected"], "known_as_of": cases[qid].query.known_as_of.isoformat(),
                        "sufficient_groups": [{"event_ids": group, "reason": proof} for group in support],
                        "relevant_event_ids": sorted(relevant), "requires_complete_visible_context": originals[qid]["expected"]["answer_kind"] == "UNKNOWN",
                        "review_status": "ai_source_semantic_review_under_user_confirmed_rules", "independent_human_review": False,
                        "graph_fact_path_sufficiency_approved": False})
    manual = read("experiments/annotations/dev_inputs_v1.json")["events"]
    facts = []
    for sid, row in rows.items():
        for event in row["events"]:
            for index, entry in enumerate(manual.get(event["event_id"], {}).get("memories", [])):
                memory = entry["memory"]
                ref = {k: memory[k] for k in ("subject", "predicate", "object")}
                predicate = ref["predicate"]
                family = "speculation" if memory["uncertain"] else "plan" if "plan" in memory["modality"] else "fact"
                mode = "preference" if predicate == "likes_language" else memory["modality"]
                start = memory["start_expression"]
                # Only explicit day dates become exact valid starts.
                from temporal_memory.temporal import resolve_date_expression
                parsed = resolve_date_expression(start, recorded_at=datetime.fromisoformat(event["recorded_at"])) if start else None
                exact = parsed.earliest.isoformat() if parsed and parsed.earliest == parsed.latest else None
                end = exact if memory["end_expression"] == start and start is not None else None
                year = int(str(ref["object"]).removesuffix("年")) if predicate == "certificate_award_year" else None
                event_time = {"kind": "year", "value": year} if year else {"kind": "date", "value": exact} if exact and family == "fact" else {"kind": "unknown", "value": None}
                target_time = {"kind": "date", "value": exact} if exact and family == "plan" else {"kind": "unknown", "value": None}
                if predicate == "project_official_deadline":
                    target_time = {"kind": "date", "value": ref["object"]}
                facts.append({**ref, "reference_id": event["event_id"] + f":claim-{index}", "event_id": event["event_id"],
                    "assertion_family": family, "raw_modalities": None if predicate == "certificate_award_year" or family == "speculation" else [mode],
                    "condition_spec": {"kind": "known", "text": memory["condition"]} if memory["condition"] else {"kind": "unconditional", "text": None},
                    "event_time": event_time, "target_time": target_time, "record_time": event["recorded_at"],
                    "valid_from": exact, "valid_to": end, "source_text": event["text"],
                    "review_basis": "source statement and versioned manual inputs, not saved model output",
                    "time_limit": "Month/year/transition-window expressions never become exact valid dates."})
    states = deepcopy(read("experiments/annotations/dev_state_units_v1.json")["units"])
    for state in states:
        state.update(modality="preference" if state["predicate"] == "likes_language" else "current_fact",
                     condition_spec={"kind": "unconditional", "text": None},
                     review_status="ai_source_semantic_review_under_user_confirmed_rules")
    sources = [AI_REPORT, "experiments/annotations/dev_adjudication_v1.json", "experiments/annotations/dev_review_v2.json",
               "experiments/annotations/dev_inputs_v1.json", "experiments/annotations/dev_state_units_v1.json",
               "experiments/annotations/dev_native_units_v1.json", "experiments/data/source_lock.json"]
    protocol = {"protocol_version": VERSION, "archive_sha256": dataset.sha256, "protocol_rules_confirmed_by_user": True,
        "authority_date": "2026-10-18", "authority": "User explicitly confirmed modality/time, frozen action contexts, modality/condition state matching, and reviewed alternative sufficient evidence groups.",
        "approval_audit": {"adjudication_sha256": accepted["adjudication_sha256"], "review_v2_sha256": accepted["query_reviews_sha256"],
                           "protocol_version": reviews["protocol_version"], "approved_query_ids": sorted(approved), "count": len(approved),
                           "approved_scopes": accepted["adjudication"]["approved_metric_scopes"], "scope_changed": False},
        "source_sha256": {p: sha256((ROOT / p).read_bytes()).hexdigest() for p in sources},
        "annotation_review": {"reviewer": "Codex source-based semantic review", "independent": False, "prior_dev_result_exposure": True,
                              "new_evidence_and_state_metrics_are_development_diagnostics": True, "formal_benchmark_approved": False},
        "rules": {"raw_predictions": "immutable; comparison projections are reported separately",
                  "condition_null": "unknown, never equal to another unknown or an unconditional condition",
                  "year_object": "separate literal and typed-object diagnostics; never convert year into valid_from",
                  "evidence": "AND within sufficient group; OR between groups; relevant corroboration allowed; unrelated/future citations invalidate accepted support",
                  "policy": "freeze full request, candidate collection, analysis, intent and config; conditional consistency is not end-to-end gold action F1"},
        "queries": queries, "fact_references": facts, "state_units": states,
        "coverage_limits": ["29 representable manual claims, not every original annotation; unsupported transition claims remain in Track B.",
                            "S6 raw month expression conflicts with original exact February-1 gold boundary; no exact start is fabricated.",
                            "Legacy null conditions prevent verified strict matching; unknowns are not counted as correct."]}
    save(TARGET, protocol)
    save(CASES, policy_cases())
    print(json.dumps({"protocol": str(TARGET), "approved_queries": len(queries), "fact_references": len(facts), "state_units": len(states)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
