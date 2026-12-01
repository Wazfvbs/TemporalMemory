"""Direct project identity declarations and their evidence in a visible session."""

from collections import defaultdict
from dataclasses import dataclass
import re

from temporal_memory_next.temporal.models import TimeAnnotation
from .models import MemoryContent, MemoryProposal, MemoryView, SourceMessage, SourceSupport


PROJECT_ALIAS = "project_alias"
_NO_TIME_LIMIT = TimeAnnotation()

# A standalone declaration licenses a cross-name join. Unsupported wording can
# still be retained for clarification. Anchor the whole message so a shortened
# quote inside reported speech cannot give it the authority of a declaration.
_INTRO = r"(?:我确认[：:]?\s*|我\s*(?:\d{1,2}\s*号|之前|先前)\s*说的\s*)?"
_NAME = r'(?:「[^「」]+」|“[^“”]+”|"[^"]+"|[\w]+(?:[.-][\w]+)*)'
_DECLARATION = re.compile(
    rf"{_INTRO}(?P<left>{_NAME})\s*(?:(?:也叫|又名|就是)\s*(?P<alias>{_NAME})"
    rf"|(?:和|与)\s*(?P<right>{_NAME})\s*(?P<relation>是两个项目|是不同的项目|不是同一个项目|是同一个项目))[。.!！]?"
)
# Unquoted clauses can otherwise be swallowed as a name, e.g. “同事说银帆”.
# Names that themselves contain attribution/qualification words can be quoted.
_CLAUSE = re.compile(r"^[我你他她它]|^(?:本人|自己|这|那)(?:个项目)?$|说|转述|告诉|表示|声称|"
                     r"听.*讲|听闻|据.*称|认为|猜|估计|可能|也许|如果|假如|是否|改名|更名|并非|不是|也叫|就是|又名|"
                     r"(?:不|没有|并未|未必|吗|吧)$")


def parse_project_declaration(text: str) -> tuple[str, str, str] | None:
    """Read a standalone identity statement. Complex clauses remain unconfirmed."""
    match = _DECLARATION.fullmatch(text.strip())
    if not match:
        return None
    names = []
    for token in (match["left"], match["alias"] or match["right"]):
        if token[0] in '「“"':
            token = token[1:-1]
        elif _CLAUSE.search(token):
            return None
        names.append(token)
    if names[0] == names[1]:
        return None
    polarity = "affirmed" if match["relation"] in (None, "是同一个项目") else "negated"
    return names[0], names[1], polarity


def match_project_declaration(text: str, left: str, right: str, polarity: str) -> bool:
    """Check source wording against the two literal project names proposed by S."""
    parsed = parse_project_declaration(text)
    return parsed in ((left, right, polarity), (right, left, polarity))


def eligible_declaration(content: MemoryContent) -> bool:
    return (content.relation == PROJECT_ALIAS and content.subject != content.object
            and content.modality == "fact" and content.polarity in ("affirmed", "negated")
            and content.object_type in (None, "project") and content.condition is None
            and not content.context and content.target_time is None and content.time == _NO_TIME_LIMIT)


def grounded_declaration(proposal: MemoryProposal) -> bool:
    c, quote = proposal.content, proposal.evidence
    if not eligible_declaration(c) or proposal.raw_text[quote.start:quote.end] != quote.text:
        return False
    if not match_project_declaration(proposal.raw_text, c.subject, c.object, c.polarity):
        return False
    return (quote.text == proposal.raw_text
            or match_project_declaration(quote.text, c.subject, c.object, c.polarity))


@dataclass
class AliasLookup:
    accepted: dict[str, tuple[MemoryView, ...]]
    disputed: dict[str, tuple[MemoryView, ...]]


class ProjectAliases:
    def __init__(self, pairs):
        self._pairs = pairs

    @classmethod
    def from_visible(cls, records: tuple[MemoryView, ...], *, sources: tuple[SourceMessage, ...] | None = None):
        """The caller supplies the adopted records visible at the knowledge cutoff."""
        pairs = defaultdict(lambda: defaultdict(list))
        originals = {s.source_id: s.text for s in sources} if sources is not None else None
        for record in records:
            c = record.content
            if record.status != "active" or not eligible_declaration(c):
                continue
            if originals is not None:
                # A standalone old view has no reconstructed support. Its original
                # messages can still independently establish an explicit declaration.
                source_ids = record.source_ids if record.direct_support is None else record.supporting_source_ids
                supported = tuple(sid for sid in source_ids if sid in originals
                                  and match_project_declaration(originals[sid], c.subject, c.object, c.polarity))
                if not supported:
                    continue
                # Each retained original explicitly makes the declaration.
                # Legacy rows may have no saved quote, even when the source is known.
                quotes = {entry.source_id: entry.quote for entry in record.direct_support or ()}
                record = record.model_copy(update={
                    "source_ids": supported,
                    "direct_support": tuple(SourceSupport(source_id=sid, quote=quotes.get(sid)) for sid in supported),
                })
            if not record.supporting_source_ids:
                continue
            pairs[c.subject][c.object].append(record)
            pairs[c.object][c.subject].append(record)
        return cls(pairs)

    def lookup(self, name: str) -> AliasLookup:
        result = AliasLookup({}, {})
        for other, records in self._pairs.get(name, {}).items():
            polarities = {record.content.polarity for record in records}
            if "affirmed" in polarities:
                evidence = result.disputed if "negated" in polarities else result.accepted
                evidence[other] = tuple(records)
        return result

    def __contains__(self, name: str) -> bool:
        return name in self._pairs

    def has_declaration(self, first: str, second: str) -> bool:
        return second in self._pairs.get(first, {})
