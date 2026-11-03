"""Explicit runtime configuration; secrets are referenced by environment name."""

from __future__ import annotations

from pathlib import Path
import os
from typing import Literal

from pydantic import Field, SecretStr, model_validator

from temporal_memory.contracts import PolicyConfig
from temporal_memory.contracts.inference import GenerationSettings
from temporal_memory.contracts.models import StrictRecord
from temporal_memory.extraction.llm import LLMExtractor, LLMSemanticAnalyzer
from temporal_memory.extraction.pipeline import ModelMemoryPipeline
from temporal_memory.extraction.structured import StructuredGenerator
from temporal_memory.memory import MemoryManager
from temporal_memory.providers.http import HTTPChatBackend, HTTPEmbeddingBackend, HTTPSettings, strict_json
from temporal_memory.providers.local import LocalBGEBackend, LocalQwenBackend
from temporal_memory.retrieval.dense import BGE_QUERY_INSTRUCTION, DenseSemanticRetriever


class ProviderSettings(StrictRecord):
    backend: Literal["http", "local"]
    model_id: str
    revision: str | None = None
    base_url: str | None = None
    model_path: str | None = None
    api_key_env: str | None = None
    api_key: SecretStr | None = Field(default=None, exclude=True, repr=False)
    device: str = "cpu"
    timeout_seconds: float = Field(default=30.0, gt=0, le=600)

    @model_validator(mode="after")
    def required_location(self):
        if self.backend == "http":
            if self.base_url is None or self.model_path is not None:
                raise ValueError("http providers require base_url and no model_path")
            self.http_settings()  # validate endpoint before any call
        elif self.model_path is None or self.base_url is not None or self.api_key_env is not None or self.api_key is not None:
            raise ValueError("local providers require model_path and no endpoint or key")
        return self

    def http_settings(self):
        return HTTPSettings(
            base_url=self.base_url, model_id=self.model_id, revision=self.revision,
            api_key_env=self.api_key_env, timeout_seconds=self.timeout_seconds,
            api_key=self.api_key,
        )


class RuntimeSettings(StrictRecord):
    memory_protocol: Literal["legacy-v1", "assertion-v2", "assertion-v3"] = "legacy-v1"
    subjects: tuple[str, ...] = ("user",)
    entity_object_predicates: tuple[str, ...] = ()
    object_kinds: dict[str, Literal["place"]] = Field(default_factory=dict)
    chat: ProviderSettings
    embedding: ProviderSettings
    predicates: dict[str, str] = Field(min_length=1)
    # Closed vocabularies remain the default for old experiments.  Live v3
    # sessions can accept a grounded relation proposed by the model.
    open_relations: bool = False
    policy: PolicyConfig
    generation: GenerationSettings = Field(default_factory=GenerationSettings)
    top_k: int = Field(default=5, ge=1)
    query_instruction: str | None = BGE_QUERY_INSTRUCTION
    max_attempts: int = Field(default=2, ge=1, le=3)


def load_settings(path: str | Path) -> RuntimeSettings:
    path = Path(path).resolve()
    raw = path.read_text(encoding="utf-8")
    strict_json(raw)
    config = RuntimeSettings.model_validate_json(raw)
    # Relative model directories are resolved relative to this configuration.
    for name in ("chat", "embedding"):
        provider = getattr(config, name)
        if provider.model_path is not None:
            resolved = (path.parent / provider.model_path).resolve()
            provider = ProviderSettings.model_validate(provider.model_dump() | {"model_path": str(resolved)})
            config = RuntimeSettings.model_validate(config.model_dump() | {name: provider})
    return config


def build_backends(config: RuntimeSettings):
    if config.chat.backend == "http":
        chat = HTTPChatBackend(config.chat.http_settings(), config.generation)
    else:
        chat = LocalQwenBackend(
            config.chat.model_path, model_id=config.chat.model_id, revision=config.chat.revision,
            device=config.chat.device, settings=config.generation,
        )
    if config.embedding.backend == "http":
        embedding = HTTPEmbeddingBackend(config.embedding.http_settings())
    else:
        embedding = LocalBGEBackend(
            config.embedding.model_path, model_id=config.embedding.model_id,
            revision=config.embedding.revision, device=config.embedding.device,
        )
    return chat, embedding


def load_env_settings(path: str | Path, template: RuntimeSettings) -> RuntimeSettings:
    """Read .env without changing process environment or interpolating secrets.

    Explicit process environment values take precedence over file values.
    """
    path = Path(path)
    if not path.is_file():
        raise ValueError("env file does not exist")
    try:
        from dotenv import dotenv_values
    except ImportError:
        from temporal_memory.providers.base import ModelCallError
        raise ModelCallError("install_services_extra_for_env_files") from None
    values = dict(dotenv_values(path, encoding="utf-8-sig", interpolate=False)) | dict(os.environ)

    def value(name, default=None):
        result = values.get("TEMPORAL_MEMORY_" + name)
        return result if result not in {None, ""} else default

    timeout = float(value("TIMEOUT_SECONDS", "30"))

    def provider(prefix, existing):
        key = value(prefix + "_API_KEY")
        return ProviderSettings(
            backend="http", model_id=value(prefix + "_MODEL", existing.model_id),
            base_url=value(prefix + "_BASE_URL", existing.base_url), revision=value(prefix + "_REVISION"),
            api_key_env="TEMPORAL_MEMORY_" + prefix + "_API_KEY" if key else None,
            api_key=SecretStr(key) if key else None,
            timeout_seconds=float(value(prefix + "_TIMEOUT_SECONDS", str(timeout))),
        )

    generation = GenerationSettings(
        response_mode=value("RESPONSE_MODE", template.generation.response_mode),
        temperature=float(value("TEMPERATURE", str(template.generation.temperature))),
        max_tokens=int(value("MAX_TOKENS", str(template.generation.max_tokens))),
        seed=int(value("SEED", str(template.generation.seed))) if value("SEED", template.generation.seed) is not None else None,
        enable_thinking=(json_boolean(value("ENABLE_THINKING")) if value("ENABLE_THINKING") is not None
                         else template.generation.enable_thinking),
    )
    instruction = values.get("TEMPORAL_MEMORY_QUERY_INSTRUCTION", "auto")
    if instruction == "auto":
        instruction = None if value("BGE_MODEL", template.embedding.model_id).lower().split("/")[-1] == "bge-m3" else template.query_instruction
    elif instruction in {"", "none"}:
        instruction = None
    return RuntimeSettings.model_validate(template.model_dump() | {
        "chat": provider("QWEN", template.chat), "embedding": provider("BGE", template.embedding),
        "generation": generation, "top_k": int(value("TOP_K", str(template.top_k))),
        "max_attempts": int(value("MAX_ATTEMPTS", str(template.max_attempts))),
        "query_instruction": instruction,
    })


def json_boolean(value: str) -> bool:
    if value.lower() not in {"true", "false"}:
        raise ValueError("boolean environment settings must be true or false")
    return value.lower() == "true"


def build_pipeline(store, config: RuntimeSettings, chat, embedding):
    if config.memory_protocol == "assertion-v3":
        from temporal_memory.extraction.layered import LayeredExtractor, LayeredMemoryPipeline
        from temporal_memory.memory.retention import RetentionAnalyzer, RetentionMemoryManager
        generator = StructuredGenerator(chat, max_attempts=config.max_attempts, detailed_feedback=True)
        policy = PolicyConfig.model_validate(config.policy.model_dump() | {"version": "assertion-retention-v3"})
        return LayeredMemoryPipeline(RetentionMemoryManager(store, policy),
            LayeredExtractor(generator, config.predicates, subjects=config.subjects,
                             entity_object_predicates=config.entity_object_predicates, object_kinds=config.object_kinds,
                             open_relations=config.open_relations), RetentionAnalyzer(generator, policy),
            DenseSemanticRetriever(embedding, top_k=config.top_k, query_instruction=config.query_instruction))
    if config.memory_protocol == "assertion-v2":
        from temporal_memory.extraction.assertions import AssertionExtractor, CompatibilityAnalyzer
        from temporal_memory.extraction.durable import DurableMemoryPipeline
        from temporal_memory.memory.compatibility import CompatibilityMemoryManager
        generator = StructuredGenerator(chat, max_attempts=config.max_attempts, detailed_feedback=True)
        policy = PolicyConfig.model_validate(config.policy.model_dump() | {"version": "assertion-compatible-v2"})
        return DurableMemoryPipeline(CompatibilityMemoryManager(store, policy),
            AssertionExtractor(generator, config.predicates, subjects=config.subjects), CompatibilityAnalyzer(generator, policy),
            DenseSemanticRetriever(embedding, top_k=config.top_k, query_instruction=config.query_instruction))
    generator = StructuredGenerator(chat, max_attempts=config.max_attempts)
    return ModelMemoryPipeline(
        MemoryManager(store, config.policy), LLMExtractor(generator, config.predicates),
        LLMSemanticAnalyzer(generator, config.policy), DenseSemanticRetriever(
            embedding, top_k=config.top_k, query_instruction=config.query_instruction,
        ),
    )
