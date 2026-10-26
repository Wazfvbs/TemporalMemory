"""Read-only memory-space projection; neither a new writer nor an answer engine."""
from collections import defaultdict
from hashlib import sha256
import json
import re

from temporal_memory.contracts.layered import parse_assertion
from temporal_memory.contracts.temporal import TemporalAnnotation
from temporal_memory.temporal.semantics import TemporalResolver

# Presentation roles, not additional mutual-exclusion or inference rules.
OBJECT_ROLES = {
    "likes": "object", "eats": "food_or_value", "uses": "object",
    "likes_language": "language", "uses_language": "language", "participates_in": "project",
    "office_city": "place", "primary_office_city": "place", "primary_workplace": "place",
    "primary_residence": "place", "training_plan": "activity",
}
CORRECTION = re.compile(r"说错|记错|更正|纠正|之前.{0,30}错")


def _id(kind, *parts):
    return kind + "_" + sha256("\n".join(parts).encode()).hexdigest()[:24]


def _temporal(item, spec):
    if spec.mode != "strict_history":
        return "not_requested"
    assertion = item["assertion"]
    resolution = item.get("state_resolution")
    if resolution:
        if resolution["status"] == "supported":
            return "supported" if resolution["value"] == assertion["memory"]["object"] else "not_selected"
        return resolution["status"]
    if (assertion["memory"]["modality"] not in {"current_fact", "historical_fact"}
            or not item["annotation"] or assertion["polarity"] != "affirmed"
            or assertion["content_status"] != "explicit" or assertion["condition_scope"] == "unknown"
            or set(assertion.get("uncertainty_dimensions", [])) & {"content", "condition", "modality"}
            or (assertion["memory"]["condition"] and assertion["memory"]["condition"] not in spec.satisfied_conditions)):
        return "unknown"
    record = parse_assertion(json.dumps(assertion))
    annotation = TemporalAnnotation.model_validate_json(json.dumps(item["annotation"]))
    # Reuse the shared support definition; no intervals are invented for display.
    return "supported" if any(s.from_day <= spec.valid_on <= s.through_day
                              for s in TemporalResolver._supports(record, annotation)) else "unknown"


def memory_groups(items, store, policy, spec):
    buckets = defaultdict(list)
    for item in items:
        a, m = item["assertion"], item["assertion"]["memory"]
        accepted = [o["accepted_fact_id"] for o in item["storage_actions"] if o.get("accepted_fact_id")]
        canonical = accepted[-1] if accepted else item["id"]
        annotation = item["annotation"] or {}
        # Repeated observations at distinct times remain distinct state evidence.
        observation = annotation.get("observed_at") if m["predicate"] in policy.single_valued_predicates else None
        key = (canonical, m["subject"], m["predicate"], m["object"], m["modality"], m["condition"],
               a["polarity"], a["condition_scope"], m["valid_from"], m["valid_to"], observation,
               item["id"] if a["condition_scope"] == "unknown" else None)
        buckets[key].append(item)
    groups = []
    for members in buckets.values():
        members.sort(key=lambda i: (i["assertion"]["known_at"], i["id"]))
        representative = members[-1]
        a, m = representative["assertion"], representative["assertion"]["memory"]
        outcomes = {o["event"]["update_id"]: o for item in members for o in item["storage_actions"]}
        accepted = any(o.get("accepted_fact_id") for o in outcomes.values())
        r = representative.get("state_resolution")
        selected = bool(r and r["status"] == "supported" and r["value"] == m["object"]
                        and set(r["assertion_ids"]) & {i["id"] for i in members})
        uncertain = (a["content_status"] != "explicit" or a["polarity"] == "unknown"
                     or a["condition_scope"] == "unknown"
                     or bool(set(a.get("uncertainty_dimensions", [])) & {"content", "condition", "modality"}))
        status = "needs_review" if uncertain else "recorded" if accepted or selected else "pending"
        if r and r["status"] == "conflicting":
            status = "conflicting"
        elif spec.mode == "latest_known" and r and r["status"] == "supported" and r["value"] != m["object"]:
            status = "superseded"
        sources = {i["source"]["episode_id"]: i["source"] for i in members}
        group = {**representative, "id": members[0]["id"], "assertion_ids": [i["id"] for i in members],
                 "members": members, "sources": list(sources.values()), "source_count": len(sources),
                 "storage_actions": list(outcomes.values()), "memory_status": status,
                 "temporal_status": _temporal(representative, spec), "corrections": [],
                 "first_known_at": members[0]["assertion"]["known_at"],
                 "last_known_at": members[-1]["assertion"]["known_at"],
                 "object_role": OBJECT_ROLES.get(m["predicate"], "literal")}
        groups.append(group)

    # A grounded correction request can flag an old claim as disputed without
    # accepting the new value or changing stored actions/valid-time boundaries.
    by_fact = defaultdict(list)
    for g in groups:
        ids = {i["assertion"]["memory"]["fact_id"] for i in g["members"]}
        ids.update(o["accepted_fact_id"] for o in g["storage_actions"] if o.get("accepted_fact_id"))
        for identity in ids:
            by_fact[identity].append(g)
    for g in groups:
        for outcome in g["storage_actions"]:
            if outcome["event"]["action"] != "CONFIRM":
                continue
            request = store.get_request(outcome["event"]["update_id"])
            if request is None or request.analysis.intent not in {"correct", "replace"}:
                continue
            evidence = request.analysis.evidence_text
            if (not evidence or evidence not in request.episode.source_text or not CORRECTION.search(evidence)):
                continue
            for old in by_fact.get(request.analysis.target_fact_id, []):
                old_fact = old["assertion"]["memory"]
                if (old["id"] == g["id"] or old_fact["predicate"] != request.candidate.predicate
                        or old_fact["object"] not in evidence or request.candidate.object not in evidence):
                    continue
                link = {"update_id": outcome["event"]["update_id"], "target_memory_id": old["id"],
                        "candidate_memory_id": g["id"], "evidence": evidence,
                        "episode_id": request.episode.episode_id, "status": "pending_review",
                        "subject_changed": old_fact["subject"] != request.candidate.subject,
                        "modality_changed": old_fact["modality"] != request.candidate.modality}
                for target in (g, old):
                    if link not in target["corrections"]:
                        target["corrections"].append(link)
                if old["memory_status"] != "superseded":
                    old["memory_status"] = "correction_pending"
    return sorted(groups, key=lambda g: (g["first_known_at"], g["id"]))


def memory_graph(groups, sid, spec, *, max_memories=100):
    """Claim-centred browsing, independent of the bounded answer path budget."""
    selected = [g for g in groups if not spec.predicates or g["assertion"]["memory"]["predicate"] in spec.predicates]
    total = len(selected)
    nodes, edges = {}, []
    for g in selected[:max_memories]:
        m = g["assertion"]["memory"]
        subject = _id("entity", sid, m["subject"])
        nodes[subject] = {"id": subject, "kind": "entity", "label": m["subject"], "role": "subject"}
        nodes[g["id"]] = {"id": g["id"], "kind": "memory", "memory_id": g["id"], "label": m["object"]}
        common = {"subject": m["subject"], "predicate": m["predicate"], "object": m["object"],
                  "assertion_ids": g["assertion_ids"], "state_status": g["memory_status"],
                  "memory_status": g["memory_status"], "temporal_status": g["temporal_status"],
                  "condition_status": "unknown" if g["assertion"]["condition_scope"] == "unknown" else
                      "unconditional" if not m["condition"] else
                      "satisfied" if m["condition"] in spec.satisfied_conditions else "not_checked",
                  "kind": "assertion_reference", "reasons": ["browse_is_not_a_temporal_proof"]}
        edges.append({**common, "id": _id("reference", subject, g["id"]), "source": subject,
                      "target": g["id"], "display_label": "陈述"})
        if g["object_role"] != "literal":
            target = _id("entity", sid, m["object"])
            nodes.setdefault(target, {"id": target, "kind": "entity", "label": m["object"], "role": g["object_role"]})
            edges.append({**common, "id": _id("reference", g["id"], target), "source": g["id"],
                          "target": target, "display_label": "对象"})
    return {"protocol": "memory-space-v1", "scope": "memory_browse_not_answer_context",
            "query": spec.model_dump(mode="json"), "nodes": list(nodes.values()), "edges": edges,
            "incomplete": total > max_memories, "total_memories": total, "display_limit": max_memories,
            "exclusions": [], "transitions": [], "answer_budget_applied": False}
