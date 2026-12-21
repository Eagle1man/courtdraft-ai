"""Preflight-проверки перед обучением.

Обучение нельзя начинать «на авось»: модуль честно сообщает, чего не хватает,
вместо того чтобы падать на импорте тяжёлых зависимостей. Поэтому torch и
другие ML-библиотеки импортируются только внутри проверок и только после
подтверждения их наличия через ``importlib.util.find_spec``.
"""

from __future__ import annotations

import ctypes
import importlib.util
import os
import shutil
from typing import Any

from pydantic import Field

from app.distillation.schema import CdtpModel


class Requirement(CdtpModel):
    """Одна проверка готовности окружения."""

    name: str
    ok: bool
    detail: str


class PreflightReport(CdtpModel):
    """Результат всех preflight-проверок."""

    requirements: list[Requirement] = Field(default_factory=list)

    def ok(self) -> bool:
        """Все требования выполнены."""
        return all(req.ok for req in self.requirements)

    def blockers(self) -> list[str]:
        """Имена невыполненных требований."""
        return [req.name for req in self.requirements if not req.ok]

    def summary(self) -> str:
        """Одна строка для лога/CLI."""
        if self.ok():
            return f"preflight: ok ({len(self.requirements)} checks)"
        blockers = ", ".join(self.blockers())
        return f"preflight: blocked ({blockers})"


class TrainingNotPossible(RuntimeError):  # noqa: N818 - имя задано контрактом
    """Окружение не готово к обучению."""


def _has_module(name: str) -> bool:
    return importlib.util.find_spec(name) is not None


def _check_module(name: str) -> Requirement:
    try:
        present = _has_module(name)
    except Exception as exc:  # noqa: BLE001 - preflight не должен падать
        return Requirement(name=name, ok=False, detail=f"ошибка проверки: {exc}")
    if present:
        return Requirement(name=name, ok=True, detail="установлен")
    return Requirement(name=name, ok=False, detail=f"{name} не установлен")


def _check_cuda(torch_available: bool) -> Requirement:
    if not torch_available:
        return Requirement(name="cuda", ok=False, detail="torch не установлен")
    try:
        import torch  # type: ignore[import-not-found,unused-ignore]

        available = bool(torch.cuda.is_available())
    except Exception as exc:  # noqa: BLE001
        return Requirement(name="cuda", ok=False, detail=f"ошибка проверки: {exc}")
    if available:
        return Requirement(name="cuda", ok=True, detail="CUDA доступна")
    return Requirement(name="cuda", ok=False, detail="CUDA недоступна")


def _check_vram(torch_available: bool, min_vram_gb: float) -> Requirement:
    if not torch_available:
        return Requirement(name="vram", ok=False, detail="torch не установлен")
    try:
        import torch  # type: ignore[import-not-found,unused-ignore]

        if not torch.cuda.is_available():
            return Requirement(
                name="vram",
                ok=False,
                detail="CUDA недоступна, VRAM не определить",
            )
        props = torch.cuda.get_device_properties(0)
        total_gb = float(props.total_memory) / (1024**3)
        ok = total_gb >= min_vram_gb
        detail = f"{total_gb:.2f} GB, требуется >= {min_vram_gb:.2f} GB"
        return Requirement(name="vram", ok=ok, detail=detail)
    except Exception as exc:  # noqa: BLE001
        return Requirement(name="vram", ok=False, detail=f"ошибка проверки: {exc}")


def _ram_total_bytes() -> int:
    # os.sysconf недоступен на Windows, поэтому читаем память через WinAPI.
    class MemoryStatusEx(ctypes.Structure):
        _fields_ = [
            ("dwLength", ctypes.c_ulong),
            ("dwMemoryLoad", ctypes.c_ulong),
            ("ullTotalPhys", ctypes.c_ulonglong),
            ("ullAvailPhys", ctypes.c_ulonglong),
            ("ullTotalPageFile", ctypes.c_ulonglong),
            ("ullAvailPageFile", ctypes.c_ulonglong),
            ("ullTotalVirtual", ctypes.c_ulonglong),
            ("ullAvailVirtual", ctypes.c_ulonglong),
            ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
        ]

    status = MemoryStatusEx()
    status.dwLength = ctypes.sizeof(MemoryStatusEx)
    kernel32: Any = ctypes.windll.kernel32  # type: ignore[attr-defined, unused-ignore]
    if not kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
        raise OSError("GlobalMemoryStatusEx вернул ошибку")
    return int(status.ullTotalPhys)


def _check_ram(min_ram_gb: float) -> Requirement:
    try:
        total_gb = _ram_total_bytes() / (1024**3)
        ok = total_gb >= min_ram_gb
        detail = f"{total_gb:.2f} GB, требуется >= {min_ram_gb:.2f} GB"
        return Requirement(name="ram", ok=ok, detail=detail)
    except Exception as exc:  # noqa: BLE001
        return Requirement(name="ram", ok=False, detail=f"ошибка проверки: {exc}")


def _check_disk(min_disk_gb: float) -> Requirement:
    try:
        usage = shutil.disk_usage(os.getcwd())
        free_gb = float(usage.free) / (1024**3)
        ok = free_gb >= min_disk_gb
        detail = f"{free_gb:.2f} GB свободно, требуется >= {min_disk_gb:.2f} GB"
        return Requirement(name="disk", ok=ok, detail=detail)
    except Exception as exc:  # noqa: BLE001
        return Requirement(name="disk", ok=False, detail=f"ошибка проверки: {exc}")


def check_environment(
    *,
    min_ram_gb: float = 8.0,
    min_disk_gb: float = 20.0,
    min_vram_gb: float = 6.0,
) -> PreflightReport:
    """Проверить окружение на пригодность к обучению.

    Любая внутренняя ошибка отдельной проверки превращается в ``ok=False``
    с текстом ошибки, а не в исключение: preflight должен дать полный отчёт.
    """
    requirements: list[Requirement] = []

    torch_req = _check_module("torch")
    requirements.append(torch_req)
    requirements.append(_check_module("transformers"))
    requirements.append(_check_module("peft"))

    torch_available = torch_req.ok
    requirements.append(_check_cuda(torch_available))
    requirements.append(_check_vram(torch_available, min_vram_gb))
    requirements.append(_check_ram(min_ram_gb))
    requirements.append(_check_disk(min_disk_gb))

    return PreflightReport(requirements=requirements)


def require_environment(
    *,
    min_ram_gb: float = 8.0,
    min_disk_gb: float = 20.0,
    min_vram_gb: float = 6.0,
) -> PreflightReport:
    """Проверить окружение и бросить исключение, если обучение невозможно."""
    report = check_environment(
        min_ram_gb=min_ram_gb,
        min_disk_gb=min_disk_gb,
        min_vram_gb=min_vram_gb,
    )
    if not report.ok():
        blockers = ", ".join(report.blockers())
        raise TrainingNotPossible(f"Обучение невозможно: {blockers}")
    return report
