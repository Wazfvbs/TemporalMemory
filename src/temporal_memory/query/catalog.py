"""Cutoff-filtered query vocabulary; no gold, archive or HTTP dependencies."""


def visible_records(store, sid, cutoff):
    result = []
    for record in store.assertions(sid, known_at=cutoff):
        source = store.get_episode(record.episode_id)
        if (source is not None and source.user_id == sid
                and max(source.recorded_at, source.created_at) <= cutoff):
            result.append(record)
    return result


def read_policy(policy, records):
    """Unknown stored relations are readable, never implicitly single-valued."""
    names = {r.memory.predicate for r in records}
    return policy.model_copy(update={"multi_valued_predicates":
        policy.multi_valued_predicates | (names - policy.single_valued_predicates)})


def object_type(record):
    raw = getattr(record, "raw_memory", {})
    explicit = raw.get("entity_type")
    if explicit:
        return str(explicit).strip().casefold()
    # Frozen legacy predicates explicitly encoded the category. Ordinary
    # likes/uses never imply a type; new records use independent metadata.
    if record.memory.predicate in {"likes_language", "uses_language"}:
        return "programming_language"
    return None


def binding_options(records, policy, descriptions=None):
    """Vocabulary for optional binding, never the input to question interpretation."""
    names = policy.single_valued_predicates | policy.multi_valued_predicates
    return {
        "entities": sorted({"user"} | {v for r in records for v in (r.memory.subject, r.memory.object)}),
        "predicates": {p: (descriptions or {}).get(p, p) for p in sorted(names)},
        "object_types": sorted({object_type(r) for r in records if object_type(r)}),
    }
