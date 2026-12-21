"""Gold-набор по протоколу v2: схема разметки, согласие разметчиков, метрики.

Модуль отвечает за три вещи и только за них:

1. `schema` — строки разметки, правила вывода статусов К1–К4, лист «Дела».
   Рубрика заморожена: статус не «выставляется на глаз», а выводится из
   счётчиков ошибок; расхождение с выводом — ошибка файла, а не повод
   тихо перезаписать данные.
2. `agreement` — Po, Cohen's kappa, Gwet's AC1, prevalence, бутстрап-CI
   и флаг парадокса распространённости.
3. `metrics` — метрики ИИ-судьи против золотых меток: «принят без правок»
   с интервалом Уилсона, фактические ошибки на документ, доля ложных
   цитат, accuracy по критериям и macro-average.
"""

from app.gold.agreement import agreement_report
from app.gold.metrics import evaluate_predictions, wilson_interval
from app.gold.schema import (
    CASE_FIELDS,
    CRITERIA,
    DOC_TYPES,
    Annotation,
    EmptySheet,
    GoldFormatError,
    read_annotations,
    read_cases,
)

__all__ = [
    "CASE_FIELDS",
    "CRITERIA",
    "DOC_TYPES",
    "Annotation",
    "EmptySheet",
    "GoldFormatError",
    "read_annotations",
    "read_cases",
    "agreement_report",
    "evaluate_predictions",
    "wilson_interval",
]
