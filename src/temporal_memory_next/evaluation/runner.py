"""Small evaluation runner over public application use cases."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RunResult:
    case_id: str
    output: object


def run_case(case_id, operation):
    return RunResult(case_id=case_id, output=operation())
