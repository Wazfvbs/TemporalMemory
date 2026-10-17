import json
import subprocess
import sys
import shutil
from hashlib import sha256
from pathlib import Path

import pytest

pytest.importorskip("networkx")
pytest.importorskip("pyvis")

from temporal_memory.contracts.graph import PathQuery
from temporal_memory.graph import GraphProjector
from temporal_memory.graph.visualization import export_html
from temporal_memory.memory.manager import MemoryManager
from temporal_memory.reasoning import EvidenceReasoner
from temporal_memory.storage import SQLiteStore


ROOT = Path(__file__).resolve().parents[1]


def test_html_is_offline_and_untrusted_fact_text_cannot_escape_script(manager, request_factory, tmp_path):
    label = '</script><img src=x onerror="alert(1)">'
    manager.ingest(request_factory(object=label, source_text=label))
    snapshot = GraphProjector(manager.store).refresh("u1")
    answer = EvidenceReasoner(snapshot).query(PathQuery(start="user", target=label))
    output = export_html(snapshot, tmp_path / "graph.html", answer=answer)
    html = output.read_text(encoding="utf-8")
    assert label not in html and "\\u003c/script\\u003e" in html
    # Verify resource tags, not URL strings inside bundled library code.
    from html.parser import HTMLParser
    class Resources(HTMLParser):
        def __init__(self):
            super().__init__()
            self.external = []
            self.scripts = []
            self.in_script = False
        def handle_starttag(self, tag, attrs):
            self.in_script = tag == "script"
            if tag in {"script", "link", "img", "iframe"}:
                self.external.extend(value for key, value in attrs if key in {"src", "href"})
        def handle_endtag(self, tag):
            if tag == "script":
                self.in_script = False
        def handle_data(self, data):
            if self.in_script:
                self.scripts.append(data)
    resources = Resources()
    resources.feed(html)
    assert not resources.external
    assert "new vis.Network" in html and "unknown_date_boundary" in html
    if shutil.which("node"):
        script = tmp_path / "page-script.js"
        script.write_text(resources.scripts[-1], encoding="utf-8")
        syntax = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True)
        assert syntax.returncode == 0, syntax.stderr
    tampered = answer.model_copy(update={"certain": answer.uncertain, "uncertain": ()})
    with pytest.raises(ValueError, match="match this snapshot"):
        export_html(snapshot, tmp_path / "tampered.html", answer=tampered)


def test_phase4_replay_checks_and_artifacts(tmp_path):
    result = subprocess.run([sys.executable, str(ROOT / "scripts/verify_phase4.py"), "--output", str(tmp_path)],
                            capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["integration_checks_passed"] and all(report["checks"].values())
    assert report["execution_mode"] == "synthetic_manual_no_model"
    assert report["model_quality_verified"] is False
    assert all((tmp_path / name).is_file() for name in ("graph.html", "latest.html", "history.html"))


def test_export_existing_database_is_read_only_and_has_evidence_json(tmp_path, request_factory):
    database = tmp_path / "memory.sqlite3"
    with SQLiteStore(database) as store:
        MemoryManager(store).ingest(request_factory())
    before = sha256(database.read_bytes()).hexdigest()
    with SQLiteStore(database, read_only=True) as store:
        assert len(GraphProjector(store).refresh("u1").edges) == 1
        with pytest.raises(RuntimeError, match="read-only"):
            with store.transaction():
                store.add_episode(request_factory("invalid").episode)
    output = tmp_path / "view.html"
    result = subprocess.run([
        sys.executable, str(ROOT / "scripts/export_graph.py"), "--database", str(database),
        "--user", "u1", "--start", "user", "--output", str(output),
    ], capture_output=True, text=True, encoding="utf-8", cwd=ROOT)
    assert result.returncode == 0, result.stderr
    assert sha256(database.read_bytes()).hexdigest() == before
    assert json.loads(output.with_suffix(".json").read_text(encoding="utf-8"))["uncertain"]


def test_export_missing_database_cannot_create_file(tmp_path):
    missing = tmp_path / "missing.sqlite3"
    result = subprocess.run([
        sys.executable, str(ROOT / "scripts/export_graph.py"), "--database", str(missing),
        "--user", "u1", "--start", "user",
    ], capture_output=True, text=True, cwd=ROOT)
    assert result.returncode != 0 and not missing.exists()
