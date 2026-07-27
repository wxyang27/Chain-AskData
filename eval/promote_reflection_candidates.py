"""Promote reviewed reflection backfill candidates into formal eval sets.

Examples:
    python eval/promote_reflection_candidates.py --candidate-id REFL_xxx
    python eval/promote_reflection_candidates.py --all --dry-run
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


DEFAULT_CANDIDATES_PATH = Path("eval/reflection_backfill_candidates.jsonl")
DEFAULT_GOLDEN_PATH = Path("eval/golden_eval_set_p0_v1.json")
DEFAULT_SCHEMA_PATH = Path("eval/schema_retrieval_eval.json")
DEFAULT_MEMORY_PATH = Path("eval/memory_followup_eval.json")


TARGET_PATHS = {
    "golden_sql": DEFAULT_GOLDEN_PATH,
    "schema_retrieval": DEFAULT_SCHEMA_PATH,
    "memory_followup": DEFAULT_MEMORY_PATH,
}


@dataclass
class PromotionResult:
    promoted: list[str] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    target_counts: dict[str, int] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "promoted": self.promoted,
            "skipped": self.skipped,
            "target_counts": self.target_counts,
        }


def load_candidates(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    candidates: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                candidates.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at {path}:{line_no}: {exc}") from exc
    return candidates


def promote_candidates(
    *,
    candidates_path: Path = DEFAULT_CANDIDATES_PATH,
    target_paths: dict[str, Path] | None = None,
    candidate_ids: set[str] | None = None,
    promote_all: bool = False,
    dry_run: bool = False,
) -> PromotionResult:
    paths = dict(TARGET_PATHS)
    if target_paths:
        paths.update(target_paths)

    result = PromotionResult()
    candidates = load_candidates(candidates_path)
    selected = [
        candidate
        for candidate in candidates
        if _selected(candidate, candidate_ids=candidate_ids, promote_all=promote_all)
    ]

    for candidate in selected:
        candidate_id = str(candidate.get("candidate_id") or "")
        eval_type = str(candidate.get("suggested_eval_type") or "golden_sql")
        target_path = paths.get(eval_type)
        suggested_case = candidate.get("suggested_case") or {}

        if not candidate_id:
            result.skipped.append({"candidate_id": "", "reason": "missing_candidate_id"})
            continue
        if not target_path:
            result.skipped.append({"candidate_id": candidate_id, "reason": f"unknown_eval_type:{eval_type}"})
            continue
        if not suggested_case:
            result.skipped.append({"candidate_id": candidate_id, "reason": "missing_suggested_case"})
            continue

        promoted, reason = _append_case(
            path=target_path,
            eval_type=eval_type,
            case=suggested_case,
            dry_run=dry_run,
        )
        if promoted:
            result.promoted.append(candidate_id)
            result.target_counts[eval_type] = result.target_counts.get(eval_type, 0) + 1
        else:
            result.skipped.append({"candidate_id": candidate_id, "reason": reason})

    return result


def _selected(
    candidate: dict[str, Any],
    *,
    candidate_ids: set[str] | None,
    promote_all: bool,
) -> bool:
    candidate_id = str(candidate.get("candidate_id") or "")
    if candidate_ids:
        return candidate_id in candidate_ids
    if promote_all:
        return True
    return str(candidate.get("status") or "").lower() == "approved"


def _append_case(
    *,
    path: Path,
    eval_type: str,
    case: dict[str, Any],
    dry_run: bool,
) -> tuple[bool, str]:
    payload = _load_eval_payload(path, eval_type)
    existing_ids = _existing_case_ids(payload, eval_type)
    case_id = str(case.get("id") or "")
    if not case_id:
        return False, "case_missing_id"
    if case_id in existing_ids:
        return False, "duplicate_case_id"

    if eval_type in {"golden_sql", "memory_followup"}:
        payload.setdefault("cases", []).append(case)
    else:
        payload.append(case)

    if not dry_run:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return True, "promoted"


def _load_eval_payload(path: Path, eval_type: str) -> Any:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    if eval_type in {"golden_sql", "memory_followup"}:
        return {
            "meta": {
                "source": "reflection_promotion",
                "description": "Cases promoted from reflection backfill candidates.",
            },
            "cases": [],
        }
    return []


def _existing_case_ids(payload: Any, eval_type: str) -> set[str]:
    if eval_type in {"golden_sql", "memory_followup"}:
        cases = payload.get("cases", []) if isinstance(payload, dict) else []
    else:
        cases = payload if isinstance(payload, list) else []
    return {str(case.get("id") or "") for case in cases if isinstance(case, dict)}


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Promote reflection backfill candidates into formal eval sets.",
    )
    parser.add_argument("--candidates", default=str(DEFAULT_CANDIDATES_PATH))
    parser.add_argument("--candidate-id", action="append", default=[])
    parser.add_argument("--all", action="store_true", help="Promote all candidates, not only status=approved.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--golden-path", default=str(DEFAULT_GOLDEN_PATH))
    parser.add_argument("--schema-path", default=str(DEFAULT_SCHEMA_PATH))
    parser.add_argument("--memory-path", default=str(DEFAULT_MEMORY_PATH))
    args = parser.parse_args()

    result = promote_candidates(
        candidates_path=Path(args.candidates),
        target_paths={
            "golden_sql": Path(args.golden_path),
            "schema_retrieval": Path(args.schema_path),
            "memory_followup": Path(args.memory_path),
        },
        candidate_ids=set(args.candidate_id) if args.candidate_id else None,
        promote_all=bool(args.all),
        dry_run=bool(args.dry_run),
    )
    print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
