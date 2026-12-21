"""Тесты GPU-runner dense-замера retrieval норм (без torch/GPU/сети)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
PROJECT_ROOT = BACKEND_DIR.parent
SCRIPTS_DIR = PROJECT_ROOT / "scripts"
for _p in (str(SCRIPTS_DIR), str(BACKEND_DIR), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import pytest  # noqa: E402
from eval_law_retrieval_dense import (  # noqa: E402
    _sample_pool,
    build_chunk_index,
    evaluate_dense,
    load_corpus,
)
from eval_law_retrieval_dense_gpu import (  # noqa: E402
    UNAVAILABLE_PREFIX,
    _build_parser,
    _build_report_md,
    evaluate_dense_fast,
    main,
    resolve_device,
)


def _write_jsonl(path: Path, rows: list[dict[str, object]]) -> None:
    path.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def _small_corpus_rows() -> list[dict[str, object]]:
    return [
        {
            "code": "gpk",
            "article": "1",
            "title": "Основные понятия",
            "text": "Гражданский процесс регулирует порядок рассмотрения дел судами.",
        },
        {
            "code": "gpk",
            "article": "2",
            "title": "Задачи гражданского судопроизводства",
            "text": "Задачами судопроизводства являются правильное и своевременное рассмотрение дел.",
        },
        {
            "code": "apk",
            "article": "10",
            "title": "Судопроизводство в арбитражных судах",
            "text": "Правосудие в арбитражных судах осуществляется на началах равенства.",
        },
        {
            "code": "kas",
            "article": "5",
            "title": "Принципы административного судопроизводства",
            "text": "Суд осуществляет административное судопроизводство на основе принципа законности.",
        },
        {
            "code": "sk",
            "article": "81",
            "title": "Размер алиментов",
            "text": "При отсутствии соглашения алименты взыскиваются в долях к заработку.",
        },
        {
            "code": "tk",
            "article": "80",
            "title": "Расторжение трудового договора по инициативе работника",
            "text": "Работник имеет право расторгнуть трудовой договор, предупредив работодателя.",
        },
    ]


def _fake_vectors(texts: list[str], *, dim: int = 8) -> list[list[float]]:
    """Детерминированные простые векторы для синтетики (без моделей)."""
    vectors: list[list[float]] = []
    for idx, text in enumerate(texts):
        base = float((idx % 5) + 1)
        length = float(len(text) % 7 + 1)
        vec = [0.0] * dim
        vec[0] = base
        vec[1] = length
        vec[2] = float(sum(ch.isalpha() for ch in text) % 13)
        vec[3] = float(sum(ch.isdigit() for ch in text) % 3)
        vec[idx % dim] = vec[idx % dim] + 3.0
        norm = sum(x * x for x in vec) ** 0.5
        vectors.append([x / norm for x in vec])
    return vectors


def test_import_module_does_not_require_torch() -> None:
    # Сам факт импорта тестового модуля уже проверяет отсутствие обязательного torch.
    import eval_law_retrieval_dense_gpu as mod

    assert hasattr(mod, "main")
    assert hasattr(mod, "run")


def test_main_returns_2_when_provider_unavailable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import eval_law_retrieval_dense_gpu as mod

    def _boom() -> tuple[object, object]:
        raise mod.DenseGpuUnavailableError("нет GPU")

    monkeypatch.setattr(mod, "_import_sentence_transformers", _boom)
    output = tmp_path / "out.json"
    report = tmp_path / "report.md"

    code = main(["--output", str(output), "--report", str(report)])

    captured = capsys.readouterr()
    assert code == 2
    assert UNAVAILABLE_PREFIX in captured.err
    assert "нет GPU" in captured.err
    assert not output.exists()
    assert not report.exists()


def test_main_returns_2_when_cuda_requested_but_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import eval_law_retrieval_dense_gpu as mod

    class _Cuda:
        @staticmethod
        def is_available() -> bool:
            return False

    class _Mps:
        @staticmethod
        def is_available() -> bool:
            return False

    class _Backends:
        mps = _Mps()

    class _Torch:
        cuda = _Cuda()
        backends = _Backends()

    class _ST:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            raise AssertionError("model must not be constructed when device unavailable")

    monkeypatch.setattr(mod, "_import_sentence_transformers", lambda: (_Torch, _ST))
    output = tmp_path / "out.json"
    report = tmp_path / "report.md"

    code = main(["--device", "cuda", "--output", str(output), "--report", str(report)])

    captured = capsys.readouterr()
    assert code == 2
    assert "dense GPU-замер недоступен" in captured.err
    assert "cuda" in captured.err
    assert not output.exists()
    assert not report.exists()


def test_resolve_device_requires_allow_cpu() -> None:
    class _Cuda:
        @staticmethod
        def is_available() -> bool:
            return False

    class _Mps:
        @staticmethod
        def is_available() -> bool:
            return False

    class _Backends:
        mps = _Mps()

    class _Torch:
        cuda = _Cuda()
        backends = _Backends()

    with pytest.raises(RuntimeError, match="устройство cpu запрещено по умолчанию"):
        resolve_device(_Torch, "cpu", allow_cpu=False)

    assert resolve_device(_Torch, "cpu", allow_cpu=True) == "cpu"


def test_arg_parser_defaults() -> None:
    args = _build_parser().parse_args([])
    assert args.sample_size == 300
    assert args.seed == 42
    assert args.model == "BAAI/bge-m3"
    assert args.batch_size == 64
    assert args.device == "auto"
    assert args.allow_cpu is False
    assert str(args.output).replace("\\", "/").endswith("artifacts/retrieval_eval_dense_gpu.json")
    assert str(args.report).replace("\\", "/").endswith(
        "artifacts/retrieval_eval_dense_gpu_report.md"
    )


def test_synthetic_metrics_match_original_evaluate_dense(tmp_path: Path) -> None:
    corpus_path = tmp_path / "laws.jsonl"
    rows = _small_corpus_rows()
    _write_jsonl(corpus_path, rows)

    loaded = load_corpus(corpus_path)
    chunk_ids, texts, chunk_meta, indexed = build_chunk_index(loaded)
    pool = _sample_pool(loaded, indexed)
    assert len(pool) == len(rows)

    sample = [row for row in loaded if str(row["article"]) != "81"][:5]
    query_texts = [str(row["title"]) for row in sample]

    # Векторы детерминированы; для честного сравнения используем одинаковые
    # векторы и для оригинальной функции, и для fast-варианта.
    chunk_vectors = _fake_vectors(texts, dim=8)
    query_vectors = _fake_vectors(query_texts, dim=8)

    original = evaluate_dense(
        rows=loaded,
        chunk_ids=chunk_ids,
        chunk_vectors=chunk_vectors,
        chunk_meta=chunk_meta,
        indexed=indexed,
        query_vectors=query_vectors,
        sample=sample,
        seed=42,
    )
    fast = evaluate_dense_fast(
        rows=loaded,
        chunk_ids=chunk_ids,
        chunk_vectors=chunk_vectors,
        chunk_meta=chunk_meta,
        indexed=indexed,
        query_vectors=query_vectors,
        sample=sample,
        seed=42,
    )

    for key in ("recall_at_1", "recall_at_5", "recall_at_10", "mrr", "found_count", "sample_size"):
        assert fast[key] == original[key]
    assert fast["by_code"] == original["by_code"]
    assert fast["pool_size"] == original["pool_size"]


def test_numpy_fast_path_matches_original_when_numpy_available() -> None:
    np = pytest.importorskip("numpy")

    rows = _small_corpus_rows()
    chunk_ids, texts, chunk_meta, indexed = build_chunk_index(rows)
    sample = rows[:5]
    query_texts = [str(row["title"]) for row in sample]
    chunk_vectors = _fake_vectors(texts, dim=8)
    query_vectors = _fake_vectors(query_texts, dim=8)

    original = evaluate_dense(
        rows=rows,
        chunk_ids=chunk_ids,
        chunk_vectors=chunk_vectors,
        chunk_meta=chunk_meta,
        indexed=indexed,
        query_vectors=query_vectors,
        sample=sample,
        seed=42,
    )
    fast = evaluate_dense_fast(
        rows=rows,
        chunk_ids=chunk_ids,
        chunk_vectors=np.asarray(chunk_vectors, dtype=np.float32),
        chunk_meta=chunk_meta,
        indexed=indexed,
        query_vectors=np.asarray(query_vectors, dtype=np.float32),
        sample=sample,
        seed=42,
    )

    assert fast["recall_at_1"] == original["recall_at_1"]
    assert fast["recall_at_5"] == original["recall_at_5"]
    assert fast["recall_at_10"] == original["recall_at_10"]
    assert fast["mrr"] == original["mrr"]


def test_report_mentions_gpu_protocol() -> None:
    payload = {
        "date": "2026-01-01T00:00:00+00:00",
        "mode": "dense_embedding",
        "provider": "sentence_transformers",
        "embedding_model": "BAAI/bge-m3",
        "device": "cuda",
        "corpus": "artifacts/corpus/official-unverified/rag/laws.jsonl",
        "corpus_rows": 2820,
        "indexed_chunks": 5961,
        "sample_size": 300,
        "seed": 42,
        "recall_at_1": 0.1,
        "recall_at_5": 0.2,
        "recall_at_10": 0.3,
        "mrr": 0.15,
        "duration_sec": 12.3,
        "pool_size": 2820,
        "by_code": {},
    }
    report = _build_report_md(payload)
    assert "GPU" in report
    assert "sentence-transformers" in report
    assert "eval_law_retrieval_dense.py" in report
    assert "recall@1" in report


def test_run_writes_payload_and_report_with_fake_model(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import eval_law_retrieval_dense_gpu as mod

    corpus = tmp_path / "corpus.jsonl"
    output = tmp_path / "out.json"
    report = tmp_path / "report.md"
    rows = _small_corpus_rows()
    _write_jsonl(corpus, rows)

    class _Cuda:
        @staticmethod
        def is_available() -> bool:
            return True

    class _Backends:
        mps = None

    class _Torch:
        cuda = _Cuda()
        backends = _Backends()

    class _FakeModel:
        def __init__(self, model_name: str, device: str | None = None) -> None:
            self.model_name = model_name
            self.device = device

        def encode(self, texts: list[str], **_kwargs: object) -> list[list[float]]:
            return _fake_vectors(texts, dim=8)

    monkeypatch.setattr(mod, "_import_sentence_transformers", lambda: (_Torch, _FakeModel))

    code = mod.main(
        [
            "--corpus",
            str(corpus),
            "--sample-size",
            "4",
            "--seed",
            "42",
            "--output",
            str(output),
            "--report",
            str(report),
            "--model",
            "fake/model",
            "--device",
            "cuda",
            "--batch-size",
            "2",
        ]
    )

    assert code == 0
    payload = json.loads(output.read_text(encoding="utf-8"))
    assert payload["mode"] == "dense_embedding"
    assert payload["provider"] == "sentence_transformers"
    assert payload["embedding_model"] == "fake/model"
    assert payload["device"] == "cuda"
    assert payload["sample_size"] == 4
    assert payload["seed"] == 42
    assert payload["corpus_rows"] == len(rows)
    assert "recall_at_1" in payload
    assert "mrr" in payload
    assert "warning" not in payload

    report_text = report.read_text(encoding="utf-8")
    assert "GPU" in report_text
    assert "fake/model" in report_text
