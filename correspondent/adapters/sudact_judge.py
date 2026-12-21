"""Практика конкретного судьи на фикстуре профиля (расширение раздела 9).

Отличие от ``SudactAdapter`` одно: каждый разобранный акт помечается
суррогатным ключом судьи. Атрибуция опирается на страницу профиля, откуда взяты
ссылки, — адаптер не угадывает авторство по тексту акта.

Имени судьи здесь нет: ключ считает контур А, профиль — публичный адрес.
"""

from __future__ import annotations

from pathlib import Path

from adapters.base import FetchResponse
from adapters.sudact import SudactAdapter
from judge_practice import tag_judge
from models import DocCandidate


class SudactJudgeAdapter(SudactAdapter):
    """СудАкт на профиле судьи: акты помечаются ``judge_key``."""

    def __init__(self, *, judge_key: str, fixture_index: str | Path | None = None) -> None:
        super().__init__(fixture_index=fixture_index)
        self._judge_key = judge_key

    def parse(self, response: FetchResponse) -> DocCandidate | None:
        document = super().parse(response)
        if document is None:
            return None
        return tag_judge(document, self._judge_key)
