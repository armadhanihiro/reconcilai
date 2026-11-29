"""Structured evidence from independent business verification."""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class InvariantResult:
    name: str
    passed: bool
    summary: str
    evidence: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class VerificationReport:
    incident_id: str
    run_id: str
    verified_at: str
    checks: tuple[InvariantResult, ...]

    @property
    def passed(self) -> bool:
        return len(self.checks) == 6 and all(check.passed for check in self.checks)

    @property
    def passed_checks(self) -> int:
        return sum(check.passed for check in self.checks)

    @property
    def failed_checks(self) -> int:
        return sum(not check.passed for check in self.checks)

    def to_dict(self) -> dict:
        return {
            "incident_id": self.incident_id,
            "run_id": self.run_id,
            "verified_at": self.verified_at,
            "passed": self.passed,
            "passed_checks": self.passed_checks,
            "failed_checks": self.failed_checks,
            "total_checks": len(self.checks),
            "checks": [asdict(check) for check in self.checks],
        }
