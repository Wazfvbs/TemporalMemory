"""Project names used for lookup, without rewriting the committed assertion."""

from collections.abc import Collection

from .models import MemoryContent


def record_project(content: MemoryContent, names: Collection[str]) -> str | None:
    project = dict(content.context).get("project", content.subject)
    return project if project in names else None


def project_scoped_content(content: MemoryContent, requested_name: str, accepted_names: Collection[str]) -> MemoryContent:
    """Express a scoped candidate under the requested name for ranking and binding."""
    project = dict(content.context).get("project", content.subject)
    if project != requested_name and project not in accepted_names:
        return content
    context = dict(content.context)
    if context.get("project") == requested_name and project == requested_name:
        return content
    context["project"] = requested_name
    subject = requested_name if content.subject == project else content.subject
    return content.model_copy(update={"subject": subject, "context": tuple(context.items())})
