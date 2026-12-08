"""Deterministic semantic adapters for offline development and tests."""

from __future__ import annotations

import re
import json
from datetime import datetime

from temporal_memory_next.memory.identity import matches_context, same_scope
from temporal_memory_next.memory.models import MemoryContent, MemoryProposal, MemoryView, SourceMessage, SourceQuote
from temporal_memory_next.memory.project_aliases import PROJECT_ALIAS, parse_project_declaration
from temporal_memory_next.memory.subject_aliases import SELF_ALIAS, parse_self_declaration
from temporal_memory_next.temporal.parse import parse_time

from .contracts import AnswerContext, AnswerDraft, ComparisonResult, MemoryProposalBatch, QueryNeed, QueryBinding
from temporal_memory_next.retrieval.contracts import BoundPath
from temporal_memory_next.temporal.normalize import association_time_request, normalize_query_time


_OBJECT_SPLIT = re.compile(r"[,，、和以及与]\s*")


class MockSemanticAdapter:
    """Small rule-based adapter; it is a test double, not the production parser."""

    def extract(self, source: SourceMessage) -> MemoryProposalBatch:
        # This offline grammar only extracts declarative clauses. Keep a
        # sentence preceding a question in a mixed message.
        sentences = re.findall(r"[^。！？!?；;]+[。！？!?；;]?", source.text.strip())
        text = "".join(s for s in sentences if not s.endswith(("？", "?")) and "是不是" not in s)
        proposals: list[MemoryProposal] = []
        declaration = parse_project_declaration(text)
        if declaration:
            subject, other, polarity = declaration
            content = MemoryContent(subject=subject, relation=PROJECT_ALIAS, object=other,
                                    object_type="project", polarity=polarity)
        elif self_name := parse_self_declaration(source.text):
            name, polarity = self_name
            content = MemoryContent(subject="我", relation=SELF_ALIAS, object=name,
                                    object_type="person", polarity=polarity)
        else:
            content = None
        if content is not None:
            return MemoryProposalBatch(proposals=(MemoryProposal(
                proposal_id=f"{source.source_id}:p0", session_id=source.session_id, content=content,
                source_id=source.source_id, raw_text=source.text,
                evidence=SourceQuote(source_id=source.source_id, start=0, end=len(source.text), text=source.text),
            ),))
        project = None
        match = re.search(r"在(.{1,40}?)(?:项目|工程)中?[,，、]?", text)
        if match:
            project = match.group(1) + ("项目" if "项目" not in match.group(1) else "")
        if "喜欢" in text:
            tail = text.split("喜欢", 1)[1]
            tail = re.split(r"[。！？；;]", tail)[0]
            tail = re.sub(r"^(?:用|吃)\s*", "", tail).strip()
            for index, value in enumerate(_OBJECT_SPLIT.split(tail)):
                value = re.sub(r"^(?:也|还|先前说的|之前说的|依然)\s*", "", value).strip()
                value = re.sub(r"(?:也)?依然喜欢$", "", value).strip()
                if not value:
                    continue
                polarity = "negated" if text.partition("喜欢")[0].endswith("不") else "affirmed"
                proposals.append(self._proposal(source, index, "喜欢", value, "preference",
                                                context=project, polarity=polarity))
        usage = re.search(r"(?:我|本人)(?:在(.{1,40}?)(?:项目|工程)中)?[，,]?\s*(?:使用|用)\s*([\w.+#-]+)", text, re.I)
        if usage:
            context = project or (usage.group(1) + "项目" if usage.group(1) else None)
            proposals.append(self._proposal(source, len(proposals), "使用", usage.group(2), "fact", context=context))
        project_deadline = re.search(r"(.{1,40}?项目)", text)
        deadline_value = re.search(r"(?:截止日|截止日期)(?:是|为|有误\s*[,，]?\s*截止日(?:期)?是)\s*(\d{4}-\d{2}-\d{2})", text)
        if project_deadline and deadline_value:
            value = deadline_value.group(1)
            intent = "correct" if any(token in text for token in ("更正", "有误", "错误", "改为")) else None
            context = project_deadline.group(1).strip()
            context = re.sub(r"(?:截止日|截止日期).*", "", context).strip()
            proposals.append(self._proposal(source, len(proposals), "截止日期", value, "fact", context=context, intent=intent))
        if not proposals:
            return MemoryProposalBatch(warnings=("mock_adapter_no_pattern",))
        return MemoryProposalBatch(proposals=tuple(proposals))

    def compare(self, proposal: MemoryProposal, candidates: tuple[MemoryView, ...]) -> ComparisonResult:
        for candidate in candidates:
            if candidate.content == proposal.content:
                return ComparisonResult(relation="equivalent", target_memory_id=candidate.memory_id, reason="same_content")
            if same_scope(candidate.content, proposal.content) and proposal.explicit_intent == "correct":
                return ComparisonResult(relation="contradictory", target_memory_id=candidate.memory_id, reason="explicit_correction")
        return ComparisonResult(relation="new", reason="no_matching_memory")

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed:
        text = question.strip()
        relation = "喜欢" if any(token in text for token in ("喜欢", "爱好", "偏好")) else None
        if relation is None and any(token in text for token in ("使用", "用什么", "工具", "语言")):
            relation = "使用"
        wants_list = any(token in text for token in ("哪些", "什么", "列表", "都"))
        context = ()
        match = re.search(r"(?:在|于)(.{1,40}?)(?:项目|工程)(?:中|里)?", text)
        if match:
            context = (("project", match.group(1) + "项目"),)
        mode = "strict_history" if any(token in text for token in ("哪天", "某日", "历史", "当时")) else "latest_known"
        valid_on = None
        date_match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
        if date_match:
            valid_on = date_match.group(1)
            mode = "strict_history"
        object_type = "programming_language" if "编程语言" in text else None
        wants_association = any(token in text for token in ("关联", "参与", "关系", "路径"))
        mode, valid_on = association_time_request(mode, valid_on, question=question,
                                                  association=wants_association, reference_at=reference_at)
        normalized = normalize_query_time(mode=mode, valid_on=valid_on, known_as_of=None, reference_at=reference_at)
        polar_question = re.search(r"是不是喜欢\s*(.+?)[？?。]?$", text)
        return QueryNeed(relation=relation, object=polar_question.group(1).strip() if polar_question else None,
                         context=context, mode=mode, **normalized.model_dump(),
                         wants_list=wants_list, object_type=object_type,
                         wants_association=wants_association)

    def answer(self, question: str, context: AnswerContext) -> AnswerDraft:
        evidence, status = context.facts, context.status
        alias_support = {q.version_id for q in context.qualifications if q.reason == "project_alias_support"}
        citations = tuple(item.current_version_id for item in evidence) + tuple(
            item.current_version_id for item in context.witnesses if item.current_version_id in alias_support
        )
        if not evidence:
            text = "现有证据不足以确定答案。"
            if context.witnesses:
                text += "已有相关陈述，但尚未满足本次查询的资格。"
            if context.gaps:
                text += "信息缺口：" + "、".join(context.gaps)
            return AnswerDraft(text=text, version_citations=tuple(r.current_version_id for r in context.witnesses))
        values = tuple(dict.fromkeys(item.content.object for item in evidence))
        if status == "conflicting":
            return AnswerDraft(text="存在相互冲突的记忆，请核对来源。", version_citations=citations)
        if any(r.content.modality in ("plan", "hypothesis") or r.content.polarity != "affirmed"
               or r.content.condition is not None for r in evidence):
            statements = []
            for record in evidence:
                item = record.content
                role = {"plan": "计划", "hypothesis": "假设", "fact": "事实", "preference": "偏好"}[item.modality]
                basis = getattr(item.condition, "basis", item.condition)
                condition = f"（{basis}）" if basis else ""
                negation = ("不" if item.modality == "preference" else "未") if item.polarity == "negated" else ""
                statement = f"{item.subject}{negation}{item.relation}{item.object}"
                if item.polarity == "unknown":
                    statement = f"尚不清楚是否{statement}"
                statements.append(f"{role}{condition}：{statement}")
            text = "；".join(statements) + "。"
        elif "截止" in question and values:
            text = f"记录的截止日期是：{values[0]}。"
        elif len(values) > 1 or "哪些" in question or "什么" in question:
            text = "记录的内容包括：" + "、".join(values) + "。"
        else:
            text = f"记录为：{values[0]}。"
        if context.gaps:
            text += "信息缺口：" + "、".join(context.gaps)
        return AnswerDraft(text=text, version_citations=citations)

    def bind(self, question, need, candidates):
        """Exact offline fixture. Synonym/alias semantics require recorded responses.

        This does not claim to understand arbitrary natural language.
        """
        if need.wants_association:
            paths = []
            for first in candidates:
                if first.content.subject != need.subject:
                    continue
                if need.object is None or first.content.object == need.object:
                    paths.append(BoundPath(start=need.subject, target=first.content.object,
                                           version_ids=(first.current_version_id,)))
                for second in candidates:
                    if first.content.object == second.content.subject and (need.object is None or second.content.object == need.object):
                        paths.append(BoundPath(start=need.subject, target=second.content.object,
                                               version_ids=(first.current_version_id, second.current_version_id)))
            return QueryBinding(paths=tuple(paths))
        ids = tuple(r.current_version_id for r in candidates if
                    all(expected is None or expected == actual for expected, actual in (
                        (need.subject, r.content.subject), (need.relation, r.content.relation),
                        (need.object, r.content.object)))
                    and matches_context(need.context, r.content.context))
        return QueryBinding(direct_version_ids=ids)

    @staticmethod
    def _proposal(source, index, relation, value, modality, *, context=None, intent=None, polarity="affirmed"):
        start = source.text.find(value)
        quote_text = value
        if polarity != "affirmed":
            start, quote_text = 0, source.text
        quote = SourceQuote(source_id=source.source_id, start=max(start, 0), end=max(start, 0) + len(quote_text), text=quote_text)
        context_items = (("project", context),) if context else ()
        # Explicit types in the offline fixture, not relation-based inference.
        object_type = {"Python": "programming_language", "Go": "programming_language",
                       "Rust": "programming_language", "苹果": "fruit"}.get(value)
        content = MemoryContent(subject="我", relation=relation, object=value, object_type=object_type,
                                 context=context_items, modality=modality, polarity=polarity,
                                 time=parse_time(None, reference_at=source.message_at))
        return MemoryProposal(proposal_id=f"{source.source_id}:p{index}", session_id=source.session_id,
                              content=content, source_id=source.source_id, evidence=quote,
                              explicit_intent=intent, raw_text=source.text)


class RecordedResponseAdapter:
    """Strict replay of normalized task outputs; missing records never call Mock."""

    def __init__(self, responses=None):
        self.responses = dict(responses or {})

    def _read(self, task, key, schema):
        identity = (task, key)
        if identity in self.responses:
            recorded = self.responses[identity]
        elif task == "answer" and key in self.responses:
            recorded = self.responses[key]
        else:
            raise LookupError(f"recorded_response_missing:{task}:{key}")
        if isinstance(recorded, schema):
            return recorded
        return schema.model_validate_json(json.dumps(recorded, ensure_ascii=False))

    def extract(self, source: SourceMessage) -> MemoryProposalBatch:
        return self._read("extract", source.source_id, MemoryProposalBatch)

    def compare(self, proposal, candidates) -> ComparisonResult:
        return self._read("compare", proposal.proposal_id, ComparisonResult)

    def interpret(self, question: str, *, reference_at: datetime) -> QueryNeed:
        return self._read("interpret", question, QueryNeed)

    def bind(self, question: str, need, candidates) -> QueryBinding:
        return self._read("bind", question, QueryBinding)

    def answer(self, question: str, context: AnswerContext) -> AnswerDraft:
        return self._read("answer", question, AnswerDraft)
