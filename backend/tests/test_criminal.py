"""Уголовный контур: псевдонимизация, сроки, гейты и quote-gate."""
from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from app.api.routes.criminal import _analysis_out, _locate
from app.config import (
    CriminalClaimMode,
    EmbeddingProviderName,
    LLMProviderName,
    Settings,
)
from app.criminal import skills
from app.criminal.agent import (
    MAX_STEPS,
    AnalysisResult,
    _abstract_fabula,
    _run_selection_pipeline,
    _verify_claims,
    _verify_cloud_claims,
    run_analysis,
)
from app.criminal.excerpts import (
    EXCERPT_SCHEMA,
    build_excerpts,
    render,
    resolve_selection,
)
from app.criminal.policy import Consent, DenyReason, decide, residual_pii
from app.criminal.vault import CaseVault, VaultUnavailable, new_key
from app.db.bootstrap import ensure_schema
from app.ingestion.jurisdiction import CRIMINAL, detect_jurisdiction
from app.llm.base import LLMRequest, LLMResponse
from app.main import create_app
from app.models.entities import DocumentChunk
from app.services.case_service import db
from app.validation.evidence import QuoteStatus, check_quote
from app.verification.laws import LawRegistry, Norm

TEXTS = {
    "01_protocol.txt": (
        "Протокол допроса от 15.03.2024. Допрошен Иванов Иван Иванович, "
        "проживающий: 101000, г. Москва, ул. Ленина, д. 5. "
        "Телефон +7 916 123-45-67. Защитник не участвовал."
    ),
    "02_charge.txt": "Обвинение по ст. 111 ч. 4 УК РФ. Деяние 01.02.2020.",
}
SECRET = "criminal-test-secret-" + "x" * 40
_REAL_LAWS_DIR = Path(__file__).resolve().parents[1] / "data" / "laws"


def _consent(
    case_id: str = "case-1", *, now: datetime | None = None,
) -> Consent:
    return Consent(
        case_id=case_id,
        granted_by="advocate",
        granted_at=now or datetime.now(UTC),
        tasks=("abstract_legal_reasoning",),
        client_informed=True,
        expires_at=(now or datetime.now(UTC)) + timedelta(hours=1),
    )


def test_mask_hides_names_phones_dates() -> None:
    vault = CaseVault.build("case-1", list(TEXTS.values()))
    masked, report = vault.mask(TEXTS["01_protocol.txt"])
    assert "Иванов" not in masked
    assert "123-45-67" not in masked
    assert "15.03.2024" not in masked
    assert "[ЛИЦО-1]" in masked and "[ДАТА:D" in masked
    assert not report.leaks


def test_mask_detects_standalone_surname_without_full_name() -> None:
    vault = CaseVault.build("case-1", ["иванов сообщил обстоятельства."])
    for text in ("Иванов сообщил обстоятельства.", "иванов сообщил обстоятельства."):
        masked, report = vault.mask(text)
        assert "иванов" not in masked.lower()
        assert "[ЛИЦО-1]" in masked and not report.leaks


def test_mask_covers_lowercase_full_name() -> None:
    source = "иванов иван иванович сообщил."
    vault = CaseVault.build("case-1", [source])
    masked, report = vault.mask(source)
    assert "иван" not in masked.lower()
    assert "[ЛИЦО-1]" in masked and not report.leaks


def test_mask_covers_surname_patronymic_and_yo_role_forms() -> None:
    vault = CaseVault.build("case-1", ["Иванов Иван Иванович", "Осуждён Петров Иван Петрович"])
    for text in ("Иванов сообщил обстоятельства.", "Иванович отказался.", "Иван дал показания."):
        masked, report = vault.mask(text)
        assert "[ЛИЦО-" in masked
        assert not report.leaks
    masked, report = vault.mask("Осуждён Петров Иван Петрович.")
    assert "Петрович" not in masked and not report.leaks


def test_mask_uses_existing_external_guard_for_other_pii() -> None:
    vault = CaseVault.build("case-1", [])
    masked, report = vault.mask("Почта person@example.com")
    assert "person@example.com" in masked
    assert "external_guard" in report.leaks


def test_unmask_roundtrip() -> None:
    vault = CaseVault.build("case-1", list(TEXTS.values()))
    masked, _ = vault.mask(TEXTS["01_protocol.txt"])
    restored, problems = vault.unmask(masked)
    assert not problems
    assert "Иванов Иван Иванович" in restored
    assert "15.03.2024" in restored


def test_unknown_token_blocks() -> None:
    vault = CaseVault.build("case-1", list(TEXTS.values()))
    restored, problems = vault.unmask("Показания [ЛИЦО-99] подтверждены.")
    assert problems and "[ЛИЦО-99]" in restored
    _, problems = vault.unmask("Чужой токен [ЛИЦО-1000].")
    assert problems
    _, problems = vault.unmask("Некорректный токен [ЛИЦО-X].")
    assert problems
    for token in (
        "[ФИО-X]", "[PERSON-X]", "[ЛИЦО - X]", "[]",
        "[ЛИЦО-" + "X" * 81 + "]", "[ЛИЦО-\nX]",
    ):
        _, problems = vault.unmask(f"Неизвестный токен {token}.")
        assert problems
    unknown_offset = 1
    while unknown_offset in vault.date_offsets:
        unknown_offset += 1
    token = f"[ДАТА:D{unknown_offset:+d}]"
    restored, problems = vault.unmask(f"Выдуманная дата {token}.")
    assert problems and restored.endswith(token + ".")


def test_random_epoch_is_not_derived_from_case_id(monkeypatch: pytest.MonkeyPatch) -> None:
    values = iter((10, 20))
    monkeypatch.setattr("app.criminal.vault.secrets.randbelow", lambda _limit: next(values))
    first = CaseVault.build("same-case", [])
    second = CaseVault.build("same-case", [])
    assert (second.epoch - first.epoch).days == 10


def test_extend_keeps_existing_tokens() -> None:
    vault = CaseVault.build("case-1", [TEXTS["01_protocol.txt"]])
    before = {entry.value: entry.token for entry in vault.entries}
    vault.extend(["Петров Пётр Петрович явился 20.03.2024."])
    after = {entry.value: entry.token for entry in vault.entries}
    assert all(after[value] == token for value, token in before.items())
    masked, report = vault.mask("Петров Пётр Петрович явился 20.03.2024.")
    assert "Петров" not in masked and not report.leaks


def test_vault_encrypted_roundtrip(tmp_path: Path) -> None:
    key = new_key()
    vault = CaseVault.build("case-1", list(TEXTS.values()))
    path = tmp_path / "c.vault"
    vault.save(path, key)
    assert "Иванов" not in path.read_bytes().decode("utf-8", "ignore")
    loaded = CaseVault.load(path, key)
    assert loaded.case_id == "case-1"
    assert loaded.epoch == vault.epoch
    assert loaded.date_offsets == vault.date_offsets
    assert len(loaded.entries) == len(vault.entries)


def test_secret_vault_has_no_open_key_and_checks_case(tmp_path: Path) -> None:
    path = tmp_path / "case-1.vault"
    vault = CaseVault.open_or_create(
        path, case_id="case-1", texts=list(TEXTS.values()), secret=SECRET,
    )
    assert path.is_file()
    assert not (tmp_path / "case-1.key").exists()
    assert "Иванов" not in path.read_bytes().decode("utf-8", "ignore")
    loaded = CaseVault.load_with_secret(path, SECRET, expected_case_id="case-1")
    assert loaded.epoch == vault.epoch
    with pytest.raises(VaultUnavailable):
        CaseVault.load_with_secret(path, SECRET, expected_case_id="case-2")
    with pytest.raises(VaultUnavailable):
        CaseVault.load_with_secret(path, "wrong-" + "y" * 40, expected_case_id="case-1")


def test_vault_fail_closed_without_secret(tmp_path: Path) -> None:
    path = tmp_path / "case.vault"
    with pytest.raises(VaultUnavailable):
        CaseVault.open_or_create(path, case_id="case-1", texts=[], secret="short")
    assert not path.exists()


def test_corrupt_vault_is_rejected(tmp_path: Path) -> None:
    path = tmp_path / "case.vault"
    path.write_bytes(b"not-a-vault")
    with pytest.raises(VaultUnavailable):
        CaseVault.load_with_secret(path, SECRET, expected_case_id="case-1")


def test_open_key_path_is_never_written(tmp_path: Path) -> None:
    vault = CaseVault.build("case-1", [])
    with pytest.raises(VaultUnavailable):
        vault.save_with_secret(tmp_path / "case-1.key", SECRET)
    assert not (tmp_path / "case-1.key").exists()


def test_vault_secret_is_hidden_in_settings_repr() -> None:
    settings = Settings(criminal_vault_secret=SECRET)
    assert SECRET not in repr(settings)


def test_cloud_denied_without_consent() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    decision = decide(
        cfg, case_id="case-1", task="abstract_legal_reasoning",
        masked_text="фабула [ЛИЦО-1]", consent=None, vault_leaks=[],
    )
    assert not decision.allowed and DenyReason.NO_CONSENT in decision.reasons


def test_cloud_denied_by_default() -> None:
    decision = decide(
        Settings(), case_id="case-1", task="abstract_legal_reasoning",
        masked_text="фабула", consent=None, vault_leaks=[],
    )
    assert DenyReason.CLOUD_DISABLED in decision.reasons


def test_consent_is_bound_to_case_and_expiry() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    kwargs: dict[str, Any] = {
        "task": "abstract_legal_reasoning", "masked_text": "фабула", "vault_leaks": [],
    }
    wrong_case = decide(cfg, case_id="case-2", consent=_consent("case-1"), **kwargs)
    assert DenyReason.CONSENT_CASE_MISMATCH in wrong_case.reasons
    old = datetime.now(UTC) - timedelta(hours=25)
    expired = decide(cfg, case_id="case-1", consent=_consent(now=old), **kwargs)
    assert DenyReason.CONSENT_EXPIRED in expired.reasons


def test_naive_consent_timestamp_is_invalid() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    consent = Consent(
        "case-1", "advocate", datetime(2026, 1, 1, 12),  # noqa: DTZ001
        ("abstract_legal_reasoning",), True,
    )
    decision = decide(
        cfg, case_id="case-1", task="abstract_legal_reasoning",
        masked_text="фабула", consent=consent, vault_leaks=[],
    )
    assert DenyReason.CONSENT_INVALID in decision.reasons


def test_special_category_blocks_even_with_consent() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    decision = decide(
        cfg, case_id="case-1", task="abstract_legal_reasoning",
        masked_text="судимость [ЛИЦО-1] и диагноз", consent=_consent(), vault_leaks=[],
    )
    assert DenyReason.SPECIAL_CATEGORY in decision.reasons


def test_special_categories_cover_minors_nationality_and_hiv_boundaries() -> None:
    from app.criminal.policy import special_category_present

    assert special_category_present("Национальность — татарская.")
    assert special_category_present("15-летний свидетель сообщил.")
    assert special_category_present("Диагноз: ВИЧ.")
    assert special_category_present("Осуждён по ст. 75 УПК РФ.")
    assert special_category_present("Назначено лечение от заболевания.")
    assert not special_category_present("Иванович дал показания.")


def test_protocol_task_always_denied() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    consent = Consent(
        "case-1", "advocate", datetime.now(UTC), ("verbatim_protocol",), True,
    )
    decision = decide(
        cfg, case_id="case-1", task="verbatim_protocol",
        masked_text="x", consent=consent, vault_leaks=[],
    )
    assert DenyReason.TASK_DENIED in decision.reasons


def test_external_masking_guard_and_empty_payload() -> None:
    cfg = Settings(allow_cloud_llm=True, llm_provider=LLMProviderName.OPENAI)
    decision = decide(
        cfg, case_id="case-1", task="abstract_legal_reasoning",
        masked_text="почта person@example.com", consent=_consent(), vault_leaks=[],
    )
    assert DenyReason.EXTERNAL_GUARD_REJECTED in decision.reasons
    empty = decide(
        cfg, case_id="case-1", task="abstract_legal_reasoning",
        masked_text="  ", consent=_consent(), vault_leaks=[],
    )
    assert DenyReason.EMPTY_PAYLOAD in empty.reasons


def test_residual_pii_detector_does_not_return_raw_values() -> None:
    assert residual_pii("Иванов Иван Иванович") == ["person"]
    assert residual_pii("15.03.2024") == ["calendar_date"]
    assert residual_pii("+7 916 123-45-67") == ["phone"]
    assert not residual_pii("[ЛИЦО-1] и [ДАТА:D+47]")


def test_limitation_needs_category() -> None:
    finding = skills.limitation_check(
        act_date=date(2020, 2, 1), category=None, filing_date=date(2026, 1, 1),
    )
    assert finding.code == "LIMITATION_NO_CATEGORY"
    assert finding.severity is skills.Severity.BLOCK
    assert finding.verification == skills.REQUIRES_REVIEW


def test_limitation_expired_and_leap_day_safe() -> None:
    finding = skills.limitation_check(
        act_date=date(2015, 1, 1), category="небольшой тяжести",
        filing_date=date(2026, 1, 1),
    )
    assert finding.code == "LIMITATION_EXPIRED"
    leap = skills.limitation_check(
        act_date=date(2020, 2, 29), category="особо тяжкое",
        filing_date=date(2021, 1, 1),
    )
    assert leap.code == "LIMITATION_RUNNING"
    assert "28.02.2035" in leap.reason


def test_detention_uses_full_timestamp() -> None:
    start = datetime(2026, 1, 1, 10, tzinfo=UTC)
    exact = skills.detention_check(start, start + timedelta(hours=48))
    assert exact is not None and exact.code == "DETENTION_OK"
    over = skills.detention_check(start, start + timedelta(hours=48, minutes=1))
    assert over is not None and over.code == "DETENTION_OVER_48H"
    naive = datetime(2026, 1, 3, 10)  # noqa: DTZ001
    mismatch = skills.detention_check(start, naive)
    assert mismatch is not None and mismatch.code == "DETENTION_TIMEZONE_UNKNOWN"


def test_appeal_deadline_has_review_marker() -> None:
    finding = skills.appeal_deadline(date(2026, 1, 1), None, today=date(2026, 1, 10))
    assert finding is not None and finding.code == "APPEAL_TERM"
    assert skills.REQUIRES_REVIEW in finding.reason


def test_no_counsel_evidence_flagged_with_exact_source() -> None:
    findings = skills.admissibility_check(TEXTS)
    finding = next(item for item in findings if item.code == "EVIDENCE_NO_COUNSEL")
    assert finding.severity is skills.Severity.WARN
    assert finding.source == "01_protocol.txt"
    assert check_quote(finding.quote, TEXTS[finding.source]).status is QuoteStatus.EXACT


def test_presumption_blocks_guilt_but_not_negation() -> None:
    assert skills.presumption_check("Иванов виновен в содеянном.")
    assert not skills.presumption_check("По версии обвинения Иванов совершил деяние.")
    assert not skills.presumption_check("Иванов не виновен в содеянном.")


def test_criminal_norms_keep_part_and_point() -> None:
    norms = skills.criminal_norms("по ст. 111 ч. 4 УК РФ и ст. 75 УПК РФ")
    assert ("111", "4", "", "УК") in norms
    assert ("75", "", "", "УПК") in norms


def test_missing_criminal_law_registry_is_not_verified() -> None:
    findings = skills.norms_check({"doc-1": "Ссылка на ст. 75 УПК РФ."}, LawRegistry())
    assert findings and findings[0].code == "LAW_NOT_FOUND"
    assert findings[0].evidence
    assert skills.REQUIRES_REVIEW in findings[0].reason


def test_law_edition_and_missing_event_date_are_gaps() -> None:
    registry = LawRegistry()
    registry.add(Norm("УПК", "75", valid_from=date(2027, 1, 1)))
    findings = skills.norms_check(
        {"doc-1": "Ссылка на ст. 75 УПК РФ."}, registry, on_date=date(2026, 1, 1),
    )
    assert any(item.code == "LAW_EDITION_UNVERIFIED" for item in findings)
    assert all(item.verification == skills.REQUIRES_REVIEW for item in findings)
    missing_date = skills.norms_check({"doc-1": "Ссылка на ст. 75 УПК РФ."}, registry)
    assert any(item.code == "LAW_EVENT_DATE_MISSING" for item in missing_date)
    no_edition = LawRegistry()
    no_edition.add(Norm("УПК", "75"))
    unverified = skills.norms_check(
        {"doc-1": "Ссылка на ст. 75 УПК РФ."}, no_edition, on_date=date(2026, 1, 1),
    )
    assert any(item.code == "LAW_EDITION_UNVERIFIED" for item in unverified)


def test_timeline_conflict_carries_all_document_quotes() -> None:
    texts = {
        "doc-1": "Допрос проведён 10.01.2026.",
        "doc-2": "Допрос проведён 11.01.2026.",
    }
    findings = skills.timeline_contradictions(skills.build_timeline(texts))
    assert findings and findings[0].code == "TIMELINE_CONFLICT"
    assert len(findings[0].evidence) == 2
    for evidence in findings[0].evidence:
        assert check_quote(evidence.quote, texts[evidence.document_id]).status is QuoteStatus.EXACT


def test_timeline_does_not_turn_scheduled_or_neighbor_action_into_event() -> None:
    timeline = skills.build_timeline({"doc-1": "Допрос назначен на 10.01.2026."})
    assert timeline.events and timeline.events[0].kind == "mention"
    assert not skills.timeline_contradictions(timeline)

    timeline = skills.build_timeline({
        "doc-1": "Допрос проведён 10.01.2026. Задержан 11.01.2026.",
        "doc-2": "Допрос проведён 12.01.2026, задержан 13.01.2026.",
    })
    kinds = {(event.when.isoformat(), event.kind) for event in timeline.events}
    assert ("2026-01-10", "interrogation") in kinds
    assert ("2026-01-11", "detention") in kinds
    assert ("2026-01-12", "interrogation") in kinds
    assert ("2026-01-13", "detention") in kinds
    assert ("2026-01-10", "detention") not in kinds

    joined = skills.build_timeline({
        "doc-3": "Допрошен 14.01.2026 и задержан 15.01.2026.",
        "doc-4": "Допрос проведён 16.01.2026 и задержан 17.01.2026.",
    })
    joined_kinds = {(event.when.isoformat(), event.kind) for event in joined.events}
    assert ("2026-01-14", "interrogation") in joined_kinds
    assert ("2026-01-15", "detention") in joined_kinds
    assert ("2026-01-16", "interrogation") in joined_kinds
    assert ("2026-01-17", "detention") in joined_kinds
    assert ("2026-01-14", "detention") not in joined_kinds
    assert ("2026-01-16", "detention") not in joined_kinds


def test_criminal_jurisdiction_detected_without_civil_template() -> None:
    verdict = detect_jurisdiction([
        "Возбуждено уголовное дело. Допрос по правилам ст. 75 УПК РФ.",
        "Материалы направлены в районный суд.",
    ])
    assert verdict.case_type == CRIMINAL
    assert verdict.confidence == "high"


class _CloudProvider:
    name = "test-cloud"

    def __init__(self, response: str) -> None:
        self.response = response
        self.requests: list[LLMRequest] = []

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        return LLMResponse(text=self.response, is_mock=False)

    async def generate_json(
        self, request: LLMRequest, *, default: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        del request
        return default or {}

    async def health(self) -> bool:
        return True


class _SequenceProvider(_CloudProvider):
    """Отдаёт ответы по очереди; после исчерпания повторяет последний."""

    def __init__(self, responses: list[str]) -> None:
        super().__init__(responses[-1] if responses else "")
        self.responses = list(responses)

    async def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        index = min(len(self.requests) - 1, len(self.responses) - 1)
        text = self.responses[index] if self.responses else ""
        return LLMResponse(text=text, is_mock=False)


async def _run_with_cloud(
    response: str, *, mode: CriminalClaimMode = CriminalClaimMode.FREE,
) -> tuple[AnalysisResult, _CloudProvider]:
    source = (
        "Иванов Иван Иванович 15.03.2024. "
        "В материалах указано ст. 75 УПК РФ. Защитник не участвовал."
    )
    texts = {"doc-1": source}
    vault = CaseVault.build("case-1", [source])
    masked, report = vault.mask(source)
    assert not report.leaks
    quote = "В материалах указано ст. 75 УПК РФ."
    assert quote in masked
    provider = _CloudProvider(response)
    result = await run_analysis(
        case_id="case-1",
        texts=texts,
        vault=vault,
        settings=Settings(
            allow_cloud_llm=True,
            llm_provider=LLMProviderName.OPENAI,
            criminal_claim_mode=mode,
        ),
        registry=LawRegistry(),
        source_types={"doc-1": "EVIDENCE"},
        cloud_provider=provider,
        consent=_consent(),
    )
    return result, provider


_SELECT_SOURCE = (
    "Сторона защиты заявила ходатайство. "
    "Суд отказал в удовлетворении ходатайства. "
    "Защитник не участвовал в заседании. "
    "Обвинение не представило доказательств."
)


def _selection_items(*quote_ids: int) -> str:
    return json.dumps({
        "items": [
            {"quote_id": quote_id, "thesis": "дословная выдержка"}
            for quote_id in quote_ids
        ],
    }, ensure_ascii=False)


async def _run_sequence(
    responses: list[str],
    *,
    best_of: int = 1,
    repair_attempts: int = 0,
) -> tuple[AnalysisResult, _SequenceProvider]:
    vault = CaseVault.build("case-1", [_SELECT_SOURCE])
    masked, report = vault.mask(_SELECT_SOURCE)
    assert not report.leaks
    provider = _SequenceProvider(responses)
    result = await run_analysis(
        case_id="case-1",
        texts={"doc-1": _SELECT_SOURCE},
        vault=vault,
        settings=Settings(
            allow_cloud_llm=True,
            llm_provider=LLMProviderName.OPENAI,
            criminal_claim_mode=CriminalClaimMode.SELECT,
            criminal_claim_best_of=best_of,
            criminal_claim_repair_attempts=repair_attempts,
            criminal_claim_best_of_temperature=0.7,
        ),
        registry=LawRegistry(),
        source_types={"doc-1": "EVIDENCE"},
        cloud_provider=provider,
        consent=_consent(),
    )
    return result, provider


async def test_cloud_quote_gate_accepts_only_exact_sourced_claims() -> None:
    response = json.dumps({
        "items": [{
            "thesis": "В материалах указано ст. 75 УПК РФ.",
            "document_id": "doc-1",
            "quote": "В материалах указано ст. 75 УПК РФ.",
        }],
    }, ensure_ascii=False)
    result, provider = await _run_with_cloud(response)
    assert result.cloud_used_view() and len(provider.requests) == 1
    assert len(result.steps_view()) == MAX_STEPS == 6
    assert len(result.cloud_claims_view()) == 1
    assert result.cloud_claims_view()[0].verification == "EXACT_SOURCE_EXCERPT"
    assert not result.unmask_problems_view()
    payload = provider.requests[0].messages[-1].content
    assert "Иванов" not in payload and "15.03.2024" not in payload
    assert provider.requests[0].json_schema is not None


async def test_cloud_rejects_paraphrase_and_invented_number() -> None:
    paraphrase = json.dumps({
        "items": [{
            "thesis": "Требуется проверить ст. 75 УПК РФ.",
            "document_id": "doc-1",
            "quote": "В протоколе указана статья 75 УПК РФ.",
        }],
    }, ensure_ascii=False)
    result, _ = await _run_with_cloud(paraphrase)
    assert not result.cloud_claims_view()
    assert any(finding.code == "CLOUD_QUOTE_GATE_FAILED" for finding in result.findings_view())

    invented = json.dumps({
        "items": [{
            "thesis": "Требуется проверить ст. 999 УПК РФ.",
            "document_id": "doc-1",
            "quote": "В материалах указано ст. 75 УПК РФ.",
        }],
    }, ensure_ascii=False)
    result, _ = await _run_with_cloud(invented)
    assert not result.cloud_claims_view()
    assert any(finding.code == "CLOUD_QUOTE_GATE_FAILED" for finding in result.findings_view())

    semantic_reuse = json.dumps({
        "items": [{
            "thesis": "75 свидетелей подтвердили алиби.",
            "document_id": "doc-1",
            "quote": "В материалах указано ст. 75 УПК РФ.",
        }],
    }, ensure_ascii=False)
    result, _ = await _run_with_cloud(semantic_reuse)
    assert not result.cloud_claims_view()
    assert any(finding.code == "CLOUD_QUOTE_GATE_FAILED" for finding in result.findings_view())


async def test_cloud_rejection_is_all_or_nothing() -> None:
    response = json.dumps({
        "items": [
            {
                "thesis": "В материалах указано ст. 75 УПК РФ.",
                "document_id": "doc-1",
                "quote": "В материалах указано ст. 75 УПК РФ.",
            },
            {
                "thesis": "Выдуманная выдержка.",
                "document_id": "missing",
                "quote": "Выдуманная выдержка.",
            },
        ],
    }, ensure_ascii=False)
    result, _ = await _run_with_cloud(response)
    assert not result.cloud_claims_view()
    assert result.unmask_problems_view()
    assert any(finding.code == "CLOUD_QUOTE_GATE_FAILED" for finding in result.findings_view())


async def test_selection_mode_quotes_source_not_model() -> None:
    """Модель выбрала выдержку 1 и пересказала тезис — цитата всё равно из дела."""
    response = json.dumps({
        "items": [{"quote_id": 1, "thesis": "собственная формулировка модели"}],
    }, ensure_ascii=False)
    result, provider = await _run_with_cloud(
        response, mode=CriminalClaimMode.SELECT,
    )
    assert len(provider.requests) == 1
    claims = result.cloud_claims_view()
    assert len(claims) == 1
    assert claims[0].verification == "EXACT_SOURCE_EXCERPT"
    source = (
        "Иванов Иван Иванович 15.03.2024. "
        "В материалах указано ст. 75 УПК РФ. Защитник не участвовал."
    )
    assert check_quote(claims[0].quote, source).status is QuoteStatus.EXACT
    assert "собственная формулировка модели" not in claims[0].thesis
    assert claims[0].thesis == claims[0].quote
    assert not result.unmask_problems_view()
    payload = provider.requests[0].messages[-1].content
    assert "1. [doc-1]" in payload
    assert "Иванов" not in payload


async def test_selection_mode_partial_acceptance_keeps_good_items() -> None:
    """Смешанный ответ: 2 верных номера приняты, выдуманный отклонён.

    Гейт для каждого пункта не ослаблен. Частичность не прячется: она
    видна в отдельной находке CLOUD_QUOTE_GATE_PARTIAL.
    """
    result, provider = await _run_sequence([_selection_items(1, 2, 999)])
    assert len(provider.requests) == 1
    assert len(result.cloud_claims_view()) == 2
    assert result.unmask_problems_view()
    codes = [finding.code for finding in result.findings_view()]
    assert "CLOUD_QUOTE_GATE_PARTIAL" in codes
    assert "CLOUD_QUOTE_GATE_FAILED" not in codes
    partial = next(
        finding for finding in result.findings_view()
        if finding.code == "CLOUD_QUOTE_GATE_PARTIAL"
    )
    assert "принято 2" in partial.reason and "отклонено 1" in partial.reason
    assert partial.severity is skills.Severity.BLOCK
    assert partial.verification == skills.REQUIRES_REVIEW
    assert result.cloud_output_view()


async def test_selection_mode_all_rejected_stays_failed() -> None:
    """Полностью выдуманный ответ: 0 принято и прежняя находка FAILED."""
    result, _ = await _run_sequence([_selection_items(999, 998)])
    assert not result.cloud_claims_view()
    codes = [finding.code for finding in result.findings_view()]
    assert "CLOUD_QUOTE_GATE_FAILED" in codes
    assert "CLOUD_QUOTE_GATE_PARTIAL" not in codes
    assert not result.cloud_output_view()


async def test_selection_repair_uses_allowed_numbers_and_reason() -> None:
    """Ремонт получает исходные выдержки, причину отказа и допустимые номера."""
    result, provider = await _run_sequence(
        [_selection_items(1, 999), _selection_items(2)],
        repair_attempts=1,
    )
    assert len(provider.requests) == 2
    repair_prompt = provider.requests[1].messages[-1].content
    assert "Допустимые номера выдержек: 1, 2, 3, 4" in repair_prompt
    assert "999" in repair_prompt
    assert "выдержки 999 нет в списке" in repair_prompt
    assert "Отклонённые пункты и причина" in repair_prompt

    claims = result.cloud_claims_view()
    assert len(claims) == 2
    keys = {(claim.document_id, claim.quote) for claim in claims}
    assert len(keys) == 2  # дедупликация по (document_id, quote)
    assert not any("999" in claim.quote for claim in claims)
    assert not result.unmask_problems_view()
    codes = [finding.code for finding in result.findings_view()]
    assert "CLOUD_QUOTE_GATE_PARTIAL" not in codes


async def test_selection_repair_cap_and_rejected_item_excluded() -> None:
    """Не больше repair_attempts дополнительных вызовов; отказ не попадает."""
    result, provider = await _run_sequence(
        [_selection_items(1, 999)],
        repair_attempts=2,
    )
    assert len(provider.requests) == 3  # первый + две попытки ремонта
    claims = result.cloud_claims_view()
    assert len(claims) == 1
    assert not any("999" in claim.quote for claim in claims)
    assert result.unmask_problems_view()
    codes = [finding.code for finding in result.findings_view()]
    assert "CLOUD_QUOTE_GATE_PARTIAL" in codes


async def test_selection_best_of_four_picks_most_accepted() -> None:
    """Best-of-4: четыре вызова, побеждает ответ с 3 принятыми против 1."""
    result, provider = await _run_sequence(
        [
            _selection_items(1),
            _selection_items(1, 2, 3),
            _selection_items(1, 2),
            _selection_items(1),
        ],
        best_of=4,
        repair_attempts=0,
    )
    assert len(provider.requests) == 4
    assert all(request.temperature == 0.7 for request in provider.requests)
    assert len(result.cloud_claims_view()) == 3
    assert not result.unmask_problems_view()


async def test_selection_best_of_one_makes_single_call() -> None:
    """N=1 — ровно один вызов и температура 0.0, поведение не меняется."""
    result, provider = await _run_sequence(
        [_selection_items(1)],
        best_of=1,
        repair_attempts=0,
    )
    assert len(provider.requests) == 1
    assert provider.requests[0].temperature == 0.0
    assert len(result.cloud_claims_view()) == 1


async def test_best_of_prefers_valid_response_over_invalid() -> None:
    """Невалидный JSON не должен выигрывать у валидного ответа с отказами.

    Регрессия: при ключе `(accepted, -rejected, ...)` невалидный ответ
    (0/0) обыгрывал валидный (0 принято, 1 отклонён), и пайплайн падал
    с ValueError, хотя нормальный разобранный ответ был.
    """
    vault = CaseVault.build("case-1", [_SELECT_SOURCE])
    masked, report = vault.mask(_SELECT_SOURCE)
    assert not report.leaks
    excerpts = build_excerpts({"doc-1": masked})
    provider = _SequenceProvider(["это не JSON", _selection_items(999)])
    accepted, problems = await _run_selection_pipeline(
        provider=provider,
        payload=render(excerpts),
        excerpts=excerpts,
        instruction="верни items",
        system_prompt="system",
        schema=EXCERPT_SCHEMA,
        settings=Settings(
            criminal_claim_best_of=2,
            criminal_claim_repair_attempts=0,
        ),
        texts={"doc-1": _SELECT_SOURCE},
        masked_texts={"doc-1": masked},
        vault=vault,
    )
    assert len(provider.requests) == 2
    assert accepted == []
    assert problems
    assert not any("формата" in problem for problem in problems)


async def test_selection_clamps_untrusted_env_limits() -> None:
    """Опечатка в .env не должна порождать сотни вызовов модели."""
    _, best = await _run_sequence([_selection_items(1)], best_of=99)
    assert len(best.requests) == 8  # best_of ограничен 8

    _, repair = await _run_sequence([_selection_items(1, 999)], repair_attempts=99)
    assert len(repair.requests) == 6  # 1 первый + 5 попыток ремонта


def test_verify_claims_accepts_safe_typographic_normalization() -> None:
    """Кавычки-ёлочки не должны отклонять верную цитату."""
    source = 'Он сказал "не помню" на допросе.'
    quote = "Он сказал «не помню»"
    vault = CaseVault.build("case-1", [source])
    verified, problems = _verify_claims(
        [{"thesis": quote, "document_id": "doc-1", "quote": quote}],
        texts={"doc-1": source},
        masked_texts={"doc-1": source},
        vault=vault,
    )
    assert not problems
    assert len(verified) == 1
    assert verified[0].verification == "EXACT_SOURCE_EXCERPT"


def test_verify_claims_rejects_changed_digit_after_normalization() -> None:
    """Нормализация не прощает подмену цифры: это уже не цитата."""
    source = "В материалах указано ст. 75 УПК РФ."
    quote = "В материалах указано ст. 76 УПК РФ."
    vault = CaseVault.build("case-1", [source])
    verified, problems = _verify_claims(
        [{"thesis": quote, "document_id": "doc-1", "quote": quote}],
        texts={"doc-1": source},
        masked_texts={"doc-1": source},
        vault=vault,
    )
    assert not verified
    assert problems


async def test_selection_without_allowed_documents_skips_cloud_call() -> None:
    """Протоколы не отправляются: пустой payload отклоняет политика, вызова нет."""
    source = "Протокол допроса. Допрошен Иванов Иван Иванович."
    vault = CaseVault.build("case-1", [source])
    provider = _CloudProvider(json.dumps({"items": []}, ensure_ascii=False))
    result = await run_analysis(
        case_id="case-1",
        texts={"doc-1": source},
        vault=vault,
        settings=Settings(
            allow_cloud_llm=True,
            llm_provider=LLMProviderName.OPENAI,
            criminal_claim_mode=CriminalClaimMode.SELECT,
        ),
        registry=LawRegistry(),
        source_types={"doc-1": "PROTOCOL"},
        cloud_provider=provider,
        consent=_consent(),
    )
    assert not provider.requests
    assert not result.cloud_used_view()
    assert "empty_payload" in result.cloud_decision_view()


def test_selection_thesis_with_date_falls_back_to_quote() -> None:
    """Дата в тезисе запрещена гейтом, поэтому берётся вся безопасная выдержка."""
    source = "Допрос проведён 10.01.2026; защитник не участвовал."
    excerpts = build_excerpts({"doc-1": source})
    assert excerpts and all(
        item.text == "защитник не участвовал."
        or "10.01.2026" not in item.text
        for item in excerpts
    )
    claims, problems = resolve_selection(
        json.dumps({
            "items": [{"quote_id": 1, "thesis": "Допрос проведён 10.01.2026"}],
        }, ensure_ascii=False),
        excerpts,
    )
    assert not problems
    assert claims[0]["quote"] == excerpts[0].text
    assert "10.01.2026" not in claims[0]["thesis"]


def test_every_excerpt_passes_gate_as_thesis() -> None:
    """Инвариант режима: любая выбранная выдержка проходит quote-gate.

    Модель здесь возвращает заведомую чушь вместо тезиса — и это не должно
    ломать гейт: цитата и тезис берутся из источника.
    """
    source = (
        "Договор заключён 01.02.2020.\n"
        "Сумма долга составляет 150 000 рублей;\n"
        "ответчик оплату не произвёл.\n"
        "Телефон +7 916 123-45-67 указан в анкете."
    )
    masked, report = CaseVault.build("case-1", [source]).mask(source)
    assert not report.leaks
    vault = CaseVault.build("case-1", [source])
    masked, report = vault.mask(source)
    excerpts = build_excerpts({"doc-1": masked})
    assert len(excerpts) >= 2
    response = json.dumps({
        "items": [
            {"quote_id": item.number, "thesis": "пересказ, а не цитата"}
            for item in excerpts
        ],
    }, ensure_ascii=False)
    claims, problems = resolve_selection(response, excerpts)
    assert not problems
    assert len(claims) == len(excerpts)
    verified, gate_problems = _verify_claims(
        claims,
        texts={"doc-1": source},
        masked_texts={"doc-1": masked},
        vault=vault,
    )
    assert not gate_problems
    assert len(verified) == len(excerpts)
    assert all(item.verification == "EXACT_SOURCE_EXCERPT" for item in verified)


def test_excerpts_skip_dates_and_pii() -> None:
    """Дата и телефон, не скрытые маской, не предлагаются: гейт их отклонит."""
    source = (
        "Событие произошло 15.03.2024. "
        "Телефон +7 916 123-45-67 записан в протоколе. "
        "Защитник не участвовал."
    )
    excerpts = build_excerpts({"doc-1": source})
    assert [item.text for item in excerpts] == ["Защитник не участвовал."]


def test_cloud_unknown_token_and_cross_document_date_are_rejected() -> None:
    vault = CaseVault.build("case-1", [])
    for token in ("[ЛИЦО-X]", "[ФИО-X]", "[PERSON-X]", "[ЛИЦО - X]"):
        quote = f"Текст {token}."
        verified, problems = _verify_cloud_claims(
            json.dumps({"items": [{
                "thesis": quote,
                "document_id": "doc-1",
                "quote": quote,
            }]}, ensure_ascii=False),
            texts={"doc-1": quote},
            masked_texts={"doc-1": quote},
            vault=vault,
        )
        assert not verified and problems

    dated = CaseVault.build("case-1", ["Событие 15.03.2024."])
    offset = next(iter(dated.date_offsets))
    token = f"[ДАТА:D{offset:+d}]"
    quote = f"Перенос даты {token}."
    verified, problems = _verify_cloud_claims(
        json.dumps({"items": [{
            "thesis": quote,
            "document_id": "doc-2",
            "quote": quote,
        }]}, ensure_ascii=False),
        texts={"doc-2": quote},
        masked_texts={"doc-2": quote},
        vault=dated,
    )
    assert not verified and problems


def test_external_fabula_excludes_protocols_and_unknown_types() -> None:
    texts = {
        "doc-1": "Протокол допроса от 15.03.2024.",
        "doc-2": "Позиция защиты по материалам.",
    }
    assert not _abstract_fabula(
        texts,
        source_labels={"doc-1": "protocol.txt", "doc-2": "position.txt"},
        source_types={"doc-1": "PROTOCOL", "doc-2": "OTHER"},
    )
    assert not _abstract_fabula(
        {"doc-1": texts["doc-1"]}, source_types={"doc-1": "EVIDENCE"},
    )
    interrogation = "Допрошен Иванов Иван Иванович 15.03.2024. Защитник не участвовал."
    assert not _abstract_fabula(
        {"doc-1": interrogation}, source_types={"doc-1": "EVIDENCE"},
    )
    interrogation_noun = "Допрос состоялся 15.03.2026. Защитник не участвовал."
    assert not _abstract_fabula(
        {"doc-1": interrogation_noun}, source_types={"doc-1": "EVIDENCE"},
    )
    for testimony in (
        "Допрашивали свидетеля 15.03.2024.",
        "Пояснил обстоятельства 15.03.2024.",
        "Объяснял обстоятельства 15.03.2024.",
    ):
        assert not _abstract_fabula(
            {"doc-1": testimony}, source_types={"doc-1": "EVIDENCE"},
        )
    safe = _abstract_fabula(
        {"doc-2": texts["doc-2"]},
        source_labels={"doc-2": "position.txt"},
        source_types={"doc-2": "EVIDENCE"},
    )
    assert "Позиция защиты" in safe


async def test_analysis_sources_are_verified_and_cloud_is_optional() -> None:
    vault = CaseVault.build("case-1", list(TEXTS.values()))
    result = await run_analysis(
        case_id="case-1",
        texts=TEXTS,
        vault=vault,
        settings=Settings(),
        registry=LawRegistry(),
    )
    assert len(result.steps_view()) == 6
    assert not result.cloud_used_view()
    assert DenyReason.CLOUD_DISABLED in result.cloud_decision_view()
    for finding in result.findings_view():
        for evidence in finding.evidence:
            assert check_quote(
                evidence.quote, TEXTS[evidence.document_id],
            ).status is QuoteStatus.EXACT
    assert result.gaps


@pytest_asyncio.fixture
async def criminal_client(tmp_path: Path) -> AsyncIterator[tuple[httpx.AsyncClient, Settings]]:
    settings = Settings(
        app_env="development",
        database_url=f"sqlite+aiosqlite:///{(tmp_path / 'criminal.db').as_posix()}",
        storage_dir=tmp_path / "storage",
        documents_dir=tmp_path / "documents",
        demo_dir=tmp_path / "demo",
        laws_dir=_REAL_LAWS_DIR,
        llm_provider=LLMProviderName.MOCK,
        embedding_provider=EmbeddingProviderName.MOCK,
        criminal_enabled=True,
        criminal_vault_secret=SECRET,
    )
    assert await db.connect(settings), "тесту нужна рабочая БД"
    await ensure_schema()
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client, settings
    finally:
        await db.disconnect()


async def _create_case(
    client: httpx.AsyncClient,
    *,
    case_type: str = "criminal",
    with_document: bool = True,
) -> tuple[str, str]:
    response = await client.post(
        "/api/cases",
        params={"student_code": "S01"},
        json={
            "case_number": f"CR-{uuid.uuid4()}",
            "court_name": "Тестовый суд",
            "case_type": case_type,
            "is_synthetic": True,
            "student_code": "S01",
        },
    )
    assert response.status_code == 201, response.text
    case_id = str(response.json()["id"])
    document_id = ""
    if with_document:
        text = (
            "Возбуждено уголовное дело. Протокол допроса от 15.03.2024. "
            "Допрошен Иванов Иван Иванович. Защитник не участвовал. "
            "Ссылка на ст. 75 УПК РФ."
            if case_type == "criminal" else
            "Исковое заявление о взыскании задолженности по ст. 309 ГК РФ."
        )
        document = await client.post(
            f"/api/cases/{case_id}/documents",
            params={"student_code": "S01"},
            json={
                "filename": "protocol.txt",
                "document_type": "PROTOCOL",
                "mime_type": "text/plain",
                "text": text,
            },
        )
        assert document.status_code == 201, document.text
        document_id = str(document.json()["id"])
    return case_id, document_id


async def test_criminal_api_isolated_sourced_and_no_open_key(
    criminal_client: tuple[httpx.AsyncClient, Settings],
) -> None:
    client, settings = criminal_client
    case_id, document_id = await _create_case(client)
    response = await client.post(
        f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"},
    )
    assert response.status_code == 200, response.text
    payload = response.json()
    assert payload["case_id"] == case_id
    assert len(payload["steps"]) == 6
    assert not payload["cloud_used"]
    assert "cloud_disabled" in payload["cloud_decision"]
    assert "проект" in payload["disclaimer"].lower()
    finding = next(item for item in payload["findings"] if item["code"] == "EVIDENCE_NO_COUNSEL")
    assert finding["evidence"][0]["document_id"] == document_id
    assert "Защитник не участвовал" in finding["evidence"][0]["quote"]
    assert finding["evidence"][0]["paragraph"] >= 1
    assert finding["evidence"][0]["page"] is None
    assert finding["evidence"][0]["locator_status"] == "EXACT_PARAGRAPH_ONLY"
    assert payload["gaps"]
    vault_path = settings.storage_dir / "criminal_vault" / f"{case_id}.vault"
    assert vault_path.is_file()
    assert not list(vault_path.parent.glob("*.key"))
    assert "Иванов" not in vault_path.read_bytes().decode("utf-8", "ignore")


async def test_criminal_api_reopens_same_vault(
    criminal_client: tuple[httpx.AsyncClient, Settings],
) -> None:
    client, settings = criminal_client
    case_id, _ = await _create_case(client)
    url = f"/api/criminal/cases/{case_id}/analyze"
    assert (await client.post(url, params={"student_code": "S01"})).status_code == 200
    path = settings.storage_dir / "criminal_vault" / f"{case_id}.vault"
    before = CaseVault.load_with_secret(path, SECRET, expected_case_id=case_id)
    assert (await client.post(url, params={"student_code": "S01"})).status_code == 200
    after = CaseVault.load_with_secret(path, SECRET, expected_case_id=case_id)
    assert before.epoch == after.epoch
    assert [(item.token, item.value) for item in before.entries] == [
        (item.token, item.value) for item in after.entries
    ]


async def test_criminal_api_access_and_case_type_guards(
    criminal_client: tuple[httpx.AsyncClient, Settings],
) -> None:
    client, _ = criminal_client
    case_id, _ = await _create_case(client)
    url = f"/api/criminal/cases/{case_id}/analyze"
    assert (await client.post(url)).status_code == 403
    assert (await client.post(url, params={"student_code": "FOREIGN"})).status_code == 403
    civil_id, _ = await _create_case(client, case_type="civil")
    criminal_reference = await client.post(
        f"/api/cases/{civil_id}/documents",
        params={"student_code": "S01"},
        json={
            "filename": "criminal-reference.txt",
            "document_type": "EVIDENCE",
            "mime_type": "text/plain",
            "text": "Возбуждено уголовное дело по ст. 75 УПК РФ.",
        },
    )
    assert criminal_reference.status_code == 201
    card = await client.get(f"/api/cases/{civil_id}", params={"student_code": "S01"})
    assert card.status_code == 200 and card.json()["case_type"] == "civil"
    response = await client.post(
        f"/api/criminal/cases/{civil_id}/analyze", params={"student_code": "S01"},
    )
    assert response.status_code == 409


async def test_criminal_api_no_materials_and_disabled_route(
    criminal_client: tuple[httpx.AsyncClient, Settings],
) -> None:
    client, _ = criminal_client
    case_id, _ = await _create_case(client, with_document=False)
    response = await client.post(
        f"/api/criminal/cases/{case_id}/analyze", params={"student_code": "S01"},
    )
    assert response.status_code == 409

    disabled = create_app(Settings(criminal_enabled=False, license_required=False))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=disabled), base_url="http://test",
    ) as other:
        response = await other.post(f"/api/criminal/cases/{uuid.uuid4()}/analyze")
        assert response.status_code == 404


async def test_criminal_api_missing_secret_and_corrupt_vault_fail_closed(
    criminal_client: tuple[httpx.AsyncClient, Settings],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, settings = criminal_client
    case_id, _ = await _create_case(client)
    url = f"/api/criminal/cases/{case_id}/analyze"
    monkeypatch.setattr(settings, "criminal_vault_secret", SecretStr(""))
    response = await client.post(url, params={"student_code": "S01"})
    assert response.status_code == 503
    monkeypatch.setattr(settings, "criminal_vault_secret", SecretStr(SECRET))
    assert (await client.post(url, params={"student_code": "S01"})).status_code == 200
    vault_path = settings.storage_dir / "criminal_vault" / f"{case_id}.vault"
    vault_path.write_bytes(b"corrupted")
    response = await client.post(url, params={"student_code": "S01"})
    assert response.status_code == 503
    assert "Иванов" not in response.text


async def test_foreign_vault_cannot_be_used_for_another_case(
    criminal_client: tuple[httpx.AsyncClient, Settings],
) -> None:
    client, settings = criminal_client
    first_id, _ = await _create_case(client)
    second_id, _ = await _create_case(client)
    first_path = settings.storage_dir / "criminal_vault" / f"{first_id}.vault"
    assert (await client.post(
        f"/api/criminal/cases/{first_id}/analyze", params={"student_code": "S01"},
    )).status_code == 200
    second_path = settings.storage_dir / "criminal_vault" / f"{second_id}.vault"
    second_path.write_bytes(first_path.read_bytes())
    response = await client.post(
        f"/api/criminal/cases/{second_id}/analyze", params={"student_code": "S01"},
    )
    assert response.status_code == 503


def test_locator_uses_document_provenance_without_inventing_page() -> None:
    text = "Первый абзац.\n\nВторой абзац с цитатой."
    quote = "Второй абзац с цитатой."
    chunk = DocumentChunk(text=text, page=4, paragraph=2)
    locator = _locate(
        "doc-1", quote, texts={"doc-1": text}, chunks={"doc-1": [chunk]},
    )
    assert locator["page"] == 4
    assert locator["paragraph"] == 2
    assert locator["locator_status"] == "EXACT_PAGE_PARAGRAPH"
    without_chunk = _locate("doc-1", quote, texts={"doc-1": text}, chunks=None)
    assert without_chunk["page"] is None
    assert without_chunk["locator_status"] == "EXACT_PARAGRAPH_ONLY"


def test_public_finding_never_exposes_raw_leak_values() -> None:
    result = AnalysisResult(case_id="case-1")
    result.add_finding(skills.Finding(
        "MASK_RESIDUAL_PII", skills.Severity.BLOCK,
        "остаточные категории phone; ТРЕБУЕТ ПРОВЕРКИ СПЕЦИАЛИСТОМ",
        verification="MASKING_GUARD",
    ))
    payload = _analysis_out(result)
    assert "+7" not in json.dumps(payload, ensure_ascii=False)
