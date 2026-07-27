from app.models.query import MetricPlan, QueryPlan, SemanticContract
from app.reflection.semantic_rebuilder import SemanticSqlRebuilder


def test_semantic_rebuild_generates_sql_from_contract_template():
    query_plan = QueryPlan(
        intent="nl2sql",
        business_domain="连锁经管",
        original_question="最近30天整体核销收入是多少？",
        template_id="payment_metric_summary_30d",
        metrics=[
            MetricPlan(
                canonical="payment_gmv",
                display_name="支付GMV",
                formula="SUM(pay_amount)",
            )
        ],
        semantic_contract=SemanticContract(
            intent="nl2sql",
            domain="连锁经管",
            metrics=["execution_income"],
            time_range="last_30d",
            template_id="execution_metric_summary_30d",
        ),
    )
    current_sql = (
        "SELECT SUM(pay_amount) AS 支付GMV "
        "FROM soyoung_dw.dm_opt_qy_order_info_all_d "
        "WHERE pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)"
    )

    result = SemanticSqlRebuilder().rebuild(
        query_plan=query_plan,
        current_sql=current_sql,
    )

    assert result.rebuilt is True
    assert result.template_id == "execution_metric_summary_30d"
    assert "dm_opt_qy_user_execution_record_all_d" in result.sql
    assert "exe_income" in result.sql
    assert "is_valid = 1" in result.sql
    assert "dm_opt_qy_order_info_all_d" not in result.sql
