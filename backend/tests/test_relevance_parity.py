"""Проверка, что eval-пул выдержек собирается с тем же бюджетом, что и production.

Проблема дрейфа: ``scripts.relevance.score`` раньше хранил PROD_* константы
отдельно от дефолтов ``app.criminal.excerpts.build_excerpts``. Тест фиксирует
один источник истины через сравнение фактического результата.

Выбор способа сравнения: ``prepare_case`` маскирует текст через ``CaseVault``
перед построением выдержек и размаскирует выдержки обратно в ``pool``.
Поэтому эталон строится на том же замаскированном тексте и тем же vault,
а сравниваются размаскированные тексты (``pool``). Это проверяет именно
равенство production-пула, а не совпадение случайных строк до/после маскировки.
"""

from __future__ import annotations

from app.criminal.candidate_pool import PoolDocument, build_candidate_pool
from app.criminal.excerpts import (
    DEFAULT_MAX_TOTAL_CHARS,
    DEFAULT_PER_DOCUMENT,
    DEFAULT_POOL_LIMIT,
)
from scripts.relevance.score import (
    MODE_PRODUCTION,
    PROD_POOL_LIMIT,
    PROD_TOTAL_CHARS,
    PRODUCTION_EVAL_DOCUMENT_TYPE,
    ReferenceCase,
    prepare_case,
)

# Русский текст без PII, 4 абзаца, > 3000 символов.
_LONG_TEXT = "\n\n".join(
    [
        (
            "Суд установил, что стороны заключили договор поставки оборудования. "
            "Поставщик обязался передать товар в согласованный срок, а покупатель "
            "обязался принять и оплатить поставку. Условия договора были согласованы "
            "в письменной форме и подписаны уполномоченными представителями сторон. "
            "В приложении к договору был определён перечень оборудования, сроки "
            "поставки и порядок приёмки товара по количеству и качеству. "
            "Стороны также согласовали порядок уведомления о готовности товара к отгрузке."
        )
        * 3,
        (
            "Фактически поставщик передал оборудование с нарушением срока. "
            "Покупатель направил претензию с требованием оплатить неустойку за "
            "просрочку поставки и возместить понесённые расходы. Претензия была "
            "оставлена без удовлетворения, что послужило основанием для обращения в суд. "
            "В материалы дела представлены накладные, акт приёмки и переписка сторон. "
            "Суд исследовал документы и установил дату фактической передачи товара."
        )
        * 3,
        (
            "Представитель ответчика возражал против удовлетворения требований. "
            "По мнению ответчика, просрочка была вызвана действиями перевозчика, "
            "которые нельзя отнести к ответственности поставщика. Суд проверил доводы "
            "ответчика и пришёл к выводу, что риск задержки перевозки несёт поставщик, "
            "если иной порядок не предусмотрен договором. Доказательств наличия "
            "оснований для освобождения от ответственности не представлено."
        )
        * 3,
        (
            "Оценивая представленные доказательства, суд руководствовался условиями "
            "договора и положениями гражданского законодательства. Суд пришёл к выводу, "
            "что требование о взыскании неустойки подлежит частичному удовлетворению. "
            "Размер неустойки был снижен судом с учётом принципа соразмерности. "
            "Расходы по оплате государственной пошлины распределены между сторонами "
            "пропорционально удовлетворённым требованиям."
        )
        * 3,
    ]
)


def test_production_pool_matches_build_excerpts_defaults() -> None:
    assert len(_LONG_TEXT) > 3000

    case = ReferenceCase(
        case_id="parity-1",
        text=_LONG_TEXT,
        key_facts=("Нарушение срока поставки оборудования.",),
        norms=("ст. 330 ГК РФ",),
    )

    prepared = prepare_case(case, mode=MODE_PRODUCTION, limit=PROD_POOL_LIMIT)

    masked, _ = prepared.vault.mask(case.text)
    # Эталон строится тем же общим модулем, что и production: фильтр типов
    # документов — часть production-пула, а не деталь eval.
    etalon_raw = build_candidate_pool(
        [
            PoolDocument(
                document_id=case.case_id,
                text=masked,
                document_type=PRODUCTION_EVAL_DOCUMENT_TYPE,
                label=case.case_id,
            )
        ],
        per_document=DEFAULT_PER_DOCUMENT,
        limit=DEFAULT_POOL_LIMIT,
        max_total_chars=DEFAULT_MAX_TOTAL_CHARS,
    )

    etalon_pool: list[str] = []
    etalon_masked: list[str] = []
    for item in etalon_raw:
        restored, problems = prepared.vault.unmask(item.text)
        if problems:
            continue
        etalon_masked.append(item.text)
        etalon_pool.append(restored)

    assert [item.text for item in prepared.excerpts] == etalon_masked
    assert list(prepared.pool) == etalon_pool


def test_prod_constants_alias_defaults() -> None:
    assert PROD_POOL_LIMIT == DEFAULT_POOL_LIMIT
    assert PROD_TOTAL_CHARS == DEFAULT_MAX_TOTAL_CHARS
