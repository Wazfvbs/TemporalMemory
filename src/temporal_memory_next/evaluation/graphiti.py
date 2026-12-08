"""Local preflight for a pinned external comparison. Does not import or launch Graphiti."""

from importlib.metadata import PackageNotFoundError, version


class GraphitiAdapter:
    distribution = "graphiti-core"

    def __init__(self, pinned_version=None):
        self.pinned_version = pinned_version

    def common_tasks(self, sources, questions, *, configuration):
        try:
            installed = version(self.distribution)
        except PackageNotFoundError:
            installed = None
        if installed is None:
            status = "not_available"
        elif not self.pinned_version or self.pinned_version != installed:
            status = "version_not_pinned_or_mismatch"
        else:
            status = "requires_backend_and_approved_model_configuration"
        identifiers = {s["source_id"]: s["session_id"] for s in sources}
        if len(identifiers) != len(sources) or any(identifiers.get(q["checkpoint_after_source"]) != q["session_id"] for q in questions):
            raise ValueError("graphiti_common_input_invalid")
        # Fixed version and a compatible live backend are prerequisites for measurement.
        return {"distribution":self.distribution, "installed_version":installed, "pinned_version":self.pinned_version,
                "availability":status, "execution":"NOT_RUN", "capability":None, "capability_review":"not_assessed",
                "model_calls":0, "score":None, "common_configuration":configuration,
                "source_count":len(sources), "question_count":len(questions),
                "tasks":[{"case_id":q["query_id"], "known_as_of":q["known_as_of"],
                          "checkpoint":q["checkpoint_after_source"], "execution":"NOT_RUN"} for q in questions]}
