import json
from pathlib import Path
from zipfile import ZipFile

import pytest

pytest.importorskip("jsonschema")

from temporal_memory.evaluation.data import ArchiveDataset, PREFIX, audit_archive, strict_loads


ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = ROOT / "data/TemporalMemory-Eval-v0.1.0.zip"
pytestmark = pytest.mark.skipif(not ARCHIVE.is_file(), reason="original optional diagnostic archive is absent")


def changed_archive(tmp_path, transform, member="data/dev.jsonl"):
    target = tmp_path / "mutated.zip"
    with ZipFile(ARCHIVE) as src, ZipFile(target, "w") as dst:
        for item in src.infolist():
            raw = src.read(item)
            if item.filename == PREFIX + member:
                if member.endswith("jsonl"):
                    rows = [json.loads(line) for line in raw.splitlines()]
                    transform(rows)
                    raw = b"".join((json.dumps(row, ensure_ascii=False) + "\n").encode("utf-8") for row in rows)
                else:
                    value = json.loads(raw)
                    transform(value)
                    raw = json.dumps(value).encode()
            dst.writestr(item.filename, raw)
    return ArchiveDataset(target)


def test_original_archive_manifest_schema_and_input_projections():
    dataset = ArchiveDataset(ARCHIVE)
    lock = strict_loads((ROOT / "experiments/data/source_lock.json").read_bytes())
    report = audit_archive(dataset, source_lock=lock)
    assert report["audit_passed"] and report["errors"] == []
    assert report["totals"] == {"scenarios": 140, "events": 560, "checkpoints": 560, "queries": 760}
    assert report["template_families"] == 35 and report["semantic_review_complete"] is False
    assert sum("unresolved_question_placeholder" in item for item in report["warnings"]) == 20
    assert all(set(values["categories"]) == {f"S{i}" for i in range(1, 8)} for values in report["splits"].values())


@pytest.mark.parametrize("mutation,code", [
    (lambda rows: rows[0]["events"][0].update(recorded_at="2026-02-03T10:00:00"), "schema"),
    (lambda rows: rows[0]["checkpoints"][0]["queries"][0].update(known_as_of="2027-01-01T00:00:00+08:00"), "query_cutoff"),
    (lambda rows: rows[0]["checkpoints"][0]["queries"][0]["expected"].update(evidence_event_ids=[rows[0]["events"][-1]["event_id"]]), "future_or_missing_gold_evidence"),
    (lambda rows: rows[0]["events"][0]["claim_annotations"][0].update(source_event_ids=["missing"]), "claim_provenance"),
    (lambda rows: rows[0]["events"][0].update(event_id=rows[0]["events"][1]["event_id"]), "duplicate_id"),
    (lambda rows: rows[0]["gold_decisions"][0].update(affected_claim_ids=[rows[0]["events"][-1]["claim_annotations"][0]["claim_id"]]), "future_decision_target"),
])
def test_independent_auditor_rejects_structural_and_future_leak_mutations(tmp_path, mutation, code):
    report = audit_archive(changed_archive(tmp_path, mutation))
    assert not report["audit_passed"]
    assert any(code in item for item in report["errors"])


def test_blind_gold_injection_is_rejected(tmp_path):
    dataset = changed_archive(tmp_path, lambda rows: rows[0].update(expected="injected"), member="blind/dev.jsonl")
    report = audit_archive(dataset)
    assert "blind_projection_mismatch:dev" in report["errors"]


def test_exported_requests_cannot_add_future_evidence(tmp_path):
    dataset = changed_archive(tmp_path, lambda rows: rows[0]["available_evidence"].append(
        {"event_id": "future", "recorded_at": "2030-01-01T00:00:00+08:00", "text": "未来证据"}),
        member="eval_requests/dev.jsonl")
    assert "eval_requests_mismatch:dev" in audit_archive(dataset)["errors"]


def test_schema_validation_never_resolves_external_references(tmp_path):
    dataset = changed_archive(tmp_path, lambda value: value.update({"$ref": "https://invalid.example/schema"}), member="schema.json")
    with pytest.raises(ValueError, match="external schema"):
        audit_archive(dataset)


def test_template_family_overlap_is_detected(tmp_path):
    family = ArchiveDataset(ARCHIVE).rows("data", "dev")[0]["template_family"]
    dataset = changed_archive(tmp_path, lambda rows: rows[0].update(template_family=family), member="data/validation.jsonl")
    assert any("template_family_overlap" in item for item in audit_archive(dataset)["errors"])


def test_runner_side_reads_only_blind_members(monkeypatch):
    dataset = ArchiveDataset(ARCHIVE)
    original = dataset.read
    accessed = []
    def restricted(name):
        accessed.append(name)
        assert name.startswith("blind/")
        return original(name)
    monkeypatch.setattr(dataset, "read", restricted)
    assert len(dataset.rows("blind", "dev")) == 56
    assert accessed == ["blind/dev.jsonl"]


@pytest.mark.parametrize("text", ['{"x":1,"x":2}', '{"x":NaN}', '{"x":1e999}'])
def test_json_rejects_duplicate_keys_and_nonfinite_values(text):
    with pytest.raises(ValueError):
        strict_loads(text)
