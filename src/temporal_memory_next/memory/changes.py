"""The single owner of identity, scope and final revision decisions."""

from datetime import datetime

from .identity import equivalent, same_scope, same_validity
from .models import (ComparisonResult, DeferredProposal, MemoryChange, MemoryChangeSet,
                     MemoryDecision, MemoryProposal, MemoryView, SourceMessage)
from .project_aliases import PROJECT_ALIAS, ProjectAliases, eligible_declaration, grounded_declaration


def needs_comparison(proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> bool:
    if proposal.content.relation == PROJECT_ALIAS:
        return False
    return bool(candidates) and not (
        proposal.explicit_intent in (None, "add", "withdraw")
        and any(equivalent(proposal.content, r.content) for r in candidates)
    )


def propose_change(proposal: MemoryProposal, candidates: tuple[MemoryView, ...], comparison: ComparisonResult,
                   *, recorded_at: datetime, complete: bool = True, sources: tuple[SourceMessage, ...] = ()) -> MemoryDecision:
    def defer(reason):
        return MemoryDecision(deferred=DeferredProposal(proposal=proposal, reason=reason))

    def accept(kind, target: MemoryView | None = None, reason="new_memory", bound=proposal):
        if kind == "merge" and target.already_supported_by(
            proposal.source_id, proposal.content.time.observed_at or proposal.content.time.observed_on
        ):
            return MemoryDecision(already_supported_version_id=target.current_version_id)
        change = MemoryChange(kind=kind, session_id=proposal.session_id, proposal=bound,
                              target_memory_id=target.memory_id if target else None,
                              expected_version_id=target.current_version_id if target else None,
                              reason=reason, recorded_at=recorded_at)
        return MemoryDecision(change_set=MemoryChangeSet(changes=(change,),
                              source_id=proposal.source_id, session_id=proposal.session_id))

    intent = proposal.explicit_intent
    ordinary = intent in (None, "add")
    if proposal.content.relation == PROJECT_ALIAS:
        if not ordinary or not grounded_declaration(proposal):
            return defer("project_alias_declaration_needs_confirmation")
        if not complete:
            return defer("new_identity_candidate_scope_truncated")
        c = proposal.content
        pair = {c.subject, c.object}
        previous = [r for r in candidates if eligible_declaration(r.content)
                    and {r.content.subject, r.content.object} == pair and r.content.polarity == c.polarity]
        if len(previous) > 1:
            return defer("duplicate_identity_ambiguous")
        if proposal.target_memory_id and (not previous or proposal.target_memory_id != previous[0].memory_id):
            return defer("target_disagreement")
        if previous:
            return accept("merge", previous[0], "same_project_declaration_add_source",
                          proposal.model_copy(update={"content": previous[0].content}))
        return accept("add", reason="explicit_project_declaration")
    target_id = comparison.target_memory_id or proposal.target_memory_id
    target = next((r for r in candidates if r.memory_id == target_id), None)
    if target_id and target is None:
        return defer("target_outside_candidates")
    if target is not None and target.content.relation == PROJECT_ALIAS and (
        comparison.relation != "compatible" or not ordinary
    ):
        return defer("target_scope_mismatch")
    if proposal.target_memory_id and comparison.target_memory_id and proposal.target_memory_id != comparison.target_memory_id:
        return defer("target_disagreement")

    exact = [r for r in candidates if equivalent(proposal.content, r.content)]
    if ordinary and exact:
        if len(exact) != 1:
            return defer("duplicate_identity_ambiguous")
        if proposal.target_memory_id and proposal.target_memory_id != exact[0].memory_id:
            return defer("target_disagreement")
        return accept("merge", exact[0], "same_memory_add_source")
    if comparison.relation == "uncertain":
        return defer("semantic_identity_uncertain")

    if target and comparison.relation in ("equivalent", "contradictory") and sources:
        c, old = proposal.content, target.content
        pairs = ((c.subject, old.subject), (dict(c.context).get("project"), dict(old.context).get("project")))
        names = [(a, b) for a, b in pairs if a and b and a != b]
        if names:
            aliases = ProjectAliases.from_visible(candidates, sources=sources)
            if any(aliases.has_declaration(a, b) for a, b in names):
                if ordinary and proposal.target_memory_id is None and complete:
                    return accept("add", reason="preserve_original_project_name")
                return defer("project_revision_requires_literal_scope")

    # A compatible candidate is a comparison reference. Adding a distinct fact
    # keeps the incoming subject, relation and context.
    if ordinary and comparison.relation == "compatible":
        if target is not None:
            content, previous = proposal.content, target.content
            if (content.condition is None) != (previous.condition is None):
                aligned = content.model_copy(update={"condition": previous.condition})
                if equivalent(aligned, previous):
                    return defer("condition_scope_unresolved")
        target = None
    bound = proposal
    if target is not None and comparison.same_identity:
        bound = proposal.model_copy(update={"content": proposal.content.model_copy(update={
            "subject": target.content.subject, "relation": target.content.relation,
        })})

    if intent == "withdraw":
        # A withdrawal identifies the old assertion, including the destination
        # and target time of a plan. Other plans in the same slot may coexist.
        if not complete:
            return defer("change_candidate_scope_truncated")
        if not exact and target is not None and comparison.relation == "equivalent":
            exact = [r for r in candidates if equivalent(bound.content, r.content)]
        if target is not None and target not in exact:
            return defer("withdraw_target_not_equivalent")
        if not exact:
            return defer("explicit_change_target_missing")
        if len(exact) != 1 and proposal.target_memory_id is None:
            return defer("change_target_ambiguous")
        return accept("withdraw", target or exact[0], "explicit_withdraw", bound)

    if target is not None:
        if not same_scope(bound.content, target.content):
            return defer("target_scope_mismatch")
        if bound.content.polarity != target.content.polarity:
            return defer("target_polarity_mismatch")
        if (bound.content.object_type is not None and target.content.object_type is not None
                and bound.content.object_type != target.content.object_type):
            return defer("target_type_mismatch")
        if comparison.relation == "equivalent":
            if not same_validity(bound.content, target.content) or bound.content.target_time != target.content.target_time:
                return defer("equivalent_time_mismatch")
            return accept("merge", target, "semantic_equivalent_add_source", bound)

    if intent in ("correct", "change"):
        if target is None:
            return defer("explicit_change_target_missing")
        if not complete:
            return defer("change_candidate_scope_truncated")
        peers = [r for r in candidates if same_scope(bound.content, r.content)]
        if len(peers) != 1 and proposal.target_memory_id is None:
            return defer("change_target_ambiguous")
        if intent == "correct" and comparison.relation != "contradictory":
            return defer("correction_relation_unresolved")
        return accept({"correct": "correction", "change": "state_change"}[intent],
                      target, "explicit_" + intent, bound)
    if comparison.relation == "contradictory":
        return defer("conflict_without_explicit_revision")
    if not complete:
        return defer("new_identity_candidate_scope_truncated")
    return accept("add")
