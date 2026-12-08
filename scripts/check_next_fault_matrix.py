"""Execute and identify the regressions for the draft F01–F16 and B01–B12 cases."""

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
DRAFT = ROOT / "data/acceptance/next-v0.1-draft"


def test(module, name):
    return f"tests/test_next_{module}.py::test_{name}"


CASES = {
    "F01": [test("service_stability", "fault_through_public_remember[F01_503]")],
    "F02": [test("service_stability", "fault_through_public_remember[F02_length]")],
    "F03": [test("boundaries", "new_model_contract_does_not_accumulate_legacy_shape_repairs"),
            test("message_transaction", "f16_partial_and_unparsed_message_persist_exactly_once")],
    "F04": [test("remote", "invalid_quote_is_rejected_without_repair"),
            test("storage_boundary", "bad_quote_rolls_back_changes_but_keeps_original_source")],
    "F05": [test("storage_boundary", "database_failure_rolls_back_entire_change_set_and_releases_connection"),
            test("storage_boundary", "failed_commit_does_not_emit_completed_commit")],
    "F06": [test("runs", "same_request_keeps_defaults_and_calls_model_once"),
            test("runs", "concurrent_duplicate_submissions_share_running_operation")],
    "F07": [test("runs", "changed_payload_with_same_key_is_conflict_before_model")],
    "F08": [test("runs", "sse_replays_only_events_after_cursor[3]"),
            test("runs", "live_tcp_sse_arrives_before_model_finishes_and_resumes")],
    "F09": [test("runs", "restart_recovers_result_and_idempotent_query"),
            test("runs", "abrupt_process_exit_is_marked_interrupted_without_reexecution")],
    "F10": [test("evidence_answer", "invalid_or_incomplete_reference_never_becomes_final_answer")],
    "F11": [test("runs", "answer_fallback_is_completed_run_with_separate_model_error"),
            test("evidence_answer", "answer_errors_keep_evidence_and_are_not_semantic_unknown")],
    "F12": [test("evidence_answer", "full_enumeration_is_not_bounded_recall"),
            test("hybrid_retrieval", "public_write_bounds_compare_and_refuses_incomplete_withdrawal")],
    "F13": [test("fault_boundaries", "nx07_two_paths_share_a_three_version_budget")],
    "F14": [test("storage_boundary", "cross_session_target_cannot_be_changed_and_prior_change_rolls_back"),
            test("clarifications", "stale_target_and_cross_session_selection_stay_pending")],
    "F15": [test("fault_boundaries", "fault_f15_missing_wrong_modality_future_and_all_unknown_have_distinct_results")],
    "F16": [test("message_transaction", "f16_partial_and_unparsed_message_persist_exactly_once")],
    "B01": [test("fault_boundaries", "relative_day_across_new_year_preserves_event_precision")],
    "B02": [test("remote", "observation_preserves_precision_without_inventing_validity"),
            test("temporal_views", "ordinary_recall_does_not_require_dates")],
    "B03": [test("fault_boundaries", "uncertain_move_is_not_an_interval_of_residence")],
    "B04": [test("fault_boundaries", "four_days_around_a_closed_february")],
    "B05": [test("fault_boundaries", "late_observation_cannot_become_current_merely_by_arriving_last")],
    "B06": [test("wave1_conditions_time", "three_states_and_paraphrases_through_public_use_cases")],
    "B07": [test("boundaries", "ambiguous_revision_is_deferred_and_preserves_proposal")],
    "B08": [test("temporal_views", "impossible_path_edge_takes_precedence_over_unknown_edge")],
    "B09": [test("metamorphic", "metamorphic_relation[B09]")],
    "B10": [test("metamorphic", "metamorphic_relation[B10]")],
    "B11": [test("fault_boundaries", "evaluation_is_downstream_of_the_online_backend"),
            test("boundaries", "association_hint_does_not_force_graph_when_direct_evidence_suffices"),
            "tests/test_temporal_memory_next.py::test_retrieval_and_semantic_adapters_are_replaceable"],
    "B12": [test("storage_boundary", "http_iso_timestamps_work_for_write_and_query"),
            test("temporal_views", "api_browse_graph_and_query_share_knowledge_view"),
            test("archived_evidence", "http_and_same_key_return_exact_archived_result_after_reopen")],
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="A new directory for JSON, JUnit and browser evidence")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    changes = {}
    definitions = {}
    for filename in ("fault-cases.json", "boundary-cases.json"):
        data = (DRAFT / filename).read_bytes()
        changes[filename] = hashlib.sha256(data).hexdigest()
        definitions.update((row["id"], row) for row in json.loads(data))
    if CASES.keys() != definitions.keys():
        raise ValueError("Acceptance case IDs have drifted. Review the mapping before execution.")
    nodes = sorted({node for group in CASES.values() for node in group})
    command = [sys.executable, "-X", "utf8", "-m", "pytest", "-q", "--tb=short", f"--junitxml={out / 'cases.xml'}", *nodes]
    with (out / "pytest.log").open("wb") as handle:
        status = subprocess.run(command, cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT).returncode
    results = {}
    for case in ElementTree.parse(out / "cases.xml").iter("testcase"):
        name = case.get("name")
        node = case.get("classname", "").replace(".", "/") + ".py::" + name
        state = "ERROR" if case.find("error") is not None else "FAIL" if case.find("failure") is not None else (
            "NOT_RUN" if case.find("skipped") is not None else "PASS")
        results[node] = state
    entries = []
    for code, required in CASES.items():
        checked = {}
        for node in required:
            matches = {key: val for key, val in results.items() if node == key or key.startswith(node + "[")}
            checked.update(matches or {node: "NOT_RUN"})
        state = next((s for s in ("ERROR", "FAIL", "NOT_RUN") if s in checked.values()), "PASS")
        entries.append({"id": code, "case": definitions[code].get("failure") or definitions[code]["case"],
                        "owner": definitions[code]["owner"], "checks": checked, "outcome": state})
    browser_dir = out / "browser"
    with (out / "browser.log").open("wb") as handle:
        browser = subprocess.run([sys.executable, "-X", "utf8", "scripts/check_next_contract_browser.py",
                                  "--output", str(browser_dir)], cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT)
    last = next(row for row in entries if row["id"] == "B12")
    last["checks"]["isolated_browser_contract"] = "PASS" if browser.returncode == 0 else "ERROR"
    last["checks"]["three_canvas_workbench"] = "NOT_RUN"
    if last["outcome"] == "PASS":
        last["outcome"] = "PARTIAL" if browser.returncode == 0 else "ERROR"
    report = {"fixture": "draft, offline injection", "input_sha256": changes, "pytest_exit": status,
              "browser_exit": browser.returncode, "cases": entries,
              "counts": {state: sum(row["outcome"] == state for row in entries)
                         for state in ("PASS", "PARTIAL", "FAIL", "ERROR", "NOT_RUN")}}
    (out / "matrix.json").write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")
    print(report["counts"])
    return int(bool(status or browser.returncode or any(report["counts"][s] for s in ("FAIL", "ERROR", "NOT_RUN"))))


if __name__ == "__main__":
    raise SystemExit(main())
