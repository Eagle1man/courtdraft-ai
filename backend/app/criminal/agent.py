"""Ограниченный оркестратор анализа материалов защиты.

Порядок шести шагов задан кодом. Модель не вызывает инструменты и не
выбирает следующие действия. Внешний вызов не является обязательным шагом
анализа и допускается только после всех гейтов конкретного дела.
"""
from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from app.config import CriminalClaimMode, Settings
from app.criminal import skills
from app.criminal.candidate_pool import (
    PoolDocument,
    build_candidate_pool,
    external_texts,
)
from app.criminal.excerpts import (
    CALENDAR_DATE as _CALENDAR_DATE,
)
from app.criminal.excerpts import (
    EXCERPT_SCHEMA,
    MAX_ITEMS,
    Excerpt,
    render,
    resolve_selection_detailed,
)
from app.criminal.excerpts import (
    SYSTEM as EXCERPT_SYSTEM,
)
from app.criminal.policy import Consent, decide, residual_pii
from app.criminal.quote_match import MatchResult, match_quote
from app.criminal.sgr import (
    MAX_STEPS as SGR_MAX_STEPS,
)
from app.criminal.sgr import (
    StepName,
    StepRecord,
    make_step,
    validate_sequence,
)
from app.criminal.vault import TOKEN_CANDIDATE_RE, CaseVault, VaultUnavailable
from app.llm.base import LLMMessage, LLMProvider, LLMRequest, LLMRole
from app.validation.evidence import QuoteStatus, check_quote
from app.verification.laws import LawRegistry

logger = logging.getLogger(__name__)

MAX_STEPS = 6
PROMPT_VERSION = "criminal-2"

_SYSTEM = (
    "Ты помощник адвоката по уголовному делу. Работаешь только с фабулой, "
    "прошедшей псевдонимизацию. Не выдумывай факты, доказательства, нормы, "
    "суммы и обстоятельства. Соблюдай презумпцию невиновности. Каждый пункт "
    "обязан содержать document_id и точную quote из соответствующего документа. "
    "Поле thesis должно быть дословной подстрокой quote: собственный вывод "
    "не формулируй. Не приводи чисел, календарных дат, норм и токенов, которых "
    "нет в quote. Если источник не подтверждает выдержку, не включай её. "
    "Это проект аналитической "
    "записки, а не готовый процессуальный документ."
)
_CLAIM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["items"],
    "properties": {
        "items": {
            "type": "array",
            "maxItems": 8,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["thesis", "document_id", "quote"],
                "properties": {
                    "thesis": {"type": "string", "minLength": 5},
                    "document_id": {"type": "string", "minLength": 1},
                    "quote": {"type": "string", "minLength": 5},
                },
            },
        },
    },
}
_NUMBER = re.compile(r"\d+(?:[.,]\d+)?")


@dataclass(frozen=True)
class _RejectedItem:
    """Отклонённый пункт ответа модели вместе с конкретной причиной гейта."""

    label: str
    text: str
    reason: str
    key: str
    quote_id: int | None = None
    quote: str = ""


@dataclass
class _GateOutcome:
    """Результат quote-gate по списку пунктов."""

    accepted: list[VerifiedClaim]
    rejected: list[_RejectedItem]
    #: Ключи принятых пунктов: по ним ремонт понимает, что уже исправлено.
    accepted_keys: set[str]

    @property
    def problems(self) -> list[str]:
        return [f"{item.label}: {item.reason}" for item in self.rejected]


@dataclass
class _AttemptOutcome:
    """Один ответ модели после разбора и гейта (вариант best-of-N)."""

    accepted: list[VerifiedClaim]
    rejected: list[_RejectedItem]
    total_items: int
    accepted_keys: set[str] = field(default_factory=set)
    returned_ids: frozenset[int] = frozenset()
    invalid: bool = False

    @property
    def problems(self) -> list[str]:
        return [f"{item.label}: {item.reason}" for item in self.rejected]


@dataclass(frozen=True)
class VerifiedClaim:
    thesis: str
    document_id: str
    quote: str
    verification: str = "QUOTE_MATCHED"


@dataclass
class AnalysisResult:
    """Результат анализа с узким интерфейсом.

    Состояние приватное: внешний код не читает и не меняет поля напрямую.
    Это фиксирует 9 диагностик `field-leak` deslop-please и делает порядок
    шагов частью контракта класса, а не случайностью вызывающего кода.
    """

    case_id: str
    _findings: list[skills.Finding] = field(default_factory=list)
    _timeline: list[dict[str, Any]] = field(default_factory=list)
    _cloud_used: bool = False
    _cloud_decision: str = ""
    _cloud_output: str = ""
    _cloud_claims: list[VerifiedClaim] = field(default_factory=list)
    _unmask_problems: list[str] = field(default_factory=list)
    _steps: list[str] = field(default_factory=list)
    _sgr_steps: list[StepRecord] = field(default_factory=list)
    prompt_version: str = PROMPT_VERSION

    # ── запись ───────────────────────────────────────────────────────────

    def add_finding(self, finding: skills.Finding) -> None:
        self._findings.append(finding)

    def extend_findings(self, findings: Iterable[skills.Finding]) -> None:
        self._findings.extend(findings)

    def set_timeline(self, events: list[dict[str, Any]]) -> None:
        self._timeline = events

    def record_step(self, name: str) -> None:
        self._steps.append(name)

    def record_sgr_step(self, step: StepRecord) -> None:
        self._sgr_steps.append(step)

    def set_cloud_decision(self, decision: str) -> None:
        self._cloud_decision = decision

    def mark_cloud_used(self) -> None:
        self._cloud_used = True

    def set_cloud_outcome(
        self,
        *,
        output: str,
        claims: list[VerifiedClaim],
        problems: list[str],
    ) -> None:
        self._cloud_output = output
        self._cloud_claims = claims
        self._unmask_problems = problems

    # ── чтение ───────────────────────────────────────────────────────────

    def findings_view(self) -> tuple[skills.Finding, ...]:
        return tuple(self._findings)

    def timeline_view(self) -> tuple[dict[str, Any], ...]:
        return tuple(dict(item) for item in self._timeline)

    def steps_view(self) -> tuple[str, ...]:
        return tuple(self._steps)

    def sgr_steps_view(self) -> tuple[StepRecord, ...]:
        return tuple(self._sgr_steps)

    def cloud_claims_view(self) -> tuple[VerifiedClaim, ...]:
        return tuple(self._cloud_claims)

    def cloud_decision_view(self) -> str:
        return self._cloud_decision

    def cloud_used_view(self) -> bool:
        return self._cloud_used

    def cloud_output_view(self) -> str:
        return self._cloud_output

    def unmask_problems_view(self) -> tuple[str, ...]:
        return tuple(self._unmask_problems)

    def to_dict(self) -> dict[str, Any]:
        """Проекция для API: формат ответа не меняется."""
        return {
            "case_id": self.case_id,
            "blocked": self.blocked,
            "cloud_used": self._cloud_used,
            "cloud_decision": self._cloud_decision,
            "steps": list(self._steps),
            "gaps": self.gaps,
            "timeline": [dict(item) for item in self._timeline],
            "findings": [self._finding_payload(item) for item in self._findings],
            "cloud_claims": [self._claim_payload(item) for item in self._cloud_claims],
            "prompt_version": self.prompt_version,
        }

    @staticmethod
    def _finding_payload(finding: skills.Finding) -> dict[str, Any]:
        return {
            "code": finding.code,
            "severity": finding.severity.value,
            "reason": finding.reason,
            "source": finding.source,
            "quote": finding.quote,
            "verification": finding.verification,
        }

    @staticmethod
    def _claim_payload(claim: VerifiedClaim) -> dict[str, Any]:
        return {
            "thesis": claim.thesis,
            "document_id": claim.document_id,
            "quote": claim.quote,
            "verification": claim.verification,
        }

    @property
    def blocked(self) -> bool:
        return any(
            finding.severity is skills.Severity.BLOCK for finding in self._findings
        )

    @property
    def gaps(self) -> list[str]:
        return [
            finding.code for finding in self._findings
            if finding.verification != "QUOTE_MATCHED"
        ]


    async def run(
        self,
        *,
        texts: dict[str, str],
        vault: CaseVault,
        settings: Settings,
        registry: LawRegistry,
        source_labels: dict[str, str] | None = None,
        source_types: dict[str, str] | None = None,
        cloud_provider: LLMProvider | None = None,
        consent: Consent | None = None,
        act_date: date | None = None,
        gravity_category: str | None = None,
        filing_date: date | None = None,
        defence_positions: list[str] | None = None,
    ) -> None:
        """Все шесть шагов внутри объекта результата."""

        _step(self, StepName.INVENTORY, tools=("vault.inventory",))

        timeline = skills.build_timeline(texts)
        self.set_timeline([
            {
                "date": event.when.isoformat(),
                "kind": event.kind,
                "source": event.source,
                "quote": event.quote,
            }
            for event in timeline.ordered()
        ])
        self.extend_findings(skills.timeline_contradictions(timeline))
        _step(
            self,
            StepName.TIMELINE,
            tools=("skills.build_timeline", "skills.timeline_contradictions"),
        )

        self.extend_findings(skills.admissibility_check(texts))
        # Детализация соединений — тоже доказательство: пропуски в ней
        # проверяются здесь, вместе с допустимостью. Разбор строгий и
        # вызывается только когда записи действительно найдены.
        billing_records = skills.parse_billing_documents(texts)
        if billing_records:
            self.extend_findings(
                skills.billing_gaps(billing_records, skills.billing_window(billing_records))
            )
        _step(
            self,
            StepName.ADMISSIBILITY,
            tools=(
                "skills.admissibility_check",
                "skills.parse_billing_documents",
                "skills.billing_gaps",
            ),
        )

        self.add_finding(skills.limitation_check(
            act_date=act_date,
            category=gravity_category,
            filing_date=filing_date,
        ))
        self.extend_findings(skills.presumption_check(texts))
        self.extend_findings(skills.norms_check(texts, registry, on_date=act_date))
        self.extend_findings(skills.alibi_windows(timeline, defence_positions or []))
        # 48 часов по ст. 94 УПК считаются только когда в протоколе явно
        # записаны оба момента. Одного момента мало: DETENTION_OPEN на
        # каждом деле без окончания задержания был бы шумом, а не находкой.
        detained_at, released_at = skills.parse_detention_moments(texts)
        if detained_at is not None and released_at is not None:
            detention = skills.detention_check(detained_at, released_at)
            if detention is not None:
                self.add_finding(detention)
        _step(
            self,
            StepName.TERMS_AND_NORMS,
            tools=(
                "skills.limitation_check",
                "skills.presumption_check",
                "skills.norms_check",
                "skills.alibi_windows",
                "skills.parse_detention_moments",
                "skills.detention_check",
            ),
        )

        masked: dict[str, str] = {}
        leaks: list[str] = []
        for document_id, text in texts.items():
            clean, report = vault.mask(text)
            masked[document_id] = clean
            if report.leaks:
                leaks.extend(report.leaks)
                self.add_finding(skills.Finding(
                    "MASK_RESIDUAL_PII", skills.Severity.BLOCK,
                    f"маскировка оставила категории {', '.join(sorted(set(report.leaks)))}; "
                    f"внешняя отправка запрещена; {skills.REQUIRES_REVIEW}",
                    source=document_id,
                    verification="MASKING_GUARD",
                ))
        _step(self, StepName.MASK, tools=("vault.mask",))

        task = "abstract_legal_reasoning"
        selecting = settings.criminal_claim_mode is CriminalClaimMode.SELECT
        excerpts: list[Excerpt] = []
        if selecting:
            # Внешней модели отдаётся ровно то, что разрешено политикой, и
            # только в виде нумерованных выдержек: цитату выберет код.
            # Пул строится тем же модулем, что и в eval: иначе цифры eval
            # описывают не тот путь, которым идёт система.
            excerpts = build_candidate_pool(
                _pool_documents(masked, source_labels, source_types)
            )
            payload = render(excerpts)
            system_prompt = EXCERPT_SYSTEM
            schema: dict[str, Any] = EXCERPT_SCHEMA
            instruction = (
                "Выбери до 8 наиболее значимых выдержек. thesis — дословная "
                "часть выдержки; если выделить часть не можешь, повтори "
                "выдержку целиком."
            )
        else:
            payload = _abstract_fabula(
                masked, source_labels=source_labels, source_types=source_types,
            )
            system_prompt = _SYSTEM
            schema = _CLAIM_SCHEMA
            instruction = (
                "Верни JSON items: только дословные выдержки источника. "
                "thesis обязан входить в quote, собственные выводы запрещены. "
                "Не более 8 пунктов."
            )
        decision = decide(
            settings,
            case_id=self.case_id,
            task=task,
            masked_text=payload,
            consent=consent,
            vault_leaks=leaks,
        )
        self.set_cloud_decision(decision.explain)
        # Пустой список выдержек политика уже отклоняет как EMPTY_PAYLOAD;
        # явная проверка здесь — второй барьер, чтобы модель не получила
        # запрос без материала, из которого можно цитировать.
        sendable = bool(excerpts) if selecting else True
        if decision.allowed and cloud_provider is not None and sendable:
            try:
                if selecting:
                    verified, problems = await _run_selection_pipeline(
                        provider=cloud_provider,
                        payload=payload,
                        excerpts=excerpts,
                        instruction=instruction,
                        system_prompt=system_prompt,
                        schema=schema,
                        settings=settings,
                        texts=texts,
                        masked_texts=masked,
                        vault=vault,
                    )
                else:
                    response = await cloud_provider.generate(_claim_request(
                        system_prompt=system_prompt,
                        user_content=(
                            f"Дословные выдержки:\n{payload}\n\n{instruction}"
                        ),
                        schema=schema,
                        temperature=0.0,
                    ))
                    verified, problems = _verify_cloud_claims(
                        response.text or "", texts=texts, masked_texts=masked, vault=vault,
                    )
                self.mark_cloud_used()
                # Принятые пункты остаются в результате даже при частичном
                # отказе. Частичность не маскируется: она видна в отдельной
                # находке CLOUD_QUOTE_GATE_PARTIAL и в списке замечаний.
                cloud_output = "\n".join(
                    f"- [{claim.document_id}] «{claim.quote}»"
                    for claim in verified
                )
                if verified and problems:
                    self.add_finding(skills.Finding(
                        "CLOUD_QUOTE_GATE_PARTIAL", skills.Severity.BLOCK,
                        f"принято {len(verified)}, отклонено {len(problems)} пунктов; "
                        f"отклонённые не включены; {skills.REQUIRES_REVIEW}",
                        verification=skills.REQUIRES_REVIEW,
                    ))
                elif problems:
                    self.add_finding(skills.Finding(
                        "CLOUD_QUOTE_GATE_FAILED", skills.Severity.BLOCK,
                        f"ответ внешней модели отклонён: {len(problems)} пунктов не "
                        f"прошли проверку источника; {skills.REQUIRES_REVIEW}",
                        verification=skills.REQUIRES_REVIEW,
                    ))
                self.set_cloud_outcome(
                    output=cloud_output,
                    claims=verified,
                    problems=problems,
                )
            except ValueError:
                self.mark_cloud_used()
                self.add_finding(skills.Finding(
                    "CLOUD_INVALID_RESPONSE", skills.Severity.BLOCK,
                    f"ответ внешней модели не прошёл проверку формата; "
                    f"текст не принят; {skills.REQUIRES_REVIEW}",
                    verification=skills.REQUIRES_REVIEW,
                ))
            except Exception as exc:
                self.mark_cloud_used()
                logger.warning("criminal cloud step failed: %s", type(exc).__name__)
                self.add_finding(skills.Finding(
                    "CLOUD_FAILED", skills.Severity.INFO,
                    f"внешняя модель недоступна ({type(exc).__name__}); "
                    f"анализ выполнен локально",
                    verification=skills.REQUIRES_REVIEW,
                ))
        _step(
            self,
            StepName.CLOUD_OPTIONAL,
            tools=("policy.decide", "llm.generate", "evidence.check_quote"),
        )

        if len(self.steps_view()) > MAX_STEPS:
            raise RuntimeError("Превышен лимит шагов уголовного анализа")
        sgr_problems = validate_sequence(list(self.sgr_steps_view()))
        if sgr_problems or SGR_MAX_STEPS != MAX_STEPS:
            raise RuntimeError("SGR-контракт шагов нарушен: " + "; ".join(sgr_problems))
        _check_internal_sources(self, texts)


#: Константы фильтра живут в app.criminal.candidate_pool: один набор правил
#: для production-агента и eval. Здесь оставлены только алиасы, чтобы
#: существующие обращения не сломались.


def _pool_documents(
    masked_texts: dict[str, str],
    source_labels: dict[str, str] | None = None,
    source_types: dict[str, str] | None = None,
) -> list[PoolDocument]:
    """Собрать документы дела в общий формат пула кандидатов."""
    labels = source_labels or {}
    types = source_types or {}
    return [
        PoolDocument(
            document_id=document_id,
            text=text or "",
            document_type=types.get(document_id, "").upper(),
            label=labels.get(document_id, document_id),
        )
        for document_id, text in masked_texts.items()
    ]


def _external_documents(
    masked_texts: dict[str, str],
    *,
    source_labels: dict[str, str] | None = None,
    source_types: dict[str, str] | None = None,
) -> dict[str, str]:
    """Документы, которые политика разрешает отправить внешней модели.

    Фильтр один для обоих режимов цитирования: выбирать выдержку из того,
    что нельзя отправлять, — та же утечка, только через номер.
    """
    return external_texts(
        _pool_documents(masked_texts, source_labels, source_types)
    )


def _abstract_fabula(
    masked_texts: dict[str, str],
    *,
    source_labels: dict[str, str] | None = None,
    source_types: dict[str, str] | None = None,
    limit: int = 3500,
) -> str:
    """Собрать только явно разрешённые типы документов; иначе payload пуст."""
    parts: list[str] = []
    used = 0
    for document_id, chunk in _external_documents(
        masked_texts, source_labels=source_labels, source_types=source_types,
    ).items():
        if used >= limit:
            break
        parts.append(f"[{document_id}]\n{chunk}")
        used += len(chunk)
    return "\n\n".join(parts)[:limit]


def _parse_claims(response_text: str) -> list[dict[str, str]]:
    if len(response_text) > 20_000:
        raise ValueError("облачный ответ превышает допустимый размер")
    try:
        payload = json.loads(response_text)
    except (TypeError, ValueError) as exc:
        raise ValueError("облачный ответ не является JSON") from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
        raise ValueError("облачный ответ не содержит items")
    items = payload["items"]
    if not 1 <= len(items) <= 8:
        raise ValueError("облачный ответ содержит пустой или слишком большой список")
    claims: list[dict[str, str]] = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("некорректный элемент облачного ответа")
        thesis = item.get("thesis")
        document_id = item.get("document_id")
        quote = item.get("quote")
        if (
            not isinstance(thesis, str)
            or not thesis.strip()
            or not isinstance(document_id, str)
            or not document_id.strip()
            or not isinstance(quote, str)
            or not quote.strip()
        ):
            raise ValueError("у тезиса нет источника или цитаты")
        claims.append({
            "thesis": thesis.strip(),
            "document_id": document_id.strip(),
            "quote": quote.strip(),
        })
    return claims


def _quote_key(document_id: str, quote: str) -> str:
    """Ключ дедупликации и отслеживания исправлений: документ + цитата."""
    return f"{document_id}|{quote}"


def _log_normalized_match(index: int, match: MatchResult) -> None:
    """В лог — только классы правок и их количество, без текста цитаты."""
    logger.info(
        "quote gate: тезис %d совпал после нормализации; классы=%s; количество=%d",
        index,
        ",".join(match.classes),
        len(match.classes),
    )


def _gate_claims(
    claims: list[dict[str, str]],
    *,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> _GateOutcome:
    """Quote-gate, числовой/date guard и проверка токенов для каждого тезиса.

    Каждый пункт проверяется независимо: принятые не отменяются из-за
    отклонённых. Сам гейт для отдельного пункта не ослаблен — те же точные
    проверки, что и раньше, плюс разрешённая типографская нормализация цитаты.
    """
    accepted: list[VerifiedClaim] = []
    rejected: list[_RejectedItem] = []
    accepted_keys: set[str] = set()
    for index, claim in enumerate(claims, 1):
        document_id = claim["document_id"]
        quote = claim["quote"]
        thesis = claim["thesis"]
        label = f"тезис {index}"
        key = _quote_key(document_id, quote)

        def reject(
            reason: str,
            *,
            label: str = label,
            thesis: str = thesis,
            key: str = key,
            quote: str = quote,
        ) -> None:
            rejected.append(_RejectedItem(
                label=label, text=thesis, reason=reason, key=key, quote=quote,
            ))

        source = masked_texts.get(document_id)
        if source is None:
            reject("документа нет в деле")
            continue
        match = match_quote(quote, source)
        if not match.matched:
            reject("цитата не совпала дословно")
            continue
        if match.normalized:
            _log_normalized_match(index, match)
        # Точная цитата доказывает только происхождение текста, но не
        # семантическое следование тезиса. Поэтому модель может выбрать лишь
        # дословную выдержку; собственный вывод она не формулирует.
        if thesis not in quote:
            reject("тезис не является дословной выдержкой")
            continue
        quote_tokens = set(TOKEN_CANDIDATE_RE.findall(quote))
        thesis_tokens = set(TOKEN_CANDIDATE_RE.findall(thesis))
        if not thesis_tokens <= quote_tokens:
            reject("токен отсутствует в цитате")
            continue
        quote_numbers = set(_NUMBER.findall(quote))
        if not set(_NUMBER.findall(thesis)) <= quote_numbers:
            reject("число отсутствует в цитате")
            continue
        if _CALENDAR_DATE.search(thesis):
            reject("календарная дата не допускается")
            continue
        if not skills.criminal_norms(thesis) <= skills.criminal_norms(quote):
            reject("норма отсутствует в цитате")
            continue
        if residual_pii(thesis):
            reject("остаточные PII")
            continue
        restored_thesis, thesis_problems = vault.unmask(thesis)
        restored_quote, quote_problems = vault.unmask(quote)
        if thesis_problems or quote_problems:
            reject("неизвестный токен")
            continue
        raw_source = texts.get(document_id, "")
        restored_match = match_quote(restored_quote, raw_source)
        if not restored_match.matched:
            reject("восстановленная цитата отсутствует в источнике")
            continue
        if restored_match.normalized:
            _log_normalized_match(index, restored_match)
        accepted.append(VerifiedClaim(
            thesis=restored_thesis,
            document_id=document_id,
            quote=restored_quote,
            verification="EXACT_SOURCE_EXCERPT",
        ))
        accepted_keys.add(key)
    return _GateOutcome(
        accepted=accepted, rejected=rejected, accepted_keys=accepted_keys,
    )


def _verify_claims(
    claims: list[dict[str, str]],
    *,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> tuple[list[VerifiedClaim], list[str]]:
    """Принятые пункты и замечания по отклонённым — без обнуления всего ответа."""
    outcome = _gate_claims(
        claims, texts=texts, masked_texts=masked_texts, vault=vault,
    )
    return outcome.accepted, outcome.problems


def _verify_cloud_claims(
    response_text: str,
    *,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> tuple[list[VerifiedClaim], list[str]]:
    """Разобрать свободный ответ модели и прогнать его через тот же гейт.

    Режим `free` остаётся «всё или ничего»: модель пишет цитату сама, и один
    отклонённый пункт означает, что доверять всему ответу нельзя (C25).
    Частичная приёмка включается только в режиме `select`, где цитату берёт
    код и отклонение пункта не ставит под сомнение остальные номера.
    """
    verified, problems = _verify_claims(
        _parse_claims(response_text),
        texts=texts,
        masked_texts=masked_texts,
        vault=vault,
    )
    if problems:
        return [], problems
    return verified, problems


def _claim_request(
    *,
    system_prompt: str,
    user_content: str,
    schema: dict[str, Any],
    temperature: float,
) -> LLMRequest:
    """Запрос с одной схемой для обоих режимов и всех вариантов best-of."""
    return LLMRequest(
        messages=[
            LLMMessage(role="system", content=system_prompt),
            LLMMessage(role="user", content=user_content),
        ],
        role=LLMRole.REASONING,
        temperature=temperature,
        max_tokens=900,
        reasoning=False,
        json_mode=True,
        json_schema=schema,
    )


def _evaluate_selection(
    response_text: str,
    excerpts: Sequence[Excerpt],
    *,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> _AttemptOutcome:
    """Разобрать ответ режима `select` и прогнать его через тот же гейт."""
    selection = resolve_selection_detailed(response_text, excerpts)
    gate = _gate_claims(
        selection.claims, texts=texts, masked_texts=masked_texts, vault=vault,
    )
    number_by_text = {excerpt.text: excerpt.number for excerpt in excerpts}
    rejected: list[_RejectedItem] = [
        _RejectedItem(
            label=item.label,
            text=item.text,
            reason=item.reason,
            key=item.key,
            quote_id=number_by_text.get(item.quote),
            quote=item.quote,
        )
        for item in gate.rejected
    ]
    # Отказ разбора (номер вне списка, выдержка не годится как тезис) — тоже
    # отклонённый пункт: ремонт должен видеть его и причину.
    for issue in selection.issues:
        rejected.append(_RejectedItem(
            label=f"пункт {issue.position}",
            text=issue.thesis or "—",
            reason=issue.reason,
            key=f"sel|{issue.quote_id}|{issue.thesis}",
            quote_id=issue.quote_id,
        ))
    return _AttemptOutcome(
        accepted=gate.accepted,
        rejected=rejected,
        total_items=selection.item_count,
        accepted_keys=gate.accepted_keys,
        returned_ids=selection.returned_ids,
    )


async def _selection_attempt(
    provider: LLMProvider,
    request: LLMRequest,
    excerpts: Sequence[Excerpt],
    *,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> _AttemptOutcome:
    """Один вызов модели. Структурно негодный ответ — invalid, не исключение."""
    response = await provider.generate(request)
    try:
        return _evaluate_selection(
            response.text or "", excerpts,
            texts=texts, masked_texts=masked_texts, vault=vault,
        )
    except ValueError:
        return _AttemptOutcome(
            accepted=[], rejected=[], total_items=0, invalid=True,
        )


def _attempt_score(outcome: _AttemptOutcome) -> tuple[int, int, int, int]:
    """Ключ выбора best-of-N: сначала годность формата, затем качество.

    Годность обязана быть первой. Иначе невалидный ответ (0 принято,
    0 отклонено) обыгрывал бы валидный ответ, где все пункты отклонены
    (0 принято, N отклонено), и пайплайн падал бы с ValueError, хотя
    нормальный разобранный ответ был. При полном равенстве остаётся
    первый вариант (сравнение строгое, `>`).
    """
    return (
        0 if outcome.invalid else 1,
        len(outcome.accepted),
        -len(outcome.rejected),
        outcome.total_items,
    )


def _merge_verified(
    base: list[VerifiedClaim], extra: list[VerifiedClaim]
) -> list[VerifiedClaim]:
    """Объединить принятые пункты без дублей по (document_id, quote)."""
    merged = list(base)
    seen = {(claim.document_id, claim.quote) for claim in merged}
    for claim in extra:
        key = (claim.document_id, claim.quote)
        if key not in seen:
            seen.add(key)
            merged.append(claim)
    return merged


def _repair_instruction(
    payload: str,
    excerpts: Sequence[Excerpt],
    rejected: Sequence[_RejectedItem],
) -> str:
    """Промпт ремонта: исходные выдержки, причины отказа, допустимые номера."""
    allowed = ", ".join(str(item.number) for item in excerpts)
    lines = [
        "Часть предыдущего ответа отклонена проверкой источника. "
        "Исправь только отклонённые пункты.",
        "Дословные выдержки:",
        payload,
        "",
        "Отклонённые пункты и причина:",
    ]
    for index, item in enumerate(rejected, 1):
        text = item.text.strip()
        if len(text) > 200:
            text = text[:200] + "…"
        lines.append(f"- пункт {index}: «{text}» — {item.reason}")
    lines.extend([
        "",
        f"Допустимые номера выдержек: {allowed}.",
        "Верни JSON items только с исправленными пунктами: thesis — дословная "
        "часть выдержки, quote_id — номер из списка.",
        "Уже принятые пункты не повторяй. Номера вне списка запрещены.",
        f"Всего пунктов в ответе не более {MAX_ITEMS}.",
    ])
    return "\n".join(lines)


async def _run_selection_pipeline(
    *,
    provider: LLMProvider,
    payload: str,
    excerpts: Sequence[Excerpt],
    instruction: str,
    system_prompt: str,
    schema: dict[str, Any],
    settings: Settings,
    texts: dict[str, str],
    masked_texts: dict[str, str],
    vault: CaseVault,
) -> tuple[list[VerifiedClaim], list[str]]:
    """Best-of-N, затем ремонт лучшего варианта.

    Порядок фиксирован: сначала N независимых генераций и выбор лучшей по
    числу принятых пунктов, затем ремонт именно её. Иначе ремонт тратил бы
    попытки на варианты, которые всё равно не выиграют. Общий бюджет вызовов
    при этом не больше N + criminal_claim_repair_attempts.
    """
    # Ограничиваем значения из .env: опечатка не должна стоить сотни
    # вызовов модели. Верхние границы — рабочая ёмкость одного прогона.
    count = min(8, max(1, settings.criminal_claim_best_of))
    temperature = (
        settings.criminal_claim_best_of_temperature if count > 1 else 0.0
    )
    initial_user = f"Дословные выдержки:\n{payload}\n\n{instruction}"
    best: _AttemptOutcome | None = None
    for _ in range(count):
        outcome = await _selection_attempt(
            provider,
            _claim_request(
                system_prompt=system_prompt,
                user_content=initial_user,
                schema=schema,
                temperature=temperature,
            ),
            excerpts,
            texts=texts,
            masked_texts=masked_texts,
            vault=vault,
        )
        if best is None or _attempt_score(outcome) > _attempt_score(best):
            best = outcome
    if best is None:  # недостижимо: count >= 1, но типы требуют проверки
        return [], []
    if best.invalid:
        raise ValueError("ответ модели не прошёл проверку формата")

    accepted = list(best.accepted)
    unresolved: dict[str, _RejectedItem] = {
        item.key: item for item in best.rejected
    }
    valid_ids = {excerpt.number for excerpt in excerpts}
    # 0..5: больше попыток ремонта на CPU — это уже минуты ожидания.
    attempts = min(5, max(0, settings.criminal_claim_repair_attempts))
    while unresolved and attempts > 0:
        attempts -= 1
        repaired = await _selection_attempt(
            provider,
            _claim_request(
                system_prompt=system_prompt,
                user_content=_repair_instruction(
                    payload, excerpts, list(unresolved.values()),
                ),
                schema=schema,
                temperature=0.0,
            ),
            excerpts,
            texts=texts,
            masked_texts=masked_texts,
            vault=vault,
        )
        if repaired.invalid:
            # Формат снова нарушен: попытка израсходована, причина остаётся.
            continue
        resolved = repaired.accepted_keys
        updated: dict[str, _RejectedItem] = {}
        attempted = repaired.total_items > 0
        for key, item in unresolved.items():
            if key in resolved:
                continue
            if item.quote_id is not None and item.quote_id in repaired.returned_ids:
                # Пункт вернулся в исправленном ответе: если он снова отклонён,
                # он попадёт ниже; если принят — уже отфильтрован выше.
                continue
            if (item.quote_id is None or item.quote_id not in valid_ids) and attempted:
                # Номер не указан или его нет в списке: повторно выбрать его
                # нельзя, а модель вернула исправленные пункты — отказ снят.
                continue
            updated[key] = item
        for item in repaired.rejected:
            if item.key in resolved:
                continue
            updated[item.key] = item
        unresolved = updated
        accepted = _merge_verified(accepted, repaired.accepted)
    problems = [f"{item.label}: {item.reason}" for item in unresolved.values()]
    return accepted, problems


def _check_internal_sources(result: AnalysisResult, texts: dict[str, str]) -> None:
    """Повторно проверить цитаты локальных находок перед выдачей результата."""
    for finding in result.findings_view():
        for evidence in finding.evidence:
            source = texts.get(evidence.document_id)
            if (
                source is None
                or check_quote(evidence.quote, source).status is not QuoteStatus.EXACT
            ):
                result.add_finding(skills.Finding(
                    "SOURCE_BINDING_FAILED", skills.Severity.BLOCK,
                    f"цитата находки {finding.code} не подтверждена документом; "
                    f"{skills.REQUIRES_REVIEW}",
                    verification=skills.REQUIRES_REVIEW,
                ))
                return
    for event in result.timeline_view():
        source = texts.get(str(event["source"]))
        quote = str(event["quote"])
        if source is None or check_quote(quote, source).status is not QuoteStatus.EXACT:
            result.add_finding(skills.Finding(
                "SOURCE_BINDING_FAILED", skills.Severity.BLOCK,
                f"цитата события таймлайна не подтверждена документом; "
                f"{skills.REQUIRES_REVIEW}",
                verification=skills.REQUIRES_REVIEW,
            ))
            return


def _step(
    result: AnalysisResult,
    name: StepName,
    *,
    tools: tuple[str, ...] = (),
) -> None:
    """Один шаг: одновременно лог и SGR-запись с проверкой схемы."""
    result.record_step(name.value)
    result.record_sgr_step(make_step(name, tools=tools))


async def run_analysis(
    *,
    case_id: str,
    texts: dict[str, str],
    vault: CaseVault,
    settings: Settings,
    registry: LawRegistry,
    source_labels: dict[str, str] | None = None,
    source_types: dict[str, str] | None = None,
    cloud_provider: LLMProvider | None = None,
    consent: Consent | None = None,
    act_date: date | None = None,
    gravity_category: str | None = None,
    filing_date: date | None = None,
    defence_positions: list[str] | None = None,
) -> AnalysisResult:
    """Выполнить не более шести детерминированных шагов."""
    if vault.case_id != case_id:
        raise VaultUnavailable("Vault принадлежит другому делу.")
    result = AnalysisResult(case_id=case_id)
    await result.run(
        texts=texts,
        vault=vault,
        settings=settings,
        registry=registry,
        source_labels=source_labels,
        source_types=source_types,
        cloud_provider=cloud_provider,
        consent=consent,
        act_date=act_date,
        gravity_category=gravity_category,
        filing_date=filing_date,
        defence_positions=defence_positions,
    )
    return result
    return result
