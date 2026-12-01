"""One answer boundary: validate version citations or render retained evidence."""

from .contracts import AnswerResult, EvidencePackage, OperationError
from .events import StageFailure, StageRecorder
from temporal_memory_next.semantic.contracts import AnswerContext, AnswerDraft, AnswerQualification


def _fallback_text(evidence: EvidencePackage) -> str:
    labels = {"fact": "陈述", "preference": "偏好", "plan": "计划", "hypothesis": "假设"}
    lines = []
    for record in evidence.records:
        content = record.content
        qualifiers = [labels[content.modality]]
        if content.polarity != "affirmed":
            qualifiers.append("否定" if content.polarity == "negated" else "极性未知")
        if content.condition:
            qualifiers.append(f"条件：{content.condition}")
        qualifiers.extend(f"{key}：{value}" for key, value in content.context)
        if content.time.valid_from or content.time.valid_to:
            qualifiers.append(f"有效时间：{content.time.valid_from or '未知'} 至 {content.time.valid_to or '未知'}")
        lines.append(f"{content.subject} / {content.relation} / {content.object}（{'；'.join(qualifiers)}）")
    prefix = {"supported": "可引用的记录如下。", "partial": "以下为部分结果，尚不能视为完整列表。",
              "conflicting": "记录存在冲突，暂不能确定唯一结论。", "unknown": "现有证据不足以确定答案。",
              "unsupported": "当前查询不受支持。"}[evidence.status]
    reasons = {q.version_id: q.reason for q in evidence.qualifications}
    identity = [row.content for row in evidence.witnesses if reasons.get(row.current_version_id) == "project_alias_support"]
    for link in identity:
        lines.append(f"项目名称依据：记录将“{link.subject}”与“{link.object}”指认为同一项目。")
    if any(reasons.get(row.current_version_id) != "project_alias_support" for row in evidence.witnesses):
        lines.append("另有相关陈述尚未满足本次查询的资格，不能据此给出确定结论。")
    if evidence.gaps:
        lines.append("信息缺口：" + "、".join(evidence.gaps))
    return "\n".join((prefix, *lines))


def compose_answer(question: str, evidence: EvidencePackage, semantic, *, on_stage=None) -> AnswerResult:
    stages = StageRecorder(on_stage)
    fact_versions = tuple(item.current_version_id for item in evidence.records)
    identity_versions = tuple(q.version_id for q in evidence.qualifications if q.reason == "project_alias_support")
    required = fact_versions + identity_versions
    available = {item.current_version_id: item for item in (*evidence.records, *evidence.witnesses)}
    if evidence.status == "needs_clarification" and "project_alias_conflict" in evidence.gaps:
        with stages.step("clarification") as step:
            links = tuple(available[q.version_id] for q in evidence.qualifications if q.reason == "project_alias_conflict")
            pairs = dict.fromkeys(tuple(sorted((link.content.subject, link.content.object))) for link in links)
            names = "、".join(f"“{left}”与“{right}”" for left, right in pairs)
            citations = tuple(link.current_version_id for link in links)
            result = AnswerResult(question=question, status=evidence.status, evidence=evidence,
                text=f"关于{names}是否为同一项目，已有陈述相互矛盾。请确认这些名称是否指同一个项目。",
                answer_mode="clarification", version_citations=citations,
                memory_citations=tuple(dict.fromkeys(link.memory_id for link in links)),
                source_citations=tuple(dict.fromkeys(sid for link in links for sid in link.supporting_source_ids)))
            step.artifact_ids = citations
        stages.skip("answer")
        return result
    context = AnswerContext(status=evidence.status, facts=evidence.records, witnesses=evidence.witnesses,
        paths=evidence.paths, gaps=evidence.gaps, coverage=evidence.coverage,
        known_as_of=evidence.known_as_of, qualifications=tuple(
            AnswerQualification(version_id=q.version_id, status=q.status, reason=q.reason)
            for q in evidence.qualifications if q.version_id in available))
    draft, error = None, None
    try:
        with stages.step("answer") as step:
            draft = semantic.answer(question, context)
            if not isinstance(draft, AnswerDraft):
                error = "answer_invalid_contract"
            else:
                cited = set(draft.version_citations)
                if not cited <= set(available):
                    error = "citation_outside_evidence"
                elif not cited.issuperset(required):
                    error = "incomplete_evidence_citations"
            if error:
                raise StageFailure(OperationError(code=error, stage="answer", message=error))
            step.artifact_ids = draft.version_citations
    except StageFailure as failure:
        error = failure.error.code
    if error:
        with stages.step("answer_fallback") as step:
            text, mode = _fallback_text(evidence), "fallback"
            citations = required
            step.artifact_ids = citations
    else:
        text, citations, mode = draft.text, tuple(dict.fromkeys(draft.version_citations)), "model"
    return AnswerResult(
        question=question, text=text, status=evidence.status, evidence=evidence,
        version_citations=citations,
        memory_citations=tuple(dict.fromkeys(available[vid].memory_id for vid in citations)),
        source_citations=tuple(dict.fromkeys(sid for vid in citations for sid in available[vid].supporting_source_ids)),
        answer_mode=mode, answer_error=error,
        answer_draft=draft if isinstance(draft, AnswerDraft) else None,
    )
