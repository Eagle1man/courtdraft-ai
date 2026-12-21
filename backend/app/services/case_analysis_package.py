"""Deterministic Case Analysis Package (UCR) builder.

Pure functions only: no DB, no LLM, no I/O. The builder assembles a
versioned, JSON-serializable package from already extracted case records and
validates referential/provenance integrity.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

PACKAGE_SCHEMA_VERSION = "cap/1.0"

SECTION_ORDER: tuple[str, ...] = (
    "documents",
    "evidence",
    "facts",
    "events",
    "positions",
    "disputes",
    "contradictions",
    "legal_sources",
    "claims",
)

# Common identifier field names per section (first present is used as primary id).
_SECTION_ID_KEYS: dict[str, tuple[str, ...]] = {
    "documents": ("document_id", "id"),
    "evidence": ("evidence_id", "id"),
    "facts": ("fact_id", "id"),
    "events": ("event_id", "id"),
    "positions": ("position_id", "id"),
    "disputes": ("dispute_id", "id"),
    "contradictions": ("contradiction_id", "id"),
    "legal_sources": ("legal_source_id", "id"),
    "claims": ("claim_id", "id"),
}

# Reference fields that must point to known IDs.
_REFERENCE_FIELDS: dict[str, tuple[str, ...]] = {
    "facts": ("evidence_ids", "event_id"),
    "events": ("fact_ids", "evidence_ids", "mention_ids"),
    "positions": ("fact_ids", "evidence_ids", "event_ids", "dispute_id"),
    "disputes": (
        "claim_position_ids",
        "objection_position_ids",
        "fact_ids",
        "event_ids",
        "evidence_ids",
        "legal_source_ids",
    ),
    "contradictions": ("fact_id_a", "fact_id_b", "evidence_id_a", "evidence_id_b"),
    "claims": ("fact_ids", "evidence_ids", "legal_source_ids"),
}

_REF_TARGET_SECTION: dict[str, str] = {
    "evidence_ids": "evidence",
    "evidence_id": "evidence",
    "evidence_id_a": "evidence",
    "evidence_id_b": "evidence",
    "fact_ids": "facts",
    "fact_id": "facts",
    "fact_id_a": "facts",
    "fact_id_b": "facts",
    "event_id": "events",
    "event_ids": "events",
    "mention_ids": "events",  # validated softly when no mention index exists
    "position_ids": "positions",
    "claim_position_ids": "positions",
    "objection_position_ids": "positions",
    "dispute_id": "disputes",
    "legal_source_ids": "legal_sources",
}

# Provenance requirements by section.
_REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "documents": ("document_id", "case_id"),
    "evidence": ("evidence_id", "case_id"),
    "facts": ("fact_id", "case_id"),
    "events": ("event_id", "case_id"),
    "positions": ("position_id", "case_id"),
    "disputes": ("dispute_id", "case_id"),
    "contradictions": ("contradiction_id", "case_id"),
    "legal_sources": ("legal_source_id", "case_id"),
    "claims": ("claim_id", "case_id"),
}


def _is_missing(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and not value.strip():
        return True
    return isinstance(value, (list, tuple, set, dict)) and len(value) == 0


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _normalize_item(item: Mapping[str, Any]) -> dict[str, Any]:
    """Return a plain dict with JSON-safe values and deterministic key order."""
    return {str(k): _json_safe(v) for k, v in item.items()}


def _json_safe(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, Mapping):
        # Preserve insertion order of source but normalize values; keys are strings.
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(v) for v in value]
    if isinstance(value, set):
        # Sets are unordered; sort by string form for determinism.
        return sorted((_json_safe(v) for v in value), key=lambda x: str(x))
    # Fallback for UUID/date/Decimal/etc.
    return str(value)


def _item_id(item: Mapping[str, Any], section: str) -> str | None:
    for key in _SECTION_ID_KEYS.get(section, ("id",)):
        val = _as_str(item.get(key))
        if val is not None:
            return val
    return None


def _item_sort_key(item: Mapping[str, Any], section: str) -> tuple[str, str]:
    item_id = _item_id(item, section) or ""
    # Secondary key for stable ordering when ids are missing/duplicated.
    secondary = (
        _as_str(item.get("normalized_statement"))
        or _as_str(item.get("quote"))
        or _as_str(item.get("subject"))
        or ""
    )
    return (item_id, secondary)


def _sorted_items(items: Sequence[Mapping[str, Any]], section: str) -> list[dict[str, Any]]:
    normalized = [_normalize_item(item) for item in items]
    normalized.sort(key=lambda it: _item_sort_key(it, section))
    return normalized


def _collect_ids(items: Sequence[Mapping[str, Any]], section: str) -> set[str]:
    ids: set[str] = set()
    for item in items:
        item_id = _item_id(item, section)
        if item_id:
            ids.add(item_id)
    return ids


def _iter_ref_values(item: Mapping[str, Any], field: str) -> list[str]:
    value = item.get(field)
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        result: list[str] = []
        for v in value:
            sv = _as_str(v)
            if sv is not None:
                result.append(sv)
        return result
    sv = _as_str(value)
    return [sv] if sv is not None else []


@dataclass(frozen=True, slots=True)
class PackageSection:
    """Named package section with deterministically ordered items."""

    name: str
    items: list[dict[str, Any]] = field(default_factory=list)

    @property
    def count(self) -> int:
        return len(self.items)

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "count": self.count,
            "items": [_json_safe(item) for item in self.items],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PackageSection:
        raw_items = data.get("items", [])
        if not isinstance(raw_items, list):
            raise ValueError(f"section '{data.get('name')}' items must be a list")
        items = [dict(item) for item in raw_items if isinstance(item, Mapping)]
        name = _as_str(data.get("name"))
        if not name:
            raise ValueError("section name is required")
        return cls(name=name, items=items)

@dataclass(frozen=True, slots=True)
class PackageValidation:
    """Validation result for a case analysis package."""

    ok: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    missing_ids: list[str] = field(default_factory=list)
    cross_case_ids: list[str] = field(default_factory=list)
    provenance_issues: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "warnings": list(self.warnings),
            "missing_ids": list(self.missing_ids),
            "cross_case_ids": list(self.cross_case_ids),
            "provenance_issues": list(self.provenance_issues),
        }


@dataclass(frozen=True, slots=True)
class CaseAnalysisPackage:
    """Deterministic UCR package for one case snapshot."""

    case_id: str
    version: int
    schema_version: str
    case_meta: dict[str, Any]
    sections: dict[str, PackageSection]

    def section(self, name: str) -> PackageSection:
        return self.sections.get(name, PackageSection(name=name, items=[]))

    def to_dict(self) -> dict[str, Any]:
        # Stable key order for JSON serialization.
        ordered_sections = {
            name: self.sections[name].to_dict()
            for name in SECTION_ORDER
            if name in self.sections
        }
        # Include any non-standard sections deterministically at the end.
        for name in sorted(self.sections):
            if name not in ordered_sections:
                ordered_sections[name] = self.sections[name].to_dict()
        return {
            "schema_version": self.schema_version,
            "case_id": self.case_id,
            "version": self.version,
            "case_meta": _json_safe(self.case_meta),
            "sections": ordered_sections,
        }


def _normalize_case_meta(case_meta: Mapping[str, Any] | None) -> dict[str, Any]:
    meta = dict(case_meta or {})
    return {str(k): _json_safe(v) for k, v in meta.items()}


def _resolve_case_id(case_meta: Mapping[str, Any]) -> str:
    for key in ("case_id", "id"):
        value = _as_str(case_meta.get(key))
        if value is not None:
            return value
    raise ValueError("case_meta must contain case_id")


def build_case_analysis_package(
    case_meta: Mapping[str, Any],
    documents: Sequence[Mapping[str, Any]] | None = None,
    evidence: Sequence[Mapping[str, Any]] | None = None,
    facts: Sequence[Mapping[str, Any]] | None = None,
    events: Sequence[Mapping[str, Any]] | None = None,
    positions: Sequence[Mapping[str, Any]] | None = None,
    disputes: Sequence[Mapping[str, Any]] | None = None,
    contradictions: Sequence[Mapping[str, Any]] | None = None,
    legal_sources: Sequence[Mapping[str, Any]] | None = None,
    claims: Sequence[Mapping[str, Any]] | None = None,
    version: int = 1,
) -> CaseAnalysisPackage:
    """Build a deterministic UCR package from case records.

    The builder does not invent data. It normalizes records, assigns sections,
    and sorts items by stable identifiers.
    """
    if not isinstance(version, int) or version < 1:
        raise ValueError("version must be a positive integer")

    normalized_meta = _normalize_case_meta(case_meta)
    case_id = _resolve_case_id(normalized_meta)
    normalized_meta.setdefault("case_id", case_id)

    section_inputs: dict[str, Sequence[Mapping[str, Any]]] = {
        "documents": documents or [],
        "evidence": evidence or [],
        "facts": facts or [],
        "events": events or [],
        "positions": positions or [],
        "disputes": disputes or [],
        "contradictions": contradictions or [],
        "legal_sources": legal_sources or [],
        "claims": claims or [],
    }

    sections: dict[str, PackageSection] = {}
    for name in SECTION_ORDER:
        sections[name] = PackageSection(name=name, items=_sorted_items(section_inputs[name], name))

    return CaseAnalysisPackage(
        case_id=case_id,
        version=version,
        schema_version=PACKAGE_SCHEMA_VERSION,
        case_meta=normalized_meta,
        sections=sections,
    )


def _validate_required_fields(pkg: CaseAnalysisPackage, errors: list[str]) -> None:
    if not pkg.case_id.strip():
        errors.append("package.case_id is required")
    if not isinstance(pkg.version, int) or pkg.version < 1:
        errors.append("package.version must be a positive integer")
    if not pkg.schema_version.strip():
        errors.append("package.schema_version is required")

    for name in SECTION_ORDER:
        section = pkg.sections.get(name)
        if section is None:
            errors.append(f"section missing: {name}")
            continue
        if section.name != name:
            errors.append(f"section name mismatch: expected {name}, got {section.name}")
        required = _REQUIRED_FIELDS.get(name, ())
        for index, item in enumerate(section.items):
            for field_name in required:
                if _is_missing(item.get(field_name)):
                    item_id = _item_id(item, name) or f"index={index}"
                    errors.append(f"{name}[{item_id}] missing required field: {field_name}")


def _validate_cross_case(
    pkg: CaseAnalysisPackage, errors: list[str], cross_case_ids: list[str]
) -> None:
    for name in SECTION_ORDER:
        section = pkg.sections.get(name)
        if section is None:
            continue
        for index, item in enumerate(section.items):
            item_case_id = _as_str(item.get("case_id"))
            if item_case_id is None:
                continue
            if item_case_id != pkg.case_id:
                item_id = _item_id(item, name) or f"index={index}"
                msg = f"{name}[{item_id}] case_id mismatch: {item_case_id} != {pkg.case_id}"
                errors.append(msg)
                cross_case_ids.append(msg)


def _validate_id_resolution(
    pkg: CaseAnalysisPackage,
    errors: list[str],
    missing_ids: list[str],
    warnings: list[str],
) -> None:
    known_ids: dict[str, set[str]] = {
        name: _collect_ids(pkg.section(name).items, name) for name in SECTION_ORDER
    }

    # Duplicate ID detection.
    for name in SECTION_ORDER:
        seen: set[str] = set()
        for index, item in enumerate(pkg.section(name).items):
            item_id = _item_id(item, name)
            if item_id is None:
                errors.append(f"{name}[index={index}] missing primary id")
                continue
            if item_id in seen:
                errors.append(f"{name}[{item_id}] duplicate id")
            seen.add(item_id)

    for name in SECTION_ORDER:
        ref_fields = _REFERENCE_FIELDS.get(name, ())
        for index, item in enumerate(pkg.section(name).items):
            item_id = _item_id(item, name) or f"index={index}"
            for field_name in ref_fields:
                refs = _iter_ref_values(item, field_name)
                if not refs:
                    continue
                target_section = _REF_TARGET_SECTION.get(field_name)
                if target_section is None:
                    warnings.append(
                        f"{name}[{item_id}] unknown reference field mapping: {field_name}"
                    )
                    continue
                # mention_ids may be external; fail only when mention index exists.
                if field_name == "mention_ids":
                    if known_ids.get(target_section):
                        for ref in refs:
                            if ref not in known_ids[target_section]:
                                msg = (
                                    f"{name}[{item_id}] {field_name} -> "
                                    f"missing {target_section}:{ref}"
                                )
                                missing_ids.append(msg)
                                errors.append(
                                    f"{name}[{item_id}] unresolved reference {field_name}={ref}"
                                )
                    else:
                        warnings.append(
                            f"{name}[{item_id}] mention_ids not validated: no event/mention index"
                        )
                    continue
                for ref in refs:
                    if ref not in known_ids.get(target_section, set()):
                        msg = (
                            f"{name}[{item_id}] unresolved reference "
                            f"{field_name}={ref} ({target_section})"
                        )
                        errors.append(msg)
                        missing_ids.append(msg)

def _has_any(item: Mapping[str, Any], *fields: str) -> bool:
    return any(not _is_missing(item.get(field)) for field in fields)


def _validate_provenance(
    pkg: CaseAnalysisPackage,
    errors: list[str],
    provenance_issues: list[str],
    warnings: list[str],
) -> None:
    for index, item in enumerate(pkg.section("evidence").items):
        item_id = _item_id(item, "evidence") or f"index={index}"
        if not _has_any(item, "document_id", "manifest_id", "source_ref"):
            msg = f"evidence[{item_id}] missing document/manifest/source_ref provenance"
            errors.append(msg)
            provenance_issues.append(msg)
        if not _has_any(item, "quote", "text_hash"):
            msg = f"evidence[{item_id}] missing quote/text_hash provenance"
            errors.append(msg)
            provenance_issues.append(msg)
        has_locator = _has_any(
            item, "span_id", "chunk_id", "page_number", "char_start", "source_ref"
        )
        if not has_locator:
            msg = f"evidence[{item_id}] missing locator (span/chunk/page/offset/source_ref)"
            provenance_issues.append(msg)
            warnings.append(msg)
        status = (_as_str(item.get("status")) or "").lower()
        if status in {"source_verified", "human_verified", "verified"}:
            if not _has_any(item, "document_id", "manifest_id"):
                msg = f"evidence[{item_id}] verified status requires document_id/manifest_id"
                errors.append(msg)
                provenance_issues.append(msg)
            if not _has_any(item, "quote"):
                msg = f"evidence[{item_id}] verified status requires quote"
                errors.append(msg)
                provenance_issues.append(msg)

    for index, item in enumerate(pkg.section("facts").items):
        item_id = _item_id(item, "facts") or f"index={index}"
        status = (_as_str(item.get("status")) or "").lower()
        evidence_ids = _iter_ref_values(item, "evidence_ids")
        if status in {"source_verified", "human_verified", "verified"} and not evidence_ids:
            msg = f"facts[{item_id}] verified status requires evidence_ids"
            errors.append(msg)
            provenance_issues.append(msg)
        if not evidence_ids and not _has_any(item, "legacy_source", "source", "metadata_json"):
            msg = f"facts[{item_id}] has no evidence_ids or source metadata"
            provenance_issues.append(msg)
            warnings.append(msg)

    for index, item in enumerate(pkg.section("legal_sources").items):
        item_id = _item_id(item, "legal_sources") or f"index={index}"
        has_identifier = _has_any(item, "act_code", "act_id", "source_name", "citation")
        has_article = _has_any(item, "article", "provision_id", "edition_id")
        if not has_identifier:
            msg = f"legal_sources[{item_id}] missing act/source identifier"
            errors.append(msg)
            provenance_issues.append(msg)
        if not has_article:
            msg = f"legal_sources[{item_id}] missing article/provision reference"
            provenance_issues.append(msg)
            warnings.append(msg)

    for index, item in enumerate(pkg.section("claims").items):
        item_id = _item_id(item, "claims") or f"index={index}"
        has_source = _has_any(item, "evidence_ids", "fact_ids", "legal_source_ids", "source_spans")
        support_status = (_as_str(item.get("support_status")) or "").upper()
        if not has_source and support_status not in {"UNVERIFIABLE", "UNSUPPORTED"}:
            msg = f"claims[{item_id}] missing source refs (evidence/facts/legal/spans)"
            errors.append(msg)
            provenance_issues.append(msg)
        if support_status == "SUPPORTED" and not has_source:
            msg = f"claims[{item_id}] cannot be SUPPORTED without source refs"
            errors.append(msg)
            provenance_issues.append(msg)
        if support_status in {"SUPPORTED", "CONTRADICTED"} and not _has_any(
            item, "verification_status", "status"
        ):
            msg = (
                f"claims[{item_id}] supported/contradicted claim should carry verification/status"
            )
            provenance_issues.append(msg)
            warnings.append(msg)


def validate_package(pkg: CaseAnalysisPackage) -> PackageValidation:
    """Validate package integrity without external side effects."""

    errors: list[str] = []
    warnings: list[str] = []
    missing_ids: list[str] = []
    cross_case_ids: list[str] = []
    provenance_issues: list[str] = []

    _validate_required_fields(pkg, errors)
    _validate_cross_case(pkg, errors, cross_case_ids)
    _validate_id_resolution(pkg, errors, missing_ids, warnings)
    _validate_provenance(pkg, errors, provenance_issues, warnings)

    # Stable ordering of messages for deterministic tests/reports.
    errors = sorted(set(errors))
    warnings = sorted(set(warnings))
    missing_ids = sorted(set(missing_ids))
    cross_case_ids = sorted(set(cross_case_ids))
    provenance_issues = sorted(set(provenance_issues))

    return PackageValidation(
        ok=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        missing_ids=missing_ids,
        cross_case_ids=cross_case_ids,
        provenance_issues=provenance_issues,
    )


def package_to_dict(pkg: CaseAnalysisPackage) -> dict[str, Any]:
    """Convert package to a JSON-serializable dict with stable key order."""
    return pkg.to_dict()


def from_dict(data: Mapping[str, Any]) -> CaseAnalysisPackage:
    """Reconstruct package from dict produced by ``package_to_dict``."""
    case_id = _as_str(data.get("case_id"))
    if case_id is None:
        raise ValueError("case_id is required")
    version = data.get("version")
    if not isinstance(version, int):
        raise ValueError("version must be an integer")
    schema_version = _as_str(data.get("schema_version")) or PACKAGE_SCHEMA_VERSION
    case_meta_raw = data.get("case_meta", {})
    if not isinstance(case_meta_raw, Mapping):
        raise ValueError("case_meta must be an object")
    case_meta = _normalize_case_meta(case_meta_raw)

    sections_raw = data.get("sections", {})
    if not isinstance(sections_raw, Mapping):
        raise ValueError("sections must be an object")

    sections: dict[str, PackageSection] = {}
    for name, section_data in sections_raw.items():
        name_str = str(name)
        if isinstance(section_data, Mapping):
            # Accept both {"name":..., "items":...} and raw list.
            if "items" in section_data:
                payload = {
                    "name": section_data.get("name", name_str),
                    "items": section_data.get("items", []),
                }
                sections[name_str] = PackageSection.from_dict(payload)
            else:
                # A mapping section without "items" is ambiguous; reject explicitly.
                raise ValueError(f"section '{name_str}' must contain items")
        elif isinstance(section_data, list):
            sections[name_str] = PackageSection(
                name=name_str,
                items=[dict(item) for item in section_data if isinstance(item, Mapping)],
            )
        else:
            raise ValueError(f"section '{name_str}' has unsupported type")

    # Ensure all standard sections exist (empty if omitted) for stable shape.
    for name in SECTION_ORDER:
        sections.setdefault(name, PackageSection(name=name, items=[]))

    return CaseAnalysisPackage(
        case_id=case_id,
        version=version,
        schema_version=schema_version,
        case_meta=case_meta,
        sections=sections,
    )


__all__ = [
    "CaseAnalysisPackage",
    "PackageSection",
    "PackageValidation",
    "PACKAGE_SCHEMA_VERSION",
    "SECTION_ORDER",
    "build_case_analysis_package",
    "from_dict",
    "package_to_dict",
    "validate_package",
]

