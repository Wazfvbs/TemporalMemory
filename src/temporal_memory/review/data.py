"""Join original dev evidence, frozen traces and saved scores for human review.

This module does not import providers, execute experiments, rescore, write a
database, or approve annotations. Automated findings are evidence-backed leads,
not root-cause verdicts or replacements for unreviewed reference labels.
"""

from __future__ import annotations

from collections import Counter
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
import re

from temporal_memory.evaluation.data import ArchiveDataset, blind_projection, strict_loads
from temporal_memory.evaluation.inputs import requests_from_scenario


VARIANTS = ("B0", "B2", "Ours", "Ours_no_path_time")
CATEGORIES = {"S1": "兼容与去重", "S2": "状态演化", "S3": "历史纠错", "S4": "争议保留",
              "S5": "模糊时间", "S6": "迟到证据", "S7": "假设与依赖"}
STAGES = {"execution": "执行与输出校验", "extraction": "抽取与时间", "relations": "语义关系",
          "policy": "写入决策", "storage": "记忆与来源", "retrieval": "证据检索",
          "query": "查询与答案", "protocol": "能力与标注协议"}


@lru_cache(maxsize=128)
def _cached_json(path, modified, size):
    return strict_loads(Path(path).read_bytes())


def read_json(path):
    path = Path(path)
    stat = path.stat()
    if stat.st_size > 20_000_000:
        raise ValueError("review artifact is too large")
    return _cached_json(str(path), stat.st_mtime_ns, stat.st_size)


def diff_states(before, after):
    old = {f["fact_id"]: f for f in before.get("facts", [])}
    new = {f["fact_id"]: f for f in after.get("facts", [])}
    return {
        "added": [f for key, f in new.items() if key not in old],
        "removed": [f for key, f in old.items() if key not in new],
        "changed": [{"fact_id": key, "before": old[key], "after": fact,
                     "fields": [k for k in fact if fact[k] != old[key].get(k)]}
                    for key, fact in new.items() if key in old and fact != old[key]],
        "source_changes": [{"fact_id": key, "added_source_ids": sorted(set(ids) - set(before.get("sources", {}).get(key, [])))}
                           for key, ids in after.get("sources", {}).items()
                           if set(ids) - set(before.get("sources", {}).get(key, []))],
    }


def _issue(stage, title, detail, *, level="lead", event_id=None, query_id=None, fact_id=None):
    return {"stage": stage, "stage_label": STAGES[stage], "title": title, "detail": detail,
            "level": level, "event_id": event_id, "query_id": query_id, "fact_id": fact_id}


def event_findings(event, writes, manual):
    issues = []
    for write in writes:
        if "request" not in write:
            attempts = write.get("attempts", [])
            task = attempts[-1].get("task") if attempts else None
            stage = "extraction" if task == "extraction" else "relations" if task == "relations" else "execution"
            issues.append(_issue(stage, "事件处理未通过", f"记录状态：{write.get('status')}；错误码：{write.get('error_code')}。这是执行失败，不是语义 CONFIRM。",
                                 level="recorded", event_id=event["event_id"]))
            continue
        request, outcome = write["request"], write["outcome"]["event"]
        fact, analysis = request["candidate"], request["analysis"]
        if outcome["action"] == "CONFIRM":
            relations = {r["relation"] for r in analysis["relations"]}
            issues.append(_issue("policy", "候选进入待确认", outcome["reason"], event_id=event["event_id"], fact_id=fact["fact_id"]))
            if "complementary" in relations:
                issues.append(_issue("relations", "互补关系触发保守边界", "关系输出包含 complementary，实际决策为 CONFIRM。需审核语义关系与策略的接口，不能仅凭此认定任一模块错误。",
                                     event_id=event["event_id"], fact_id=fact["fact_id"]))
        matches = [m["memory"] for m in manual.get("memories", []) if
                   (m["memory"]["subject"], m["memory"]["predicate"], m["memory"]["object"]) ==
                   (fact["subject"], fact["predicate"], fact["object"])]
        if len(matches) == 1 and matches[0]["modality"] != fact["modality"]:
            issues.append(_issue("extraction", "modality 与工程候选不同",
                f"当前抽取：{fact['modality']}；工程候选：{matches[0]['modality']}。工程候选尚未人工批准，差异是审查线索，不是自动裁定。",
                event_id=event["event_id"], fact_id=fact["fact_id"]))
        evidence = request.get("extraction_evidence", {})
        if any(evidence.get(k) for k in ("start_expression", "end_expression")) and (
                evidence.get("start_expression") and fact["valid_from"] is None or
                evidence.get("end_expression") and fact["valid_to"] is None):
            issues.append(_issue("extraction", "时间原文未形成精确边界", "查看原始时间片段与 earliest/latest。无法确定的边界保留 null，不将其解释为无限有效。",
                                 event_id=event["event_id"], fact_id=fact["fact_id"]))
    if manual.get("capability_gap"):
        issues.append(_issue("protocol", "已有能力缺口记录", manual["capability_gap"], event_id=event["event_id"]))
    if not writes:
        issues.append(_issue("execution", "没有候选或失败明细", "现有轨迹未保存此事件的候选/失败条目；可能是空抽取，也可能缺少观测，不能据此推断模型没有输出。",
                             event_id=event["event_id"]))
    return issues


class ReviewRepository:
    def __init__(self, root):
        self.root = Path(root).resolve()
        self.run_root = (self.root / "runs/phase5").resolve()
        self.dataset = ArchiveDataset(self.root / "data/TemporalMemory-Eval-v0.1.0.zip")
        lock = read_json(self.root / "experiments/data/source_lock.json")
        if self.dataset.sha256 != lock["archive_sha256"]:
            raise ValueError("review source differs from audited archive")
        # Deliberately dev-only: validation/test gold cannot be browsed here.
        self.rows = {r["scenario_id"]: r for r in self.dataset.rows("data", "dev")}
        self.cases = {c.query_id: c for r in self.rows.values() for c in requests_from_scenario(blind_projection(r))}
        self.reviews = self._sidecar("dev_review_v1.json", "queries", "query_id")
        self.manual = self._sidecar("dev_inputs_v1.json", "events", None)
        self.native = self._sidecar("dev_native_units_v1.json", "units", "unit_id")
        self.protected = self._sidecar("dev_state_units_v1.json", "units", "unit_id")

    def _sidecar(self, name, field, key):
        path = self.root / "experiments/annotations" / name
        if not path.is_file():
            return {}
        raw = read_json(path)
        if raw["archive_sha256"] != self.dataset.sha256:
            raise ValueError("review annotation source mismatch")
        return {item[key]: item for item in raw[field]} if key else raw[field]

    def run_ids(self):
        if not self.run_root.is_dir():
            return []
        result = []
        for path in self.run_root.iterdir():
            if path.is_dir() and path.resolve().is_relative_to(self.run_root) and all((path / f).is_file() for f in ("configuration.json", "run.json", "summary.json")):
                result.append(path.name)
        return sorted(result, key=lambda name: (name != "live-dev-v2", not name.startswith("live"), name))

    def run_path(self, run):
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,100}", run) or run not in self.run_ids():
            raise ValueError("unknown review run")
        path = (self.run_root / run).resolve()
        if not path.is_relative_to(self.run_root):
            raise ValueError("run outside review workspace")
        return path

    def _run(self, run):
        path = self.run_path(run)
        config, meta, summary = [read_json(path / name) for name in ("configuration.json", "run.json", "summary.json")]
        if config["pilot"]["split"] != "dev" or config["pilot"]["archive_sha256"] != self.dataset.sha256:
            raise ValueError("run source/split mismatch")
        if not set(meta["completed_scenarios"]) <= self.rows.keys():
            raise ValueError("run contains an unknown dev scenario")
        return path, config, meta, summary

    def _scores(self, path):
        result = {}
        for variant in VARIANTS:
            score_path = path / f"{variant}-score.json"
            raw = read_json(score_path) if score_path.is_file() else {}
            if raw and (raw.get("archive_sha256") != self.dataset.sha256 or raw.get("split") != "dev"):
                raise ValueError("score source mismatch")
            result[variant] = raw
        return result

    def manifest(self):
        runs = []
        for name in self.run_ids():
            _, config, meta, summary = self._run(name)
            mode = config["execution_mode"]
            runs.append({"id": name, "label": name, "mode": mode,
                "output_limit": config["runtime"]["generation"]["max_tokens"] if mode == "live" else None,
                "scenarios": len(meta["completed_scenarios"]), "queries": summary["selected_queries"],
                "calls": meta["actual_calls"], "started_at": config["started_at"]})
        report = self.root / "experiments/reports/phase5_dev_pilot_v1.json"
        published = read_json(report) if report.is_file() else {}
        return {"title": "TemporalMemory 审查工作台", "dataset_sha256": self.dataset.sha256,
            "dev_scenarios": len(self.rows), "dev_queries": len(self.cases), "categories": CATEGORIES,
            "variants": VARIANTS, "stages": STAGES, "runs": runs,
            "combined_calls": published.get("combined_actual_call_observations", {}),
            "ai_review_available": (self.root / "experiments/reports/phase5_ai_review_v1.json").is_file(),
            "review_policy": "开发诊断；Track A 与原生动作 F1 未批准。参考答案由程序生成，尚未独立人工审定。",
            "capabilities": {"read_only": True, "model_calls": False, "server_note_writes": False,
                             "raw_model_responses_available": False, "split": "dev"}}

    def overview(self, run):
        path, config, meta, summary = self._run(run)
        scores = self._scores(path)
        scenarios, issues, actions = [], [], Counter()
        for sid in meta["completed_scenarios"]:
            detail = self.scenario(run, sid)
            local_issues = detail["findings"]
            issues.extend(dict(item, scenario_id=sid) for item in local_issues)
            actions.update(w["outcome"]["event"]["action"] for w in detail["trace"].get("writes", []) if "outcome" in w)
            ours = [q for q in detail["queries"] if q["predictions"]["Ours"]["status"] != "missing"]
            scenarios.append({"id": sid, "category": detail["category"], "label": CATEGORIES[detail["category"]],
                "events": len(detail["events"]), "queries": len(ours),
                "correct": sum(q["predictions"]["Ours"]["correct"] is True for q in ours),
                "execution_errors": sum(q["predictions"]["Ours"]["status"] in {"api_error", "parse_error", "system_error", "protocol_error"} for q in ours),
                "findings": len(local_issues), "recorded_errors": sum(i["level"] == "recorded" for i in local_issues)})
        integrity = []
        published = self.root / "experiments/reports/phase5_dev_pilot_v1.json"
        if published.is_file():
            report = read_json(published)
            for filename, expected in report.get("runs", {}).get(run, {}).get("artifact_sha256", {}).items():
                if Path(filename).name != filename:
                    continue
                actual = path / filename
                integrity.append({"file": filename, "matches": actual.is_file() and sha256(actual.read_bytes()).hexdigest() == expected})
        return {"run": run, "mode": config["execution_mode"], "generation": config["runtime"]["generation"],
            "models": ({"chat": config["runtime"]["chat"]["model_id"], "embedding": config["runtime"]["embedding"]["model_id"]}
                       if config["execution_mode"] == "live" else {"chat": None, "embedding": "fixture-char-hash-v1"}),
            "summary": summary, "scores": {v: {k: scores[v].get(k) for k in (
                "selected_dev_diagnostics", "proposed_compatible_dev_diagnostics", "path_diagnostics", "protected_state_diagnostics",
                "original_episode_retention", "performance", "coverage_counts", "track_a_approved_count", "shared_write_trace_verified")}
                for v in VARIANTS}, "scenarios": scenarios, "findings": issues,
            "actions": dict(actions), "integrity": integrity, "source_locked": True,
            "current_review": self.ratification(),
            "snapshot_note": "读取已保存评分与快照；页面不重算评分或改变实验。自动线索需由人核对。"}

    def _queries(self, row, path, trace):
        scores = self._scores(path)
        score_index = {v: {q["query_id"]: q for q in score.get("details", [])} for v, score in scores.items()}
        predicted = {}
        for v in VARIANTS:
            file = path / f"{v}.jsonl"
            predicted[v] = {p["query_id"]: p for p in (strict_loads(line) for line in file.read_bytes().splitlines() if line.strip())} if file.is_file() else {}
        retrieval = {v: {q["query_id"]: q for q in trace.get("retrieval", {}).get(v, [])} for v in VARIANTS}
        result = []
        for cp in row["checkpoints"]:
            for raw in cp["queries"]:
                qid = raw["query_id"]
                case = self.cases[qid]
                preds = {}
                for v in VARIANTS:
                    prediction = predicted[v].get(qid)
                    score = score_index[v].get(qid, {})
                    preds[v] = {"status": "missing", "correct": None} if prediction is None else {
                        **prediction, "correct": score.get("correct"), "evidence_precision": score.get("evidence_precision"),
                        "evidence_recall": score.get("evidence_recall"), "evidence_f1": score.get("evidence_f1")}
                signatures = {json.dumps([p.get("status"), p.get("answer_kind"), sorted(p["value"], key=str) if p.get("answer_kind") == "SET" else p.get("value")], ensure_ascii=False, sort_keys=True) for p in preds.values()}
                result.append({**raw, "checkpoint_id": cp["checkpoint_id"], "checkpoint_time": cp["knowledge_cutoff"],
                    "scenario_id": row["scenario_id"], "category": row["category"], "predictions": preds,
                    "retrieval": {v: retrieval[v].get(qid) for v in VARIANTS},
                    "visible_event_ids": [e.event_id for e in case.query.available_evidence],
                    "support": self.reviews.get(qid), "baseline_disagreement": len(signatures) > 1,
                    "reference_status": "程序生成，未独立人工审核"})
        return result

    def scenario(self, run, sid):
        path, _, meta, _ = self._run(run)
        if sid not in self.rows:
            raise ValueError("unknown dev scenario")
        row = self.rows[sid]
        trace = read_json(path / sid / "trace.json") if sid in meta["completed_scenarios"] else {}
        if trace and trace["scenario_id"] != sid:
            raise ValueError("trace scenario mismatch")
        findings, events, before = [], [], {}
        for event in row["events"]:
            writes = [w for w in trace.get("writes", []) if w["event_id"] == event["event_id"]]
            manual = self.manual.get(event["event_id"], {})
            local = event_findings(event, writes, manual) if trace else []
            findings.extend(local)
            targets = {f["fact_id"]: f for state in trace.get("states", [])
                       if [e["event_id"] for e in row["events"]].index(state["after_event_id"]) < [e["event_id"] for e in row["events"]].index(event["event_id"])
                       for f in state["versioned"]["facts"]}
            events.append({**event, "writes": writes, "engineering_input": manual,
                           "engineering_native_units": [u for u in self.native.values() if u["event_id"] == event["event_id"]],
                           "findings": local, "relation_targets_before_event": targets})
        checkpoints = []
        references = {cp["checkpoint_id"]: cp for cp in row["checkpoints"]}
        scores = self._scores(path)
        for state in trace.get("states", []):
            cp = {**state, "diff": {}, "reference_state": references[state["checkpoint_id"]].get("expected_state"),
                  "protected_units": [u for u in self.protected.values() if u["checkpoint_id"] == state["checkpoint_id"]]}
            cp["protected_results"] = {v: [result for result in scores[v].get("protected_state_diagnostics", {}).get("details", [])
                if result["unit_id"] in {u["unit_id"] for u in cp["protected_units"]}] for v in VARIANTS}
            prefix = [e["event_id"] for e in row["events"]]
            expected_ids = prefix[:prefix.index(state["after_event_id"]) + 1]
            cp["missing_episode_ids"] = {key: sorted(set(expected_ids) - {trace["source_map"][e["episode_id"]] for e in state[key]["episodes"]}) for key in ("B0", "versioned")}
            for variant, key in (("B0", "B0"), ("versioned", "versioned")):
                cp["diff"][variant] = diff_states(before.get(variant, {}), state[key])
                before[variant] = state[key]
            checkpoints.append(cp)
        queries = self._queries(row, path, trace)
        for q in queries:
            prediction = q["predictions"]["Ours"]
            if prediction["status"] == "ok" and prediction["correct"] is False:
                findings.append(_issue("query", "答案与未审参考不一致", q["question"], level="comparison", query_id=q["query_id"]))
            elif prediction["status"] == "not_supported":
                findings.append(_issue("protocol", "查询机制尚未支持", prediction.get("error_code", "not_supported"), query_id=q["query_id"]))
        return {"scenario_id": sid, "category": row["category"], "category_label": CATEGORIES[row["category"]],
            "has_trace": bool(trace), "events": events, "checkpoints": checkpoints, "queries": queries,
            "source_map": trace.get("source_map", {}), "findings": findings,
            "trace": {"writes": trace.get("writes", [])}, "notes": [
                "参考答案/原始标注是程序生成诊断数据，工程候选也未获人工批准。",
                "只显示已保存的验证后候选与尝试元数据，不包含原始模型回复。",
                "CONFIRM 是业务决定；api_error/parse_error/system_error 是执行失败。"]}

    def queries(self, run, *, full=False):
        path, _, meta, _ = self._run(run)
        result = []
        for sid in self.rows if full else meta["completed_scenarios"]:
            result.extend(self.scenario(run, sid)["queries"])
        return {"queries": result, "scope": "full_dev" if full else "selected", "count": len(result)}

    def calls(self, run):
        _, _, meta, summary = self._run(run)
        return {"calls": meta["calls"], "summary": summary["call_observations"],
                "cache": meta.get("cache_hits", []),
                "attribution_note": "HTTP 调用日志只记录任务，缺少事件 ID，不能逐条绑定到消息。事件/候选的模型尝试在场景页独立展示，两者不可重复相加。"}

    def approval(self):
        """Read the AI recommendation artifact; never change scoring approvals."""
        path = self.root / "experiments/reports/phase5_ai_review_v1.json"
        report = read_json(path)
        if (report.get("format") != "temporalmemory-ai-review-v1" or report.get("split") != "dev"
                or report.get("archive_sha256") != self.dataset.sha256
                or report.get("formal_approval") is not False or report.get("changes_track_a") is not False):
            raise ValueError("invalid AI review source or approval scope")
        allowed_sources = {
            "experiments/annotations/dev_review_v1.json", "experiments/annotations/dev_native_units_v1.json",
            "experiments/annotations/dev_state_units_v1.json", "experiments/annotations/dev_inputs_v1.json",
            "src/temporal_memory/memory/policy.py", "src/temporal_memory/evaluation/state_scoring.py",
            "src/temporal_memory/evaluation/protocol.py",
        }
        if set(report["source_sha256"]) != allowed_sources:
            raise ValueError("unrecognized AI review source files")
        integrity = [{"file": name, "matches": (self.root / name).is_file()
                      and sha256((self.root / name).read_bytes()).hexdigest() == expected}
                     for name, expected in report["source_sha256"].items()]
        seen = set()
        for item in report["items"]:
            sid, kind, uid = item["scenario_id"], item["kind"], item["unit_id"]
            if sid not in self.rows or item["id"] in seen or item["id"] != kind + ":" + uid:
                raise ValueError("invalid or duplicate AI review unit")
            if item["ai_decision"] not in {"pass", "revise", "defer"} or item["formal_approval"] is not False:
                raise ValueError("invalid review decision")
            seen.add(item["id"])
            row = self.rows[sid]
            if kind == "query" and uid in self.cases and self.cases[uid].scenario_id == sid:
                visible = {e.event_id for e in self.cases[uid].query.available_evidence}
            elif kind == "native" and uid in self.native:
                event_id = self.native[uid]["event_id"]
                index = next(i for i, e in enumerate(row["events"]) if e["event_id"] == event_id)
                visible = {e["event_id"] for e in row["events"][:index + 1]}
            elif kind == "state" and uid in self.protected and self.protected[uid]["scenario_id"] == sid:
                cp = next(c for c in row["checkpoints"] if c["checkpoint_id"] == self.protected[uid]["checkpoint_id"])
                visible = set(cp["available_event_ids"])
            else:
                raise ValueError("unknown dev review unit")
            if not {e["event_id"] for e in item["source_events"]} <= visible:
                raise ValueError("AI review context contains future evidence")
            originals = {e["event_id"]: e for e in row["events"]}
            if any(e["text"] != originals[e["event_id"]]["text"] or e["recorded_at"] != originals[e["event_id"]]["recorded_at"] for e in item["source_events"]):
                raise ValueError("AI review quote differs from original evidence")
        expected_units = ({"query:" + uid for uid in self.reviews} | {"native:" + uid for uid in self.native}
                          | {"state:" + uid for uid in self.protected})
        if seen != expected_units or report["scope"]["total_units"] != len(seen):
            raise ValueError("AI review unit coverage differs from pinned annotations")
        return {"report": report, "report_sha256": sha256(path.read_bytes()).hexdigest(),
                "source_integrity": integrity, "source_matches": all(i["matches"] for i in integrity),
                "recommendations_only": True, "user_ratification": self.ratification()}

    def ratification(self):
        from temporal_memory.evaluation.adjudication import ADJUDICATION, load_ratification

        if not (self.root / ADJUDICATION).is_file():
            return None
        path = self.root / "experiments/reports/phase5_ai_review_v1.json"
        return load_ratification(self.root, read_json(path), sha256(path.read_bytes()).hexdigest())
