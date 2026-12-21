"""Ошибки сборки корпуса.

Все ошибки импортёра наследуют :class:`CorpusError`: вызывающий код должен
различать «входные данные не годятся» и «внутренний сбой». Частичный
корпус при ошибке не пишется — иначе неполный набор выглядел бы полным.
"""

from __future__ import annotations


class CorpusError(ValueError):
    """Корпус не может быть собран из этих данных."""


class LicenseError(CorpusError):
    """Основание использования не подтверждает машинную обработку."""


class UnsupportedFormatError(CorpusError):
    """Формат файла не поддерживается или файл повреждён."""


class ClassificationError(CorpusError):
    """Нельзя однозначно отнести документ к нормам или практике."""


class DateParseError(CorpusError):
    """Дата в выгрузке не разбирается без догадок."""


class RegistryError(CorpusError):
    """Реестр норм нельзя собрать: не хватает обязательных полей."""
