"""Run the independent backend's offline release checks and retain their evidence."""

import argparse
import hashlib
import json
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from tempfile import mkdtemp
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]


def sha256(path):
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wave", type=int, choices=range(8), required=True)
    parser.add_argument("--protected", type=Path, action="append", default=[],
                        help="Prior map of repository-relative paths to raw SHA-256; repeat for multiple baselines")
    args = parser.parse_args()
    started = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    runs = ROOT / "runs"
    runs.mkdir(exist_ok=True)
    output = Path(mkdtemp(prefix=f"wave{args.wave}-{started}-", dir=runs))
    print(output, flush=True)
    python = [sys.executable, "-X", "utf8"]
    npm = [shutil.which("npm.cmd") or "npm.cmd", "--prefix", "frontend", "run"]
    tests = sorted(path.relative_to(ROOT).as_posix() for path in (ROOT / "tests").glob("test*.py")
                   if path.name.startswith("test_next") or path.name == "test_temporal_memory_next.py")
    commands = {
        "pytest": [*python, "-m", "pytest", "-q", "--tb=short", f"--junitxml={output / 'pytest.xml'}", *tests],
        "contracts": [*python, "scripts/export_next_contracts.py", "--check"],
        "types": [*npm, "contracts:check"],
        "build": [*npm, "build"],
        "integrity": [*python, "scripts/check_next_integrity.py"],
        "whitespace": ["git", "diff", "--check"],
    }
    report = {"wave": args.wave, "commands": {}, "contracts": {}}
    errors = []
    for name, command in commands.items():
        with (output / f"{name}.log").open("wb") as handle:
            result = subprocess.run(command, cwd=ROOT, stdout=handle, stderr=subprocess.STDOUT)
        report["commands"][name] = {"argv": command, "exit": result.returncode}
        print(name, result.returncode, flush=True)
        if result.returncode:
            errors.append(name)
    junit = output / "pytest.xml"
    if junit.is_file():
        suite = ElementTree.parse(junit).find("testsuite")
        report["pytest"] = {key: int(suite.attrib[key]) for key in ("tests", "failures", "errors", "skipped")}
    for path in sorted((ROOT / "docs/contracts").glob("v*/manifest.json")):
        entries = json.loads(path.read_text(encoding="utf-8"))["sha256"]
        mismatches = [name for name, digest in entries.items()
                      if not (path.parent / name).is_file() or sha256(path.parent / name) != digest]
        report["contracts"][path.parent.name] = {
            "manifest_sha256": sha256(path), "openapi_sha256": entries["openapi.json"],
            "files": len(entries), "mismatches": mismatches,
        }
        errors.extend(mismatches)
    for baseline in args.protected:
        entries = json.loads(baseline.read_text(encoding="utf-8"))
        differences = [name for name, digest in entries.items()
                       if not (ROOT / name).is_file() or sha256(ROOT / name) != digest]
        report.setdefault("protected", []).append({
            "baseline": str(baseline), "files": len(entries), "differences": differences,
        })
        errors.extend(differences)
    report["errors"] = errors
    (output / "verification.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                                             encoding="utf-8", newline="\n")
    return int(bool(errors))


if __name__ == "__main__":
    raise SystemExit(main())
