"""Reference-based measures over observed annotations and persisted data."""

from collections import Counter
from collections.abc import Mapping
from math import ceil, floor, isfinite
import json


def ratio(numerator=0, denominator=0):
    return {"numerator": numerator, "denominator": denominator,
            "value": numerator / denominator if denominator else None,
            "status": "SCORED" if denominator else "NOT_SCORED"}


def truth(value):
    return ratio(int(value), 1) if value is not None else ratio()


def prf(metrics, prefix, expected, observed):
    if expected is None or observed is None:
        for suffix in ("precision", "recall", "f1"):
            metrics[f"{prefix}.{suffix}"] = ratio()
        return
    tp = len(expected & observed)
    metrics[f"{prefix}.precision"] = ratio(tp, len(observed))
    metrics[f"{prefix}.recall"] = ratio(tp, len(expected))
    metrics[f"{prefix}.f1"] = ratio(2 * tp, len(expected) + len(observed))


def harmonic(precision, recall):
    """Combine micro precision/recall even when alternative groups have different TP counts."""
    pn, pd = precision["numerator"], precision["denominator"]
    rn, rd = recall["numerator"], recall["denominator"]
    den = pn * rd + rn * pd
    if not den:
        return ratio(0, 1) if pd or rd else ratio()
    return ratio(2 * pn * rn, den)


def align_claims(expected, actual):
    """Maximum-weight one-to-one alignment by annotated field agreement (Hungarian)."""
    # Canonical ordering makes equal-weight ties independent of file row order.
    key = lambda c: json.dumps(c, ensure_ascii=False, sort_keys=True)
    left, right = sorted(expected, key=key), sorted(actual, key=key)
    size = max(len(left), len(right))
    left.extend([{}] * (size - len(left)))
    right.extend([{}] * (size - len(right)))
    weights = [[-sum(k in b and b[k] == v for k, v in a.items()) for b in right] for a in left]
    u, v = [0] * (size + 1), [0] * (size + 1)
    assigned, via = [0] * (size + 1), [0] * (size + 1)
    for i in range(1, size + 1):
        assigned[0] = i
        best, used = [float("inf")] * (size + 1), set()
        j = 0
        while True:
            used.add(j)
            row = assigned[j]
            for k in range(1, size + 1):
                if k not in used:
                    reduced = weights[row - 1][k - 1] - u[row] - v[k]
                    if reduced < best[k]:
                        best[k], via[k] = reduced, j
            delta, next_j = min((best[k], k) for k in range(1, size + 1) if k not in used)
            for k in range(size + 1):
                if k in used:
                    u[assigned[k]] += delta
                    v[k] -= delta
                else:
                    best[k] -= delta
            j = next_j
            if assigned[j] == 0:
                break
        while j:
            parent = via[j]
            assigned[j] = assigned[parent]
            j = parent
    return [(left[assigned[j] - 1], right[j - 1]) for j in range(1, size + 1)]


def claim_fields(metrics, expected, observed):
    keys = ("subject", "relation", "value", "modality", "polarity")
    observed_fields = set(keys)
    if expected is not None:
        observed_fields.update(k for row in expected for k in row)
    correct, total = Counter(), Counter()
    if expected is not None and observed is not None:
        for target, prediction in align_claims(expected, observed):
            for key in (target.keys() if target else prediction.keys() & observed_fields):
                total[key] += 1
                correct[key] += key in target and key in prediction and target[key] == prediction[key]
    for field in sorted(observed_fields):
        metrics[f"fact_field.{field}"] = ratio(correct[field], total[field])
    metrics["fact_fields"] = ratio(sum(correct.values()), sum(total.values()))


_ABSENT = object()


def agrees(ref, obs):
    """A reference mapping can explicitly annotate a subset of an observed object."""
    if isinstance(ref, Mapping):
        return isinstance(obs, Mapping) and all(k in obs and agrees(v, obs[k]) for k, v in ref.items())
    if isinstance(ref, list):
        return isinstance(obs, list) and len(ref) == len(obs) and all(agrees(x, y) for x, y in zip(ref, obs))
    return ref == obs


def store_checks(ref, pred, metrics):
    result = {}
    r, p = ref.get("storage"), pred.get("storage")
    counters = Counter()
    known = (r is not None and p is not None and "keys" in r
             and all(isinstance(x.get(t), Mapping) for x in (r, p) for t in ("before", "after")))
    if known:
        for key in set(r["keys"]):
            before, after = (r[t].get(key, _ABSENT) for t in ("before", "after"))
            was, now = (p[t].get(key, _ABSENT) for t in ("before", "after"))
            right = agrees(after, now)
            counters["slots"] += 1
            counters["correct"] += right
            if before is not _ABSENT and agrees(before, was):
                counters["at_risk"] += 1
                # Actual damage requires an observed change away from both the prior
                # correct fields and the expected post-write fields. Missed writes
                # remain post-state errors even when no prior data was overwritten.
                counters["damaged"] += not agrees(before, now) and not right
        result["storage"] = counters["slots"] == counters["correct"]
    elif r is not None:
        result["storage"] = None
    metrics["storage.post_state_correct"] = ratio(counters["correct"], counters["slots"])
    metrics["storage.actual_damage"] = ratio(counters["damaged"], counters["at_risk"])
    for field in ("history", "sources"):
        required, observed = ref.get(field), pred.get(field)
        hits, n = 0, 0
        if isinstance(required, Mapping) and isinstance(observed, Mapping):
            n = len(required)
            hits = sum(k in observed and agrees(v, observed[k]) for k, v in required.items())
            result[field] = hits == n
        elif required is not None:
            result[field] = None
        metrics[f"{field}.completeness"] = ratio(hits, n)
    return result


def path_checks(ref, prediction, metrics):
    graph, paths = ref.get("graph"), prediction.get("paths")
    counts = Counter()
    sufficient = None
    all_legal = None
    if graph is not None and paths is not None:
        edges = graph.get("edges")
        allowed = graph.get("admissible_version_ids")
        visible = ref.get("visible_source_ids")
        groups = graph.get("sufficient_path_groups")
        if groups is None and graph.get("sufficient_paths") is not None:
            groups = [[path] for path in graph["sufficient_paths"]]
        if edges is not None:
            supported = []
            for path in paths:
                ids, nodes = path.get("edge_ids"), path.get("node_ids")
                if ids is None or nodes is None or any(
                    e in edges and not {"source", "target"} <= edges[e].keys() for e in ids
                ):
                    continue
                connected = (bool(ids) and len(nodes) == len(ids) + 1 and
                             all(e in edges and edges[e]["source"] == nodes[i] and edges[e]["target"] == nodes[i + 1]
                                 for i, e in enumerate(ids)))
                counts["paths"] += 1
                counts["connected"] += connected
                if allowed is None or visible is None:
                    continue
                if connected and (not {"version_ids", "memory_ids"} <= path.keys() or any(
                    not {"role", "version_id", "memory_id", "source_ids"} <= edges[e].keys() for e in ids
                )):
                    continue
                legal = (connected and 1 <= len(ids) <= 2 and len(set(nodes)) == len(nodes) and
                         all(edges[e]["role"] == "fact" and edges[e]["version_id"] in allowed and
                             bool(edges[e]["source_ids"]) and set(edges[e]["source_ids"]) <= set(visible) for e in ids)
                         and [edges[e]["version_id"] for e in ids] == path.get("version_ids")
                         and [edges[e]["memory_id"] for e in ids] == path.get("memory_ids")
                         and graph.get("start", nodes[0]) == nodes[0] and graph.get("target", nodes[-1]) == nodes[-1])
                counts["assessed"] += 1
                counts["legal"] += legal
                if legal:
                    supported.append(ids)
            if allowed is not None and visible is not None:
                all_legal = (False if counts["assessed"] != counts["legal"] else
                             True if counts["assessed"] == len(paths) else None)
                if groups is not None:
                    found_group = any(all(p in supported for p in group) for group in groups) if groups else not paths
                    sufficient = True if found_group else False if counts["assessed"] == len(paths) else None
    metrics["path.connected"] = ratio(counts["connected"], counts["paths"])
    metrics["path.legal"] = ratio(counts["legal"], counts["assessed"])
    metrics["path.sufficient"] = truth(sufficient)
    if False in (all_legal, sufficient):
        return False
    return True if all_legal and sufficient else None


def _percentile(values, fraction):
    if not values:
        return None
    values = sorted(values)
    i = (len(values) - 1) * fraction
    return values[floor(i)] + (values[ceil(i)] - values[floor(i)]) * (i - floor(i))


def resource_usage(predictions, audit):
    audit = audit or {}
    calls = audit.get("calls")
    def token_sum(key):
        if calls is None or any(c.get(key) is None for c in calls):
            return None
        if any(type(c[key]) is not int or c[key] < 0 for c in calls):
            raise ValueError(f"invalid_token_count:{key}")
        return sum(c[key] for c in calls)
    it, ot = token_sum("input_tokens"), token_sum("output_tokens")
    ip, op = audit.get("input_price_per_million"), audit.get("output_price_per_million")
    if any(x is not None and (type(x) not in (int, float) or x < 0 or not isfinite(x)) for x in (ip, op)):
        raise ValueError("token_prices_must_be_nonnegative_and_finite")
    cost = (it * ip + ot * op) / 1_000_000 if None not in (it, ot, ip, op) else None
    result = {"calls": None if calls is None else len(calls), "input_tokens": it, "output_tokens": ot,
              "total_tokens": it + ot if it is not None and ot is not None else token_sum("total_tokens"),
              "failed_calls": None if calls is None or any(c.get("failed") is None for c in calls)
              else sum(bool(c["failed"]) for c in calls),
              "cost": cost, "currency": audit.get("currency"), "cost_status": "known" if cost is not None else "unknown"}
    for label, pool in (("case", predictions), ("call", calls or [])):
        times = [item["elapsed_ms"] for item in pool if item.get("elapsed_ms") is not None]
        if any(t < 0 or not isfinite(t) for t in times):
            raise ValueError("elapsed_ms_must_be_nonnegative_and_finite")
        result.update({f"{label}_latency_sample_count": len(times),
                       f"{label}_latency_p50_ms": _percentile(times, .50), f"{label}_latency_p95_ms": _percentile(times, .95)})
    return result
