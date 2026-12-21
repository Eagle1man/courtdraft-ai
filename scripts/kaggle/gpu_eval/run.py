"""GPU-прогон оценки CourtDraft на Kaggle.

Ollama берётся из датасета, а не из сети: `ollama.com/download/...` отдаёт
404, а ассет `ollama-linux-amd64.tgz` переименован в `.tar.zst`. Датасет
монтируется в /kaggle/input и доступен без интернета; сеть — запасной путь.
Собирает ту же модель `meno-lite-q4` из GGUF-датасета, запускает A/B
`current` против `pick` и базовый замер `eval_local_models`.
Ничего не публикует: только считает и складывает отчёты в /kaggle/working.
"""
from __future__ import annotations

import json
import os
import pathlib
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.request

WORK = pathlib.Path("/kaggle/working")
WORK.mkdir(parents=True, exist_ok=True)
# Бинарь Ollama и блобы модели — вне /kaggle/working: иначе они попадут
# в архив output (около 10 ГБ) и скачивание отчётов станет бессмысленно долгим.
RUN = pathlib.Path("/tmp/courtdraft-kaggle")
RUN.mkdir(parents=True, exist_ok=True)
SUMMARY = WORK / "summary.json"
OLLAMA_PORT = "11434"
BASE_URL = f"http://127.0.0.1:{OLLAMA_PORT}"
# Запасной путь: актуальное имя ассета в релизах Ollama (вместо .tgz).
OLLAMA_ZST_URL = (
    "https://github.com/ollama/ollama/releases/latest/download/"
    "ollama-linux-amd64.tar.zst"
)
OLLAMA_ARCHIVES = ("ollama-linux-amd64.tgz", "ollama-linux-amd64.tar.zst")
ENV = dict(os.environ)
ENV["OLLAMA_HOST"] = f"127.0.0.1:{OLLAMA_PORT}"
ENV["OLLAMA_MODELS"] = str(RUN / "ollama-models")
ENV["OLLAMA_BASE_URL"] = BASE_URL
ENV["OLLAMA_MODEL"] = "meno-lite-q4"
ENV["OLLAMA_TIMEOUT_SEC"] = "180"
ENV["PYTHONUNBUFFERED"] = "1"
ENV["PYTHONPATH"] = str(WORK / "backend")


def say(message: str) -> None:
    print(message, flush=True)


def run(cmd: str, *, cwd: pathlib.Path | None = None, check: bool = True) -> int:
    say(f"+ {cmd}")
    started = time.monotonic()
    result = subprocess.run(
        cmd, shell=True, cwd=cwd, env=ENV, text=True, check=False,
    )
    say(f"  -> код {result.returncode}, {time.monotonic() - started:.1f} с")
    if check and result.returncode != 0:
        raise SystemExit(f"команда завершилась с кодом {result.returncode}: {cmd}")
    return result.returncode


def find(pattern: str) -> pathlib.Path:
    matches = sorted(pathlib.Path("/kaggle/input").rglob(pattern))
    if not matches:
        raise SystemExit(f"в /kaggle/input нет файла {pattern}")
    say(f"найден {matches[0]}")
    return matches[0]


def find_ollama_prefix(root: pathlib.Path) -> pathlib.Path | None:
    """Каталог с `bin/ollama` и (желательно) `lib/ollama` внутри `root`."""
    fallback: pathlib.Path | None = None
    for binary in sorted(root.rglob("ollama")):
        if not binary.is_file() or binary.parent.name != "bin":
            continue
        prefix = binary.parent.parent
        if (prefix / "lib" / "ollama").is_dir():
            return prefix
        fallback = fallback or prefix
    return fallback


def _usable_prefix(prefix: pathlib.Path, work: pathlib.Path) -> pathlib.Path:
    """Вернуть префикс, из которого действительно можно запускать ollama.

    `/kaggle/input` смонтирован только на чтение, а Kaggle, распаковывая
    архив датасета, может потерять бит выполнения. Тогда дерево копируется
    в рабочий каталог — без сети и без повторной распаковки.
    """
    if os.access(prefix / "bin" / "ollama", os.X_OK):
        return prefix
    target = work / "ollama-dist"
    if find_ollama_prefix(target) is None:
        say(f"в {prefix} нет бита выполнения — копирую дерево в {target}")
        shutil.copytree(prefix, target, dirs_exist_ok=True)
    (target / "bin" / "ollama").chmod(0o755)
    return target


def _extract_zstd_python(archive: pathlib.Path, dest: pathlib.Path) -> None:
    """tarfile не умеет zstd: читаем поток через zstandard.

    В образе Kaggle внешнего `zstd` может не быть, поэтому `tar --zstd`
    не гарантирован. Пакет ставится только на этом запасном пути.
    """
    run(f"{sys.executable} -m pip install -q zstandard")
    # Импорт локальный: пакет нужен только для распаковки .tar.zst.
    import zstandard

    with (
        archive.open("rb") as raw,
        zstandard.ZstdDecompressor().stream_reader(raw) as stream,
        tarfile.open(fileobj=stream, mode="r|") as tar,
    ):
        # data-фильтр снимает setuid и опасные пути; бит выполнения
        # для bin/ollama выставляем явно ниже.
        tar.extractall(dest, filter="data")


def unpack_ollama(archive: pathlib.Path, dest: pathlib.Path) -> pathlib.Path:
    dest.mkdir(parents=True, exist_ok=True)
    existing = find_ollama_prefix(dest)
    if existing is not None:
        return existing
    name = archive.name.lower()
    if name.endswith((".tgz", ".tar.gz")):
        run(f"tar -xzf {archive} -C {dest}")
    elif name.endswith(".tar.zst"):
        if run(f"tar --zstd -xf {archive} -C {dest}", check=False) != 0:
            say("tar --zstd недоступен — распаковываю через python zstandard")
            _extract_zstd_python(archive, dest)
    else:
        raise SystemExit(f"неизвестный формат архива Ollama: {archive}")
    prefix = find_ollama_prefix(dest)
    if prefix is None:
        raise SystemExit(f"в {archive} нет bin/ollama")
    (prefix / "bin" / "ollama").chmod(0o755)
    return prefix


def stage_ollama(
    root: pathlib.Path | None = None, work: pathlib.Path | None = None,
) -> tuple[pathlib.Path, str]:
    """Найти Ollama без сети: готовое дерево → архив → скачивание.

    Порядок важен: датасет уже смонтирован и не зависит от того, переименуют
    ли ассеты в релизах GitHub. `root` и `work` — параметры, чтобы путь
    можно было проверить локально, не поднимая Kaggle.
    """
    source = root or pathlib.Path("/kaggle/input")
    target_root = work or RUN
    target_root.mkdir(parents=True, exist_ok=True)

    prefix = find_ollama_prefix(source)
    if prefix is not None:
        say(f"Ollama из датасета: {prefix}")
        return _usable_prefix(prefix, target_root), "dataset-tree"

    for name in OLLAMA_ARCHIVES:
        archives = sorted(source.rglob(name))
        if archives:
            say(f"архив Ollama: {archives[0]}")
            prefix = unpack_ollama(archives[0], target_root / "ollama-dist")
            return prefix, f"dataset:{name}"

    say("Ollama в датасете не найден — скачиваю .tar.zst")
    archive = target_root / "ollama-linux-amd64.tar.zst"
    if not archive.exists():
        urllib.request.urlretrieve(OLLAMA_ZST_URL, archive)
    prefix = unpack_ollama(archive, target_root / "ollama-dist")
    return prefix, "download:tar.zst"


def wait_ollama(server: subprocess.Popen[bytes]) -> None:
    for attempt in range(180):
        if server.poll() is not None:
            raise SystemExit(
                f"ollama serve завершился с кодом {server.returncode}, "
                f"лог: {WORK / 'ollama.log'}"
            )
        try:
            with urllib.request.urlopen(f"{BASE_URL}/api/version", timeout=2) as response:
                say(f"ollama готов: {response.read().decode('utf-8', 'replace')}")
                return
        except OSError:
            if attempt % 15 == 0:
                say(f"ожидание ollama, {attempt} с")
            time.sleep(1)
    raise SystemExit("ollama не поднялся за 180 с")


def api(path: str) -> str:
    with urllib.request.urlopen(f"{BASE_URL}{path}", timeout=15) as response:
        return response.read().decode("utf-8", "replace")


def generate(prompt: str, num_predict: int) -> str:
    payload = json.dumps({
        "model": "meno-lite-q4",
        "prompt": prompt,
        "stream": False,
        "options": {"num_predict": num_predict},
    }).encode("utf-8")
    request = urllib.request.Request(
        f"{BASE_URL}/api/generate",
        data=payload,
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=300) as response:
        return response.read().decode("utf-8", "replace")


def stage_code(
    root: pathlib.Path | None = None, work: pathlib.Path | None = None,
) -> pathlib.Path:
    """Разложить код в рабочий каталог.

    Kaggle распаковывает tar-архив датасета сам, поэтому архива может уже не
    быть — тогда переносим готовое дерево. Оба пути ведут к одному каталогу.
    """
    source = root or pathlib.Path("/kaggle/input")
    target_root = work or WORK
    target_root.mkdir(parents=True, exist_ok=True)
    archives = sorted(source.rglob("courtdraft-backend.tar.gz"))
    if archives:
        say(f"архив кода: {archives[0]}")
        run(f"tar -xzf {archives[0]} -C {target_root}")
        return target_root / "backend"
    trees = [
        path for path in source.rglob("backend")
        if (path / "app").is_dir() and (path / "scripts").is_dir()
    ]
    if not trees:
        raise SystemExit(f"код не найден в {source}")
    say(f"дерево кода: {trees[0]}")
    shutil.copytree(trees[0], target_root / "backend", dirs_exist_ok=True)
    return target_root / "backend"


def evaluate(summary: dict[str, object]) -> None:
    say("=== GPU ===")
    run("nvidia-smi", check=False)
    run("df -h /tmp /kaggle/working", check=False)
    summary["gpu"] = subprocess.run(
        "nvidia-smi --query-gpu=name,memory.total,driver_version "
        "--format=csv,noheader",
        shell=True, text=True, capture_output=True, check=False,
    ).stdout.strip()

    say("=== Ollama ===")
    prefix, source = stage_ollama()
    ollama = str(prefix / "bin" / "ollama")
    summary["ollama_source"] = source
    summary["ollama_prefix"] = str(prefix)
    run(f"{ollama} --version", check=False)
    # Дескриптор живёт столько же, сколько процесс сервера: закрывать его
    # сразу нельзя, иначе Ollama потеряет stdout.
    server_log = (WORK / "ollama.log").open("w", encoding="utf-8")
    server = subprocess.Popen(
        [ollama, "serve"],
        env=ENV,
        stdout=server_log,
        stderr=subprocess.STDOUT,
    )
    summary["ollama_pid"] = server.pid
    wait_ollama(server)
    summary["ollama_version"] = api("/api/version").strip()

    gguf = find("Q4_K_M.gguf")
    modelfile = WORK / "Modelfile"
    modelfile.write_text(
        "\n".join([
            f"FROM {gguf}",
            'TEMPLATE "{{ if .System }}<|im_start|>system',
            "{{ .System }}<|im_end|>",
            "{{ end }}{{ if .Prompt }}<|im_start|>user",
            "{{ .Prompt }}<|im_end|>",
            "{{ end }}<|im_start|>assistant",
            '"',
            "PARAMETER num_ctx 4096",
            "PARAMETER stop <|im_end|>",
            "PARAMETER stop <|im_start|>",
            "PARAMETER temperature 0",
            "",
        ]),
        encoding="utf-8",
    )
    say("=== модель ===")
    run(f"{ollama} create meno-lite-q4 -f {modelfile}")
    warmup = generate("Тест", 8)
    say(f"прогрев: {warmup[:300]}")
    loaded = api("/api/ps")
    say(f"/api/ps: {loaded}")
    summary["ollama_ps"] = loaded
    try:
        models = json.loads(loaded).get("models", [])
        summary["size_vram"] = models[0].get("size_vram", 0) if models else 0
    except (ValueError, AttributeError):
        summary["size_vram"] = "unparsed"

    say("=== код ===")
    backend = stage_code()
    run(f"{sys.executable} -m pip install -q pydantic-settings httpx")
    run(
        f"grep -i -E 'cuda|gpu|offload' {WORK / 'ollama.log'} | head -20",
        check=False,
    )

    say("=== A/B: current против pick (12 кейсов на профиль) ===")
    started = time.monotonic()
    run(
        f"{sys.executable} scripts/eval_prompt_variants.py --per-profile 12 "
        f"--variants current,pick 2>&1 | tee {WORK / 'eval_variants.txt'}",
        cwd=backend,
    )
    summary["ab_seconds"] = round(time.monotonic() - started, 1)

    say("=== базовый замер eval_local_models (12 кейсов на профиль) ===")
    started = time.monotonic()
    run(
        f"{sys.executable} scripts/eval_local_models.py --per-profile 12 "
        f"--out {WORK / 'local_models.json'} 2>&1 | tee {WORK / 'eval_local.txt'}",
        cwd=backend,
    )
    summary["local_seconds"] = round(time.monotonic() - started, 1)
    summary["local_models"] = json.loads(
        (WORK / "local_models.json").read_text(encoding="utf-8")
    )


def main() -> int:
    summary: dict[str, object] = {
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    try:
        evaluate(summary)
    except BaseException as error:
        # Отчёт нужен и при падении: иначе причина видна только в логе ядра.
        summary["status"] = "error"
        summary["error"] = f"{type(error).__name__}: {error}"
        summary["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        SUMMARY.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        say(f"ошибка: {summary['error']}")
        say(SUMMARY.read_text(encoding="utf-8"))
        raise
    summary["status"] = "ok"
    summary["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    SUMMARY.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8",
    )
    say(f"готово: {SUMMARY}")
    say(SUMMARY.read_text(encoding="utf-8"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
