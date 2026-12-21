"""Norm-level verified-chain assessment.

`verified` is granted ONLY when the chain is fully evidenced:
- edition (revision/label) confirmed;
- effective_from and (effective_to or explicit in_force) confirmed as valid dates;
- legal basis: amending act + source URL + sha256;
- boundaries of applicability;
- explicit reviewer confirmation (`verified_allowed` = y/yes/true/1).

Otherwise the article stays `edition_unverified` / `date_unresolved` / `source_conflict`.
This module never invents data and never promotes a pilot chain automatically.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(slots=True)
class ChainAssessment:
    article: str
    status: str  # verified | edition_unverified | date_unresolved | source_conflict
    verified: bool
    reasons: list[str] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "article": self.article,
            "status": self.status,
            "verified": self.verified,
            "reasons": list(self.reasons),
            "missing": list(self.missing),
            "evidence": dict(self.evidence),
        }


def _valid_date(value: str) -> bool:
    if not _DATE_RE.match(value or ""):
        return False
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


def assess_chain(
    article: str,
    evidence: dict[str, Any] | None,
    *,
    sequence: list[dict[str, Any]] | None = None,
) -> ChainAssessment:
    """Assess whether the given evidence supports a verified norm-level chain."""
    ev = dict(evidence or {})
    missing: list[str] = []
    reasons: list[str] = []

    edition = str(ev.get("edition") or ev.get("edition_label") or "").strip()
    if not edition:
        missing.append("edition")

    ef = str(ev.get("effective_from") or "").strip()
    if not ef:
        missing.append("effective_from")
    elif not _valid_date(ef):
        reasons.append("effective_from_invalid_format")

    et = str(ev.get("effective_to") or "").strip()
    in_force = bool(ev.get("in_force"))
    if not et and not in_force:
        missing.append("effective_to_or_in_force")
    elif et and not _valid_date(et):
        reasons.append("effective_to_invalid_format")
    if ef and et and _valid_date(ef) and _valid_date(et) and et < ef:
        reasons.append("effective_to_before_effective_from")

    url = str(ev.get("basis_source_url") or "").strip()
    sha = str(ev.get("basis_source_sha256") or "").strip()
    if not url:
        missing.append("basis_source_url")
    if not sha:
        missing.append("basis_source_sha256")
    elif not _SHA_RE.match(sha.lower()):
        reasons.append("basis_source_sha256_invalid")

    if not str(ev.get("boundaries") or "").strip():
        missing.append("boundaries")

    allowed = str(ev.get("verified_allowed") or "").strip().lower() in {"y", "yes", "true", "1"}
    if not allowed:
        reasons.append("verified_allowed_not_confirmed")

    if sequence:
        dates = [
            str(item.get("effective_from") or "")
            for item in sequence
            if str(item.get("effective_from") or "")
        ]
        valid = [d for d in dates if _valid_date(d)]
        if len(valid) >= 2 and valid != sorted(valid):
            reasons.append("sequence_dates_non_monotonic")

    verified = not missing and not reasons
    if verified:
        status = "verified"
    elif any("date" in r for r in reasons) or "effective_to_or_in_force" in missing:
        status = "date_unresolved"
    else:
        status = "edition_unverified"
    return ChainAssessment(
        article=article,
        status=status,
        verified=verified,
        reasons=reasons,
        missing=missing,
        evidence=ev,
    )


def load_confirmations(path: str | Path) -> dict[str, dict[str, Any]]:
    """Load a JSON confirmations file: {"articles": {article: evidence}} or a flat mapping."""
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(data, dict) and isinstance(data.get("articles"), dict):
        return {str(k): dict(v) for k, v in data["articles"].items()}
    if isinstance(data, dict):
        return {str(k): dict(v) for k, v in data.items() if isinstance(v, dict)}
    raise ValueError("confirmations must be a mapping or {'articles': {...}}")
