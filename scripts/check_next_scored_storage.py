"""Score an actual SQLite deadline correction and an untouched adjacent preference."""

import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import re

from temporal_memory_next.application.contracts import BrowseRequest, QueryRequest
from temporal_memory_next.bootstrap import build_backend
from temporal_memory_next.memory.models import SourceMessage


ROOT = Path(__file__).resolve().parents[1]
AT = datetime(2026, 4, 1, 9, tzinfo=timezone(timedelta(hours=8)))
SESSION = "storage-audit"
INPUT = (("other", "我喜欢 Python。"), ("first", "岚桥项目截止日是2026-06-10。"),
         ("correct", "岚桥项目截止日有误，截止日期是2026-06-18。"))
QUESTION = "在岚桥项目中，截止日期是哪一天？"


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf8", newline="\n")


def snapshot(browse, cutoff):
    result = browse.browse(BrowseRequest(session_id=SESSION, known_as_of=cutoff))
    storage, history, sources = {}, {}, {}
    for record in result.records:
        slot = {"截止日期": "deadline", "喜欢": "preference"}.get(record.content.relation)
        if slot:
            storage.setdefault(slot, []).append(record.content.object)
        for version in browse.versions(SESSION, record.memory_id, known_as_of=cutoff):
            key = version.source_quote.source_id if version.source_quote else version.version_id
            history[key] = {"value": version.content.object, "kind": version.kind, "version_id": version.version_id}
    for key, _ in INPUT:
        try:
            src = browse.source(SESSION, key, known_as_of=cutoff)
        except KeyError:
            continue
        sources[key] = src.model_dump(mode="json")
    return {"storage": {k: sorted(v) for k, v in storage.items()}, "history": history, "sources": sources,
            "view": result.model_dump(mode="json")}


def predict(output):
    app = build_backend(output / "memory.sqlite3", write_clock=lambda: AT + timedelta(days=10))
    snapshots, receipts = [], []
    for i, (sid, text) in enumerate(INPUT):
        stamp = AT + timedelta(days=i)
        source = SourceMessage(source_id=sid, session_id=SESSION, text=text, message_at=stamp, known_at=stamp)
        receipts.append(app["write"].remember(source).model_dump(mode="json"))
        snapshots.append(snapshot(app["browse"], stamp))
    app = build_backend(output / "memory.sqlite3")
    preds = []
    for i, case_id in ((1, "before-correction"), (2, "after-correction")):
        stamp = AT + timedelta(days=i)
        current = snapshot(app["browse"], stamp)
        answer = app["query"].ask(QueryRequest(session_id=SESSION, reference_at=AT + timedelta(days=7),
                                              known_as_of=stamp, question=QUESTION))
        # Decode only the exact, documented offline renderer for this control.
        # Other wording is explicitly unannotated, including plausible paraphrases.
        match = re.fullmatch(r"记录的截止日期是：(\d{4}-\d{2}-\d{2})。", answer.text)
        pred = {"case_id": case_id, "execution": "COMPLETED", "capability": "SUPPORTED", "status": answer.status,
                "source_citations": list(answer.source_citations), "version_citations": list(answer.version_citations),
                "storage": {"before": snapshots[i - 1]["storage"], "after": current["storage"]},
                "sources": current["sources"], "history": current["history"]}
        if match:
            pred["claims"] = [{"subject": "我", "relation": "截止日期", "value": match[1],
                               "modality": "fact", "polarity": "affirmed"}]
        preds.append(pred)
        save(output / f"{case_id}.json", {"result": answer.model_dump(mode="json"), "snapshot": current})
    save(output / "writes.json", receipts)
    save(output / "predictions.json", preds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--predict-only", action="store_true")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    predict(out)
    if args.predict_only:
        return
    from temporal_memory_next.evaluation.scorer import score_suite
    reference = ROOT / "data/fixtures/next-storage-audit-v1/reference.json"
    refs = json.loads(reference.read_text(encoding="utf8"))["cases"]
    preds = json.loads((out / "predictions.json").read_text(encoding="utf8"))
    report = score_suite(refs, preds, system="public A with offline Mock and reopened SQLite reads",
                         audit={"calls": []})
    save(out / "scores.json", report)
    print(out / "scores.json")
    if any(row["outcome"] != "PASS" for row in report["rows"]) or len(report["rows"]) != len(INPUT) - 1:
        raise SystemExit("Reopened SQLite storage control failed; inspect the saved scores.")


if __name__ == "__main__":
    main()
