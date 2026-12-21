"""Normalized legal-corpus ingestion (Phase 2 data plane).

This module imports a local, pre-normalized snapshot into the existing
`legal_acts` / `legal_provisions` / `legal_editions` tables. It does not fetch
anything from the network and does not mark a norm as verified: verification
remains the job of legal_audit, which needs an official source, edition date
and content hash.

Expected snapshot layout::

    <snapshot-dir>/
      manifest.json
      provisions.jsonl

`manifest.json` describes the provider, retrieval time, official status,
license and acts. Each line of `provisions.jsonl` is one article/part/point
with its text, effective dates and source hash.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.case_evidence import (
    LegalActRepository,
    LegalEditionRepository,
    LegalProvisionRepository,
    LegalSourceSnapshotRepository,
)
from app.models.entities import LegalEdition, LegalSourceSnapshot

ALLOWED_SOURCE_STATUSES = frozenset(
    {
        "official",
        "official_consolidated",
        "secondary_dataset",
        "derived",
        "unverified",
    }
)
ALLOWED_OFFICIAL_STATUSES = frozenset(
    {"official", "official_consolidated", "secondary", "unverified"}
)


class LegalCorpusError(ValueError):
    pass


class SnapshotIntegrityError(LegalCorpusError):
    pass


@dataclass(frozen=True, slots=True)
class NormalizedAct:
    act_id: str
    code: str
    title: str
    act_type: str = "code"
    act_number: str = ""
    act_date: date | None = None
    source_url: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class NormalizedProvision:
    act_id: str
    provision_id: str
    article: str
    text: str
    part: str | None = None
    point: str | None = None
    paragraph: str | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    source_status: str = "secondary_dataset"
    consolidation_status: str = "history_unverified"
    source_name: str = ""
    source_url: str = ""
    source_artifact_sha256: str = ""
    limitations: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def text_hash(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def history_available(self) -> bool:
        return self.effective_from is not None or self.effective_to is not None

    @property
    def edition_id(self) -> str:
        start = self.effective_from.isoformat() if self.effective_from else "na"
        end = self.effective_to.isoformat() if self.effective_to else "open"
        return f"{self.provision_id}:ed:{start}:{end}:{self.text_hash[:12]}"

    @property
    def record_hash(self) -> str:
        raw = "|".join(
            [
                self.act_id,
                self.provision_id,
                self.article,
                self.part or "",
                self.point or "",
                self.paragraph or "",
                self.text,
                self.effective_from.isoformat() if self.effective_from else "",
                self.effective_to.isoformat() if self.effective_to else "",
                self.source_status,
                self.consolidation_status,
                self.source_name,
                self.source_url,
                self.source_artifact_sha256,
            ]
        )
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class NormalizedManifest:
    snapshot_id: str
    provider: str
    source_url: str
    retrieved_at: datetime
    official_status: str
    license: str
    parser_version: str
    acts: tuple[NormalizedAct, ...]
    limitations: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)
    manifest_hash: str = ""
    provisions_sha256: str = ""


def read_normalized_snapshot(snapshot_dir: str | Path) -> NormalizedManifest:
    """Read and validate the manifest, and hash the provisions file.

    The hash is computed before any DB write, so a truncated or edited file
    cannot be imported under an existing snapshot id.
    """

    directory = Path(snapshot_dir)
    manifest_path = directory / "manifest.json"
    provisions_path = directory / "provisions.jsonl"
    if not manifest_path.exists():
        raise LegalCorpusError(f"manifest not found: {manifest_path}")
    if not provisions_path.exists():
        raise LegalCorpusError(f"provisions file not found: {provisions_path}")

    try:
        raw_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise LegalCorpusError(f"cannot read manifest: {exc}") from exc
    if not isinstance(raw_manifest, dict):
        raise LegalCorpusError("manifest root must be a mapping")

    snapshot_id = _required_str(raw_manifest, "snapshot_id")
    provider = _required_str(raw_manifest, "provider")
    source_url = _required_str(raw_manifest, "source_url")
    retrieved_at = _parse_datetime(_required_str(raw_manifest, "retrieved_at"))
    official_status = _required_str(raw_manifest, "official_status").lower()
    if official_status not in ALLOWED_OFFICIAL_STATUSES:
        raise LegalCorpusError(
            f"official_status must be one of {sorted(ALLOWED_OFFICIAL_STATUSES)}"
        )
    license_name = _required_str(raw_manifest, "license")
    parser_version = str(raw_manifest.get("parser_version") or "legal-corpus-v1")

    acts_raw = raw_manifest.get("acts")
    if not isinstance(acts_raw, list) or not acts_raw:
        raise LegalCorpusError("manifest.acts must be a non-empty list")
    acts = tuple(_parse_act(item) for item in acts_raw)
    act_ids = [act.act_id for act in acts]
    if len(set(act_ids)) != len(act_ids):
        raise LegalCorpusError("manifest.acts contains duplicate act_id values")

    limitations = _string_list(raw_manifest.get("limitations"), "manifest.limitations")
    metadata = raw_manifest.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise LegalCorpusError("manifest.metadata must be a mapping")

    provisions_sha256 = _sha256_file(provisions_path)
    declared_provisions_hash = str(raw_manifest.get("provisions_sha256") or "")
    if declared_provisions_hash and declared_provisions_hash != provisions_sha256:
        raise SnapshotIntegrityError(
            "provisions.jsonl hash does not match manifest.provisions_sha256"
        )

    manifest_canonical = json.dumps(
        raw_manifest, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    manifest_hash = hashlib.sha256(
        (manifest_canonical + "|" + provisions_sha256).encode("utf-8")
    ).hexdigest()

    return NormalizedManifest(
        snapshot_id=snapshot_id,
        provider=provider,
        source_url=source_url,
        retrieved_at=retrieved_at,
        official_status=official_status,
        license=license_name,
        parser_version=parser_version,
        acts=acts,
        limitations=tuple(limitations),
        metadata=metadata,
        manifest_hash=manifest_hash,
        provisions_sha256=provisions_sha256,
    )


def iter_normalized_provisions(
    snapshot_dir: str | Path,
    manifest: NormalizedManifest,
    *,
    require_text: bool = True,
) -> Iterator[NormalizedProvision]:
    directory = Path(snapshot_dir)
    path = directory / "provisions.jsonl"
    known_acts = {act.act_id for act in manifest.acts}
    seen: set[str] = set()
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, start=1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
            except json.JSONDecodeError as exc:
                raise LegalCorpusError(
                    f"provisions.jsonl:{line_number}: invalid JSON: {exc}"
                ) from exc
            if not isinstance(raw, dict):
                raise LegalCorpusError(
                    f"provisions.jsonl:{line_number}: line must be a JSON object"
                )
            provision = _parse_provision(raw, line_number=line_number)
            if provision.act_id not in known_acts:
                raise LegalCorpusError(
                    f"provisions.jsonl:{line_number}: unknown act_id {provision.act_id!r}"
                )
            if require_text and not provision.text.strip():
                raise LegalCorpusError(
                    f"provisions.jsonl:{line_number}: text is required for a legal corpus"
                )
            if provision.provision_id in seen:
                raise LegalCorpusError(
                    f"provisions.jsonl:{line_number}: duplicate provision_id "
                    f"{provision.provision_id!r}"
                )
            seen.add(provision.provision_id)
            yield provision


async def load_normalized_legal_snapshot(
    session: AsyncSession,
    snapshot_dir: str | Path,
    *,
    commit: bool = True,
) -> dict[str, Any]:
    """Import a normalized snapshot idempotently and immutably.

    Re-importing the same snapshot id with the same content hash is a no-op.
    Re-importing a different content under the same id raises
    SnapshotIntegrityError: a frozen snapshot cannot silently change.
    """

    manifest = read_normalized_snapshot(snapshot_dir)
    existing = (
        await session.execute(
            select(LegalSourceSnapshot).where(
                LegalSourceSnapshot.snapshot_id == manifest.snapshot_id
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        if existing.manifest_hash == manifest.manifest_hash:
            return {
                "snapshot_id": manifest.snapshot_id,
                "manifest_hash": manifest.manifest_hash,
                "acts": 0,
                "provisions": 0,
                "editions": 0,
                "skipped": True,
            }
        raise SnapshotIntegrityError(
            f"snapshot {manifest.snapshot_id!r} already exists with a different hash"
        )

    acts_repo = LegalActRepository(session)
    provisions_repo = LegalProvisionRepository(session)
    editions_repo = LegalEditionRepository(session)
    snapshots_repo = LegalSourceSnapshotRepository(session)

    act_db_ids: dict[str, Any] = {}
    imported_acts = 0
    for act in manifest.acts:
        row = await acts_repo.upsert(
            act_id=act.act_id,
            jurisdiction="RU",
            act_type=act.act_type,
            code=act.code,
            act_number=act.act_number,
            act_date=act.act_date,
            title=act.title,
            source_metadata={
                **act.metadata,
                "snapshot_id": manifest.snapshot_id,
                "provider": manifest.provider,
                "official_status": manifest.official_status,
                "license": manifest.license,
                "source_url": act.source_url or manifest.source_url,
                "retrieved_at": manifest.retrieved_at.isoformat(),
            },
        )
        act_db_ids[act.act_id] = row.id
        imported_acts += 1

    imported_provisions = 0
    imported_editions = 0
    for provision in iter_normalized_provisions(snapshot_dir, manifest):
        prov = await provisions_repo.upsert(
            act_id=act_db_ids[provision.act_id],
            provision_id=provision.provision_id,
            article=provision.article,
            part=provision.part,
            point=provision.point,
            paragraph=provision.paragraph,
            text=provision.text,
            text_hash=provision.text_hash,
            metadata_json={
                **provision.metadata,
                "snapshot_id": manifest.snapshot_id,
                "provider": manifest.provider,
                "official_status": manifest.official_status,
                "license": manifest.license,
                "effective_from": _iso(provision.effective_from),
                "effective_to": _iso(provision.effective_to),
            },
        )
        imported_provisions += 1

        edition_exists = (
            await session.execute(
                select(LegalEdition).where(LegalEdition.edition_id == provision.edition_id)
            )
        ).scalar_one_or_none()
        if edition_exists is not None:
            continue

        limitations = list(provision.limitations)
        if provision.source_status != "official":
            limitations.append("source_status_not_official")
        if not provision.source_artifact_sha256:
            limitations.append("source_artifact_hash_missing")
        if not provision.history_available:
            limitations.append("edition_history_unverified")
        limitations = list(dict.fromkeys(limitations))

        await editions_repo.add(
            provision_id=prov.id,
            edition_id=provision.edition_id,
            effective_from=provision.effective_from,
            effective_to=provision.effective_to,
            consolidation_status=provision.consolidation_status,
            source_status=provision.source_status,
            history_available=provision.history_available,
            source_name=provision.source_name or manifest.provider,
            source_url=provision.source_url or manifest.source_url,
            source_artifact_sha256=provision.source_artifact_sha256,
            retrieved_at=manifest.retrieved_at,
            extractor_version=manifest.parser_version,
            record_hash=provision.record_hash,
            limitations=limitations,
            metadata_json={
                **provision.metadata,
                "snapshot_id": manifest.snapshot_id,
                "provider": manifest.provider,
                "official_status": manifest.official_status,
                "license": manifest.license,
            },
        )
        imported_editions += 1

    snapshot_limitations = list(manifest.limitations)
    if manifest.official_status != "official":
        snapshot_limitations.append("snapshot_is_not_official")
    if not any(act.source_url for act in manifest.acts):
        snapshot_limitations.append("act_source_url_missing")

    await snapshots_repo.upsert(
        snapshot_id=manifest.snapshot_id,
        provider=manifest.provider,
        retrieved_at=manifest.retrieved_at,
        manifest_hash=manifest.manifest_hash,
        coverage_stats={
            "acts": imported_acts,
            "provisions": imported_provisions,
            "editions": imported_editions,
            "act_codes": sorted({act.code for act in manifest.acts}),
            "provisions_sha256": manifest.provisions_sha256,
        },
        limitations=list(dict.fromkeys(snapshot_limitations)),
        metadata_json={
            **manifest.metadata,
            "source_url": manifest.source_url,
            "official_status": manifest.official_status,
            "license": manifest.license,
            "parser_version": manifest.parser_version,
        },
    )
    if commit:
        await session.commit()

    return {
        "snapshot_id": manifest.snapshot_id,
        "manifest_hash": manifest.manifest_hash,
        "provider": manifest.provider,
        "official_status": manifest.official_status,
        "acts": imported_acts,
        "provisions": imported_provisions,
        "editions": imported_editions,
        "skipped": False,
    }


def _parse_act(raw: Any) -> NormalizedAct:
    if not isinstance(raw, dict):
        raise LegalCorpusError("manifest.acts entries must be mappings")
    act_id = _required_str(raw, "act_id")
    code = _required_str(raw, "code")
    title = _required_str(raw, "title")
    act_date = None
    if raw.get("act_date"):
        act_date = _parse_date(str(raw["act_date"]), field_name="act_date")
    metadata = raw.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise LegalCorpusError(f"act {act_id!r}: metadata must be a mapping")
    return NormalizedAct(
        act_id=act_id,
        code=code,
        title=title,
        act_type=str(raw.get("act_type") or "code"),
        act_number=str(raw.get("act_number") or ""),
        act_date=act_date,
        source_url=str(raw.get("source_url") or ""),
        metadata=metadata,
    )


def _parse_provision(raw: dict[str, Any], *, line_number: int) -> NormalizedProvision:
    prefix = f"provisions.jsonl:{line_number}"
    act_id = _required_str(raw, "act_id", prefix=prefix)
    provision_id = _required_str(raw, "provision_id", prefix=prefix)
    article = _required_str(raw, "article", prefix=prefix)
    text = str(raw.get("text") or "")
    source_status = str(raw.get("source_status") or "secondary_dataset").lower()
    if source_status not in ALLOWED_SOURCE_STATUSES:
        raise LegalCorpusError(
            f"{prefix}: source_status must be one of {sorted(ALLOWED_SOURCE_STATUSES)}"
        )

    effective_from = _optional_date(raw.get("effective_from"), f"{prefix}.effective_from")
    effective_to = _optional_date(raw.get("effective_to"), f"{prefix}.effective_to")
    if effective_from and effective_to and effective_from > effective_to:
        raise LegalCorpusError(f"{prefix}: effective_from is after effective_to")

    limitations = _string_list(raw.get("limitations"), f"{prefix}.limitations")
    metadata = raw.get("metadata") or {}
    if not isinstance(metadata, dict):
        raise LegalCorpusError(f"{prefix}: metadata must be a mapping")

    artifact_hash = str(raw.get("source_artifact_sha256") or "").lower()
    if artifact_hash and not _is_sha256_hex(artifact_hash):
        raise LegalCorpusError(f"{prefix}: source_artifact_sha256 must be 64 hex chars")

    return NormalizedProvision(
        act_id=act_id,
        provision_id=provision_id,
        article=article,
        part=_optional_str(raw.get("part")),
        point=_optional_str(raw.get("point")),
        paragraph=_optional_str(raw.get("paragraph")),
        text=text,
        effective_from=effective_from,
        effective_to=effective_to,
        source_status=source_status,
        consolidation_status=str(raw.get("consolidation_status") or "history_unverified"),
        source_name=str(raw.get("source_name") or ""),
        source_url=str(raw.get("source_url") or ""),
        source_artifact_sha256=artifact_hash,
        limitations=limitations,
        metadata=metadata,
    )


def _required_str(
    raw: dict[str, Any],
    key: str,
    *,
    prefix: str = "manifest",
) -> str:
    value = str(raw.get(key) or "").strip()
    if not value:
        raise LegalCorpusError(f"{prefix}.{key} is required")
    return value


def _optional_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _string_list(value: Any, field_name: str) -> list[str]:
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise LegalCorpusError(f"{field_name} must be a list of strings")
    return [item for item in value if item.strip()]


def _parse_datetime(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise LegalCorpusError(f"retrieved_at is not ISO-8601: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed


def _parse_date(value: str, *, field_name: str) -> date:
    try:
        return date.fromisoformat(value[:10])
    except ValueError as exc:
        raise LegalCorpusError(f"{field_name} is not ISO date: {value!r}") from exc


def _optional_date(value: Any, field_name: str) -> date | None:
    if value in (None, ""):
        return None
    return _parse_date(str(value), field_name=field_name)


def _iso(value: date | None) -> str | None:
    return value.isoformat() if value else None


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _is_sha256_hex(value: str) -> bool:
    return len(value) == 64 and all(char in "0123456789abcdef" for char in value)
