"""Stateful dev comparison. Business writes still use the existing P2/P3 code."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from time import perf_counter

from temporal_memory.contracts import Episode, IngestRequest, MemoryFact, RelationAssessment, SemanticAnalysis, UpdateAction, UpdateEvent
from temporal_memory.contracts.graph import GraphFilter, PathQuery
from temporal_memory.extraction.llm import ExtractedEpisode, ExtractedMemory, LLMExtractor, LLMSemanticAnalyzer, make_candidate
from temporal_memory.extraction.pipeline import ModelMemoryPipeline, PipelineError, PreparedEpisode
from temporal_memory.extraction.structured import StructuredGenerator, StructuredOutputError
from temporal_memory.graph import GraphProjector
from temporal_memory.memory import MemoryManager
from temporal_memory.memory.models import UpdateOutcome
from temporal_memory.providers.base import ModelCallError
from temporal_memory.reasoning.paths import EvidenceReasoner, assess_edges
from temporal_memory.retrieval.dense import DenseSemanticRetriever
from temporal_memory.storage import SQLiteStore
from temporal_memory.evaluation.inputs import requests_from_scenario
from temporal_memory.evaluation.protocol import parse_query
from temporal_memory.evaluation.runner import QueryPrediction
from temporal_memory.evaluation.unknown import explain_unknown


VARIANTS = ("B0", "B2", "Ours", "Ours_no_path_time")


def failure_status(code):
    if code == "pilot_budget_exhausted" or code == "transport_adapter_exception":
        return "system_error"
    return "api_error" if code.startswith("http_") or code in {"transport_error", "missing_api_key", "invalid_api_key"} else "parse_error"


@dataclass(frozen=True)
class EvidenceRecord:
    fact: MemoryFact
    event_ids: tuple[str, ...]
    revision: int

    def context(self):
        return {"fact": self.fact.model_dump(mode="json"), "event_ids": self.event_ids, "revision": self.revision}


def checkpoint_state(store, user):
    facts = store.list_latest(user)
    return {
        "episodes": [e.model_dump(mode="json") for e in store.list_episodes(user)],
        "facts": [f.model_dump(mode="json") for f in facts],
        "histories": {f.fact_id: [r.model_dump(mode="json") for r in store.history(f.fact_id)] for f in facts},
        "sources": {f.fact_id: [e.episode_id for e in store.sources(f.fact_id)] for f in facts},
    }


def append_candidates(store, episode, extraction, config):
    """B0: append validated, non-uncertain extractions, without dedup/replacement."""
    with store.transaction():
        store.add_episode(episode)
        for index, candidate in enumerate(extraction.candidates):
            if candidate.uncertain:
                continue
            request = IngestRequest(request_id=f"append:{episode.episode_id}:{index}", episode=episode,
                                    candidate=candidate.fact, analysis=SemanticAnalysis(), processed_at=episode.recorded_at)
            event = UpdateEvent(action=UpdateAction.ADD, reason="append-only evaluation baseline", update_id=request.request_id,
                                new_fact_id=candidate.fact.fact_id, created_at=episode.recorded_at, approved=True)
            policy = config.policy.model_copy(update={"version": "append-only-v1"})
            outcome = UpdateOutcome(event=event, accepted_fact_id=candidate.fact.fact_id, policy_version=policy.version, policy_config=policy)
            store.add_outcome(request, sha256(request.model_dump_json().encode()).hexdigest(), outcome)
            store.add_fact(candidate.fact, episode.user_id, request.request_id)
            store.add_source(candidate.fact.fact_id, episode.episode_id, request.request_id)


def records_at(store, user, query):
    visible = {event.event_id for event in query.available_evidence}
    records = []
    for revision in store.list_latest_revisions(user, known_at=query.known_as_of):
        fact = revision.fact
        if fact.source_episode_id not in visible:
            continue
        sources = {e.episode_id for e in store.sources(fact.fact_id, known_at=query.known_as_of)}
        update = store.get_request(revision.update_id)
        if update is not None:
            sources.add(update.episode.episode_id)  # evidence for a revised boundary
        if not sources <= visible:
            raise ValueError("state revision contains non-visible provenance")
        records.append(EvidenceRecord(fact, tuple(sorted(sources)), revision.revision))
    return tuple(records)


def _filter(query):
    return GraphFilter(mode="date" if query.valid_at else "latest", day=query.valid_at)


def _path_allowed(facts, query, *, disable_time=False):
    if any(f.condition is not None or "plan" in f.modality for f in facts):
        return False
    if query.valid_at is None and any(f.retired_at is not None for f in facts):
        return False
    if disable_time:
        return True
    # assess_edges uses only .revision.fact for this operation.
    from types import SimpleNamespace
    assessment = assess_edges(tuple(SimpleNamespace(revision=SimpleNamespace(fact=f)) for f in facts), _filter(query))
    return bool(assessment and (query.valid_at is None or assessment["state"] == "certain"))


def _pairs(records, spec):
    for left in records:
        if (left.fact.subject, left.fact.predicate, left.fact.object) != ("user", "participates_in", spec.intermediate):
            continue
        for right in records:
            if (right.fact.subject, right.fact.predicate) == (spec.intermediate, spec.predicate):
                yield left, right


def retrieve(store, user, query, spec, variant, dense, *, fact_budget, context_chars):
    records = records_at(store, user, query)
    by_id = {r.fact.fact_id: r for r in records}
    if variant != "B0":
        predicates = {spec.predicate, "participates_in"} if spec.operation == "graph" else {spec.predicate}
        records = tuple(r for r in records if r.fact.predicate in predicates and (
            r.fact.subject in {spec.subject, spec.intermediate}) and (
            r.fact.retired_at is None if query.valid_at is None else r.fact.contains(query.valid_at) is not False))
    ranking = dense.rank(query.question, {r.fact.fact_id: json.dumps(r.context(), ensure_ascii=False, sort_keys=True) for r in records})
    order = [by_id[item.fact_id] for item in ranking]
    selected, selected_ids, rejected = [], set(), []

    def add(group):
        proposed = selected + [r for r in group if r.fact.fact_id not in selected_ids]
        size = len(json.dumps([r.context() for r in proposed], ensure_ascii=False, sort_keys=True, separators=(",", ":")))
        if len(proposed) > fact_budget or size > context_chars:
            rejected.append({"fact_ids": [r.fact.fact_id for r in group], "reason": "evidence_budget"})
            return False
        selected[:] = proposed
        selected_ids.update(r.fact.fact_id for r in group)
        return True

    routes = []
    if spec.operation == "graph" and variant in {"Ours", "Ours_no_path_time"}:
        if variant == "Ours":
            snapshot = GraphProjector(store).refresh(user, known_at=query.known_as_of)
            answer = EvidenceReasoner(snapshot).query(PathQuery(start="user", mode=_filter(query).mode,
                day=query.valid_at, max_hops=2, bidirectional=False,
                predicates=frozenset({"participates_in", spec.predicate})))
            for path in answer.certain + answer.uncertain:
                ids = [s.edge.revision.fact.fact_id for s in path.steps]
                if len(ids) == 2 and all(fid in by_id for fid in ids):
                    pair = tuple(by_id[fid] for fid in ids)
                    if next(_pairs(pair, spec), None) and _path_allowed([r.fact for r in pair], query):
                        routes.append(pair)
        else:
            # Evaluation-only ablation: preserve sources, condition/modal gates,
            # system retirement and connectivity; bypass only path date checks.
            routes = [pair for pair in _pairs(tuple(by_id.values()), spec)
                      if _path_allowed([r.fact for r in pair], query, disable_time=True)]
        ranks = {r.fact.fact_id: i for i, r in enumerate(order)}
        routes.sort(key=lambda pair: (ranks.get(pair[-1].fact.fact_id, len(order)), tuple(r.fact.fact_id for r in pair)))
        for pair in routes:
            add(pair)  # all intermediate facts count, atomically
    for record in order:
        add((record,))
    return tuple(selected), {"fact_budget": fact_budget, "context_char_budget": context_chars,
        "selected_fact_count": len(selected), "context_chars": len(json.dumps([r.context() for r in selected], ensure_ascii=False, sort_keys=True, separators=(",", ":"))),
        "rejected": rejected, "graph_route_candidates": len(routes)}


def compose(query, spec, records, variant):
    """Identical bounded answer composition; only the named path ablation differs."""
    paths = []
    if spec.operation == "graph":
        usable = []
        for pair in _pairs(records, spec):
            facts = [r.fact for r in pair]
            if _path_allowed(facts, query, disable_time=variant == "Ours_no_path_time"):
                usable.extend(pair)
                # True/False/None reports validity independently of ablation.
                from types import SimpleNamespace
                check = assess_edges(tuple(SimpleNamespace(revision=SimpleNamespace(fact=f)) for f in facts), _filter(query))
                paths.append({"fact_ids": [f.fact_id for f in facts], "connected": True,
                              "temporal_state": check["state"] if check else "invalid",
                              "dates": [[str(f.valid_from) if f.valid_from else None, str(f.valid_to) if f.valid_to else None] for f in facts],
                              "conditions": [f.condition for f in facts], "directions": ["forward", "forward"]})
        values = sorted({r.fact.object for r in usable if r.fact.predicate == spec.predicate})
        evidence = {e for r in usable for e in r.event_ids}
        kind, value = ("SCALAR", values[0]) if len(values) == 1 else ("UNKNOWN", None)
    else:
        usable = [r for r in records if r.fact.subject == spec.subject and r.fact.predicate == spec.predicate
                  and r.fact.condition is None and "plan" not in r.fact.modality
                  and (r.fact.contains(query.valid_at) is True if query.valid_at else r.fact.retired_at is None)]
        values = sorted({r.fact.object for r in usable})
        evidence = {e for r in usable for e in r.event_ids}
        if not values:
            kind, value = "UNKNOWN", None
        elif spec.operation == "set":
            kind, value = "SET", values
        elif spec.operation == "count":
            kind, value = "INTEGER", len(values)
        elif len(values) != 1:
            kind, value = "UNKNOWN", None
        elif spec.operation == "integer":
            import re
            numeric = re.fullmatch(r"(\d{4})(?:年)?", values[0])
            kind, value = ("INTEGER", int(numeric[1])) if numeric else ("UNKNOWN", None)
        else:
            kind, value = "SCALAR", values[0]
    return kind, value, tuple(sorted(evidence)), paths


def answer_case(store, user, case, variant, dense, *, fact_budget, context_chars, failure=None):
    started = perf_counter()
    query, citation_map = case.model_input()
    spec = parse_query(query)
    trace = {"query_id": case.query_id, "spec": spec.model_dump(mode="json"), "selected": [], "paths": []}
    payload = {}
    try:
        if spec.operation == "unsupported":
            payload = {"status": "not_supported", "error_code": spec.reason}
        elif failure:
            payload = {"status": failure[0], "error_code": failure[1]}
        else:
            selected, budget = retrieve(store, user, query, spec, variant, dense, fact_budget=fact_budget, context_chars=context_chars)
            kind, value, ids, paths = compose(query, spec, selected, variant)
            if kind == "UNKNOWN":
                explanation = explain_unknown(store, user, query, spec, selected, records_at(store, user, query),
                    fact_budget=fact_budget, context_chars=context_chars)
                trace["unknown_explanation"] = explanation
                ids = tuple(explanation["event_ids"])
            if not set(ids) <= set(citation_map):
                raise ValueError("answer provenance exceeds visible evidence")
            payload = {"status": "ok", "answer_kind": kind, "value": value,
                       "evidence_event_ids": tuple(citation_map[e] for e in ids)}
            if kind == "UNKNOWN":
                payload.update(explanation=explanation["message"], uncertainty_reason=explanation["category"])
            trace.update(selected=[r.context() for r in selected], paths=paths, budget=budget)
    except ModelCallError as error:
        payload = {"status": failure_status(error.code), "error_code": error.code}
    except ValueError:
        payload = {"status": "protocol_error", "error_code": "state_or_evidence_validation_failed"}
    prediction = QueryPrediction(query_id=case.query_id, elapsed_ms=(perf_counter() - started) * 1000, **payload)
    return prediction, trace


class ScopedAnalyzer:
    def __init__(self, analyzer, ledger):
        self.analyzer, self.ledger = analyzer, ledger

    def analyze(self, *args):
        with self.ledger.scope("relations"):
            return self.analyzer.analyze(*args)


class FixedExtraction:
    def __init__(self, result):
        self.result = result

    def extract(self, episode):
        return self.result


def structured_prepare(episode, annotation, store):
    candidates, requests = [], []
    old = store.list_latest(episode.user_id)
    for index, raw in enumerate(annotation["memories"]):
        memory = ExtractedMemory.model_validate_json(json.dumps(raw["memory"], ensure_ascii=False))
        if memory.evidence_text not in episode.source_text or memory.object not in memory.evidence_text:
            raise ValueError("ungrounded manual extraction")
        extracted = make_candidate(episode, memory, index)
        candidates.append(extracted)
        peers = [f for f in old if f.subject == extracted.fact.subject and f.predicate == extracted.fact.predicate]
        target = next((f for f in peers if f.object == raw.get("target_object") and f.retired_at is None), None)
        analysis = SemanticAnalysis(intent=raw.get("intent", "assert"), uncertain=extracted.uncertain,
            target_fact_id=target.fact_id if target else None,
            evidence_text=memory.evidence_text if raw.get("intent", "assert") in {"replace", "correct", "cancel"} else None,
            relations=tuple(RelationAssessment(
                fact_id=f.fact_id, relation="equivalent" if f.object == extracted.fact.object else "different") for f in peers))
        requests.append(IngestRequest(request_id=f"{episode.episode_id}:{index:03}", episode=episode,
                        candidate=extracted.fact, analysis=analysis, processed_at=episode.recorded_at,
                        extraction_evidence=extracted.evidence))
    return ExtractedEpisode(tuple(candidates), ()), PreparedEpisode(requests=tuple(requests), attempts=())


def run_scenario(row, config, embedding, *, output: Path, ledger, chat=None, fixture=None, fact_budget=3, context_chars=8000):
    """Process each arrival once, query persistent versions at the requested known_at."""
    import re
    cases = requests_from_scenario(row)
    inputs = {case.query_id: case.model_input() for case in cases}
    # Same opaque mapping as QueryCase, independently for every source.
    opaque = {e["event_id"]: "ev_" + sha256(e["event_id"].encode()).hexdigest()[:24] for e in row["events"]}
    source_map = {v: k for k, v in opaque.items()}
    by_checkpoint = {}
    for cp in row["checkpoints"]:
        by_checkpoint.setdefault(cp["after_event_id"], []).append(cp["checkpoint_id"])
    user = "actor_" + sha256(row["scenario_id"].encode()).hexdigest()[:16]
    predictions, traces, states, writes = {v: [] for v in VARIANTS}, {v: [] for v in VARIANTS}, [], []
    failures = {"B0": [], "B2": []}
    output.mkdir(parents=True, exist_ok=True)
    dense = DenseSemanticRetriever(embedding, top_k=10000, query_instruction=config.query_instruction)
    with SQLiteStore(output / "versioned.sqlite3") as store, SQLiteStore(output / "append.sqlite3") as append:
        manager = MemoryManager(store, config.policy)
        for raw_event in row["events"]:
            event_id = opaque[raw_event["event_id"]]
            instant = datetime.fromisoformat(raw_event["recorded_at"])
            episode = Episode(episode_id=event_id, user_id=user, source_type="synthetic_dev",
                              source_text=raw_event["text"], recorded_at=instant, created_at=instant)
            extraction, prepared, error, rejected_attempts = None, None, None, ()
            try:
                if fixture is not None:
                    extraction, prepared = structured_prepare(episode, fixture[raw_event["event_id"]], store)
                else:
                    generator = StructuredGenerator(chat, max_attempts=config.max_attempts)
                    subjects = ("user", *dict.fromkeys(re.findall(r"[“\"]([^”\"]+)[”\"]", episode.source_text)))
                    with ledger.scope("extraction"):
                        extraction = LLMExtractor(generator, config.predicates, subjects=subjects).extract(episode)
                    pipeline = ModelMemoryPipeline(manager, FixedExtraction(extraction),
                        ScopedAnalyzer(LLMSemanticAnalyzer(generator, config.policy), ledger),
                        DenseSemanticRetriever(embedding, top_k=config.top_k, query_instruction=config.query_instruction))
                    with ledger.scope("write_retrieval"):
                        prepared = pipeline.prepare(episode, processed_at=instant)
                outcomes = manager.ingest_batch(prepared.requests)
                writes.extend({"event_id": raw_event["event_id"], "request": request.model_dump(mode="json"),
                               "outcome": outcome.model_dump(mode="json")} for request, outcome in zip(prepared.requests, outcomes))
            except (PipelineError, ModelCallError) as exc:
                code = exc.code
                attempts = getattr(exc, "attempts", ())
                rejected_attempts = attempts
                actual_code = attempts[-1].status if attempts and code == "model_output_rejected" else code
                error = (failure_status(actual_code), actual_code)
            except StructuredOutputError as exc:
                rejected_attempts = exc.attempts
                actual_code = exc.attempts[-1].status
                error = (failure_status(actual_code), actual_code)
            except ValueError:
                error = ("system_error", "ingest_validation_failed")
            if error:
                failures["B2"].append((event_id, error))
                writes.append({"event_id": raw_event["event_id"], "status": error[0], "error_code": error[1],
                               "attempts": [a.model_dump(mode="json") for a in rejected_attempts]})
            if extraction is not None:
                append_candidates(append, episode, extraction, config)
            else:
                failures["B0"].append((event_id, error or ("system_error", "missing_extraction")))
            for cp_id in by_checkpoint.get(raw_event["event_id"], []):
                b2_state = checkpoint_state(store, user)
                shared_hash = sha256(json.dumps(b2_state, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
                states.append({"checkpoint_id": cp_id, "after_event_id": raw_event["event_id"],
                               "B0": checkpoint_state(append, user), "versioned": b2_state,
                               "write_state_sha256": {v: shared_hash for v in VARIANTS if v != "B0"}})
                for case in (c for c in cases if c.checkpoint_id == cp_id):
                    visible = {e.event_id for e in inputs[case.query_id][0].available_evidence}
                    for variant in VARIANTS:
                        state_variant = "B0" if variant == "B0" else "B2"
                        failed = next((failure for eid, failure in failures[state_variant] if eid in visible), None)
                        with ledger.scope("query_retrieval:" + variant):
                            prediction, trace = answer_case(append if variant == "B0" else store, user, case, variant, dense,
                                fact_budget=fact_budget, context_chars=context_chars, failure=failed)
                        predictions[variant].append(prediction)
                        traces[variant].append(trace)
    return {"scenario_id": row["scenario_id"], "source_map": source_map, "states": states, "writes": writes,
            "predictions": predictions, "retrieval": traces}
