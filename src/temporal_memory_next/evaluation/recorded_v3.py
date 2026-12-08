"""Read saved raw v3 replies against their archived schema. No live transport."""

import hashlib
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from temporal_memory_next.semantic.model_io import ExtractedAssertion, ExtractionResponse, ModelContent, ModelQuery
from temporal_memory_next.semantic.prompts import build_messages
from temporal_memory_next.semantic.remote import RemoteSemanticAdapter


class _RecordedContent(ModelContent):
    condition: str | None = None


class _RecordedAssertion(ExtractedAssertion):
    content: _RecordedContent


class _RecordedExtraction(ExtractionResponse):
    assertions: tuple[_RecordedAssertion, ...]


class _RecordedQuery(ModelQuery):
    condition: str | None = None


class RecordedV3SemanticAdapter(RemoteSemanticAdapter):
    """Replay one supplied reply per named task, using the v1.1.0 bundle."""

    protocol = "next-semantic-v3"
    prompt_version = "next-semantic-prompts-v3"

    def __init__(self, responses: dict, *, bundle: Path):
        self.responses = responses
        self.bundle = bundle
        self.requests = []
        manifest = json.loads((bundle / "manifest.json").read_text(encoding="utf-8"))
        if manifest["versions"]["bundle"] != "1.1.0" or manifest["versions"]["semantic"] != self.protocol:
            raise ValueError("recorded_v3_bundle_mismatch")
        self.digests = manifest["sha256"]

    @property
    def reserved_answer_tokens(self) -> int:
        return 4096

    def _task(self, task, model, inputs):
        if task not in self.responses:
            raise LookupError(f"recorded_response_missing:{task}")
        path = self.bundle / f"{model.__name__}.schema.json"
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != self.digests[path.name]:
            raise ValueError("recorded_v3_schema_digest_mismatch")
        schema = json.loads(data.decode("utf-8"))
        self.requests.append({"task": task, "payload": {"messages": build_messages(self.protocol, task, schema, inputs)}})
        raw = self.responses[task]
        Draft202012Validator(schema).validate(raw)
        read_model = {"extract": _RecordedExtraction, "interpret": _RecordedQuery}.get(task, model)
        return read_model.model_validate_json(json.dumps(raw, ensure_ascii=False))
