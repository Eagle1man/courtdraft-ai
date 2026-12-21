"""Файловый обмен контур А ↔ контур Б (раздел 16).

Транспорт — файлы в папке, которую шифрует ОС (eCryptfs/BitLocker): модуль не
знает ни про облако, ни про сеть. Каждый файл сопровождается отсоединённой
подписью HMAC-SHA256 (``<файл>.sig``). Ключ живёт только у оператора и читается
из переменной окружения — в репозиторий и в артефакты он не попадает.

Подпись проверяется **до** разбора JSON: подделанный пакет не должен даже
попасть в pydantic.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path

from pydantic import BaseModel

from models import TASK_ID_RE, KnowledgeBundle, Manifest, Receipt, TaskV2

ENV_KEY = "CORRESPONDENT_EXCHANGE_KEY"
MIN_KEY_BYTES = 32
SIGNATURE_SUFFIX = ".sig"
TASKS_DIR = "tasks"
RESULTS_DIR = "results"
RECEIPTS_DIR = "receipts"

_HEX_KEY_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_UNSAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9_.-]")


class ExchangeError(RuntimeError):
    """Ошибка файлового обмена."""


class ExchangeKeyError(ExchangeError):
    """Ключ отсутствует или слишком короткий."""


class SignatureError(ExchangeError):
    """Подпись отсутствует либо не совпала."""


def key_from_env(name: str = ENV_KEY) -> bytes:
    """Прочитать ключ из окружения. 64 hex-символа трактуются как 32 байта."""
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        raise ExchangeKeyError(f"переменная окружения {name} не задана")
    value = raw.strip()
    key = bytes.fromhex(value) if _HEX_KEY_RE.match(value) else value.encode("utf-8")
    _check_key(key)
    return key


def _check_key(key: bytes) -> None:
    if len(key) < MIN_KEY_BYTES:
        raise ExchangeKeyError(f"ключ короче {MIN_KEY_BYTES} байт")


def sign(key: bytes, payload: bytes) -> str:
    """HMAC-SHA256 в hex."""
    _check_key(key)
    return hmac.new(key, payload, hashlib.sha256).hexdigest()


def verify(key: bytes, payload: bytes, signature: str) -> bool:
    """Сравнение подписи за постоянное время."""
    _check_key(key)
    expected = hmac.new(key, payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def canonical_json(model: BaseModel) -> str:
    """Канонический вид пакета: стабильный порядок ключей, UTF-8, перевод строки в конце."""
    payload = model.model_dump(mode="json")
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2)
    return text + "\n"


def _write_atomic(path: Path, data: bytes) -> None:
    """Запись через временный файл: читатель не увидит половину пакета."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp-{secrets.token_hex(4)}")
    try:
        temporary.write_bytes(data)
        temporary.replace(path)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_signed(path: str | Path, payload: bytes, key: bytes) -> Path:
    """Записать файл и его подпись. Подпись пишется до полезной нагрузки."""
    _check_key(key)
    target = Path(path)
    signature_path = target.with_name(target.name + SIGNATURE_SUFFIX)
    signature = sign(key, payload)
    _write_atomic(
        signature_path,
        (signature + "\n").encode("ascii"),
    )
    _write_atomic(target, payload)
    return target


def read_signed(path: str | Path, key: bytes) -> bytes:
    """Проверить подпись и вернуть содержимое. Без подписи файл не читается."""
    target = Path(path)
    if not target.is_file():
        raise ExchangeError(f"файл не найден: {target}")
    signature_path = target.with_name(target.name + SIGNATURE_SUFFIX)
    if not signature_path.is_file():
        raise SignatureError(f"подпись отсутствует: {signature_path.name}")
    payload = target.read_bytes()
    signature = signature_path.read_text(encoding="ascii").strip()
    if not verify(key, payload, signature):
        raise SignatureError(f"подпись не совпала: {target.name}")
    return payload


def write_task(
    folder: str | Path,
    task: TaskV2,
    key: bytes,
    *,
    overwrite: bool = False,
) -> Path:
    """Выгрузить задание контура А в exchange-папку.

    Повторная выгрузка того же task_id по умолчанию запрещена: перезапись
    задания скрыла бы расхождение контуров.
    """
    target = Path(folder) / TASKS_DIR / f"{task.task_id}.json"
    if target.exists() and not overwrite:
        raise ExchangeError(f"задание уже выгружено: {target.name}")
    payload = canonical_json(task).encode("utf-8")
    return write_signed(target, payload, key)


def read_task(path: str | Path, key: bytes) -> TaskV2:
    """Проверить подпись и разобрать задание."""
    payload = read_signed(path, key)
    return TaskV2.model_validate_json(payload)


def _manifest_name(manifest: Manifest) -> str:
    stamp = manifest.generated_at.astimezone().strftime("%Y%m%dT%H%M%S%z")
    safe_package = _UNSAFE_FILENAME_RE.sub("_", manifest.package_id)
    return f"{safe_package}__{stamp}.json"


def write_manifest(
    folder: str | Path,
    manifest: Manifest,
    key: bytes,
    *,
    name: str | None = None,
) -> Path:
    """Выгрузить манифест результатов контура Б."""
    target = Path(folder) / RESULTS_DIR / (name or _manifest_name(manifest))
    payload = canonical_json(manifest).encode("utf-8")
    return write_signed(target, payload, key)


def read_manifest(path: str | Path, key: bytes) -> Manifest:
    """Проверить подпись и разобрать манифест."""
    payload = read_signed(path, key)
    return Manifest.model_validate_json(payload)


def _bundle_name(bundle: KnowledgeBundle) -> str:
    stamp = bundle.generated_at.astimezone().strftime("%Y%m%dT%H%M%S%z")
    safe_package = _UNSAFE_FILENAME_RE.sub("_", bundle.package_id)
    return f"{safe_package}__{stamp}.knowledge.json"


def write_bundle(
    folder: str | Path,
    bundle: KnowledgeBundle,
    key: bytes,
    *,
    name: str | None = None,
) -> Path:
    """Выгрузить пакет текстов для эмбеддингов рядом с манифестом."""
    target = Path(folder) / RESULTS_DIR / (name or _bundle_name(bundle))
    payload = canonical_json(bundle).encode("utf-8")
    return write_signed(target, payload, key)


def read_bundle(path: str | Path, key: bytes) -> KnowledgeBundle:
    """Проверить подпись и разобрать пакет текстов."""
    payload = read_signed(path, key)
    return KnowledgeBundle.model_validate_json(payload)


def list_tasks(folder: str | Path) -> list[Path]:
    """Задания в папке обмена (без подписей), в порядке имён."""
    directory = Path(folder) / TASKS_DIR
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.glob("*.json") if not path.name.endswith(SIGNATURE_SUFFIX)
    )


def list_results(folder: str | Path) -> list[Path]:
    """Манифесты в папке обмена (без подписей), в порядке имён."""
    directory = Path(folder) / RESULTS_DIR
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.glob("*.json") if not path.name.endswith(SIGNATURE_SUFFIX)
    )


# --- Квитанции контура Б -----------------------------------------------------
#
# Квитанция — не пакет обмена: она остаётся внутри папки, которую шифрует ОС,
# и не несёт ни задания, ни результата. Поэтому HMAC здесь не нужен, и
# ``status`` может прочитать сводку без ключа. Формат — обычный JSON, запись
# атомарная, чтобы оборванный прогон не оставил половину квитанции.


def receipt_path(folder: str | Path, task_id: str) -> Path:
    """Путь квитанции задания. task_id проверяется: имя файла не должно уводить из папки."""
    if TASK_ID_RE.match(task_id) is None:
        raise ExchangeError(f"некорректный task_id для квитанции: {task_id!r}")
    return Path(folder) / RECEIPTS_DIR / f"{task_id}.json"


def write_receipt(folder: str | Path, receipt: Receipt) -> Path:
    """Записать квитанцию атомарно. Повторная запись заменяет состояние."""
    target = receipt_path(folder, receipt.task_id)
    payload = canonical_json(receipt).encode("utf-8")
    _write_atomic(target, payload)
    return target


def read_receipt(folder: str | Path, task_id: str) -> Receipt | None:
    """Квитанция задания либо ``None``, если задание ещё не брали в работу."""
    target = receipt_path(folder, task_id)
    if not target.is_file():
        return None
    return Receipt.model_validate_json(target.read_bytes())


def list_receipts(folder: str | Path) -> list[Path]:
    """Квитанции в папке обмена, в порядке имён."""
    directory = Path(folder) / RECEIPTS_DIR
    if not directory.is_dir():
        return []
    return sorted(
        path for path in directory.glob("*.json") if not path.name.endswith(SIGNATURE_SUFFIX)
    )


def load_receipts(folder: str | Path) -> dict[str, Receipt]:
    """Все квитанции по task_id. Битая квитанция — ошибка, а не тихий пропуск."""
    loaded: dict[str, Receipt] = {}
    for path in list_receipts(folder):
        receipt = Receipt.model_validate_json(path.read_bytes())
        if receipt.task_id != path.stem:
            raise ExchangeError(
                f"квитанция {path.name} относится к другому заданию: {receipt.task_id}"
            )
        loaded[receipt.task_id] = receipt
    return loaded
