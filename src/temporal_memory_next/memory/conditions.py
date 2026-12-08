"""Source-grounded premises. A condition describes applicability, never its fulfillment."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class ConditionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, strict=True, json_schema_serialization_defaults_required=True)


class ConditionProposition(ConditionRecord):
    subject: Text
    predicate: Text
    object: Text | None = None
    polarity: Literal["affirmed", "negated"]
    time_scope: Text | None = None
    project_scope: Text | None = None


class Unconditional(ConditionRecord):
    state: Literal["unconditional"]
    basis: Text


class Conditional(ConditionRecord):
    state: Literal["conditional"]
    basis: Text
    proposition: ConditionProposition | None = None


# Null denotes unspecified. A string is a v1.1 archived condition with no
# normalized proposition. Only persisted/domain inputs accept that old shape.
StatedCondition = Annotated[Unconditional | Conditional, Field(discriminator="state")]
StoredCondition = StatedCondition | str | None


def require_condition_basis(condition: StoredCondition, quote: str) -> None:
    if isinstance(condition, (Unconditional, Conditional)) and condition.basis not in quote:
        raise ValueError("condition_basis_not_in_source")


def unresolved_condition(condition: StoredCondition) -> bool:
    return isinstance(condition, str) or (isinstance(condition, Conditional) and condition.proposition is None)


def condition_key(condition: StoredCondition) -> tuple:
    if condition is None:
        return ("unspecified",)
    if isinstance(condition, Unconditional):
        return ("unconditional",)
    if isinstance(condition, Conditional) and condition.proposition is not None:
        return ("conditional", condition.proposition)
    return ("unresolved", condition if isinstance(condition, str) else condition.basis)
