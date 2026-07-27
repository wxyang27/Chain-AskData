import importlib.util
import json
import sys
from pathlib import Path


def _promotion_module():
    path = Path("eval/promote_reflection_candidates.py")
    spec = importlib.util.spec_from_file_location("promote_reflection_candidates", path)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def test_promote_approved_candidates_into_formal_golden_eval(tmp_path):
    module = _promotion_module()
    candidates_path = tmp_path / "candidates.jsonl"
    golden_path = tmp_path / "golden.json"
    candidate = {
        "candidate_id": "REFL_001",
        "status": "approved",
        "suggested_eval_type": "golden_sql",
        "suggested_case": {
            "id": "reflection_REFL_001",
            "question": "最近30天整体核销收入是多少？",
            "expected_template_id": "execution_metric_summary_30d",
        },
    }
    candidates_path.write_text(json.dumps(candidate, ensure_ascii=False) + "\n", encoding="utf-8")

    result = module.promote_candidates(
        candidates_path=candidates_path,
        target_paths={"golden_sql": golden_path},
    )
    duplicate = module.promote_candidates(
        candidates_path=candidates_path,
        target_paths={"golden_sql": golden_path},
    )

    payload = json.loads(golden_path.read_text(encoding="utf-8"))
    assert result.promoted == ["REFL_001"]
    assert payload["cases"][0]["id"] == "reflection_REFL_001"
    assert duplicate.skipped[0]["reason"] == "duplicate_case_id"


def test_promote_candidate_id_can_select_unapproved_schema_case(tmp_path):
    module = _promotion_module()
    candidates_path = tmp_path / "candidates.jsonl"
    schema_path = tmp_path / "schema.json"
    candidate = {
        "candidate_id": "REFL_SCHEMA",
        "status": "candidate",
        "suggested_eval_type": "schema_retrieval",
        "suggested_case": {
            "id": "schema_REFL_SCHEMA",
            "question": "门店名称用哪个字段？",
            "expected_fields": ["sy_hospital_name"],
        },
    }
    candidates_path.write_text(json.dumps(candidate, ensure_ascii=False) + "\n", encoding="utf-8")

    result = module.promote_candidates(
        candidates_path=candidates_path,
        target_paths={"schema_retrieval": schema_path},
        candidate_ids={"REFL_SCHEMA"},
    )

    payload = json.loads(schema_path.read_text(encoding="utf-8"))
    assert result.promoted == ["REFL_SCHEMA"]
    assert payload[0]["id"] == "schema_REFL_SCHEMA"
