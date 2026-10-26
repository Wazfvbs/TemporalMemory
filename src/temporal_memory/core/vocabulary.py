"""Small, versioned relation vocabulary for the open workbench contract.

Extraction remains open: a model may propose a surface relation that is not in
this table.  This module only normalizes stable aliases and supplies conservative
storage policy hints.  Entity type is deliberately kept on Entity and is never
derived from a relation name.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class RelationSpec:
    name: str
    aliases: tuple[str, ...] = ()
    cardinality: str = "unknown"
    family: str = "unknown"


RELATION_SPECS = (
    RelationSpec("likes", ("喜欢", "喜爱", "偏好", "likes_language"), "multiple", "preference"),
    RelationSpec("eats", ("吃", "喜欢吃", "食用", "爱吃"), "multiple", "activity"),
    RelationSpec("uses", ("使用", "采用", "uses_language"), "multiple", "usage"),
    RelationSpec("participates_in", ("参与", "参加", "加入"), "multiple", "membership"),
    RelationSpec("lives_in", ("居住", "住在", "生活在"), "single", "location"),
    RelationSpec("works_at", ("工作于", "就职于"), "single", "affiliation"),
)

_ALIASES = {alias.casefold(): spec for spec in RELATION_SPECS for alias in (spec.name, *spec.aliases)}


def canonical_relation(value: str) -> str:
    """Return a stable relation key without inventing a relation for unknown text."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("relation must be non-empty")
    spec = _ALIASES.get(value.strip().casefold())
    return spec.name if spec is not None else value.strip()


def relation_cardinality(value: str) -> str:
    canonical = canonical_relation(value)
    return next((spec.cardinality for spec in RELATION_SPECS if spec.name == canonical), "unknown")


def relation_family(value: str) -> str:
    """Return a descriptive family without making unknown relations invalid."""
    canonical = canonical_relation(value)
    return next((spec.family for spec in RELATION_SPECS if spec.name == canonical), "unknown")

