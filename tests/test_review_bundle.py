import base64
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import shutil
from zipfile import ZipFile

import pytest

from temporal_memory.review.bundle import build_bundle


ROOT = Path(__file__).resolve().parents[1]


class Page(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.scripts, self.references, self.csp = [], [], ""
        self.active = None
        self.feed(html)

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.active = {"attrs": attrs, "text": ""}
        if tag == "meta" and attrs.get("http-equiv") == "Content-Security-Policy":
            self.csp = attrs["content"]
        for key in ("src", "href"):
            if attrs.get(key):
                self.references.append(attrs[key])

    def handle_data(self, data):
        if self.active is not None:
            self.active["text"] += data

    def handle_endtag(self, tag):
        if tag == "script" and self.active is not None:
            self.scripts.append(self.active)
            self.active = None


@pytest.fixture
def bundle_root(tmp_path):
    names = ["data/TemporalMemory-Eval-v0.1.0.zip", "experiments/data/source_lock.json",
             "experiments/reports/phase5_ai_review_v1.json", "experiments/annotations/dev_review_v1.json",
             "experiments/annotations/dev_native_units_v1.json", "experiments/annotations/dev_state_units_v1.json",
             "experiments/annotations/dev_inputs_v1.json", "src/temporal_memory/memory/policy.py",
             "src/temporal_memory/evaluation/state_scoring.py", "src/temporal_memory/evaluation/protocol.py"]
    if not (ROOT / names[0]).is_file():
        pytest.skip("optional original archive is absent")
    for name in names:
        destination = tmp_path / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / name, destination)
    return tmp_path


def test_bundle_contains_only_self_contained_html_and_instructions(bundle_root):
    before = {str(p): sha256(p.read_bytes()).hexdigest() for p in bundle_root.rglob("*") if p.is_file()}
    output = build_bundle(bundle_root)
    html = Path(output["html"]).read_bytes()
    with ZipFile(output["zip"]) as archive:
        assert set(archive.namelist()) == {"TemporalMemory-Review-v1.html", "使用说明.txt"}
        assert archive.read("TemporalMemory-Review-v1.html") == html
        assert "导出我的审批" in archive.read("使用说明.txt").decode("utf-8-sig")
    page = Page(html.decode("utf-8"))
    assert all(url.startswith(("#", "data:")) for url in page.references)
    assert all("src" not in script["attrs"] for script in page.scripts)
    assert "connect-src 'none'" in page.csp
    assert "@@" not in html.decode("utf-8")
    assert {name: sha256(Path(name).read_bytes()).hexdigest() for name in before} == before
    assert output["review_units"] == 81


def test_embedded_report_preserves_exact_bytes_and_existing_draft_compatibility(bundle_root):
    result = build_bundle(bundle_root)
    page = Page(Path(result["html"]).read_text(encoding="utf-8"))
    data = json.loads(next(s["text"] for s in page.scripts if s["attrs"].get("id") == "embedded-review"))
    raw = base64.b64decode(data["report_base64"], validate=True)
    assert raw == (bundle_root / "experiments/reports/phase5_ai_review_v1.json").read_bytes()
    assert sha256(raw).hexdigest() == data["report_sha256"] == result["report_sha256"]
    report = json.loads(raw)
    assert report["changes_track_a"] is False and len(report["items"]) == 81
    for script in page.scripts:
        if script["attrs"].get("type") != "application/json":
            digest = base64.b64encode(sha256(script["text"].encode()).digest()).decode()
            assert f"'sha256-{digest}'" in page.csp


@pytest.mark.parametrize("suffix", ["html", "zip"])
def test_bundle_does_not_overwrite_existing_distribution(bundle_root, suffix):
    existing = bundle_root / f"TemporalMemory-Review-v1.{suffix}"
    existing.write_bytes(b"previous reviewer package")
    with pytest.raises(FileExistsError):
        build_bundle(bundle_root)
    assert existing.read_bytes() == b"previous reviewer package"
    other = "zip" if suffix == "html" else "html"
    assert not (bundle_root / f"TemporalMemory-Review-v1.{other}").exists()


def test_stale_source_is_not_silently_packaged_as_current(bundle_root):
    (bundle_root / "src/temporal_memory/memory/policy.py").write_text("# simulated newer code", encoding="utf-8")
    with pytest.raises(ValueError, match="source files changed"):
        build_bundle(bundle_root)
    assert not (bundle_root / "TemporalMemory-Review-v1.zip").exists()
