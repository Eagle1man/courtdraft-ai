"""База законодательства и расчёт госпошлины.

Две проверки, которых не было:

1. Ссылка на норму подтверждается базой законодательства, а не
   материалами дела. Суд применяет ст. 309 ГК — в иске её нет, и раньше
   каждая верная ссылка помечалась неподтверждённой.
2. Госпошлина сверяется с расчётной по цене иска (НК РФ, ст. 333.19).
   Сумма из иска могла быть указана неверно, и это видно только при
   расчёте.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.config import Settings
from app.drafting.operative import MoneyClaim, build_operative
from app.verification.engine import verify_draft
from app.verification.laws import (
    LawRegistry,
    extract_fee,
    state_fee,
    state_fee_order,
)


def make_pack(*texts: str) -> EvidencePack:
    pack = EvidencePack(case_number="T-0001")
    for index, text in enumerate(texts, start=1):
        pack.items.append(
            EvidenceItem(
                category="claims",
                text=text,
                source_document="01_claim.txt",
                source_type="CLAIM",
                order=index,
            )
        )
    return pack


ROOT = Path(__file__).resolve().parent.parent
CORPUS = (
    ROOT.parent / "artifacts" / "corpus" / "official-unverified" / "rag" / "laws.jsonl"
)


def settings() -> Settings:
    # Путь абсолютный: pytest запускается из backend/, и относительный
    # «data/laws» разрешался бы в backend/data/laws, которого нет.
    return Settings(
        app_env="development",
        laws_dir=str(ROOT / "data" / "laws"),
        laws_corpus_path=str(CORPUS),
    )


class TestLawRegistry:
    """Нормы загружаются и находятся."""

    def test_loads_gpk(self) -> None:
        registry = LawRegistry.load(settings().laws_dir)
        assert registry.contains("ГПК", "198")

    def test_loads_gk(self) -> None:
        registry = LawRegistry.load(settings().laws_dir)
        assert registry.contains("ГК", "309")

    def test_absent_article(self) -> None:
        # Ст. 999 у ГК есть, поэтому «выдуманная» статья — 99999.
        registry = LawRegistry.load(settings().laws_dir)
        assert not registry.contains("ГК", "99999")

    def test_missing_reason(self) -> None:
        registry = LawRegistry.load(settings().laws_dir)
        assert "отсутствует" in registry.missing("ГК", "99999")


class TestLawRegistryCorpus:
    """Корпус норм: норма находится, редакция остаётся неподтверждённой."""

    def test_without_corpus_path_old_behaviour(self) -> None:
        """Без корпуса реестр грузится из data/laws, как раньше."""
        registry = LawRegistry.load(settings().laws_dir)
        assert registry.contains("ГПК", "198")
        assert registry.contains("ГК", "309")
        assert not registry.contains("ГК", "809")

    def test_missing_corpus_file_falls_back_to_data_laws(self, tmp_path: Path) -> None:
        """Нет файла корпуса — не падаем, работаем по прежнему набору."""
        registry = LawRegistry.load(
            settings().laws_dir, corpus_path=tmp_path / "no-such-laws.jsonl"
        )
        assert registry.contains("ГПК", "198")
        assert not registry.contains("ГК", "809")

    @pytest.mark.skipif(not CORPUS.is_file(), reason="локальный корпус норм отсутствует")
    def test_gk_809_and_810_found_in_corpus(self) -> None:
        """Ст. 809/810 ГК есть в корпусе — LAW_NOT_FOUND быть не должно."""
        registry = LawRegistry.load(settings().laws_dir, corpus_path=CORPUS)
        assert registry.contains("ГК", "809")
        assert registry.contains("ГК", "810")
        # Дата снимка корпуса не выдаётся за дату вступления в силу:
        # иначе действующая статья «не действовала» бы до 2026 года.
        assert registry.norms["ГК"]["809"].valid_from is None
        assert registry.in_force("ГК", "809", date(2020, 5, 1))

    @pytest.mark.skipif(not CORPUS.is_file(), reason="локальный корпус норм отсутствует")
    def test_gk_809_edition_stays_unverified(self, tmp_path: Path) -> None:
        """Запись корпуса с пометкой «требует проверки» не выдаётся за проверенную."""
        corpus = tmp_path / "laws.jsonl"
        corpus.write_text(
            '{"code": "ГК", "article": "809", "title": "Проценты по договору займа", '
            '"edition": "Локальная выгрузка, требует проверки редакции специалистом"}\n',
            encoding="utf-8",
        )
        registry = LawRegistry.load(settings().laws_dir, corpus_path=corpus)
        norm = registry.norms["ГК"]["809"]
        assert norm.edition_verified is False
        assert "требует проверки" in norm.edition.lower()

    def test_verified_data_laws_record_wins_over_corpus(self) -> None:
        """Проверенная запись data/laws не перекрывается записью корпуса."""
        registry = LawRegistry.load(
            settings().laws_dir,
            corpus_path=CORPUS if CORPUS.is_file() else None,
        )
        assert registry.norms["ГК"]["309"].edition_verified is True

    @pytest.mark.skipif(not CORPUS.is_file(), reason="локальный корпус норм отсутствует")
    def test_absent_article_still_not_found(self) -> None:
        """Несуществующая статья с корпусом всё равно LAW_NOT_FOUND."""
        registry = LawRegistry.load(settings().laws_dir, corpus_path=CORPUS)
        assert not registry.contains("ГК", "99999")
        assert "отсутствует" in registry.missing("ГК", "99999")

    @pytest.mark.skipif(not CORPUS.is_file(), reason="локальный корпус норм отсутствует")
    def test_gk_809_verification_is_edition_gap_not_law_not_found(
        self, tmp_path: Path
    ) -> None:
        """Без подтверждённой редакции 809 — NORM_EDITION_UNVERIFIED, а не LAW_NOT_FOUND."""
        from app.agents.draft_agent import SectionDraft

        pack = make_pack("Истец просит взыскать проценты по договору займа.")
        draft = type("D", (), {})()
        draft.sections = [
            SectionDraft(
                key="motive",
                name="Мотивировочная часть",
                text="Суд применяет ст. 809 ГК РФ о процентах по займу.",
                is_mock=False,
            )
        ]
        # Корпус с неподтверждённой редакцией и пустой реестр: проверяем
        # именно fail-closed ветку корпуса.
        unverified_corpus = tmp_path / "laws.jsonl"
        unverified_corpus.write_text(
            '{"code": "ГК", "article": "809", "title": "Проценты по договору займа", '
            '"edition": "Локальная выгрузка, требует проверки редакции специалистом"}\n',
            encoding="utf-8",
        )
        empty_registry = tmp_path / "empty_registry.json"
        empty_registry.write_text('{"schema_version": 1, "entries": []}', encoding="utf-8")
        gap_settings = Settings(
            app_env="development",
            laws_dir=str(ROOT / "data" / "laws"),
            laws_corpus_path=str(unverified_corpus),
            law_editions_registry_path=str(empty_registry),
        )
        report = verify_draft(draft, pack, settings=gap_settings)
        types = [issue.type.value for issue in report.issues]
        assert "LAW_NOT_FOUND" not in types
        assert "NORM_EDITION_UNVERIFIED" in types
        edition_issue = next(
            i for i in report.issues if i.type.value == "NORM_EDITION_UNVERIFIED"
        )
        assert "ст. 809 ГК" in edition_issue.reason
        assert "ТРЕБУЕТ ПРОВЕРКИ" in edition_issue.reason


class TestLawCheckAgainstBase:
    """Ссылка на существующую норму не требует подтверждения материалом."""

    def test_real_law_not_flagged(self) -> None:
        """Ст. 309 ГК существует — замечания быть не должно."""
        pack = make_pack("Истец просит взыскать задолженность по договору.")
        operative = build_operative(
            [MoneyClaim(amount=150000, basis="задолженность по договору",
                        source="01_claim.txt")],
            legal_basis="ст. 309, 310 ГК РФ",
        )
        from app.agents.draft_agent import SectionDraft
        draft = type("D", (), {})()
        draft.sections = [
            SectionDraft(key="operative", name="Резолютивная часть",
                         text="\n".join(operative.items), is_mock=False)
        ]
        report = verify_draft(draft, pack, settings=settings())
        law_issues = [i for i in report.issues if i.type.value == "LAW_NOT_FOUND"]
        assert not law_issues

    def test_invented_law_flagged(self) -> None:
        """Ст. 99999 ГК не существует — замечание должно быть."""
        pack = make_pack("Истец просит взыскать задолженность по договору.")
        operative = build_operative(
            [MoneyClaim(amount=150000, basis="задолженность по договору",
                        source="01_claim.txt")],
            legal_basis="ст. 99999 ГК РФ",
        )
        from app.agents.draft_agent import SectionDraft
        draft = type("D", (), {})()
        draft.sections = [
            SectionDraft(key="operative", name="Резолютивная часть",
                         text="\n".join(operative.items), is_mock=False)
        ]
        report = verify_draft(draft, pack, settings=settings())
        law_issues = [i for i in report.issues if i.type.value == "LAW_NOT_FOUND"]
        assert law_issues


class TestStateFeeCalculation:
    """Расчёт пошлины по НК РФ — тарифы проверены на 2026-10-19."""

    def test_fee_for_150000_after_2024(self) -> None:
        # Новая редакция: 4 000 + 3% от 50 000 = 5 500
        # (то же число, что назвал рецензент по ст. 333.19).
        assert state_fee(150_000) == 5_500

    def test_fee_for_250000(self) -> None:
        # Пример с zakonrf.info: 4 000 + 3% от 150 000 = 8 500.
        assert state_fee(250_000) == 8_500

    def test_fee_for_100000(self) -> None:
        assert state_fee(100_000) == 4_000

    def test_fee_for_20000(self) -> None:
        assert state_fee(20_000) == 4_000

    def test_fee_zero(self) -> None:
        assert state_fee(0) == 0

    def test_fee_cap_900000(self) -> None:
        # 314 000 + 0,15% от 300 000 000 = 764 000 — ещё под максимумом.
        assert state_fee(400_000_000) == 764_000
        # 314 000 + 0,15% от от 786 666 667 — выше 900 000 → максимум.
        assert state_fee(900_000_000) == 900_000  # noqa: PLR2004 - предел

    def test_fee_before_2024_uses_old_tariff(self) -> None:
        # Прежняя редакция: 3 200 + 2% от 50 000 = 4 200.
        assert state_fee(150_000, date(2020, 5, 1)) == 4_200

    def test_fee_before_2024_minimum(self) -> None:
        # Прежняя редакция: 4% цены иска, но не менее 400.
        assert state_fee(15_000, date(2020, 1, 1)) == 600
        assert state_fee(5_000, date(2015, 1, 1)) == 400

    def test_fee_before_2024_cap_60000(self) -> None:
        # 13 200 + 0,5% от 15 000 000 = 88 200 → не больше 60 000.
        assert state_fee(16_000_000, date(2023, 1, 1)) == 60_000

    def test_fee_edition_boundary_2024(self) -> None:
        # П. 28 ст. 19 ФЗ-259: новая сетка — для исков, направленных
        # в суд после 08.09.2024. Якоря: 80 000 → прежняя 800+3%×60 000
        # = 2 600, новая — фиксированные 4 000.
        assert state_fee(80_000, date(2024, 9, 8)) == 2_600  # noqa: PLR2004 - якорь
        assert state_fee(80_000, date(2024, 9, 9)) == 4_000  # noqa: PLR2004 - якорь

    def test_fee_old_edition_anchors(self) -> None:
        # Якоря прежней редакции: 4% от 10 400 = 416, от 11 100 = 444.
        assert state_fee(10_400, date(2020, 1, 1)) == 416  # noqa: PLR2004 - якорь
        assert state_fee(11_100, date(2020, 1, 1)) == 444  # noqa: PLR2004 - якорь

    def test_fee_pre2010_edition(self) -> None:
        # Редакция 2001 года: 4% цены иска, но не менее 200 руб.;
        # 30 000 → 400 + 3% от 20 000 = 1 000; потолок — 20 000.
        assert state_fee(8_000, date(2005, 1, 1)) == 320  # noqa: PLR2004 - якорь
        assert state_fee(2_000, date(2005, 1, 1)) == 200  # noqa: PLR2004 - якорь
        assert state_fee(30_000, date(2005, 1, 1)) == 1_000  # noqa: PLR2004 - якорь
        assert state_fee(40_000_000, date(2005, 1, 1)) == 20_000  # noqa: PLR2004 - якорь

    def test_fee_pre2010_boundary(self) -> None:
        # 28.01.2010 — ещё сетка 2001 года: 1 600 + 2% от 30 000 = 2 200;
        # 29.01.2010 — сетка 2010 года: 800 + 3% от 60 000 = 2 600.
        assert state_fee(80_000, date(2010, 1, 28)) == 2_200  # noqa: PLR2004 - якорь
        assert state_fee(80_000, date(2010, 1, 29)) == 2_600  # noqa: PLR2004 - якорь

    def test_order_fee_half(self) -> None:
        assert state_fee_order(150_000) == 2_750


class TestFeeCheck:
    """Пошлина в проекте сверяется с расчётной."""

    def _draft(self, fee_text: str):
        from app.agents.draft_agent import SectionDraft
        draft = type("D", (), {})()
        draft.sections = [
            SectionDraft(key="operative", name="Резолютивная часть",
                         text=fee_text, is_mock=False)
        ]
        return draft

    def test_matching_fee_not_flagged(self) -> None:
        pack = make_pack("Взыскать задолженность по договору в размере 150 000 руб. 00 коп.")
        draft = self._draft(
            "Взыскать с ответчика в пользу истца государственную пошлину "
            "в размере 5 500 руб. (ст. 98 ГПК РФ)."
        )
        report = verify_draft(draft, pack, settings=settings())
        fee_issues = [
            i for i in report.issues
            if "пошлин" in i.reason and "расчётной" in i.reason
        ]
        assert not fee_issues

    def test_wrong_fee_flagged(self) -> None:
        """5 100 вместо расчётных 5 500 — замечание (дата обращения явная)."""
        from datetime import date

        pack = make_pack("Взыскать задолженность по договору в размере 150 000 руб. 00 коп.")
        pack.filing_date = date(2026, 1, 15)
        draft = self._draft(
            "Взыскать с ответчика в пользу истца государственную пошлину "
            "в размере 5 100 руб. (ст. 98 ГПК РФ)."
        )
        report = verify_draft(draft, pack, settings=settings())
        fee_issues = [
            i for i in report.issues
            if "пошлин" in i.reason and "расчётной" in i.reason
        ]
        assert fee_issues

    def test_fee_extraction(self) -> None:
        assert extract_fee("пошлину в размере 5 100 руб.") == 5100
        assert extract_fee("пошлина 4 700 руб. 00 коп.") == 4700
        assert extract_fee("без пошлины") is None

    def _dated_pack(self, date_str: str, fee_text: str):
        from datetime import date

        pack = make_pack(
            "Взыскать задолженность по договору в размере 150 000 руб. 00 коп."
        )
        # Редакция пошлины определяется явной датой обращения (filing_date),
        # а не любой датой из документов: дата рождения стороны давала
        # редакцию 1975 года. Поэтому тесты задают filing_date.
        pack.filing_date = date(2020, 3, 5) if date_str else None
        pack.dates = [date_str] if date_str else []
        draft = self._draft(fee_text)
        return draft, pack

    def test_archive_date_uses_old_tariff(self) -> None:
        # Материалы датируют дело 2020 годом: расчётная пошлина 4 200
        # по прежней редакции. Указано 5 500 (новый тариф) — расхождение.
        draft, pack = self._dated_pack(
            "5 марта 2020 года",
            "Взыскать с ответчика государственную пошлину "
            "в размере 5 500 руб. (ст. 98 ГПК РФ).",
        )
        report = verify_draft(draft, pack, settings=settings())
        fee_issues = [
            i for i in report.issues if "расчётной" in i.reason and "2020" in i.reason
        ]
        assert fee_issues

    def test_archive_date_old_fee_not_flagged(self) -> None:
        # Дело 2020 года, пошлина 4 200 — верная по прежней редакции.
        draft, pack = self._dated_pack(
            "5 марта 2020 года",
            "Взыскать с ответчика государственную пошлину "
            "в размере 4 200 руб. (ст. 98 ГПК РФ).",
        )
        report = verify_draft(draft, pack, settings=settings())
        fee_issues = [
            i for i in report.issues
            if "расчётной" in i.reason and "пошлин" in i.reason
        ]
        assert not fee_issues

    def test_no_date_does_not_guess_tariff(self) -> None:
        # Явной даты обращения в материалах нет — редакцию пошлины не
        # угадываем (иначе дата рождения стороны давала чужую редакцию).
        # Расхождения пошлины не показываем: сравнивать не с чем.
        draft, pack = self._dated_pack(
            "",
            "Взыскать с ответчика государственную пошлину "
            "в размере 6 500 руб. (ст. 98 ГПК РФ).",
        )
        report = verify_draft(draft, pack, settings=settings())
        fee_issues = [i for i in report.issues if "расчётной" in i.reason]
        assert not fee_issues
