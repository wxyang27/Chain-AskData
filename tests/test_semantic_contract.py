from app.cot_planning.semantic_contract import SemanticContractBuilder


import json
from pathlib import Path

from app.memory.objects import ConversationState, FollowUpDelta
from eval.run_eval import _evaluate_contract

def test_contract_maps_unverified_synonym_to_inventory_metric():
    contract = SemanticContractBuilder().build("各机构还有多少没核销的金额，排个前十")

    assert contract.intent == "nl2sql"
    assert contract.template_id == "unverified_amount_store_top10"
    assert "unverified_amount" in contract.metrics
    assert "left_num > 0" in contract.filters
    assert "sy_hospital_name" in contract.dimensions


def test_contract_maps_payment_synonym_to_payment_domain():
    contract = SemanticContractBuilder().build("近30天新客付了多少、多少人付的、人均多少")

    assert contract.template_id == "new_customer_payment_30d"
    assert contract.domain == "payment"
    assert {"payment_gmv", "payment_user_count", "payment_aov_by_user_day"}.issubset(
        set(contract.metrics)
    )
    assert "is_paydate_cash = 0" in contract.filters
    assert "is_pay_new = 1" in contract.filters


def test_contract_prioritizes_specific_time_and_filter_templates():
    builder = SemanticContractBuilder()

    yesterday = builder.build("昨天整体核销收入、核销GMV、核销人次、核销人数、核销客单价是多少？")
    private_new = builder.build("私域新客本周收入")

    assert yesterday.template_id == "execution_summary_yesterday"
    assert private_new.template_id == "private_new_customer_income_this_week"


def test_contract_compiles_yesterday_new_old_income_into_structured_requirements():
    contract = SemanticContractBuilder().build("昨天新老客收入")

    assert contract.metrics == ["execution_income"]
    assert contract.dimensions == ["is_new"]
    assert contract.output.shape == "breakdown"
    assert contract.grain == "by_customer_type"
    assert any(
        requirement.field == "executed_date"
        and requirement.operator == "="
        and requirement.end_expr == "DATE_SUB(CURRENT_DATE(), 1)"
        for requirement in contract.time_constraints
    )
    assert any(
        requirement.field == "is_new"
        and requirement.role == "breakdown"
        and requirement.allowed_output_shapes == ["grouped_rows", "pivot_columns"]
        for requirement in contract.dimension_requirements
    )
    assert any(
        predicate.field == "is_valid"
        and predicate.source == "metric_required"
        for predicate in contract.predicates
    )


def test_contract_compiles_ranking_shape_and_top_n():
    contract = SemanticContractBuilder().build("最近30天门店核销收入 TOP5")

    assert contract.output.shape == "ranking"
    assert contract.output.top_n == 5
    assert contract.output.order_direction == "DESC"
    assert contract.top_n == 5


def test_contract_parses_compact_store_topn_with_area_and_item_filters():
    builder = SemanticContractBuilder()

    for question in (
        "本周华北地区奇迹胶原核销收入门店top5",
        "本周华北大区奇迹胶原核销收入各门店top5",
    ):
        contract = builder.build(question)

        assert contract.template_id == "store_income_top10_30d"
        assert contract.metrics == ["execution_income"]
        assert contract.dimensions == ["sy_hospital_name"]
        assert contract.top_n == 5
        assert contract.output.shape == "ranking"
        assert contract.output.top_n == 5
        assert contract.time_range == "this_week"
        assert "area_name LIKE '%华北%'" in contract.filters
        assert "standard_name REGEXP '奇迹胶原'" in contract.filters
        assert "sy_hospital_name LIKE" not in " ".join(contract.filters)
        assert any(
            requirement.field == "sy_hospital_name"
            and requirement.role == "breakdown"
            for requirement in contract.dimension_requirements
        )


def test_contract_compiles_conversion_cohort_windows():
    contract = SemanticContractBuilder().build("最近60天支付后30日核销率是多少？")
    windows = {
        requirement.field: (requirement.start_expr, requirement.end_expr)
        for requirement in contract.time_constraints
        if requirement.semantic_type == "business_date"
    }

    assert windows["pay_date"] == (
        "DATE_SUB(CURRENT_DATE(), 59)",
        "DATE_SUB(CURRENT_DATE(), 30)",
    )
    assert windows["executed_date"] == (
        "DATE_SUB(CURRENT_DATE(), 59)",
        "DATE_SUB(CURRENT_DATE(), 1)",
    )


def test_contract_treats_single_channel_as_filter_not_breakdown():
    contract = SemanticContractBuilder().build("私域新客本周收入")

    assert contract.output.shape == "aggregate"
    assert any(
        requirement.field == "cx_first_channel"
        and requirement.role == "filter"
        for requirement in contract.dimension_requirements
    )


def test_contract_treats_store_ranking_as_a_dimension_not_a_store_name():
    contract = SemanticContractBuilder().build("30天门店收入排行")

    assert contract.template_id == "store_income_top10_30d"
    assert "sy_hospital_name LIKE" not in " ".join(contract.filters)


def test_contract_separates_prediction_from_diagnostic_questions():
    builder = SemanticContractBuilder()

    assert builder.build("帮我预测下个月收入是多少？").intent == "unsupported"
    assert builder.build("为什么昨天收入下降？").intent == "diagnosis"
    assert builder.build("帮我分析哪个门店有问题").intent == "diagnosis"


def test_contract_routes_store_field_question_to_schema_explain():
    contract = SemanticContractBuilder().build("门店名称用哪个字段？")

    assert contract.intent == "schema_explain"
    assert "sy_hospital_name" in contract.required_fields


def test_contract_routes_penetration_how_to_question_to_caliber_explain():
    contract = SemanticContractBuilder().build("怎么看一个品项的大单品品项渗透率？")

    assert contract.intent == "caliber_explain"
    assert "standard_item_penetration" in contract.metrics
    assert "standard_name" in contract.required_fields


def test_contract_maps_revenue_category_dimension_and_filters():
    builder = SemanticContractBuilder()

    category_contract = builder.build("最近30天全连锁各品类的核销收入占比")
    assert "revenue_category" in category_contract.dimensions
    assert category_contract.time_range == "last_30d"

    master_contract = builder.build("最近7天大师团核销收入和新客核销人次占比")
    assert "revenue_category = '大师团'" in master_contract.filters
    assert "execution_visit_count" in master_contract.metrics
    assert master_contract.time_range == "last_7d"


def test_contract_extracts_named_city_and_item_as_hard_filters():
    contract = SemanticContractBuilder().build("最近30天杭州奇迹胶原核销收入 TOP5门店")

    assert "city_name LIKE '%杭州%'" in contract.filters
    assert "standard_name REGEXP '奇迹胶原'" in contract.filters
    assert "city_name" in contract.required_fields
    assert "standard_name" in contract.required_fields


def test_contract_keeps_new_old_template_before_single_channel_filter():
    contract = SemanticContractBuilder().build(
        "最近30天新客和老客核销收入、人次、客单价分别是多少？，私域"
    )

    assert contract.template_id == "new_old_customer_execution_30d"
    assert "is_new" in contract.dimensions
    assert "is_new = 1" not in contract.filters
    assert "cx_first_channel = '私域'" in contract.filters


def test_contract_routes_p1_delta_resolved_questions_to_specific_templates():
    builder = SemanticContractBuilder()

    assert (
        builder.build("最近30天整体核销收入是多少？").template_id
        == "execution_income_summary_30d"
    )
    assert (
        builder.build("最近30天品项核销收入占比 TOP20").template_id
        == "standard_item_income_share_top20_30d"
    )
    assert (
        builder.build("最近30天北京奇迹胶原支付GMV TOP5门店").template_id
        == "payment_gmv_store_topn_30d"
    )


def test_contract_maps_oral_payment_income_to_overall_payment_summary():
    builder = SemanticContractBuilder()

    contract = builder.build("本周整体支付收入是多少？")

    assert contract.template_id == "payment_gmv_summary_30d"
    assert contract.domain == "payment"
    assert contract.time_range == "this_week"
    assert contract.metrics == ["payment_gmv"]
    assert "is_paydate_cash = 0" in contract.filters
    assert "is_pay_new = 1" not in contract.filters


def test_contract_maps_atomic_metric_words_without_metric_bleed():
    builder = SemanticContractBuilder()

    execution_gmv = builder.build("核销gmv")
    assert execution_gmv.metrics == ["execution_gmv"]
    assert execution_gmv.template_id == "execution_metric_summary_30d"
    assert builder.build("支付订单数").metrics == ["payment_order_count"]
    assert builder.build("支付人数").metrics == ["payment_user_count"]
    assert builder.build("支付人次").metrics == ["payment_visit_count"]
    assert builder.build("待核销订单数").metrics == ["unverified_order_count"]
    assert builder.build("升单订单数").metrics == ["upgrade_order_count"]


def test_contract_maps_item_total_cost_to_gross_margin_table_metric():
    contract = SemanticContractBuilder().build("品项总成本")

    assert contract.template_id == "item_gross_margin_summary"
    assert contract.domain == "item_gross_margin"
    assert contract.metrics == ["item_total_cost"]
    assert "standard_name" in contract.dimensions
    assert "ware_manual_cost" in contract.required_fields


def test_contract_routes_dimension_breakdown_without_top_to_dynamic_templates():
    builder = SemanticContractBuilder()

    payment = builder.build("本月各门店支付GMV")
    assert payment.template_id == "payment_metric_summary_30d"
    assert payment.domain == "payment"
    assert payment.time_range == "this_month_mtd"
    assert payment.metrics == ["payment_gmv"]
    assert payment.dimensions == ["sy_hospital_name"]

    execution = builder.build("本月各门店核销收入")
    assert execution.template_id == "execution_metric_summary_30d"
    assert execution.metrics == ["execution_income"]
    assert execution.dimensions == ["sy_hospital_name"]


def test_contract_applies_composite_follow_up_delta_to_remove_previous_filters():
    delta = FollowUpDelta(
        operations=["filter_removal", "dimension_removal", "dimension_addition"],
        remove_filters=["area_name"],
        remove_dimensions=["area_name"],
        add_dimensions=["sy_hospital_name"],
        preserve=["time_range", "metrics", "filters"],
    )
    previous = ConversationState(
        session_id="semantic-delta",
        metrics=["payment_gmv"],
        filters=["is_paydate_cash = 0", "area_name LIKE '%华东%'"],
        dimensions=[],
        time_range="this_month_mtd",
    )

    contract = SemanticContractBuilder().build(
        "本月各门店支付GMV",
        delta=delta,
        previous_state=previous,
    )

    assert contract.template_id == "payment_metric_summary_30d"
    assert contract.metrics == ["payment_gmv"]
    assert contract.dimensions == ["sy_hospital_name"]
    assert "area_name LIKE '%华东%'" not in contract.filters
    assert "is_paydate_cash = 0" in contract.filters


def test_contract_extracts_named_store_filter_without_store_grouping():
    contract = SemanticContractBuilder().build("本周整体支付GMV是多少？，北京保利店")

    assert contract.template_id == "payment_gmv_summary_30d"
    assert "sy_hospital_name LIKE '%保利%'" in contract.filters
    assert "city_name LIKE '%北京%'" in contract.filters
    assert "sy_hospital_name" in contract.required_fields
    assert "sy_hospital_name" not in contract.dimensions


def test_contract_maps_named_area_to_area_filter():
    contract = SemanticContractBuilder().build("本周华北大区支付GMV是多少？")

    assert contract.template_id == "payment_gmv_summary_30d"
    assert contract.domain == "payment"
    assert "area_name LIKE '%华北%'" in contract.filters
    assert "area_name" in contract.required_fields
    assert "area_name" not in contract.dimensions


def test_contract_maps_area_breakdown_to_area_dimension():
    execution_contract = SemanticContractBuilder().build("最近30天各大区核销收入")
    payment_contract = SemanticContractBuilder().build("最近30天各大区支付GMV")

    assert execution_contract.template_id == "area_execution_30d"
    assert "area_name" in execution_contract.dimensions
    assert "area_name" in execution_contract.required_fields
    assert "area_name LIKE" not in " ".join(execution_contract.filters)

    assert payment_contract.template_id == "area_payment_30d"
    assert payment_contract.domain == "payment"
    assert "area_name" in payment_contract.dimensions


def test_contract_maps_p0_metric_clusters():
    builder = SemanticContractBuilder()

    execution_service = builder.build("本周北京保利店核销服务点是多少？")
    assert execution_service.template_id == "execution_metric_summary_30d"
    assert execution_service.metrics == ["execution_service_point_count"]
    assert "exe_cnt" in execution_service.required_fields
    assert "is_valid = 1" in execution_service.filters
    assert "city_name LIKE '%北京%'" in execution_service.filters
    assert "sy_hospital_name LIKE '%保利%'" in execution_service.filters

    execution_order = builder.build("最近30天核销订单数是多少？")
    assert execution_order.template_id == "execution_metric_summary_30d"
    assert "execution_order_count" in execution_order.metrics
    assert "main_order_id" in execution_order.required_fields

    payment_order = builder.build("最近30天各门店支付订单数 TOP10")
    assert payment_order.template_id == "payment_metric_summary_30d"
    assert "payment_order_count" in payment_order.metrics
    assert "sy_hospital_name" in payment_order.dimensions
    assert "is_paydate_cash = 0" in payment_order.filters

    unverified_service = builder.build("截至昨天各城市待核销服务点排行TOP5")
    assert unverified_service.template_id == "unverified_inventory_summary"
    assert "unverified_service_point_count" in unverified_service.metrics
    assert "city_name" in unverified_service.dimensions
    assert "left_num > 0" in unverified_service.filters

    unverified_order = builder.build("截至昨天各门店待核销订单数 TOP10")
    assert unverified_order.template_id == "unverified_inventory_summary"
    assert "unverified_order_count" in unverified_order.metrics
    assert "main_order_id" in unverified_order.required_fields


def test_contract_maps_p1_efficiency_metric_clusters():
    builder = SemanticContractBuilder()

    income_per_point = builder.build("最近30天各大区单服务点收入")
    assert income_per_point.template_id == "execution_metric_summary_30d"
    assert "income_per_service_point" in income_per_point.metrics
    assert "area_name" in income_per_point.dimensions
    assert {"exe_income", "exe_cnt"}.issubset(set(income_per_point.required_fields))

    points_per_user = builder.build("本月北京人均核销服务点是多少？")
    assert points_per_user.template_id == "execution_metric_summary_30d"
    assert "service_points_per_user" in points_per_user.metrics
    assert "customer_id" in points_per_user.required_fields
    assert points_per_user.time_range == "this_month_mtd"


def test_contract_routes_membership_question_to_schema_explain():
    contract = SemanticContractBuilder().build("怎么知道一个用户是不是连锁的L3以上会员")

    assert contract.intent == "schema_explain"
    assert "membership_level" in contract.required_fields


def test_layered_semantic_eval_set_has_complete_balanced_structure():
    eval_path = (
        Path(__file__).resolve().parents[1]
        / "eval"
        / "layered_semantic_eval_v1.json"
    )
    payload = json.loads(eval_path.read_text(encoding="utf-8"))
    cases = payload["cases"]

    assert len(cases) == 60
    assert len({case["id"] for case in cases}) == 60
    assert all(case.get("source_metric", {}).get("row") for case in cases)
    assert {
        "metric_basic",
        "time_semantics",
        "dimension_ranking",
        "composite_filter",
        "ambiguity_clarification",
        "explain_boundary",
    } == {case["category"] for case in cases}


def test_layered_contract_evaluator_catches_missing_required_predicate():
    expected = {
        "metrics": ["execution_income"],
        "predicates": [
            {
                "field": "is_valid",
                "operator": "=",
                "values": ["1"],
                "source": "metric_required",
            },
            {
                "field": "is_new",
                "operator": "=",
                "values": ["1"],
                "source": "user",
            },
        ],
        "output": {"shape": "aggregate"},
    }
    actual = {
        "metrics": ["execution_income"],
        "predicates": [
            {
                "field": "is_valid",
                "operator": "=",
                "values": ["1"],
                "source": "metric_required",
            },
        ],
        "output": {"shape": "aggregate", "top_n": None},
    }

    checks = {
        name: passed
        for name, passed, _detail in _evaluate_contract(expected, actual)
    }

    assert checks["contract:metrics"] is True
    assert checks["contract:predicates"] is False
    assert checks["contract:output"] is True
