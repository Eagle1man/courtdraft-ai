"""Приёмка качества уголовного контура: 25 проверок C01…C25.

Проверяются не «красивость анализа», а юридические инварианты защиты:
порядок шести шагов SGR, источники у каждого вывода, сроки давности,
48 часов задержания, редакции норм, quote-gate внешнего вывода и полный
запрет облака без согласия.

Запуск:
    python backend/scripts/acceptance_claim.py   # не трогаем
    python backend/scripts/acceptance_criminal.py
Код возврата: 0 — все PASS, 2 — есть FAIL.
"""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import sys
from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8", errors="replace")

BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

RESULTS: list[tuple[str, str, str, str]] = []
EXPECTED = BACKEND / "tests" / "data" / "criminal_expected.sha256"

TEXTS = {
    "01_protocol.txt": (
        "Протокол допроса от 15.03.2024. Допрошен Иванов Иван Иванович, "
        "проживающий: 101000, г. Москва, ул. Ленина, д. 5. "
        "Телефон +7 916 123-45-67. Защитник не участвовал."
    ),
    "02_charge.txt": (
        "Обвинение по ст. 111 ч. 4 УК РФ. Деяние 01.02.2020. "
        "Задержан 11.01.2026. Допрос проведён 10.01.2026."
    ),
    "03_alt.txt": "Допрос проведён 12.01.2026.",
}


def check(code: str, title: str) -> Callable[[Callable[[], tuple[bool, str]]], None]:
    def wrap(fn: Callable[[], tuple[bool, str]]) -> None:
        try:
            ok, detail = fn()
        except ImportError as exc:
            ok, detail = False, f"не реализовано: {exc}"
        except Exception as exc:  # noqa: BLE001
            ok, detail = False, f"{type(exc).__name__}: {exc}"
        RESULTS.append((code, title, "PASS" if ok else "FAIL", detail))
    return wrap


def _findings() -> list[Any]:
    from app.criminal import skills

    return [
        skills.admissibility_check(TEXTS)[0],
        skills.limitation_check(act_date=None, category=None, filing_date=None),
    ]


# ── SGR: фиксированный порядок и узкий набор инструментов ──────────────────

@check("C01", "шесть шагов SGR в фиксированном порядке")
def c01() -> tuple[bool, str]:
    from app.criminal.sgr import MAX_STEPS, ORDER

    expected = [
        "inventory", "timeline", "admissibility",
        "terms_and_norms", "mask", "cloud_optional",
    ]
    return [step.value for step in ORDER] == expected and MAX_STEPS == 6, str(expected)


@check("C02", "шаг не может вызвать чужой инструмент")
def c02() -> tuple[bool, str]:
    from app.criminal.sgr import StepName, make_step

    try:
        make_step(StepName.INVENTORY, tools=("llm.generate",))
    except ValueError:
        return True, "чужой инструмент отклонён"
    return False, "чужой инструмент прошёл"


@check("C03", "нарушенная последовательность шагов обнаруживается")
def c03() -> tuple[bool, str]:
    from app.criminal.sgr import StepName, make_step, validate_sequence

    bad = [make_step(StepName.TIMELINE), make_step(StepName.INVENTORY)]
    reasons = validate_sequence(bad)
    return bool(reasons), str(reasons[:1])


@check("C04", "только маскировка не требует источника")
def c04() -> tuple[bool, str]:
    from app.criminal.sgr import CONTRACTS, StepName

    no_source = [name.value for name, item in CONTRACTS.items() if not item.requires_source]
    return no_source == [StepName.MASK.value], str(no_source)


# ── Хронология и допустимость ──────────────────────────────────────────────

@check("C05", "события несу source и дословную цитату")
def c05() -> tuple[bool, str]:
    from app.criminal import skills
    from app.validation.evidence import QuoteStatus, check_quote

    events = skills.build_timeline(TEXTS).ordered()
    ok = bool(events) and all(
        check_quote(event.quote, TEXTS[event.source]).status is QuoteStatus.EXACT
        for event in events
    )
    return ok, f"событий: {len(events)}"


@check("C06", "хронология отсортирована по дате")
def c06() -> tuple[bool, str]:
    from app.criminal import skills

    dates = [event.when for event in skills.build_timeline(TEXTS).ordered()]
    return dates == sorted(dates), str([item.isoformat() for item in dates])


@check("C07", "конфликт дат подтверждён цитатами из разных документов")
def c07() -> tuple[bool, str]:
    from app.criminal import skills
    from app.validation.evidence import QuoteStatus, check_quote

    texts = {
        "doc-1": "Допрос проведён 10.01.2026.",
        "doc-2": "Допрос проведён 11.01.2026.",
    }
    found = skills.timeline_contradictions(skills.build_timeline(texts))
    ok = (
        bool(found)
        and found[0].code == "TIMELINE_CONFLICT"
        and len(found[0].evidence) == 2
        and all(
            check_quote(item.quote, texts[item.document_id]).status is QuoteStatus.EXACT
            for item in found[0].evidence
        )
    )
    return ok, found[0].code if found else "нет замечания"


@check("C08", "отсутствие защитника помечено с точной ссылкой")
def c08() -> tuple[bool, str]:
    from app.criminal import skills
    from app.validation.evidence import QuoteStatus, check_quote

    found = [
        item for item in skills.admissibility_check(TEXTS)
        if item.code == "EVIDENCE_NO_COUNSEL"
    ]
    ok = bool(found) and check_quote(
        found[0].quote, TEXTS[found[0].source]
    ).status is QuoteStatus.EXACT
    return ok, found[0].source if found else "нет замечания"


# ── Сроки, задержание, апелляция ───────────────────────────────────────────

@check("C09", "без даты деяния давность не рассчитывается")
def c09() -> tuple[bool, str]:
    from app.criminal import skills

    item = skills.limitation_check(act_date=None, category=None, filing_date=None)
    ok = item.code == "LIMITATION_NO_ACT_DATE" and item.severity is skills.Severity.BLOCK
    return ok, item.code


@check("C10", "без категории тяжести давность не рассчитывается")
def c10() -> tuple[bool, str]:
    from app.criminal import skills

    item = skills.limitation_check(
        act_date=date(2020, 2, 1), category=None, filing_date=date(2026, 1, 1)
    )
    ok = item.code == "LIMITATION_NO_CATEGORY" and item.severity is skills.Severity.BLOCK
    return ok, item.code


@check("C11", "истёкшая давность помечена как требующая проверки")
def c11() -> tuple[bool, str]:
    from app.criminal import skills

    item = skills.limitation_check(
        act_date=date(2015, 1, 1), category="небольшой тяжести",
        filing_date=date(2026, 1, 1),
    )
    return item.code == "LIMITATION_EXPIRED" and skills.REQUIRES_REVIEW in item.reason, item.code


@check("C12", "високосный год не сдвигает срок давности")
def c12() -> tuple[bool, str]:
    from app.criminal import skills

    item = skills.limitation_check(
        act_date=date(2020, 2, 29), category="особо тяжкое",
        filing_date=date(2021, 1, 1),
    )
    return item.code == "LIMITATION_RUNNING" and "28.02.2035" in item.reason, item.reason[:80]


@check("C13", "48 часов задержания: ровно — OK, больше — BLOCK")
def c13() -> tuple[bool, str]:
    from app.criminal import skills

    start = datetime(2026, 1, 1, 10, tzinfo=UTC)
    exact = skills.detention_check(start, start + timedelta(hours=48))
    over = skills.detention_check(start, start + timedelta(hours=48, minutes=1))
    ok = (
        exact is not None and exact.code == "DETENTION_OK"
        and over is not None and over.code == "DETENTION_OVER_48H"
    )
    return ok, f"{exact.code if exact else '-'} / {over.code if over else '-'}"


@check("C14", "неизвестный часовой пояс блокирует расчёт задержания")
def c14() -> tuple[bool, str]:
    from app.criminal import skills

    start = datetime(2026, 1, 1, 10, tzinfo=UTC)
    item = skills.detention_check(start, datetime(2026, 1, 3, 10))  # noqa: DTZ001
    ok = item is not None and item.code == "DETENTION_TIMEZONE_UNKNOWN"
    return ok, item.code if item else "-"


@check("C15", "срок обжалования всегда с пометкой проверки")
def c15() -> tuple[bool, str]:
    from app.criminal import skills

    item = skills.appeal_deadline(date(2026, 1, 1), None, today=date(2026, 1, 10))
    ok = (
        item is not None
        and item.code == "APPEAL_TERM"
        and skills.REQUIRES_REVIEW in item.reason
    )
    return ok, item.code if item else "-"


# ── Презумпция, нормы, алиби ───────────────────────────────────────────────

@check("C16", "утверждение о виновности блокируется, отрицание — нет")
def c16() -> tuple[bool, str]:
    from app.criminal import skills

    return (
        bool(skills.presumption_check("Иванов виновен в содеянном."))
        and not skills.presumption_check("Иванов не виновен в содеянном.")
        and not skills.presumption_check("По версии обвинения Иванов совершил деяние.")
    ), "презумпция сохранена"


@check("C17", "номер статьи сохраняет часть и пункт")
def c17() -> tuple[bool, str]:
    from app.criminal import skills

    norms = skills.criminal_norms("по ст. 111 ч. 4 УК РФ и ст. 75 УПК РФ")
    return ("111", "4", "", "УК") in norms and ("75", "", "", "УПК") in norms, str(sorted(norms))


@check("C18", "неизвестная норма не считается подтверждённой")
def c18() -> tuple[bool, str]:
    from app.criminal import skills
    from app.verification.laws import LawRegistry

    found = skills.norms_check({"doc-1": "Ссылка на ст. 75 УПК РФ."}, LawRegistry())
    return bool(found) and found[0].code == "LAW_NOT_FOUND", found[0].code if found else "-"


@check("C19", "редакция нормы, не действовавшая на дату, не подтверждена")
def c19() -> tuple[bool, str]:
    from app.criminal import skills
    from app.verification.laws import LawRegistry, Norm

    registry = LawRegistry()
    registry.add(Norm("УПК", "75", valid_from=date(2027, 1, 1)))
    found = skills.norms_check(
        {"doc-1": "Ссылка на ст. 75 УПК РФ."}, registry, on_date=date(2026, 1, 1)
    )
    ok = any(item.code == "LAW_EDITION_UNVERIFIED" for item in found)
    return ok, str([item.code for item in found])


@check("C20", "без даты события редакция нормы не проверяется")
def c20() -> tuple[bool, str]:
    from app.criminal import skills
    from app.verification.laws import LawRegistry, Norm

    registry = LawRegistry()
    registry.add(Norm("УПК", "75"))
    found = skills.norms_check({"doc-1": "Ссылка на ст. 75 УПК РФ."}, registry)
    ok = any(item.code == "LAW_EVENT_DATE_MISSING" for item in found)
    return ok, str([item.code for item in found])


@check("C21", "алиби вне окна событий помечается")
def c21() -> tuple[bool, str]:
    from app.criminal import skills

    timeline = skills.build_timeline({"doc-1": "Предъявлено обвинение 10.01.2026."})
    found = skills.alibi_windows(timeline, ["Алиби 09.01.2026–11.01.2026."])
    ok = (
        bool(found)
        and found[0].code == "ALIBI_OVERLAP"
        and found[0].verification == skills.REQUIRES_REVIEW
    )
    return ok, str([item.code for item in found])


# ── Маскировка, облако, quote-gate ─────────────────────────────────────────

@check("C22", "ФИО, телефон и дата маскируются до выхода из дела")
def c22() -> tuple[bool, str]:
    from app.criminal.vault import CaseVault

    vault = CaseVault.build("case-1", list(TEXTS.values()))
    masked, report = vault.mask(TEXTS["01_protocol.txt"])
    ok = (
        "Иванов" not in masked
        and "123-45-67" not in masked
        and "15.03.2024" not in masked
        and "[ЛИЦО-1]" in masked
        and not report.leaks
    )
    return ok, f"остатков PII: {len(report.leaks)}"


@check("C23", "незамаскированный телефон блокирует внешнюю отправку")
def c23() -> tuple[bool, str]:
    from app.criminal.policy import residual_pii

    return residual_pii("+7 916 123-45-67") == ["phone"], str(residual_pii("+7 916 123-45-67"))


@check("C24", "облако запрещено без согласия")
def c24() -> tuple[bool, str]:
    from app.config import Settings
    from app.criminal.policy import decide

    decision = decide(
        Settings(), case_id="case-1", task="abstract_legal_reasoning",
        masked_text="Псевдонимированные выдержки.", consent=None, vault_leaks=[],
    )
    ok = not decision.allowed and "cloud_disabled" in decision.explain.lower()
    return ok, decision.explain[:120]


async def _quote_gate() -> tuple[bool, str]:
    from app.criminal.agent import _verify_cloud_claims
    from app.criminal.vault import CaseVault

    text = "В материалах указано ст. 75 УПК РФ."
    vault = CaseVault.build("case-1", [text])
    texts = {"doc-1": text}
    masked = {"doc-1": text}

    valid = json.dumps(
        {"items": [{"thesis": text, "document_id": "doc-1", "quote": text}]},
        ensure_ascii=False,
    )
    accepted, clean_problems = _verify_cloud_claims(
        valid, texts=texts, masked_texts=masked, vault=vault
    )

    mixed = json.dumps(
        {
            "items": [
                {"thesis": text, "document_id": "doc-1", "quote": text},
                {
                    "thesis": "Требуется проверить ст. 999 УПК РФ.",
                    "document_id": "doc-1",
                    "quote": text,
                },
            ]
        },
        ensure_ascii=False,
    )
    rejected, problems = _verify_cloud_claims(
        mixed, texts=texts, masked_texts=masked, vault=vault
    )
    ok = (
        len(accepted) == 1
        and accepted[0].verification == "EXACT_SOURCE_EXCERPT"
        and not clean_problems
        and not rejected
        and bool(problems)
    )
    return ok, f"верных принято: {len(accepted)}, смесь отклонена: {len(problems)}"


@check("C25", "quote-gate: верная цитата принята, выдумка отклоняет весь вывод")
def c25() -> tuple[bool, str]:
    return asyncio.run(_quote_gate())


def main() -> int:
    print("=" * 88)
    print("ПРИЁМКА УГОЛОВНОГО КОНТУРА: 25 проверок C01…C25")
    print("=" * 88)
    for code, title, status, detail in RESULTS:
        print(f"{code}  {status}  {title:<62} {detail}")
    passed = sum(1 for item in RESULTS if item[2] == "PASS")
    digest = hashlib.sha256(
        "".join(f"{code}:{status}" for code, _, status, _ in RESULTS).encode("utf-8")
    ).hexdigest()[:16]
    print("-" * 88)
    print(f"ИТОГО: {passed}/{len(RESULTS)}, контрольная сумма: {digest}")
    if not EXPECTED.exists():
        EXPECTED.write_text(digest + "\n", encoding="utf-8")
        print("эталон создан:", EXPECTED.name)
    expected = EXPECTED.read_text(encoding="utf-8").strip()
    if expected != digest:
        print("РАСХОЖДЕНИЕ С ЭТАЛОНОМ:", expected)
    print(json.dumps({
        "passed": passed,
        "total": len(RESULTS),
        "digest": digest,
        "expected": expected,
    }, ensure_ascii=False))
    return 0 if passed == len(RESULTS) and expected == digest else 2


if __name__ == "__main__":
    raise SystemExit(main())
