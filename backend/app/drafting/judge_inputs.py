"""Ответы судьи на вопросы по пробелам → факты пакета доказательств.

Зачем отдельный модуль. Ответ на вопрос «дата подачи иска» — это не
подсказка модели, а установленное человеком обстоятельство. Ему положен
источник «ввод судьи», а не «документ дела»: при проверке проекта видно,
откуда взялась дата, и её нельзя потерять при пересборке.

Ответы попадают в пакет как обычные `EvidenceItem`, поэтому генератор и
верификатор видят их тем же путём, что и цитаты из документов. Никакой
отдельной ветки «модель может выдумать» здесь нет.
"""

from __future__ import annotations

from app.agents.evidence_pack import EvidenceItem, EvidencePack
from app.verification.gaps import parse_gap_date

#: Источник факта в интерфейсе и в проверке.
JUDGE_SOURCE = "ввод судьи"

#: Категория пакета по виду вопроса. От неё зависит, в какой раздел
#: проекта факт попадёт: дата подачи — установленное обстоятельство,
#: правовой режим — правовая позиция, остальное — доказательство.
_CATEGORY_BY_GAP: dict[str, str] = {
    "filing_date": "established_facts",
    "qualification": "legal_position",
    "expertise": "evidence",
    "pretrial": "evidence",
}

#: Человеческая подпись факта. Без неё в пакете окажется голое «ГК РФ»
#: и модель не поймёт, что это ответ на вопрос о правовом режиме.
_LABEL_BY_GAP: dict[str, str] = {
    "filing_date": "Дата обращения в суд",
    "qualification": "Правовой режим спора",
    "expertise": "Экспертиза (отчёт об оценке)",
    "pretrial": "Досудебный порядок",
}


def apply_answers_to_pack(pack: EvidencePack, answers: dict[str, str]) -> int:
    """Добавить ответы судьи в пакет. Возвращает число добавленных фактов.

    Дата подачи дополнительно ставится в `pack.filing_date`: от неё
    считается давность, и искать её в тексте факта было бы лишним шагом.
    """
    applied = 0
    for gap_id, raw in answers.items():
        value = " ".join(str(raw or "").split())
        if not value:
            continue
        label = _LABEL_BY_GAP.get(gap_id, "Уточнение судьи")
        if gap_id == "filing_date":
            parsed = parse_gap_date(value)
            if parsed is not None:
                pack.filing_date = parsed
        pack.items.append(
            EvidenceItem(
                category=_CATEGORY_BY_GAP.get(gap_id, "evidence"),
                text=f"{label}: {value}",
                source_document=JUDGE_SOURCE,
                source_type="JUDGE_INPUT",
                page=None,
                chunk_anchor="",
                amounts=[],
                order=0,
            )
        )
        applied += 1
    return applied
