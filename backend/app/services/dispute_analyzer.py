"""Deterministic dispute analyzer (Phase 4, D3).

Rule-first module: builds dispute candidates from party positions, facts and
evidence links. No LLM, no DB, no I/O. The same input always produces the same
result.

Invariants (enforced here, not by callers):
- no dispute without references (positions + evidence/fact anchors);
- no dispute without two sides;
- no dispute without an actual conflict signal;
- cross-case mixing is forbidden;
- confidence is a heuristic score, not proof.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final

ALLOWED_DISPUTE_TYPES: Final[frozenset[str]] = frozenset(
    {"factual", "legal", "evidentiary", "procedural", "mixed"}
)
ALLOWED_STATUSES: Final[frozenset[str]] = frozenset(
    {
        "not_disputed_by_parties",
        "disputed",
        "partially_disputed",
        "insufficient_information",
        "conflicting_evidence",
        "requires_human_review",
    }
)

# Position kinds that signal disagreement with the subject/claim.
_CONFLICT_KINDS: Final[frozenset[str]] = frozenset(
    {"objection", "denial", "dispute", "contradiction", "counterclaim"}
)
# Position kinds that signal an explicit admission/agreement.
_ADMISSION_KINDS: Final[frozenset[str]] = frozenset({"admission", "agreement"})
# Position kinds that assert a claim/position.
_ASSERTION_KINDS: Final[frozenset[str]] = frozenset(
    {"claim", "assertion", "allegation", "procedural_request", "explanation", "other"}
)

_TYPE_PREFIXES: Final[tuple[tuple[str, str], ...]] = (
    ("legal:", "legal"),
    ("procedural:", "procedural"),
    ("evidentiary:", "evidentiary"),
    ("factual:", "factual"),
    ("mixed:", "mixed"),
)


def _clean_text(value: str | None) -> str:
    if value is None:
        return ""
    return " ".join(value.strip().split())


def _normalize_key(value: str) -> str:
    return _clean_text(value).casefold()


def _get_id(item: Any, *names: str) -> str:
    """Read an identifier from a dataclass/object or mapping."""
    if isinstance(item, Mapping):
        for name in names:
            raw = item.get(name)
            if raw is not None:
                text = str(raw).strip()
                if text:
                    return text
        return ""
    for name in names:
        if hasattr(item, name):
            raw = getattr(item, name)
            if raw is not None:
                text = str(raw).strip()
                if text:
                    return text
    return ""


def _get_case_id(item: Any) -> str:
    return _get_id(item, "case_id")


@dataclass(frozen=True, slots=True)
class PartyPositionInput:
    """Normalized party position used for dispute analysis.

    This is a service-layer input, not a DB model. Callers map ORM/DTO objects
    into this shape before analysis.
    """

    position_id: str
    case_id: str
    party_role: str
    position_kind: str
    subject_key: str
    subject_matter: str
    text: str = ""
    evidence_ids: tuple[str, ...] = ()
    fact_ids: tuple[str, ...] = ()
    dispute_type: str = "factual"

    def normalized_subject_key(self) -> str:
        return _normalize_key(self.subject_key) or _normalize_key(self.subject_matter)

    def normalized_party_role(self) -> str:
        return _normalize_key(self.party_role) or "other"

    def normalized_kind(self) -> str:
        return _normalize_key(self.position_kind) or "other"

    def normalized_dispute_type(self) -> str:
        value = _normalize_key(self.dispute_type)
        return value if value in ALLOWED_DISPUTE_TYPES else "factual"


@dataclass(frozen=True, slots=True)
class DisputeCandidate:
    """Deterministic dispute candidate produced by the analyzer."""

    case_id: str
    dispute_key: str
    subject_matter: str
    dispute_type: str
    status: str
    confidence: float | None
    summary: str
    unresolved_questions: tuple[str, ...] = ()
    review_required: bool = True
    detection_method: str = "rule"
    source_basis: str = "party_positions"
    position_ids: tuple[str, ...] = ()
    fact_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    participant_roles: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable representation."""
        return {
            "case_id": self.case_id,
            "dispute_key": self.dispute_key,
            "subject_matter": self.subject_matter,
            "dispute_type": self.dispute_type,
            "status": self.status,
            "confidence": self.confidence,
            "summary": self.summary,
            "unresolved_questions": list(self.unresolved_questions),
            "review_required": self.review_required,
            "detection_method": self.detection_method,
            "source_basis": self.source_basis,
            "position_ids": list(self.position_ids),
            "fact_ids": list(self.fact_ids),
            "evidence_ids": list(self.evidence_ids),
            "participant_roles": list(self.participant_roles),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True, slots=True)
class DisputeAnalysisResult:
    """Result of deterministic dispute analysis."""

    case_id: str
    candidates: tuple[DisputeCandidate, ...]
    rejected: tuple[dict[str, Any], ...] = ()
    limitations: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "candidates": [candidate.to_dict() for candidate in self.candidates],
            "rejected": [dict(item) for item in self.rejected],
            "limitations": list(self.limitations),
        }

def _infer_dispute_type(subject_key: str, explicit: str) -> str:
    normalized_explicit = _normalize_key(explicit)
    if normalized_explicit in ALLOWED_DISPUTE_TYPES and normalized_explicit != "factual":
        # Explicit non-default type wins.
        return normalized_explicit
    lowered = _normalize_key(subject_key)
    for prefix, dispute_type in _TYPE_PREFIXES:
        if lowered.startswith(prefix):
            return dispute_type
    if normalized_explicit in ALLOWED_DISPUTE_TYPES:
        return normalized_explicit
    return "factual"


def _collect_known_ids(items: Sequence[Any], *names: str) -> set[str]:
    known: set[str] = set()
    for item in items:
        item_id = _get_id(item, *names)
        if item_id:
            known.add(item_id)
    return known


def _ensure_same_case(
    positions: Sequence[PartyPositionInput],
    facts: Sequence[Any],
    evidence: Sequence[Any],
) -> str:
    case_ids = {p.case_id.strip() for p in positions if p.case_id.strip()}
    for item in facts:
        case_id = _get_case_id(item)
        if case_id:
            case_ids.add(case_id)
    for item in evidence:
        case_id = _get_case_id(item)
        if case_id:
            case_ids.add(case_id)
    if not case_ids:
        return ""
    if len(case_ids) > 1:
        ordered = ", ".join(sorted(case_ids))
        raise ValueError(f"cross-case dispute analysis is forbidden: {ordered}")
    return next(iter(case_ids))


def _position_refs(
    positions: Sequence[PartyPositionInput],
    known_fact_ids: set[str],
    known_evidence_ids: set[str],
) -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    position_ids = tuple(
        sorted({p.position_id.strip() for p in positions if p.position_id.strip()})
    )
    fact_ids = tuple(
        sorted(
            {
                fact_id.strip()
                for p in positions
                for fact_id in p.fact_ids
                if fact_id.strip() and (not known_fact_ids or fact_id.strip() in known_fact_ids)
            }
        )
    )
    evidence_ids = tuple(
        sorted(
            {
                evidence_id.strip()
                for p in positions
                for evidence_id in p.evidence_ids
                if evidence_id.strip()
                and (not known_evidence_ids or evidence_id.strip() in known_evidence_ids)
            }
        )
    )
    unknown_refs: list[str] = []
    for p in positions:
        for fact_id in p.fact_ids:
            fid = fact_id.strip()
            if fid and known_fact_ids and fid not in known_fact_ids:
                unknown_refs.append(f"fact:{fid}")
        for evidence_id in p.evidence_ids:
            eid = evidence_id.strip()
            if eid and known_evidence_ids and eid not in known_evidence_ids:
                unknown_refs.append(f"evidence:{eid}")
    return position_ids, fact_ids, evidence_ids, tuple(sorted(set(unknown_refs)))


def _build_dispute_key(subject_key: str) -> str:
    normalized = _normalize_key(subject_key) or "subject"
    slug_chars: list[str] = []
    for ch in normalized:
        if ch.isalnum():
            slug_chars.append(ch)
        elif ch in {" ", "-", "_", ":", ".", "/"}:
            slug_chars.append("-")
    slug = "".join(slug_chars).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    if not slug:
        slug = "subject"
    return f"dispute:{slug}"[:120]


def _summarize(subject_matter: str, status: str, roles: Sequence[str]) -> str:
    subject = _clean_text(subject_matter) or "предмет не указан"
    role_text = ", ".join(roles) if roles else "стороны не указаны"
    if status == "disputed":
        return f"Спор по предмету '{subject}': позиции сторон расходятся ({role_text})."
    if status == "partially_disputed":
        return f"Частичный спор по предмету '{subject}': часть позиций расходится ({role_text})."
    if status == "conflicting_evidence":
        return (
            f"Конфликт материалов по предмету '{subject}': позиции сторон подтверждаются "
            f"противоречивыми ссылками ({role_text})."
        )
    if status == "not_disputed_by_parties":
        return (
            f"По предмету '{subject}' возражения другой стороны не зафиксированы "
            f"({role_text})."
        )
    if status == "insufficient_information":
        return (
            f"По предмету '{subject}' недостаточно данных для квалификации спора "
            f"({role_text})."
        )
    return f"Предмет '{subject}' требует проверки специалистом ({role_text})."


def _confidence_for(
    status: str,
    *,
    has_refs: bool,
    has_two_sides: bool,
    has_conflict: bool,
) -> float | None:
    # Confidence is a deterministic heuristic, not proof.
    if status == "disputed":
        score = 0.55
        if has_two_sides:
            score += 0.15
        if has_conflict:
            score += 0.15
        if has_refs:
            score += 0.10
        return round(min(score, 0.95), 2)
    if status == "partially_disputed":
        return 0.6 if has_refs else 0.45
    if status == "conflicting_evidence":
        return 0.7 if has_refs else 0.5
    if status == "not_disputed_by_parties":
        return 0.8 if has_refs else 0.6
    if status == "insufficient_information":
        return 0.3
    if status == "requires_human_review":
        return 0.2
    return None


def _evaluate_group(
    *,
    case_id: str,
    subject_key: str,
    positions: Sequence[PartyPositionInput],
    known_fact_ids: set[str],
    known_evidence_ids: set[str],
) -> DisputeCandidate:
    ordered = sorted(
        positions,
        key=lambda p: (p.normalized_party_role(), p.position_id.strip(), p.normalized_kind()),
    )
    subject_matter = _clean_text(ordered[0].subject_matter) or subject_key
    dispute_type = _infer_dispute_type(subject_key, ordered[0].dispute_type)
    # If group mixes explicit non-factual types, mark as mixed.
    explicit_types = {
        p.normalized_dispute_type() for p in ordered if _normalize_key(p.dispute_type)
    }
    if len(explicit_types) > 1:
        dispute_type = "mixed"

    roles = tuple(sorted({p.normalized_party_role() for p in ordered if p.normalized_party_role()}))
    position_ids, fact_ids, evidence_ids, unknown_refs = _position_refs(
        ordered, known_fact_ids, known_evidence_ids
    )

    by_role: dict[str, list[PartyPositionInput]] = {}
    for p in ordered:
        by_role.setdefault(p.normalized_party_role(), []).append(p)

    has_two_sides = len(by_role) >= 2
    assertion_roles: set[str] = set()
    conflict_roles: set[str] = set()
    admission_roles: set[str] = set()
    for role, role_positions in by_role.items():
        kinds = {p.normalized_kind() for p in role_positions}
        if kinds & _CONFLICT_KINDS:
            conflict_roles.add(role)
        if kinds & (_ASSERTION_KINDS | _CONFLICT_KINDS):
            # A conflict-kind position also asserts a position in substance.
            assertion_roles.add(role)
        if kinds & _ADMISSION_KINDS and not (kinds & (_ASSERTION_KINDS | _CONFLICT_KINDS)):
            admission_roles.add(role)

    has_conflict = bool(conflict_roles) and bool(
        (assertion_roles | admission_roles) - conflict_roles
    )
    has_only_admission_against_claim = (
        bool(admission_roles) and not bool(conflict_roles) and len(by_role) >= 2
    )
    has_refs = bool(position_ids) and bool(fact_ids or evidence_ids)

    unresolved: list[str] = []
    status: str
    source_basis = "party_positions"
    if fact_ids and evidence_ids:
        source_basis = "mixed"
    elif fact_ids:
        source_basis = "facts"
    elif evidence_ids:
        source_basis = "party_positions"

    if unknown_refs:
        unresolved.append("Есть ссылки на факты/доказательства, отсутствующие во входном наборе.")

    if not has_refs:
        status = "insufficient_information"
        unresolved.append("Недостаточно подтвержденных ссылок на доказательства или факты.")
    elif not has_two_sides:
        status = "not_disputed_by_parties"
        unresolved.append("В материалах зафиксирована позиция только одной стороны.")
    elif has_only_admission_against_claim:
        status = "not_disputed_by_parties"
        unresolved.append("Вторая сторона не оспаривает предмет, зафиксировано признание/согласие.")
    elif has_two_sides and has_conflict:
        # Evidence conflict signal: explicit conflict kinds on both sides or mixed source pressure.
        if len(conflict_roles) >= 2 and fact_ids and evidence_ids:
            status = "conflicting_evidence"
            unresolved.append("Требуется проверка специалистом: источники сторон конфликтуют.")
        else:
            status = "disputed"
    elif has_two_sides and not has_conflict:
        status = "partially_disputed"
        unresolved.append("Стороны говорят о предмете, но прямой конфликт не подтвержден правилом.")
    else:
        status = "requires_human_review"
        unresolved.append(
            "Требуется проверка специалистом: правило не дало однозначной квалификации."
        )

    # Hard invariant: no disputed/conflicting status without refs + two sides + conflict.
    if (
        status in {"disputed", "partially_disputed", "conflicting_evidence"}
        and not (has_refs and has_two_sides and has_conflict)
    ):
        status = "insufficient_information"
        unresolved.append(
            "Статус спора понижен: нет ссылок, двух сторон или подтвержденного конфликта."
        )

    confidence = _confidence_for(
        status,
        has_refs=has_refs,
        has_two_sides=has_two_sides,
        has_conflict=has_conflict,
    )

    metadata: dict[str, Any] = {
        "subject_key": subject_key,
        "side_count": len(by_role),
        "conflict_roles": sorted(conflict_roles),
        "assertion_roles": sorted(assertion_roles),
        "admission_roles": sorted(admission_roles),
        "has_conflict": has_conflict,
        "has_references": has_refs,
        "unknown_references": list(unknown_refs),
        "confidence_is_heuristic": True,
    }

    return DisputeCandidate(
        case_id=case_id,
        dispute_key=_build_dispute_key(subject_key),
        subject_matter=subject_matter,
        dispute_type=dispute_type,
        status=status,
        confidence=confidence,
        summary=_summarize(subject_matter, status, roles),
        unresolved_questions=tuple(sorted(set(unresolved))),
        review_required=True,
        detection_method="rule",
        source_basis=source_basis,
        position_ids=position_ids,
        fact_ids=fact_ids,
        evidence_ids=evidence_ids,
        participant_roles=roles,
        metadata=metadata,
    )


def analyze_disputes(
    positions: Sequence[PartyPositionInput],
    facts: Sequence[Any] = (),
    evidence: Sequence[Any] = (),
) -> DisputeAnalysisResult:
    """Analyze party positions and return deterministic dispute candidates.

    The function is rule-first and side-effect free. It does not mutate inputs,
    does not access DB/LLM, and returns stable ordering for the same payload.
    """

    normalized_positions = [p for p in positions if p.position_id.strip()]
    case_id = _ensure_same_case(normalized_positions, facts, evidence)

    known_fact_ids = _collect_known_ids(facts, "fact_id", "id")
    known_evidence_ids = _collect_known_ids(evidence, "evidence_id", "evidence_span_id", "id")

    groups: dict[str, list[PartyPositionInput]] = {}
    rejected: list[dict[str, Any]] = []
    for position in sorted(
        normalized_positions,
        key=lambda p: (
            p.normalized_subject_key(),
            p.normalized_party_role(),
            p.position_id.strip(),
        ),
    ):
        subject_key = position.normalized_subject_key()
        if not subject_key:
            rejected.append(
                {
                    "position_id": position.position_id,
                    "reason": "missing_subject_key",
                }
            )
            continue
        if not position.case_id.strip():
            rejected.append(
                {
                    "position_id": position.position_id,
                    "reason": "missing_case_id",
                }
            )
            continue
        groups.setdefault(subject_key, []).append(position)

    candidates = tuple(
        _evaluate_group(
            case_id=case_id or positions_group[0].case_id,
            subject_key=subject_key,
            positions=positions_group,
            known_fact_ids=known_fact_ids,
            known_evidence_ids=known_evidence_ids,
        )
        for subject_key, positions_group in sorted(groups.items(), key=lambda item: item[0])
    )

    limitations: list[str] = []
    if not normalized_positions:
        limitations.append("Позиции сторон не переданы: анализ споров не выполнен.")
    if not known_evidence_ids:
        limitations.append("Список доказательств пуст или не содержит идентификаторов.")
    if not known_fact_ids:
        limitations.append("Список фактов пуст или не содержит идентификаторов.")
    if rejected:
        limitations.append("Часть позиций отклонена из-за отсутствия обязательных полей.")

    # Keep only deterministic, user-safe limitations.
    return DisputeAnalysisResult(
        case_id=case_id,
        candidates=candidates,
        rejected=tuple(
            sorted(
                rejected,
                key=lambda item: (
                    str(item.get("reason")),
                    str(item.get("position_id")),
                ),
            )
        ),
        limitations=tuple(limitations),
    )


__all__ = [
    "ALLOWED_DISPUTE_TYPES",
    "ALLOWED_STATUSES",
    "DisputeAnalysisResult",
    "DisputeCandidate",
    "PartyPositionInput",
    "analyze_disputes",
]
