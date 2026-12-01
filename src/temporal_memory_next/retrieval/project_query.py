"""Working names for semantic lookup; results always refer to the stored versions."""

from dataclasses import dataclass

from temporal_memory_next.memory.models import MemoryView
from temporal_memory_next.memory.project_aliases import PROJECT_ALIAS, AliasLookup, ProjectAliases
from temporal_memory_next.memory.project_scope import project_scoped_content, record_project

from .contracts import QueryNeed


@dataclass
class ProjectQuery:
    name: str
    links: AliasLookup
    need: QueryNeed

    @classmethod
    def for_need(cls, need, visible, sources):
        name = dict(need.context).get("project")
        aliases = ProjectAliases.from_visible(visible, sources=sources)
        links = aliases.lookup(name or need.subject)
        if name:
            return cls(name, links, need)
        if need.subject in aliases or any(
            ("project", need.subject) in row.content.context for row in visible
        ):
            context = (*need.context, ("project", need.subject))
            return cls(need.subject, links, need.model_copy(update={"context": context}))
        return None

    def candidates(self, records, *, disputed=False):
        names = self.links.disputed if disputed else self.links.accepted
        projected = []
        for record in records:
            if disputed and not record_project(record.content, names):
                continue
            if record.content.relation == PROJECT_ALIAS and self.need.relation != PROJECT_ALIAS:
                # Declarations accompany the facts they justify as separate witnesses.
                # Keeping the original row preserves visible_count in the ordinary recall.
                if not disputed:
                    projected.append(record)
                continue
            content = project_scoped_content(record.content, self.name, names)
            projected.append(record if content is record.content else record.model_copy(update={"content": content}))
        return tuple(projected)

    def conflict_witnesses(self, bound_versions: set[str], originals: dict[str, MemoryView]):
        witnesses = {}
        for version in sorted(bound_versions):
            name = record_project(originals[version].content, self.links.disputed)
            for declaration in self.links.disputed.get(name, ()):
                witnesses[declaration.current_version_id] = declaration
        return tuple(witnesses.values())
