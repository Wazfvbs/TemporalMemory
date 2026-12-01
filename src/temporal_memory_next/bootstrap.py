"""Dependency composition for the independent backend."""

from __future__ import annotations

from pathlib import Path

from .adapters.sqlite import SQLiteStore
from .application.browse import BrowseApplication
from .application.query import QueryApplication
from .application.write import WriteApplication
from .semantic.mock import MockSemanticAdapter


def build_backend(db_path: str | Path = "runs/temporal-memory-next/memory.sqlite3", *, semantic=None, observer=None):
    from .memory.service import MemoryService
    from .retrieval.search import MemoryRetriever
    from .application.evidence import build_evidence

    store = SQLiteStore(db_path)
    adapter = semantic or MockSemanticAdapter()
    memory, retrieval = MemoryService(), MemoryRetriever()
    evidence_builder = build_evidence
    if observer:
        store = observer.wrap(store, "I", ("save_source", "read_snapshot", "commit"))
        adapter = observer.wrap(adapter, "S", ("extract", "compare", "interpret", "bind", "answer"))
        memory = observer.wrap(memory, "M", ("select_view", "needs_comparison", "propose_change", "apply_change"))
        retrieval = observer.wrap(retrieval, "R", ("find_for_write", "recall"))
        def evidence_builder(**kwargs):
            return observer.call("A.build_evidence", build_evidence, **kwargs)
    return {
        "store": store,
        "semantic": adapter,
        "write": WriteApplication(store=store, semantic=adapter, memory=memory, retriever=retrieval),
        "query": QueryApplication(store=store, semantic=adapter, memory=memory, retriever=retrieval,
                                  evidence_builder=evidence_builder),
        "browse": BrowseApplication(store=store, memory=memory),
    }


def build_runtime(db_path: str | Path, *, semantic=None, observer=None):
    """Compose the local durable runner around the same Python use cases."""
    from .adapters.runs import SQLiteRunStore
    from .application.runs import RunCoordinator

    backend = build_backend(db_path, semantic=semantic, observer=observer)
    path = Path(db_path)
    journal = SQLiteRunStore(path.with_name(path.stem + ".runs.sqlite3"))
    backend["journal"] = journal
    backend["runs"] = RunCoordinator(store=journal, write=backend["write"],
                                     query=backend["query"], observer=observer)
    return backend
