"""Source-grounded first-person names in one visible session."""

from collections import defaultdict
from dataclasses import dataclass
import re

from temporal_memory_next.temporal.models import TimeAnnotation
from .models import MemoryContent, MemoryView, SourceMessage
from .project_aliases import _CLAUSE


SELF_ALIAS = "self_alias"
_SELF_RELATIONS = frozenset({SELF_ALIAS, "是", "叫", "姓名", "名字"})
_NO_TIME_LIMIT = TimeAnnotation()
_NAME = r'(?:「[^「」]+」|“[^“”]+”|"[^"]+"|[A-Za-z]+(?: [A-Za-z]+)+|[\w]+(?:[·.-][\w]+)*)'
_DECLARATION = re.compile(
    r"(?:我确认\s*[：:]\s*)?(?P<subject>我的(?:名字|姓名)|我|本人)"
    rf"(?P<verb>就是|不是|不叫|是|叫)\s*(?P<name>{_NAME})\s*[。.!！]?"
)
# A copular sentence can describe a role, qualify another assertion, or
# introduce an action. Such predicates do not declare a person's name.
_CLAUSE_MARKERS = re.compile(
    r"^(?:否|不|很|比较|个|一[个位名种辆份]|在|从|来|去|被|把|要|想|了|为了|因为|负责)|"
    r"的|喜欢|打算|希望|已经|正在|曾经|周[一二三四五六日天]|星期|(?:了|过|呢|么|怎样|怎么样|过来|过去|帮忙)$"
)
# Without a naming subject or quotation, common role predicates and objects
# of 叫 (call/order) cannot establish a literal personal name.
_NON_NAME_NOUN = re.compile(
    r"(?:员|师|者|经理|主任|负责人|学生|医生|同事|司机|乘客|朋友|外卖|出租车)$"
)


def parse_self_declaration(text: str) -> tuple[str, str] | None:
    """Recognize a whole-message declaration. Quoting a name disambiguates it."""
    match = _DECLARATION.fullmatch(text.strip())
    if not match:
        return None
    name = match["name"]
    if name[0] in '「“"':
        name = name[1:-1].strip()
    elif (_CLAUSE.search(name) or _CLAUSE_MARKERS.search(name)
          or match["subject"] in ("我", "本人") and _NON_NAME_NOUN.search(name)):
        return None
    if not name or name == "我":
        return None
    return name, "negated" if match["verb"] in ("不是", "不叫") else "affirmed"


def match_self_declaration(text: str, name: str, polarity: str) -> bool:
    return parse_self_declaration(text) == (name, polarity)


def eligible_self_declaration(content: MemoryContent) -> bool:
    return (content.subject == "我" and content.relation in _SELF_RELATIONS and content.object != "我"
            and content.modality == "fact" and content.polarity in ("affirmed", "negated")
            and content.object_type in (None, "person", "name") and content.condition is None
            and not content.context and content.target_time is None and content.time == _NO_TIME_LIMIT)


@dataclass
class SelfAliases:
    accepted: dict[str, tuple[MemoryView, ...]]
    disputed: dict[str, tuple[MemoryView, ...]]

    @classmethod
    def from_visible(cls, records: tuple[MemoryView, ...], *, sources: tuple[SourceMessage, ...] | None = None):
        """Only adopted declarations and their direct support at the caller's cutoff count."""
        originals = {s.source_id: s.text for s in sources} if sources is not None else None
        by_name = defaultdict(list)
        for row in records:
            c = row.content
            if row.status != "active" or not eligible_self_declaration(c) or not row.supporting_source_ids:
                continue
            if originals is not None and not any(
                sid in originals and match_self_declaration(originals[sid], c.object, c.polarity)
                for sid in row.supporting_source_ids
            ):
                continue
            by_name[c.object].append(row)
        accepted, disputed = {}, {}
        for name, evidence in by_name.items():
            polarities = {row.content.polarity for row in evidence}
            if "affirmed" in polarities:
                group = disputed if "negated" in polarities else accepted
                group[name] = tuple(evidence)
        return cls(accepted, disputed)

    @property
    def names(self) -> tuple[str, ...]:
        return tuple(sorted(self.accepted))
