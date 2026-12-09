"""Audit, judge or compare completed LifeBench replay artifacts."""

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from temporal_memory_next.adapters.model import RequestBudgetExceeded
from temporal_memory_next.evaluation.lifebench_judge import (
    JUDGE_PROMPT_VERSION, SCORE_PROTOCOL, MockJudgeTransport, aggregate_scores, build_judge_transport,
    compare_score_reports, has_prediction, judge_question, load_run_bundle, read_judge_options, summarize_calls,
)


ROOT = Path(__file__).resolve().parents[1]


def _atomic_report(path, value):
    stream = NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
            stream.write("\n")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


@contextmanager
def _score_session(output, meta, resume):
    """The metadata file also provides a process lock, released by the OS after interruption."""
    with (output / "meta.json").open("r+b" if resume else "x+b") as stream:
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise ValueError("Score directory is already in use") from exc
        if resume:
            saved = json.load(stream)
            for key, value in meta.items():
                if saved.get(key) != value or key not in saved:
                    raise ValueError(f"Cannot resume: metadata mismatch for {key}")
        else:
            stream.write((json.dumps(meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            stream.flush()
        yield


def _read_judge_rows(path):
    latest = {}
    if path.exists():
        with path.open("r+b") as stream:
            while line := stream.readline():
                if not line.strip() and line.endswith(b"\n"):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    if line.endswith(b"\n"):
                        raise
                    # An interrupted append is the only corrupt row safe to discard.
                    stream.truncate(stream.tell() - len(line))
                    break
                if not line.endswith(b"\n"):
                    stream.write(b"\n")
                latest[row["question_id"]] = row
    return latest


def _judge_remaining(questions, latest, path, transport):
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for question in questions:
            qid = question["question_id"]
            if latest.get(qid, {}).get("judge_status") in ("judged", "skipped_no_prediction"):
                continue
            row = {"question_id": qid}
            if not has_prediction(question):
                row["judge_status"] = "skipped_no_prediction"
            else:
                ref = question["reference"]
                try:
                    score = judge_question(transport, question=question["question"], ask_time=ref["ask_time"],
                                           reference_answer=ref["answer"], score_points=ref["score_points"],
                                           prediction=question["prediction"])
                except RequestBudgetExceeded:
                    return True
                except Exception as exc:
                    # Only the exception class goes in the score file. Transport details stay in its ledger.
                    row.update(judge_status="judge_error", error_type=type(exc).__name__)
                else:
                    row.update(judge_status="judged", **score)
            stream.write(json.dumps(row, ensure_ascii=False, allow_nan=False) + "\n")
            stream.flush()
            latest[qid] = row
    return False


def _score(args):
    directory, output = args.run_dir.resolve(), args.output.resolve()
    if output == directory or output.is_relative_to(directory / "calls"):
        raise ValueError("Choose a separate score directory outside the original call ledger")
    if args.resume:
        if not (output / "meta.json").is_file():
            raise ValueError("--resume requires an existing score directory with meta.json")
        if args.person_dir is None:
            saved_person = json.loads((output / "meta.json").read_bytes()).get("person_dir")
            args.person_dir = Path(saved_person) if saved_person else None
    elif output.exists() and (not output.is_dir() or any(output.iterdir())):
        raise ValueError("Output directory is not empty; choose a new directory or use --resume")

    mode = args.mode or "offline_only"
    overrides = {"env_file": ROOT / ".env", "model_override": args.judge_model,
                 "base_url_override": args.judge_base_url, "audit_payloads_override": args.audit_payloads}
    model = read_judge_options(**overrides)["model"] if mode == "live" else None
    if mode == "mock":
        model = MockJudgeTransport.model
    bundle = load_run_bundle(directory, person_dir=args.person_dir)
    inputs = bundle["inputs"]
    meta = {"score_protocol": SCORE_PROTOCOL, "judge_prompt_version": JUDGE_PROMPT_VERSION,
            "mode": mode, "judge_model": model,
            "person_dir": str(args.person_dir.resolve()) if args.person_dir else None,
            **{key: inputs[key] for key in ("plan_sha256", "references_sha256", "predictions_sha256")}}
    output.mkdir(parents=True, exist_ok=True)
    with _score_session(output, meta, args.resume):
        rows_path = output / "judge_rows.jsonl"
        latest = _read_judge_rows(rows_path)
        exhausted = False
        if mode == "offline_only":
            rows_path.touch(exist_ok=True)
        else:
            if mode == "mock":
                transport = MockJudgeTransport()
            else:
                transport = build_judge_transport(output, args.max_requests, **overrides)
                if transport.model != model:
                    raise ValueError("Judge model changed while opening the scoring session")
            exhausted = _judge_remaining(bundle["audit"]["questions"], latest, rows_path, transport)
        resources = summarize_calls(output / "calls")["chat"]
        report = aggregate_scores(bundle, latest, judge_meta=meta, judge_calls_summary=resources)
        _atomic_report(output / "scores.json", report)
    rubric = report["rubric"]
    summary = {"mode": mode, "complete": report["judge"]["complete"], "assigned": report["assigned"],
               "judged": report["judged"], "raw_micro_pct": rubric["raw"]["micro_pct"] if rubric else None,
               "strict_micro_pct": rubric["protocol_strict"]["micro_pct"] if rubric else None,
               "raw_macro_pct": rubric["raw"]["macro_pct"] if rubric else None, "output": str(output)}
    print(json.dumps(summary, ensure_ascii=False))
    return int(exhausted or not summary["complete"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--compare", nargs=2, type=Path, metavar=("SCORES_A", "SCORES_B"))
    parser.add_argument("--output", type=Path, help="Score directory, or a new comparison JSON file with --compare")
    parser.add_argument("--run-dir", type=Path, help="Original LifeBench replay directory (read-only)")
    parser.add_argument("--person-dir", type=Path, help="Original dataset directory for historical question types")
    parser.add_argument("--resume", action="store_true")
    modes = parser.add_mutually_exclusive_group()
    for mode in ("offline_only", "mock", "live"):
        modes.add_argument("--" + mode.replace("_", "-"), dest="mode", action="store_const", const=mode)
    parser.add_argument("--max-requests", type=int, help="Budget of physical HTTP attempts for this invocation")
    parser.add_argument("--judge-model")
    parser.add_argument("--judge-base-url")
    parser.add_argument("--audit-payloads", choices=("files", "jsonl", "none"))
    args = parser.parse_args(argv)
    live_options = (args.max_requests, args.judge_model, args.judge_base_url, args.audit_payloads)
    try:
        if args.compare:
            if args.run_dir or args.person_dir or args.resume or args.mode or any(v is not None for v in live_options):
                parser.error("--compare accepts only the two score reports and optional --output")
            result = compare_score_reports(*(json.loads(path.read_bytes()) for path in args.compare))
            document = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                with args.output.open("x", encoding="utf-8") as stream:
                    stream.write(document + "\n")
            print(document)
            return 0
        if not args.run_dir or not args.output:
            parser.error("Scoring requires --run-dir and --output")
        if args.mode == "live":
            if args.max_requests is None or args.max_requests < 1:
                parser.error("--live requires a positive --max-requests")
        elif any(v is not None for v in live_options):
            parser.error("Judge transport options and --max-requests require --live")
        return _score(args)
    except (ValueError, OSError, KeyError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
