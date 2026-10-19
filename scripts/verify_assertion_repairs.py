"""Offline acceptance for assertion-v2. Never reads .env or calls model APIs."""

from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from run_assertion_memory import run
from temporal_memory.contracts import IngestRequest, MemoryFact
from temporal_memory.memory.compatibility import CompatibilityPolicy
from temporal_memory.memory.policy import ConservativePolicy
from temporal_memory.providers.config import load_settings


ROOT = Path(__file__).resolve().parents[1]


def raw(source, predicate, value, **changes):
    return dict(subject="user", predicate=predicate, object=value, modality="current_fact", condition=None,
        evidence_text=source, start_expression=None, end_expression=None, uncertain=False,
        polarity="affirmed", condition_scope="unconditional", uncertainty_dimensions=[],
        current_observation=False, observation_evidence=None, transition=None) | changes


def extracted(*items):
    return json.dumps({"memories": items}, ensure_ascii=False)


def analyzed(old=None, *, relation="different", coexist=None, same=None, evidence=None, **changes):
    return json.dumps(dict(intent="assert", retain=True, uncertain=False, target_fact_id=None,
        evidence_text=None, relations=[] if old is None else [{"fact_id": old, "relation": relation}],
        compatibility=[] if old is None else [{"fact_id": old, "same_assertion": same,
                                              "can_coexist": coexist, "evidence_text": evidence}]) | changes, ensure_ascii=False)


def source(identifier, text, month, user):
    time = f"2026-{month:02}-01T10:00:00+08:00"
    return dict(episode_id=identifier, source_text=text, user_id=user, source_type="offline-diagnostic",
                recorded_at=time, created_at=time)


def fact_id(user, identifier, index=0):
    return "fact_" + uuid5(NAMESPACE_URL, f"temporalmemory:{user}:{identifier}:{index}").hex


def query(user, kind, month, *, day=None):
    item = dict(user_id=user, subject="user", predicate="primary_residence", kind=kind,
                known_as_of=f"2026-{month:02}-01T10:00:00+08:00")
    if day is not None:
        item["valid_on"] = day
    return item


def fixtures():
    """Manual public-input probes, not recovered model replies or dataset gold."""
    first = "我喜欢Python。"
    both = "另外，我也喜欢Go，先前说的Python也依然喜欢。"
    old = fact_id("s1-probe", "preference-first")
    s1 = {"version": "manual-assertion-probe-v1", "description": "Mock capability test, not a P5 prediction",
        "episodes": [source("preference-first", first, 1, "s1-probe"), source("preference-second", both, 2, "s1-probe")],
        "mock_replies": [extracted(raw(first, "likes_language", "Python", modality="preference")), analyzed(),
            extracted(raw(both, "likes_language", "Go", modality="preference"), raw(both, "likes_language", "Python", modality="preference")),
            analyzed(old, relation="complementary", coexist=True, same=False, evidence=both),
            analyzed(old, relation="equivalent", same=True)], "queries": []}

    beijing = "从2026-01-01起直到现在，我唯一的主要办公城市是北京。"
    shanghai = "从2026-05-10开始，我的唯一主要办公城市由北京变为上海。"
    still = "确认一下，我现在的唯一主要办公城市仍是上海。"
    project = "“星河-01”项目办公室也设在上海，我正在参与该项目。"
    s2 = {"version": "manual-assertion-probe-v1", "description": "Synthetic failure injection; historical failed bytes were unavailable",
        "episodes": [source("office-failed", beijing, 3, "s2-probe"), source("office-change", shanghai, 6, "s2-probe"),
                     source("office-now", still, 7, "s2-probe"), source("office-project-failed", project, 8, "s2-probe")],
        "mock_replies": [{"code": "transport_error", "retryable": True, "category": "TimeoutError"},
            extracted(raw(beijing, "primary_office_city", "北京市")),
            extracted(raw(shanghai, "primary_office_city", "上海", start_expression="2026-05-10")),
            analyzed(intent="replace", evidence_text=shanghai),
            extracted(raw(still, "primary_office_city", "上海", current_observation=True, observation_evidence=still)), analyzed(),
            extracted(raw(project, "office_city", "上海", subject="星河-01")),
            extracted(raw(project, "office_city", "上海"), raw(project, "participates_in", "星河01"))], "queries": []}

    early = "从2026年2月起到今天，我唯一的主要居住城市一直是北京。"
    now = "我现在唯一的主要居住城市是上海。"
    late = "补充一段历史：我在2026-05-13从北京搬到上海，从2月到现在这段时间里只搬过这一次。"
    old = fact_id("s6-probe", "residence-early")
    s6 = {"version": "manual-assertion-probe-v1", "description": "Bounded single-transition capability; no gold scoring or real extraction claim",
        "episodes": [source("residence-early", early, 3, "s6-probe"), source("residence-now", now, 6, "s6-probe"),
                     source("residence-late", late, 7, "s6-probe")],
        "mock_replies": [extracted(raw(early, "primary_residence", "北京", start_expression="2026年2月", end_expression="今天",
                uncertainty_dimensions=["time"], current_observation=True, observation_evidence=early)), analyzed(),
            extracted(raw(now, "primary_residence", "上海", uncertainty_dimensions=["time"],
                current_observation=True, observation_evidence=now)), analyzed(old, intent="replace", target_fact_id=old, evidence_text=now),
            extracted(raw(late, "primary_residence", "上海", modality="historical_fact", start_expression="2026-05-13",
                uncertainty_dimensions=["time"], transition={"previous_object": "北京", "new_object": "上海",
                "change_expression": "2026-05-13", "evidence_text": late, "single_change_evidence": "只搬过这一次",
                "scope_start_expression": "2月", "scope_end_expression": "现在"})),
            analyzed(old, intent="replace", target_fact_id=old, evidence_text=late)],
        "queries": [query("s6-probe", "latest_observation", 3), query("s6-probe", "latest_observation", 6),
                    query("s6-probe", "history", 6, day="2026-05-22"), query("s6-probe", "history", 7, day="2026-05-22"),
                    query("s6-probe", "history", 8, day="2026-04-10"), query("s6-probe", "history", 8, day="2026-07-02")]}
    return {"s1": s1, "s2": s2, "s6": s6}


def check_frozen(path):
    lock = json.loads(Path(path).read_text(encoding="utf-8"))
    changed = [name for name, expected in lock.items()
               if not (ROOT / name).is_file() or sha256((ROOT / name).read_bytes()).hexdigest() != expected]
    if changed:
        raise ValueError(f"frozen historical files changed: {changed}")
    return lock


def replay_existing_s1():
    saved = json.loads((ROOT / "experiments/reports/phase5_decision_review_v1.json").read_bytes())
    result = []
    for unit in saved["s1"]["units"]:
        request = IngestRequest.model_validate_json(json.dumps(unit["request"], ensure_ascii=False))
        memories = tuple(MemoryFact.model_validate_json(json.dumps(f, ensure_ascii=False)) for f in unit["write_boundary_candidates"])
        policy = request.analysis
        from temporal_memory.contracts import PolicyConfig
        config = PolicyConfig.model_validate_json(json.dumps(unit["outcome"]["policy_config"]))
        before = ConservativePolicy(config).decide(request, memories)
        after = CompatibilityPolicy(config).decide(request, memories)
        if before.action.value != unit["outcome"]["event"]["action"] or before != after:
            raise ValueError("historical requests without new compatibility evidence changed")
        result.append({"event_id": unit["event_id"], "request_id": request.request_id,
            "before": before.action.value, "after_without_new_fields": after.action.value,
            "compatibility_evidence_present": bool(policy.compatibility)})
    return result


def verify(output, historical_lock):
    frozen = check_frozen(historical_lock)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    config = load_settings(ROOT / "configs/assertion.runtime.v2.json")
    reports = {}
    for name, fixture in fixtures().items():
        input_path = output / f"{name}.input.json"
        input_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        reports[name] = run(config, input_path, output / name)
    s1, s2, s6 = (reports[name] for name in ("s1", "s2", "s6"))
    actions = [[o["event"]["action"] for o in row["outcomes"]] for row in s1["events"]]
    if actions != [["ADD"], ["COEXIST", "MERGE"]]:
        raise ValueError("S1 independent compatible assertion regression")
    if [a["trace"]["status"] for a in s2["attempts"]] != ["transport_error", "ungrounded_memory", "valid", "valid", "valid", "valid", "unconfigured_subject_or_predicate", "ungrounded_memory"]:
        raise ValueError("S2 failure diagnostics changed unexpectedly")
    if len({p["episode_id"] for p in s2["processing_events"]}) != 4 or len(s2["assertions"]) != 2:
        raise ValueError("S2 raw source preservation regression")
    if [(row["answer"]["status"], row["answer"]["value"]) for row in s6["queries"]] != [
            ("supported", "北京"), ("supported", "上海"), ("unknown", None), ("supported", "上海"), ("supported", "北京"), ("unknown", None)]:
        raise ValueError("S6 scope / known-time / bounded-history regression")
    legacy = replay_existing_s1()
    check_frozen(historical_lock)
    source_files = sorted([*ROOT.glob("src/temporal_memory/**/*.py"), ROOT / "scripts/run_assertion_memory.py",
        Path(__file__), ROOT / "tests/test_assertion_repairs.py", ROOT / "configs/assertion.runtime.v2.json"])
    source_hashes = {p.relative_to(ROOT).as_posix(): sha256(p.read_bytes()).hexdigest() for p in source_files}
    report = {"version": "phase5-assertion-repairs-v1", "additional_real_api_calls": 0, "cost": 0,
        "formal_p5_score": False, "v3_approvals_gold_changed": False,
        "historical_files_verified": len(frozen), "historical_input_sha256": frozen,
        "source_sha256": source_hashes,
        "diagnostic_input_sha256": {name: sha256((output / f"{name}.input.json").read_bytes()).hexdigest() for name in reports},
        "mock_chat_calls": {name: report["mock_chat_calls"] for name, report in reports.items()},
        "legacy_s1_replay": legacy,
        "mock_probes": {"s1_actions": actions,
            "s2_raw_messages_retained": 4, "s2_valid_assertions": len(s2["assertions"]),
            "s2_model_attempts": len(s2["attempts"]),
            "s6_queries": s6["queries"]},
        "limits": ["Manual fixtures test capability, not real model extraction accuracy.",
            "Historical S2 rejected raw replies were unavailable; injections are synthetic.",
            "Legacy responses without new fields are not backfilled or relabeled.",
            "New assertion history is separate from P4 accepted facts and V3 formal scoring.",
            "B0/B2/Ours definitions and historical metrics are unchanged; no comparative superiority claim."]}
    (output / "acceptance.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True)
    parser.add_argument("--historical-lock", default="runs/evolution-repairs-v1/historical_inputs.json")
    args = parser.parse_args()
    report = verify(args.output, args.historical_lock)
    print(json.dumps({"output": args.output, "historical_files_verified": report["historical_files_verified"],
                      "legacy_s1_replayed": len(report["legacy_s1_replay"]), "additional_real_api_calls": 0}, ensure_ascii=False))


if __name__ == "__main__":
    main()
