"""Dependency composition for the independent backend."""

from __future__ import annotations

from pathlib import Path

from .adapters.sqlite import SQLiteStore
from .application.browse import BrowseApplication
from .application.clarifications import ClarificationApplication
from .application.query import QueryApplication
from .application.write import WriteApplication
from .semantic.mock import MockSemanticAdapter


def build_backend(db_path: str | Path = "runs/temporal-memory-next/memory.sqlite3", *,
                  semantic=None, observer=None, retriever=None, embedding=None,
                  candidate_limit: int = 50, write_limit: int = 50, write_compare_limit: int | None = None,
                  list_candidate_limit: int = 200, shortlist_width: int | None = None,
                  vector_cache_size: int = 8192, use_graph: bool = True, write_clock=None):
    from .memory.service import MemoryService
    from .retrieval.search import MemoryRetriever
    from .application.evidence import build_evidence

    if retriever is not None and (embedding is not None or candidate_limit != 50 or write_limit != 50
                                  or write_compare_limit is not None or list_candidate_limit != 200
                                  or shortlist_width is not None or vector_cache_size != 8192):
        raise ValueError("custom_retriever_owns_embedding_and_limits")
    retrieval = retriever if retriever is not None else MemoryRetriever(
        candidate_limit=candidate_limit, write_limit=write_limit, write_compare_limit=write_compare_limit,
        list_candidate_limit=list_candidate_limit, shortlist_width=shortlist_width,
        vector_cache_size=vector_cache_size, embedding=embedding)
    store = SQLiteStore(db_path)
    adapter = semantic or MockSemanticAdapter()
    memory = MemoryService()
    evidence_builder = build_evidence
    if observer:
        store = observer.wrap(store, "I", ("save_source", "read_snapshot", "commit"))
        adapter = observer.wrap(adapter, "S", ("extract", "compare", "interpret", "bind", "answer"))
        memory = observer.wrap(memory, "M", ("select_view", "select_write_view", "needs_comparison",
                                              "propose_change", "apply_change"))
        retrieval = observer.wrap(retrieval, "R", ("find_for_write", "recall"))
        def evidence_builder(**kwargs):
            return observer.call("A.build_evidence", build_evidence, **kwargs)
    return {
        "store": store,
        "semantic": adapter,
        "write": WriteApplication(store=store, semantic=adapter, memory=memory, retriever=retrieval, clock=write_clock),
        "query": QueryApplication(store=store, semantic=adapter, memory=memory, retriever=retrieval,
                                  evidence_builder=evidence_builder, use_graph=use_graph),
        "browse": BrowseApplication(store=store, memory=memory),
        "clarifications": ClarificationApplication(store=store, memory=memory),
    }


def build_runtime(db_path: str | Path, *, semantic=None, observer=None, retriever=None,
                  embedding=None, candidate_limit: int = 50, write_limit: int = 50,
                  write_compare_limit: int | None = None, list_candidate_limit: int = 200,
                  shortlist_width: int | None = None, vector_cache_size: int = 8192, use_graph: bool = True):
    """Compose the local durable runner around the same Python use cases."""
    from .adapters.runs import SQLiteRunStore
    from .application.runs import RunCoordinator

    backend = build_backend(db_path, semantic=semantic, observer=observer, retriever=retriever,
                            embedding=embedding, candidate_limit=candidate_limit, write_limit=write_limit,
                            write_compare_limit=write_compare_limit, list_candidate_limit=list_candidate_limit,
                            shortlist_width=shortlist_width, vector_cache_size=vector_cache_size, use_graph=use_graph)
    path = Path(db_path)
    journal = SQLiteRunStore(path.with_name(path.stem + ".runs.sqlite3"))
    backend["journal"] = journal
    backend["runs"] = RunCoordinator(store=journal, write=backend["write"],
                                     query=backend["query"], observer=observer,
                                     clarifications=backend["clarifications"])
    return backend


def live_backend_options(data_dir: Path, max_requests: int, *, env_file: Path,
                         no_embedding: bool = False) -> dict:
    """Compose bounded live adapters for both the API and the benchmark runner."""
    import os
    from uuid import uuid4

    from dotenv import dotenv_values
    from temporal_memory_next.adapters.model import HttpModelTransport
    from temporal_memory_next.semantic.remote import RemoteSemanticAdapter

    settings = dict(dotenv_values(env_file, encoding="utf-8-sig", interpolate=False)) | dict(os.environ)

    def setting(name, default=None):
        return settings.get("TEMPORAL_MEMORY_" + name) or default

    base_url, model = setting("QWEN_BASE_URL"), setting("QWEN_MODEL")
    if not base_url or not model:
        raise ValueError("Set TEMPORAL_MEMORY_QWEN_BASE_URL and TEMPORAL_MEMORY_QWEN_MODEL in .env or the environment.")
    thinking = setting("ENABLE_THINKING")
    if thinking is not None and thinking.lower() not in ("true", "false"):
        raise ValueError("TEMPORAL_MEMORY_ENABLE_THINKING must be true, false or empty.")

    def positive_integer(name, default):
        try:
            value = int(settings.get(name, default))
            if value >= 1:
                return value
        except (TypeError, ValueError):
            pass
        raise ValueError(f"{name} must be a positive integer.")

    max_attempts = positive_integer("TEMPORAL_MEMORY_MAX_ATTEMPTS", "2")
    vector_cache_size = positive_integer("TEMPORAL_MEMORY_VECTOR_CACHE_SIZE", "65536")
    candidate_limit = positive_integer("TEMPORAL_MEMORY_CANDIDATE_LIMIT", "50")
    list_candidate_limit = positive_integer("TEMPORAL_MEMORY_LIST_CANDIDATE_LIMIT", "80")
    audit_payloads = (settings.get("TEMPORAL_MEMORY_AUDIT_PAYLOADS", "files") or "").strip().lower()
    if audit_payloads not in ("files", "jsonl", "none"):
        raise ValueError("TEMPORAL_MEMORY_AUDIT_PAYLOADS must be files, jsonl or none.")

    write_compare_limit = int(setting("WRITE_COMPARE_LIMIT", "15"))
    if write_compare_limit < 1:
        raise ValueError("TEMPORAL_MEMORY_WRITE_COMPARE_LIMIT must be positive.")
    disabled = setting("DISABLE_EMBEDDING", "0").strip().lower()
    if disabled not in ("0", "false", "off", "no", "1", "true", "on", "yes"):
        raise ValueError("TEMPORAL_MEMORY_DISABLE_EMBEDDING must be a boolean.")
    run_dir = data_dir / "calls" / uuid4().hex
    transport = HttpModelTransport(
        base_url=base_url, model=model, api_key=setting("QWEN_API_KEY", ""),
        audit_dir=run_dir, audit_payloads=audit_payloads, max_requests=max_requests, max_retries=max_attempts - 1,
        max_tokens=int(setting("MAX_TOKENS", "4096")), temperature=float(setting("TEMPERATURE", "0")),
        timeout=float(setting("QWEN_TIMEOUT_SECONDS", setting("TIMEOUT_SECONDS", "60"))),
        enable_thinking=None if thinking is None else thinking.lower() == "true",
    )
    embedding = None
    bge_url = setting("BGE_BASE_URL", "").strip()
    bge_model = setting("BGE_MODEL", "").strip()
    if bge_url and bge_model and not no_embedding and disabled in ("0", "false", "off", "no"):
        from httpx import URL
        from temporal_memory_next.adapters.embedding import CachedEmbeddingAdapter, HttpEmbeddingAdapter

        bge = HttpEmbeddingAdapter(base_url=bge_url, model=bge_model, api_key=setting("BGE_API_KEY", ""),
                                   timeout=float(setting("BGE_TIMEOUT_SECONDS", "30")),
                                   max_requests=int(setting("BGE_MAX_REQUESTS", "500")), audit_dir=run_dir,
                                   max_retries=max_attempts - 1)
        embedding = CachedEmbeddingAdapter(bge, data_dir / "memory.vectors.sqlite3",
                                           model_key=f"{URL(bge.url)} {bge_model}")
    print(f"Live chat model: {model} | max_tokens: {transport.max_tokens} | max_attempts: {max_attempts} | "
          f"embedding: {bge_model if embedding is not None else 'disabled (lexical)'} | "
          f"write_compare_limit: {write_compare_limit} | "
          f"request limit: {max_requests} | data: {data_dir}", flush=True)
    return {"semantic": RemoteSemanticAdapter(transport), "embedding": embedding,
            "candidate_limit": candidate_limit, "list_candidate_limit": list_candidate_limit,
            "write_compare_limit": write_compare_limit, "vector_cache_size": vector_cache_size}
