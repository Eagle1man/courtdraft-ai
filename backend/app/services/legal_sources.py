"""Legal Sources layer (Stage 2.x, additive, behind flags).

Provides adapter interface, local adapter over existing law data/DB snapshot
entities, and edition resolver with honest provenance/status fields. This does
not claim verified historical coverage unless explicitly available.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any, Protocol

from app.config import get_settings
from app.verification.laws import LawRegistry, Norm

OFFICIAL_SOURCE_STATUSES = frozenset({"official", "official_consolidated"})
VERIFIED_CONSOLIDATION_STATUSES = frozenset({"derived_consolidation", "official_consolidated"})


def is_official_source_status(source_status: str) -> bool:
    """Является ли статус источника официальным, а не производным набором данных."""
    return source_status.strip().lower() in OFFICIAL_SOURCE_STATUSES


def is_verified_consolidation_status(consolidation_status: str) -> bool:
    """Подтверждена ли консолидация, а не только наличие производной истории."""
    return consolidation_status.strip().lower() in VERIFIED_CONSOLIDATION_STATUSES


@dataclass(slots=True)
class LegalProvisionHit:
    code: str
    article: str
    part: str | None = None
    point: str | None = None
    text: str = ""
    title: str = ""
    source_name: str = "local_data_laws"
    source_url: str = ""
    retrieved_at: datetime | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    source_status: str = "secondary_dataset"
    consolidation_status: str = "history_unverified"
    history_available: bool = False
    limitations: list[str] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def record_hash(self) -> str:
        raw = "|".join(
            [
                self.code,
                self.article,
                self.part or "",
                self.point or "",
                self.text,
                self.source_status,
                self.consolidation_status,
                str(self.effective_from or ""),
                str(self.effective_to or ""),
            ]
        )
        return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()


class LegalSourceAdapter(Protocol):
    async def search_provisions(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]: ...

    async def get_provision(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None: ...

    async def get_source_metadata(self, act_id: str | None = None) -> dict[str, Any]: ...


def _sqlite_path_from_settings() -> Path | None:
    try:
        from app.db.session import build_database_url, is_sqlite

        cfg = get_settings()
        url = build_database_url(cfg)
        if not is_sqlite(url):
            return None
        # sqlite+aiosqlite:///C:/... or sqlite:///...
        path = url.split("sqlite+aiosqlite:///", 1)[-1]
        if path == url:
            path = url.split("sqlite:///", 1)[-1]
        if path == url or not path:
            return None
        # Windows drive path like C:/...
        return Path(path)
    except Exception:
        return None


def _parse_date_value(raw: Any) -> date | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, date) and not isinstance(raw, datetime):
        return raw
    try:
        s = str(raw)[:10]
        return date.fromisoformat(s)
    except Exception:
        return None


def _json_load(raw: Any, default: Any) -> Any:
    if raw is None:
        return default
    if isinstance(raw, (dict, list)):
        return raw
    try:
        return json.loads(raw)
    except Exception:
        return default


def _row_to_mapping(row: sqlite3.Row) -> dict[str, Any]:
    # У sqlite3.Row нет Mapping.get, а оператор in проверяет значения, не имена столбцов.
    return dict(zip(row.keys(), row, strict=True))


def _edition_covers(ed_from: date | None, ed_to: date | None, as_of: date | None) -> bool:
    if as_of is None:
        return True
    if ed_from and as_of < ed_from:
        return False
    return not (ed_to and as_of > ed_to)


class LocalLawRegistryAdapter:
    """Local adapter backed by existing `data/laws` JSON registry (scaffold/fallback)."""

    def __init__(self, laws_dir: Path | None = None, corpus_path: Path | None = None) -> None:
        cfg = get_settings()
        self.laws_dir = laws_dir or cfg.laws_dir
        # Корпус дополняет ручной data/laws; его записи остаются с
        # неподтверждённой редакцией, поэтому EditionResolver вернёт
        # edition_unverified, а не «проверено».
        self.registry = LawRegistry.load(
            self.laws_dir,
            corpus_path=corpus_path if corpus_path is not None else cfg.laws_corpus_path,
            editions_registry_path=getattr(cfg, "law_editions_registry_path", None),
        )
        self.snapshot_id = (
            f"local-laws-{hashlib.sha256(str(self.laws_dir).encode()).hexdigest()[:12]}"
        )

    def _norm_to_hit(self, norm: Norm, *, as_of: date | None = None) -> LegalProvisionHit:
        history_available = bool(norm.valid_from or norm.valid_to)
        in_force = norm.is_in_force(as_of) if as_of is not None else norm.is_in_force(date.today())
        limitations = [
            "text_not_available_in_local_registry",
            "edition_history_not_verified",
        ]
        if not norm.edition_verified:
            limitations.append("edition_source_unverified")
        if as_of is not None and not history_available:
            limitations.append("as_of_unresolved_due_to_missing_history")
        return LegalProvisionHit(
            code=norm.code,
            article=norm.article,
            title=norm.title,
            text="",
            source_name="local_data_laws",
            retrieved_at=datetime.now(UTC),
            effective_from=norm.valid_from,
            effective_to=norm.valid_to,
            source_status="secondary_dataset",
            consolidation_status="history_unverified"
            if not history_available
            else "derived_consolidation",
            history_available=history_available,
            limitations=limitations,
            metadata={
                "in_force_on_date": in_force if as_of is not None else None,
                "snapshot_id": self.snapshot_id,
                "provider": "local",
                "adapter": "registry",
                "edition": norm.edition,
                "edition_verified": norm.edition_verified,
            },
        )

    def search_provisions_sync(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        q = (query or "").strip().lower()
        out: list[LegalProvisionHit] = []
        for c, norms in self.registry.norms.items():
            if code and c != code:
                continue
            for norm in norms.values():
                hay = f"{c} {norm.article} {norm.title}".lower()
                if q and q not in hay:
                    continue
                out.append(self._norm_to_hit(norm, as_of=as_of))
                if len(out) >= limit:
                    return out
        return out

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        norm = self.registry.norms.get(code, {}).get(article)
        if norm is None:
            return None
        return self._norm_to_hit(norm, as_of=as_of)

    async def search_provisions(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        return self.search_provisions_sync(query, code=code, as_of=as_of, limit=limit)

    async def get_provision(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        return self.get_provision_sync(code, article, part=part, point=point, as_of=as_of)

    async def get_source_metadata(self, act_id: str | None = None) -> dict[str, Any]:
        return {
            "provider": "local",
            "snapshot_id": self.snapshot_id,
            "laws_dir": str(self.laws_dir),
            "codes": sorted(self.registry.norms.keys()),
            "limitations": [
                "local_registry_metadata_only",
                "no_full_provision_text",
                "history_may_be_unverified",
            ],
            "adapter": "registry",
        }


class DbLocalSnapshotAdapter:
    """Reads imported legal snapshot entities from local DB (read-only, sync-capable).

    Prefers DB snapshot data when available; returns honest provenance/edition
    statuses and snapshot metadata. Falls back to None/empty so callers can
    combine with registry adapter.
    """

    def __init__(self, db_path: Path | None = None, laws_dir: Path | None = None) -> None:
        cfg = get_settings()
        self.db_path = db_path or _sqlite_path_from_settings()
        self.laws_dir = laws_dir or cfg.laws_dir
        self._ensure_attempted = False

    def _connect(self) -> sqlite3.Connection | None:
        if not self.db_path or not Path(self.db_path).exists():
            return None
        try:
            conn = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=2.0)
            conn.row_factory = sqlite3.Row
            return conn
        except Exception:
            try:
                conn = sqlite3.connect(str(self.db_path), timeout=2.0)
                conn.row_factory = sqlite3.Row
                return conn
            except Exception:
                return None

    def _laws_dir_manifest(self) -> tuple[str, str] | None:
        try:
            laws_dir = Path(self.laws_dir)
            files = (
                sorted([p for p in laws_dir.glob("*.json") if p.is_file()])
                if laws_dir.exists()
                else []
            )
            manifest_src = "|".join(
                f"{p.name}:{p.stat().st_size}:{int(p.stat().st_mtime)}" for p in files
            )
            manifest_hash = (
                hashlib.sha256(manifest_src.encode("utf-8")).hexdigest()
                if files
                else hashlib.sha256(str(laws_dir).encode()).hexdigest()
            )
            snapshot_id = f"local-laws-{manifest_hash[:16]}"
            return snapshot_id, manifest_hash
        except Exception:
            return None

    def ensure_snapshot_loaded_sync(self) -> dict[str, Any] | None:
        """Импортировать локальные нормы в snapshot-таблицы при необходимости."""
        if self._ensure_attempted:
            return self._latest_snapshot_meta_sync(provider="local")
        self._ensure_attempted = True
        if not self.db_path or not Path(self.db_path).exists():
            return None
        man = self._laws_dir_manifest()
        if not man:
            return None
        snapshot_id, _manifest_hash = man
        try:
            conn = self._connect()
            if conn is None:
                return None
            try:
                cur = conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='legal_source_snapshots'"
                )
                if cur.fetchone() is None:
                    return None
                row = conn.execute(
                    "SELECT snapshot_id FROM legal_source_snapshots WHERE snapshot_id=?",
                    (snapshot_id,),
                ).fetchone()
                if row is not None:
                    return self._latest_snapshot_meta_sync(provider="local")
                latest = self._latest_snapshot_meta_sync(provider="local")
                # A normalized/full-text snapshot should not be overshadowed by the
                # legacy metadata-only file-registry auto-load.
                if latest and latest.get("snapshot_id") != snapshot_id:
                    lims = latest.get("limitations") or []
                    cov = latest.get("coverage_stats") or {}
                    if "no_full_provision_text" not in lims and int(cov.get("provisions") or 0) > 0:
                        return latest
            finally:
                conn.close()
            from app.services.legal_snapshot import load_local_legal_snapshot_sync

            res = load_local_legal_snapshot_sync(Path(self.db_path), Path(self.laws_dir))
            return res or self._latest_snapshot_meta_sync(provider="local")
        except Exception:
            return self._latest_snapshot_meta_sync(provider="local")

    @staticmethod
    def _code_aliases(code: str) -> list[str]:
        c = (code or "").strip()
        if not c:
            return []
        aliases = [c]
        # short <-> "X РФ" aliases for common RF codes/corpuses
        if c.endswith(" РФ"):
            short = c[:-3].strip()
            if short:
                aliases.append(short)
        elif c in {"ГК", "АПК", "ГПК", "НК", "УК", "ТК", "СК", "ЖК", "КоАП", "КАС", "БК", "ЗК"}:
            aliases.append(f"{c} РФ")
        # GK may be imported as per-part acts (pravo savetext snapshot)
        base = c
        if base == "ГК":
            base = "ГК РФ"
        if base == "ГК РФ" or base.startswith("ГК РФ ч"):
            for part in ("ГК РФ ч.1", "ГК РФ ч.2", "ГК РФ ч.3", "ГК РФ ч.4"):
                aliases.append(part)
            aliases.append("ГК РФ")
            aliases.append("ГК")
        # de-dup preserving order
        out: list[str] = []
        seen: set[str] = set()
        for a in aliases:
            if a and a not in seen:
                seen.add(a)
                out.append(a)
        return out

    def _is_rdk_variant_provision(self, prov: Mapping[str, Any]) -> bool:
        pid = str(prov["provision_id"] or "") if "provision_id" in prov else ""
        meta = _json_load(prov.get("metadata"), {})
        rdk = meta.get("rdk")
        return (":rdk:" in pid) or (rdk is not None and str(rdk).isdigit())

    def _provision_score(
        self, item: tuple[Mapping[str, Any], Mapping[str, Any]], *, prefer_canonical: bool = False
    ) -> tuple[int, int, int, int, int]:
        _act, prov = item
        txt = str(prov["text"] or "") if "text" in prov else ""
        meta = _json_load(prov.get("metadata"), {})
        snap = str(meta.get("snapshot_id") or "")
        provider = str(meta.get("provider") or "")
        official_pref = (
            1 if ("pravo" in snap or "pravo" in provider or provider.startswith("pravo")) else 0
        )
        is_rdk = 1 if self._is_rdk_variant_provision(prov) else 0
        canonical_pref = 0 if is_rdk else 1
        if prefer_canonical:
            return (
                canonical_pref,
                1 if txt.strip() else 0,
                official_pref,
                1 if snap else 0,
                len(txt),
            )
        return (1 if txt.strip() else 0, official_pref, canonical_pref, 1 if snap else 0, len(txt))

    def _find_provision_candidates(
        self, conn: sqlite3.Connection, code: str, article: str, part: str | None, point: str | None
    ) -> list[tuple[Mapping[str, Any], Mapping[str, Any]]]:
        candidates: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
        for cand in self._code_aliases(code):
            try:
                act_rows = conn.execute("SELECT * FROM legal_acts WHERE code=?", (cand,)).fetchall()
                acts = [_row_to_mapping(row) for row in act_rows]
            except Exception:
                acts = []
            for act in acts:
                sql = "SELECT * FROM legal_provisions WHERE act_id=? AND article=?"
                params: list[Any] = [act["id"], str(article)]
                if part is not None:
                    sql += " AND part=?"
                    params.append(part)
                if point is not None:
                    sql += " AND point=?"
                    params.append(point)
                try:
                    provs = [
                        _row_to_mapping(row) for row in conn.execute(sql, params).fetchall()
                    ]
                except Exception:
                    provs = []
                for prov in provs:
                    candidates.append((act, prov))
        # de-dup by provision id
        uniq: list[tuple[Mapping[str, Any], Mapping[str, Any]]] = []
        seen_ids: set[str] = set()
        for candidate_act, candidate_prov in candidates:
            pid = str(candidate_prov["id"]) if "id" in candidate_prov else None
            if pid and pid in seen_ids:
                continue
            if pid:
                seen_ids.add(pid)
            uniq.append((candidate_act, candidate_prov))
        return uniq

    def _find_provision_row(
        self, conn: sqlite3.Connection, code: str, article: str, part: str | None, point: str | None
    ) -> tuple[Mapping[str, Any] | None, Mapping[str, Any] | None]:
        candidates = self._find_provision_candidates(conn, code, article, part, point)
        if not candidates:
            return None, None
        # prefer canonical (non-rdk) provisions with actual text over rdk history variants
        ranked = sorted(
            candidates, key=lambda x: self._provision_score(x, prefer_canonical=True), reverse=True
        )
        return ranked[0]

    def _latest_snapshot_meta_sync(self, provider: str = "local") -> dict[str, Any] | None:
        conn = self._connect()
        if conn is None:
            return None
        try:
            if provider == "local":
                # Prefer latest snapshot with actual provision text; consider all providers.
                cur = conn.execute(
                    "SELECT snapshot_id, provider, manifest_hash, coverage_stats, "
                    "limitations, metadata, retrieved_at, created_at "
                    "FROM legal_source_snapshots ORDER BY created_at DESC"
                )
                rows = [_row_to_mapping(row) for row in cur.fetchall()]
                if not rows:
                    return None

                def meta_of(row: Mapping[str, Any]) -> dict[str, Any]:
                    return {
                        "snapshot_id": row["snapshot_id"],
                        "provider": row["provider"],
                        "manifest_hash": row["manifest_hash"] or "",
                        "coverage_stats": _json_load(row["coverage_stats"], {}),
                        "limitations": _json_load(row["limitations"], []),
                        "metadata": _json_load(row["metadata"], {}),
                        "retrieved_at": row["retrieved_at"],
                    }

                metas: list[dict[str, Any]] = [meta_of(r) for r in rows]

                def is_full(m: dict[str, Any]) -> bool:
                    lims = m.get("limitations") or []
                    cov = m.get("coverage_stats") or {}
                    return (
                        int(cov.get("provisions") or 0) > 0 and "no_full_provision_text" not in lims
                    )

                # Сначала полный локальный snapshot, затем любой полный.
                predicates: tuple[Callable[[dict[str, Any]], bool], ...] = (
                    lambda m: str(m.get("provider", "")).startswith("local") and is_full(m),
                    lambda m: is_full(m),
                    lambda m: str(m.get("provider", "")).startswith("local"),
                )
                for pred in predicates:
                    for m in metas:
                        if pred(m):
                            return m
                return metas[0]
            cur = conn.execute(
                "SELECT snapshot_id, provider, manifest_hash, coverage_stats, "
                "limitations, metadata, retrieved_at "
                "FROM legal_source_snapshots WHERE provider=? "
                "ORDER BY created_at DESC LIMIT 1",
                (provider,),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "snapshot_id": row["snapshot_id"],
                "provider": row["provider"],
                "manifest_hash": row["manifest_hash"] or "",
                "coverage_stats": _json_load(row["coverage_stats"], {}),
                "limitations": _json_load(row["limitations"], []),
                "metadata": _json_load(row["metadata"], {}),
                "retrieved_at": row["retrieved_at"],
            }
        except Exception:
            return None
        finally:
            conn.close()

    def latest_snapshot_meta_sync(self, provider: str = "local") -> dict[str, Any] | None:
        self.ensure_snapshot_loaded_sync()
        return self._latest_snapshot_meta_sync(provider=provider)

    def _select_edition(
        self, editions: list[dict[str, Any]], as_of: date | None
    ) -> dict[str, Any] | None:
        if not editions:
            return None
        # prefer edition covering as_of
        if as_of is not None:
            covering = [
                e
                for e in editions
                if _edition_covers(e.get("effective_from"), e.get("effective_to"), as_of)
            ]
            if covering:
                # choose the one with latest effective_from among covering
                covering.sort(key=lambda e: e.get("effective_from") or date.min)
                return covering[-1]
            # none covering: return closest by effective_from (or last known)
            with_from = [e for e in editions if e.get("effective_from") is not None]
            if with_from:
                with_from.sort(key=lambda e: e["effective_from"])
                # last edition starting at or before as_of else first after
                before = [e for e in with_from if e["effective_from"] <= as_of]
                return before[-1] if before else with_from[0]
        # no as_of: prefer open-ended/latest
        open_ended = [e for e in editions if e.get("effective_to") is None]
        if open_ended:
            open_ended.sort(key=lambda e: e.get("effective_from") or date.min)
            return open_ended[-1]
        editions_sorted = sorted(editions, key=lambda e: e.get("effective_from") or date.min)
        return editions_sorted[-1]

    def _row_to_hit(
        self,
        prov: Mapping[str, Any],
        act: Mapping[str, Any],
        editions: list[dict[str, Any]],
        snap_meta: dict[str, Any] | None,
        as_of: date | None,
        extra_meta: dict[str, Any] | None = None,
    ) -> LegalProvisionHit:
        ed = self._select_edition(editions, as_of)
        history_available = (
            any(
                bool(e.get("history_available")) or e.get("effective_from") or e.get("effective_to")
                for e in editions
            )
            if editions
            else False
        )
        in_force_on_date = None
        effective_from = ed.get("effective_from") if ed else None
        effective_to = ed.get("effective_to") if ed else None
        if ed and as_of is not None:
            in_force_on_date = _edition_covers(effective_from, effective_to, as_of)
            covering = [
                e
                for e in editions
                if _edition_covers(e.get("effective_from"), e.get("effective_to"), as_of)
            ]
            if not covering:
                in_force_on_date = False

        prov_text = str(prov["text"] or "") if "text" in prov else ""
        limitations = list(_json_load(ed.get("limitations") if ed else None, []))
        if not editions:
            limitations.append("edition_not_found_in_snapshot")
        if as_of is not None and not history_available:
            limitations.append("as_of_unresolved_due_to_missing_history")
        # only mark missing text when there is no provision text either
        if not prov_text:
            limitations.append("text_not_available_in_local_snapshot")

        # merge snapshot-level limitations, but avoid attributing metadata-only snapshot
        # "no full text" to a provision that actually has text
        if snap_meta:
            for lim in snap_meta.get("limitations") or []:
                if lim == "no_full_provision_text" and prov_text:
                    continue
                if lim == "local_registry_metadata_only" and prov_text:
                    continue
                if lim not in limitations:
                    limitations.append(lim)

        source_status = (ed.get("source_status") if ed else None) or "secondary_dataset"
        consolidation_status = (ed.get("consolidation_status") if ed else None) or (
            "history_unverified" if not history_available else "derived_consolidation"
        )
        source_name = (ed.get("source_name") if ed else None) or "local_data_laws_snapshot"
        source_url = (ed.get("source_url") if ed else None) or ""
        retrieved_at = None
        if ed and ed.get("retrieved_at"):
            try:
                retrieved_at = datetime.fromisoformat(str(ed.get("retrieved_at")))
            except Exception:
                retrieved_at = None

        prov_meta = _json_load(prov.get("metadata"), {})
        meta = dict(prov_meta)
        if ed:
            em = _json_load(ed.get("metadata"), {})
            meta.update({k: v for k, v in em.items() if v is not None})

        conflict = False
        conflict_details: dict[str, Any] = {}
        if as_of is not None and editions:
            covering = [
                e
                for e in editions
                if _edition_covers(e.get("effective_from"), e.get("effective_to"), as_of)
            ]
            rec_hashes = sorted(
                {str(e.get("record_hash") or "") for e in covering if e.get("record_hash")}
            )
            srcs = sorted(
                {str(e.get("source_name") or "") for e in covering if e.get("source_name")}
            )
            if len(rec_hashes) > 1 or len(srcs) > 1:
                conflict = True
                conflict_details = {
                    "covering_editions": len(covering),
                    "record_hashes": rec_hashes,
                    "sources": srcs,
                }
        if conflict:
            source_status = "source_conflict"
            consolidation_status = "source_conflict"
            limitations = list(dict.fromkeys(list(limitations) + ["source_conflict"]))

        prov_snapshot_id = prov_meta.get("snapshot_id") or meta.get("snapshot_id")
        effective_snapshot_id = prov_snapshot_id or ((snap_meta or {}).get("snapshot_id"))
        meta.update(
            {
                "provider": "local",
                "adapter": "db_snapshot",
                "snapshot_id": effective_snapshot_id,
                "manifest_hash": (snap_meta or {}).get("manifest_hash") or "",
                "in_force_on_date": in_force_on_date if as_of is not None else None,
                "edition_id": ed.get("edition_id") if ed else None,
                "provision_db_id": str(prov["id"]) if "id" in prov else None,
                "source_conflict": conflict,
                "conflict_details": conflict_details,
            }
        )
        if snap_meta and snap_meta.get("coverage_stats") and not prov_snapshot_id:
            meta["snapshot_coverage"] = snap_meta.get("coverage_stats")
        if extra_meta:
            # do not overwrite core provenance keys except additive history/selection info
            for k, v in extra_meta.items():
                if v is not None:
                    meta[k] = v
        # if indicative rdk-date selection used, be honest in limitations
        sel = meta.get("selected_variant") or {}
        if (
            sel.get("indicative_date_selection")
            and "as_of_selection_indicative_portal_label_date" not in limitations
        ):
            limitations.append("as_of_selection_indicative_portal_label_date")

        return LegalProvisionHit(
            code=str(act["code"] or ""),
            article=str(prov["article"] or ""),
            part=prov.get("part"),
            point=prov.get("point"),
            text=prov_text,
            title=str(prov_meta.get("title") or ""),
            source_name=source_name,
            source_url=source_url,
            retrieved_at=retrieved_at,
            effective_from=effective_from,
            effective_to=effective_to,
            source_status=source_status,
            consolidation_status=consolidation_status,
            history_available=history_available,
            limitations=limitations,
            metadata=meta,
        )

    def _load_editions_for_provision(
        self, conn: sqlite3.Connection, prov_id: object
    ) -> list[dict[str, Any]]:
        try:
            ed_rows = conn.execute(
                "SELECT * FROM legal_editions WHERE provision_id=? ORDER BY effective_from ASC",
                (prov_id,),
            ).fetchall()
        except Exception:
            ed_rows = []
        editions: list[dict[str, Any]] = []
        for r in ed_rows:
            d = _row_to_mapping(r)
            d["effective_from"] = _parse_date_value(d.get("effective_from"))
            d["effective_to"] = _parse_date_value(d.get("effective_to"))
            editions.append(d)
        return editions

    def _variant_summary(
        self, prov: Mapping[str, Any], editions: list[dict[str, Any]]
    ) -> dict[str, Any]:
        meta = _json_load(prov.get("metadata"), {})
        ed = self._select_edition(editions, None)
        eff = (
            (ed or {}).get("effective_from")
            or _parse_date_value(meta.get("portal_date_iso"))
            or _parse_date_value(meta.get("effective_from"))
        )
        effective_to = ed.get("effective_to") if ed else None
        return {
            "provision_id": str(prov["provision_id"] or "") if "provision_id" in prov else "",
            "rdk": meta.get("rdk"),
            "effective_from": eff.isoformat()
            if hasattr(eff, "isoformat") and eff
            else (str(eff) if eff else None),
            "effective_to": (
                effective_to.isoformat()
                if effective_to and hasattr(effective_to, "isoformat")
                else None
            ),
            "edition_date_label": meta.get("edition_date_label") or meta.get("portal_date_label"),
            "amending_law": meta.get("amending_law") or meta.get("portal_amending_law"),
            "source_url": (ed or {}).get("source_url") or meta.get("source_url"),
            "artifact_sha256": (ed or {}).get("source_artifact_sha256")
            or meta.get("artifact_sha256")
            or meta.get("source_artifact_sha256"),
            "text_sha256": (
                hashlib.sha256((str(prov["text"] or "")).encode("utf-8")).hexdigest()
                if "text" in prov
                else ""
            ),
            "snapshot_id": meta.get("snapshot_id"),
            "is_rdk_variant": self._is_rdk_variant_provision(prov),
        }

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        self.ensure_snapshot_loaded_sync()
        conn = self._connect()
        if conn is None:
            return None
        try:
            snap_meta = self.latest_snapshot_meta_sync(provider="local")
            candidates = self._find_provision_candidates(conn, code, article, part, point)
            if not candidates:
                return None

            # load editions for all candidates to support as_of selection and history exposure
            cand_data: list[
                tuple[Mapping[str, Any], Mapping[str, Any], list[dict[str, Any]]]
            ] = []
            for act_c, prov_c in candidates:
                eds = self._load_editions_for_provision(conn, prov_c["id"])
                cand_data.append((act_c, prov_c, eds))

            selected: tuple[
                Mapping[str, Any], Mapping[str, Any], list[dict[str, Any]]
            ] | None = None
            selection_mode = "canonical"
            if as_of is not None:
                # Выбор редакции по дате является ориентировочным.
                dated: list[
                    tuple[date, Mapping[str, Any], Mapping[str, Any], list[dict[str, Any]]]
                ] = []
                for act_c, prov_c, eds in cand_data:
                    meta = _json_load(prov_c.get("metadata"), {})
                    eff = None
                    # prefer edition effective_from
                    for e in eds:
                        if e.get("effective_from"):
                            eff = e.get("effective_from")
                            break
                    if eff is None:
                        eff = _parse_date_value(meta.get("portal_date_iso")) or _parse_date_value(
                            meta.get("effective_from")
                        )
                    if eff is not None:
                        dated.append((eff, act_c, prov_c, eds))
                if dated:
                    dated.sort(key=lambda x: x[0])
                    before = [x for x in dated if x[0] <= as_of]
                    pick = before[-1] if before else None
                    if pick is not None:
                        selected = (pick[1], pick[2], pick[3])
                        selection_mode = (
                            "history_variant_by_as_of_indicative"
                            if self._is_rdk_variant_provision(selected[1])
                            else "dated_edition_by_as_of_indicative"
                        )
            if selected is None:
                ranked = sorted(
                    cand_data,
                    key=lambda x: self._provision_score((x[0], x[1]), prefer_canonical=True),
                    reverse=True,
                )
                selected = ranked[0]
            selected_act, selected_prov, selected_editions = selected

            # history variants summary (rdk and other dated variants)
            history_variants: list[dict[str, Any]] = []
            for _act_c, prov_c, eds in cand_data:
                vs = self._variant_summary(prov_c, eds)
                if (
                    vs.get("is_rdk_variant")
                    or vs.get("effective_from")
                    or vs.get("rdk") is not None
                ):
                    history_variants.append(vs)

            def _vsort(v: dict[str, Any]) -> tuple[int, date, str]:
                ef = v.get("effective_from")
                try:
                    return (0, _parse_date_value(ef) or date.min, str(v.get("rdk") or ""))
                except Exception:
                    return (1, date.min, str(v.get("rdk") or ""))

            history_variants = sorted(history_variants, key=_vsort)

            extra_meta: dict[str, Any] = {}
            if history_variants:
                extra_meta["history_variants"] = history_variants
                extra_meta["history_variants_count"] = len(history_variants)
                extra_meta["history_variants_available"] = True
            extra_meta["selected_variant"] = {
                "provision_id": str(selected_prov["provision_id"] or "")
                if "provision_id" in selected_prov
                else "",
                "selection_mode": selection_mode,
                "is_rdk_variant": self._is_rdk_variant_provision(selected_prov),
                "as_of": as_of.isoformat() if as_of else None,
                "indicative_date_selection": bool(as_of and selection_mode.endswith("indicative")),
            }
            return self._row_to_hit(
                selected_prov,
                selected_act,
                selected_editions,
                snap_meta,
                as_of,
                extra_meta=extra_meta,
            )
        except Exception:
            return None
        finally:
            conn.close()

    def search_provisions_sync(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        self.ensure_snapshot_loaded_sync()
        conn = self._connect()
        if conn is None:
            return []
        q = f"%{(query or '').strip().lower()}%"
        try:
            snap_meta = self.latest_snapshot_meta_sync(provider="local")
            sql = (
                "SELECT p.*, a.code as act_code, a.id as act_db_id, a.title as act_title "
                "FROM legal_provisions p JOIN legal_acts a ON a.id = p.act_id "
                "WHERE (lower(a.code) LIKE ? OR lower(p.article) LIKE ? "
                "OR lower(p.text) LIKE ? OR lower(COALESCE(p.metadata,'')) LIKE ?)"
            )
            params: list[Any] = [q, q, q, q]
            if code:
                sql += " AND a.code=?"
                params.append(code)
            sql += " ORDER BY p.article LIMIT ?"
            params.append(int(limit))
            rows = [_row_to_mapping(row) for row in conn.execute(sql, params).fetchall()]
            out: list[LegalProvisionHit] = []
            for r in rows:
                act_row = conn.execute(
                    "SELECT * FROM legal_acts WHERE id=? LIMIT 1", (r["act_id"],)
                ).fetchone()
                if not act_row:
                    continue
                act = _row_to_mapping(act_row)
                ed_rows = conn.execute(
                    "SELECT * FROM legal_editions WHERE provision_id=? ORDER BY effective_from ASC",
                    (r["id"],),
                ).fetchall()
                editions: list[dict[str, Any]] = []
                for er in ed_rows:
                    d = _row_to_mapping(er)
                    d["effective_from"] = _parse_date_value(d.get("effective_from"))
                    d["effective_to"] = _parse_date_value(d.get("effective_to"))
                    editions.append(d)
                out.append(self._row_to_hit(r, act, editions, snap_meta, as_of))
            return out
        except Exception:
            return []
        finally:
            conn.close()

    async def search_provisions(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        return self.search_provisions_sync(query, code=code, as_of=as_of, limit=limit)

    async def get_provision(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        return self.get_provision_sync(code, article, part=part, point=point, as_of=as_of)

    async def get_source_metadata(self, act_id: str | None = None) -> dict[str, Any]:
        meta = self.latest_snapshot_meta_sync(provider="local") or {}
        meta["adapter"] = "db_snapshot"
        return meta


class LocalLegalAdapter:
    """Combined local adapter: prefers imported DB snapshot entities, falls back to file registry.

    This makes snapshot corpus/provenance available to sync and async callers
    (verification, rag, legal audit) without requiring an async session.
    """

    def __init__(self, laws_dir: Path | None = None, db_path: Path | None = None) -> None:
        self.registry = LocalLawRegistryAdapter(laws_dir=laws_dir)
        self.db = DbLocalSnapshotAdapter(db_path=db_path, laws_dir=laws_dir)

    def get_provision_sync(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        hit = self.db.get_provision_sync(code, article, part=part, point=point, as_of=as_of)
        if hit is not None:
            return hit
        return self.registry.get_provision_sync(code, article, part=part, point=point, as_of=as_of)

    def search_provisions_sync(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        hits = self.db.search_provisions_sync(query, code=code, as_of=as_of, limit=limit)
        if hits:
            return hits
        return self.registry.search_provisions_sync(query, code=code, as_of=as_of, limit=limit)

    async def search_provisions(
        self, query: str, *, code: str | None = None, as_of: date | None = None, limit: int = 10
    ) -> list[LegalProvisionHit]:
        return self.search_provisions_sync(query, code=code, as_of=as_of, limit=limit)

    async def get_provision(
        self,
        code: str,
        article: str,
        *,
        part: str | None = None,
        point: str | None = None,
        as_of: date | None = None,
    ) -> LegalProvisionHit | None:
        return self.get_provision_sync(code, article, part=part, point=point, as_of=as_of)

    async def get_source_metadata(self, act_id: str | None = None) -> dict[str, Any]:
        meta = self.db.latest_snapshot_meta_sync(provider="local")
        if meta:
            meta["adapter"] = "db_snapshot+registry_fallback"
            return meta
        return await self.registry.get_source_metadata(act_id=act_id)


@dataclass(slots=True)
class EditionResolution:
    status: str  # resolved | edition_unverified | date_unresolved | missing | source_conflict
    as_of: date | None
    provision: LegalProvisionHit | None
    history_available: bool
    limitations: list[str] = field(default_factory=list)
    details: dict[str, Any] = field(default_factory=dict)


class EditionResolver:
    def __init__(self, adapter: LegalSourceAdapter) -> None:
        self.adapter = adapter

    def resolve_sync(
        self,
        code: str,
        article: str,
        *,
        as_of: date | None = None,
        part: str | None = None,
        point: str | None = None,
    ) -> EditionResolution:
        if hasattr(self.adapter, "get_provision_sync"):
            hit = self.adapter.get_provision_sync(
                code, article, part=part, point=point, as_of=as_of
            )
        else:
            import asyncio

            try:
                asyncio.get_running_loop()
                hit = None
            except RuntimeError:
                hit = asyncio.run(
                    self.adapter.get_provision(code, article, part=part, point=point, as_of=as_of)
                )
        return self._resolution_from_hit(
            hit, code=code, article=article, as_of=as_of, part=part, point=point
        )

    def _resolution_from_hit(
        self,
        hit: LegalProvisionHit | None,
        *,
        code: str,
        article: str,
        as_of: date | None,
        part: str | None,
        point: str | None,
    ) -> EditionResolution:
        if hit is None:
            return EditionResolution(
                status="missing",
                as_of=as_of,
                provision=None,
                history_available=False,
                limitations=["provision_not_found"],
                details={"code": code, "article": article, "part": part, "point": point},
            )

        # honor explicit source conflict marker if present
        if hit.source_status == "source_conflict" or hit.consolidation_status == "source_conflict":
            return EditionResolution(
                status="source_conflict",
                as_of=as_of,
                provision=hit,
                history_available=hit.history_available,
                limitations=list(hit.limitations) + ["source_conflict"],
                details={
                    "source_status": hit.source_status,
                    "consolidation_status": hit.consolidation_status,
                },
            )

        if as_of is None:
            return EditionResolution(
                status="edition_unverified",
                as_of=None,
                provision=hit,
                history_available=hit.history_available,
                limitations=list(hit.limitations) + ["as_of_not_provided"],
                details={"reason": "as_of_required_for_edition_resolution"},
            )

        in_force = hit.metadata.get("in_force_on_date")
        # Наличие истории и производная консолидация не подтверждают действие
        # нормы на конкретную дату: без явного результата дата не разрешена.
        if (
            in_force is None
            or not hit.history_available
            or not is_verified_consolidation_status(hit.consolidation_status)
        ):
            status = "date_unresolved" if in_force is None else "edition_unverified"
            lim = list(hit.limitations)
            if in_force is None:
                lim.append("in_force_on_date_not_confirmed")
            if in_force is False:
                lim.append("not_in_force_by_available_metadata")
            if not is_verified_consolidation_status(hit.consolidation_status):
                lim.append("consolidation_not_verified")
            return EditionResolution(
                status=status,
                as_of=as_of,
                provision=hit,
                history_available=hit.history_available,
                limitations=lim,
                details={
                    "in_force_on_date": in_force,
                    "source_status": hit.source_status,
                    "consolidation_status": hit.consolidation_status,
                },
            )

        if in_force is False:
            return EditionResolution(
                status="date_unresolved",
                as_of=as_of,
                provision=hit,
                history_available=hit.history_available,
                limitations=list(hit.limitations) + ["not_in_force_on_date"],
                details={"in_force_on_date": False},
            )

        if in_force is not True:
            # Истинное значение недостаточно: подтверждением считается только
            # явный булев результат, а не строка или число из нестрогих данных.
            return EditionResolution(
                status="edition_unverified",
                as_of=as_of,
                provision=hit,
                history_available=hit.history_available,
                limitations=list(hit.limitations) + ["in_force_on_date_not_confirmed"],
                details={
                    "in_force_on_date": in_force,
                    "source_status": hit.source_status,
                    "consolidation_status": hit.consolidation_status,
                },
            )

        if not is_official_source_status(hit.source_status):
            return EditionResolution(
                status="edition_unverified",
                as_of=as_of,
                provision=hit,
                history_available=hit.history_available,
                limitations=list(hit.limitations) + ["official_source_required"],
                details={
                    "in_force_on_date": True,
                    "source_status": hit.source_status,
                    "consolidation_status": hit.consolidation_status,
                },
            )

        return EditionResolution(
            status="resolved",
            as_of=as_of,
            provision=hit,
            history_available=hit.history_available,
            limitations=list(hit.limitations),
            details={"in_force_on_date": True},
        )

    async def resolve(
        self,
        code: str,
        article: str,
        *,
        as_of: date | None = None,
        part: str | None = None,
        point: str | None = None,
    ) -> EditionResolution:
        hit = await self.adapter.get_provision(code, article, part=part, point=point, as_of=as_of)
        return self._resolution_from_hit(
            hit, code=code, article=article, as_of=as_of, part=part, point=point
        )


async def get_default_legal_adapter() -> LegalSourceAdapter:
    # Stage 2.x: prefer imported DB snapshot entities, fall back to file registry.
    cfg = get_settings()
    provider = (cfg.legal_source_provider or "local").lower()
    if provider != "local":
        return LocalLegalAdapter(cfg.laws_dir)
    return LocalLegalAdapter(cfg.laws_dir)
