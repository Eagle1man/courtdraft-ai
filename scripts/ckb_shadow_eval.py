"""Build a CKB shadow EvidencePack candidate and comparison trace.

Read-only utility. No production wiring, no network, no writes outside explicit output file.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_ROOT = REPO_ROOT / "backend"
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.services.ckb.evidencepack_adapter import (  # noqa: E402
    CkbShadowAdapterError,
    EvidencePackShadowAdapter,
)


class StaticCkbQueryPort:
    """Read-only in-memory query port loaded from JSON payload."""

    def __init__(self, payload: dict[str, Any]) -> None:
        self._payload = payload

    def query_records(
        self,
        *,
        case_id: str,
        question: str | None = None,
        version: str | None = None,
    ) -> dict[str, Any]:
        _ = (case_id, question, version)
        return dict(self._payload)


def _load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("input JSON must be an object")
    return data


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="CKB shadow EvidencePack evaluation (read-only)")
    parser.add_argument(
        "--input-json",
        required=True,
        help="Path to JSON payload with CKB query records",
    )
    parser.add_argument(
        "--case-id",
        required=True,
        help="Case ID (required for case-scope enforcement)",
    )
    parser.add_argument("--question", default=None, help="Optional question/context label")
    parser.add_argument("--version", default=None, help="Optional requested wiki version")
    parser.add_argument(
        "--rag-reference-json",
        default=None,
        help="Optional JSON file with external RAG reference artifact (not executed here)",
    )
    parser.add_argument(
        "--output-json",
        default=None,
        help="Optional output file path. When omitted, prints JSON to stdout.",
    )
    parser.add_argument(
        "--pretty",
        action="store_true",
        help="Pretty-print JSON output",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    try:
        payload = _load_json(Path(args.input_json))
        rag_reference = (
            _load_json(Path(args.rag_reference_json)) if args.rag_reference_json else None
        )
        adapter = EvidencePackShadowAdapter(query_port=StaticCkbQueryPort(payload))
        trace = adapter.build_comparison_trace(
            case_id=args.case_id,
            question=args.question,
            version=args.version,
            rag_reference=rag_reference,
        )
        result = {
            "mode": "ckb_shadow_eval",
            "status": "ok",
            "trace": trace.to_dict(),
        }
    except (OSError, ValueError, json.JSONDecodeError, CkbShadowAdapterError) as exc:
        result = {
            "mode": "ckb_shadow_eval",
            "status": "error",
            "error": {"type": type(exc).__name__, "message": str(exc)},
        }

    text = json.dumps(result, ensure_ascii=False, indent=2 if args.pretty else None, sort_keys=True)
    if args.output_json:
        output_path = Path(args.output_json)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(text + "\n", encoding="utf-8")
    else:
        sys.stdout.write(text + "\n")

    return 0 if result["status"] == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
