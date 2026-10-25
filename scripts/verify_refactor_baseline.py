"""Read-only verification of the frozen source and evidence archives.

Default: check archive hashes and archived entries. --worktree additionally
checks every original source file except the five explicitly updated documents.
No ZIP extraction, database connection, model call or automatic restore occurs.
"""
import argparse
import hashlib
import json
from pathlib import Path
import zipfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(root, receipt, *, worktree=False):
    snapshot = root / receipt["snapshot_dir"]
    manifest_bytes = (snapshot / "manifest.json").read_bytes()
    if digest(manifest_bytes) != receipt["manifest_sha256"]:
        raise ValueError("baseline manifest hash mismatch")
    manifest = json.loads(manifest_bytes)
    for name, expected in manifest["archives"].items():
        if digest((snapshot / name).read_bytes()) != expected:
            raise ValueError("archive hash mismatch: " + name)
    for name, key in (("worktree.zip", "worktree"), ("evidence.zip", "evidence")):
        with zipfile.ZipFile(snapshot / name) as archive:
            if set(archive.namelist()) != {e["path"] for e in manifest[key]}:
                raise ValueError("archive membership mismatch: " + name)
            for entry in manifest[key]:
                data = archive.read(entry["path"])
                if len(data) != entry["bytes"] or digest(data) != entry["sha256"]:
                    raise ValueError("archived entry hash mismatch: " + entry["path"])
    checked = 0
    if worktree:
        allowed = set(receipt["allowed_document_changes"]) | set(receipt.get("allowed_post_freeze_changes", ()))
        for entry in manifest["worktree"]:
            if entry["path"] in allowed:
                continue
            if digest((root / entry["path"]).read_bytes()) != entry["sha256"]:
                raise ValueError("frozen worktree file changed: " + entry["path"])
            checked += 1
    return {"status": "verified", "worktree_files": len(manifest["worktree"]),
            "evidence_files": len(manifest["evidence"]), "unchanged_worktree_files": checked}


def main():
    root = Path(__file__).resolve().parents[1]
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path, default=root / "experiments/refactor/baseline-v1.json")
    parser.add_argument("--worktree", action="store_true")
    args = parser.parse_args()
    receipt = json.loads(args.receipt.read_text(encoding="utf-8"))
    print(json.dumps(verify(root, receipt, worktree=args.worktree), indent=2))


if __name__ == "__main__":
    main()
