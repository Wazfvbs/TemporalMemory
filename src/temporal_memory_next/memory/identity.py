"""Memory identity and scope comparisons."""

from __future__ import annotations

from temporal_memory_next.temporal.models import TimeAnnotation
from .conditions import condition_key, unresolved_condition
from .models import MemoryContent


Context = tuple[tuple[str, str], ...]
# These are names of one structured field, not aliases for entities or values.
_CONTEXT_ROLES = {"usage": "purpose", "用途": "purpose"}


def _context_fields(context: Context) -> dict[str, frozenset[str]]:
    values: dict[str, set[str]] = {}
    for key, value in context:
        role = _CONTEXT_ROLES.get(key, key)
        values.setdefault(role, set()).add(value)
    return {role: frozenset(items) for role, items in values.items()}


def matches_context(required: Context, actual: Context) -> bool:
    """A partial query must agree on all values of every requested role."""
    return _context_fields(required).items() <= _context_fields(actual).items()


def _scope_key(content: MemoryContent) -> tuple:
    return (content.subject, content.relation, frozenset(_context_fields(content.context).items()),
            condition_key(content.condition), content.modality)


def identity_key(content: MemoryContent) -> tuple:
    return (*_scope_key(content), content.object, content.object_type,
            content.polarity, content.target_time)


def same_scope(left: MemoryContent, right: MemoryContent) -> bool:
    return not unresolved_condition(left.condition) and _scope_key(left) == _scope_key(right)


def equivalent(left: MemoryContent, right: MemoryContent) -> bool:
    return (not unresolved_condition(left.condition)
            and identity_key(left) == identity_key(right) and same_validity(left, right))


def _validity_key(time: TimeAnnotation) -> tuple:
    # T has already normalized any supported boundary. Preserve the evidence
    # for unresolved bounds so two different unknown periods cannot collapse.
    unresolved = frozenset(
        claim for claim in time.claims
        if (claim.role == "valid_from" and time.valid_from is None)
        or (claim.role == "valid_to" and time.valid_to is None)
    )
    legacy_expression = time.expression if not time.claims and time.uncertainty != "none" else None
    return time.valid_from, time.valid_to, time.uncertainty, unresolved, legacy_expression


def same_validity(left: MemoryContent, right: MemoryContent) -> bool:
    return _validity_key(left.time) == _validity_key(right.time)
