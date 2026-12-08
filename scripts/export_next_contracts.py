"""Export or check public contracts without opening any user database or model."""

import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from temporal_memory_next import __version__
from temporal_memory_next.adapters.batch_contracts import BatchFileLine, BatchImportReport
from temporal_memory_next.api.routes import create_app
from temporal_memory_next.application.contracts import RunEvent
from temporal_memory_next.evaluation.scorer_contracts import EvaluationReport
from temporal_memory_next.memory.models import ComparisonResult
from temporal_memory_next.retrieval.contracts import QueryBinding
from temporal_memory_next.semantic.contracts import AnswerContext, AnswerDraft
from temporal_memory_next.semantic.remote import ExtractionResponse, ModelQuery


ROOT = Path(__file__).resolve().parents[1]
BUNDLE = "1.5.0"
DEST = ROOT / "docs/contracts" / f"v{BUNDLE}"


def encoded(value):
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def artifacts():
    with TemporaryDirectory(prefix="tm-contract-export-") as directory:
        with patch.dict("os.environ", {"TM_OBSERVE": "0"}):
            with TestClient(create_app(Path(directory) / "memory.sqlite3")) as client:
                spec = client.get("/openapi.json").json()
    files = {"openapi.json": encoded(spec)}
    for model in (ExtractionResponse, ComparisonResult, ModelQuery, QueryBinding,
                  AnswerContext, AnswerDraft, RunEvent):
        files[f"{model.__name__}.schema.json"] = encoded(model.model_json_schema())
    files["BatchFileLine.schema.json"] = encoded(BatchFileLine.model_json_schema(mode="validation"))
    files["BatchImportReport.schema.json"] = encoded(BatchImportReport.model_json_schema(mode="serialization"))
    files["EvaluationReport.schema.json"] = encoded(EvaluationReport.model_json_schema(mode="serialization"))
    versions = {
        "bundle": BUNDLE, "software": __version__, "api": "next-api-v1",
        "runs": "next-runs-v2", "resolution_runs": "next-runs-v3", "events": "next-events-v2",
        "semantic": "next-semantic-v4", "prompts": "next-semantic-prompts-v4", "write": "next-write-v4",
        "evidence": "next-evidence-v7", "read": "next-read-view-v4",
        "observation": "next-observation-v1", "architecture": "next-architecture-v1",
        "evaluation_summary": "next-result-summary-v1", "batch_client": "next-source-batch-v1",
        "independent_scoring": "next-independent-scoring-v1",
    }
    files["manifest.json"] = encoded({"versions": versions,
        "sha256": {name: hashlib.sha256(data.encode("utf-8")).hexdigest() for name, data in files.items()},
        "compatibility": "The public HTTP and semantic schemas match 1.4.0. An independent offline evaluation report is added alongside the original citation-count summary.",
        "evaluation": "Post-execution scoring records applicability, execution, evidence, storage observations, missing checks and resource denominators. Frozen V3 results retain their original protocol."})
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Fail on schema drift; never rewrite snapshots.")
    args = parser.parse_args()
    mismatches = []
    for name, content in artifacts().items():
        path = DEST / name
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != content:
                mismatches.append(name)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8", newline="\n")
    if mismatches:
        raise SystemExit("Contract drift: " + ", ".join(mismatches))
    print(f"Contract bundle {BUNDLE} " + ("matches source" if args.check else "exported"))


if __name__ == "__main__":
    main()
