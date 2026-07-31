import unittest

from app.cot_planning.intent_router import IntentRouter
from app.knowledge_indexer.retrieval_context import RetrievalContext, RetrievalHit


class FakeRouterClient:
    def __init__(self, response):
        self.response = response
        self.calls = 0

    def chat_json(self, **_kwargs):
        self.calls += 1
        return self.response


class IntentRouterTestCase(unittest.TestCase):
    def test_routes_field_question_to_schema_explain(self):
        context = RetrievalContext(
            query="核销人数应该用哪个字段",
            fields=[
                RetrievalHit(
                    document="字段：customer_id\n业务含义：核销人数",
                    metadata={"asset_type": "field", "field_name": "customer_id"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter().route("核销人数应该用哪个字段", context)

        self.assertEqual(result.intent, "schema_explain")
        self.assertIn("customer_id", result.evidence)

    def test_routes_caliber_difference_question_to_caliber_explain(self):
        context = RetrievalContext(
            query="核销收入和支付GMV有什么区别",
            fields=[
                RetrievalHit(
                    document="字段：exe_income\n业务含义：核销收入",
                    metadata={"asset_type": "field", "field_name": "exe_income"},
                    distance=0.1,
                    rerank_score=20.0,
                ),
                RetrievalHit(
                    document="字段：pay_gmv\n业务含义：支付GMV",
                    metadata={"asset_type": "field", "field_name": "pay_gmv"},
                    distance=0.1,
                    rerank_score=19.0,
                ),
            ],
        )

        result = IntentRouter().route("核销收入和支付GMV有什么区别", context)

        self.assertEqual(result.intent, "caliber_explain")
        self.assertIn("exe_income", result.evidence)
        self.assertIn("pay_gmv", result.evidence)

    def test_routes_how_to_view_penetration_to_caliber_explain(self):
        context = RetrievalContext(
            query="怎么看一个品项的大单品品项渗透率",
            fields=[
                RetrievalHit(
                    document="字段：standard_name\n业务含义：品项",
                    metadata={"asset_type": "field", "field_name": "standard_name"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter().route("怎么看一个品项的大单品品项渗透率？", context)

        self.assertEqual(result.intent, "caliber_explain")

    def test_routes_membership_question_to_schema_explain(self):
        context = RetrievalContext(
            query="怎么知道一个用户是不是连锁的L3以上会员",
            fields=[
                RetrievalHit(
                    document="字段：membership_level\n业务含义：会员等级",
                    metadata={"asset_type": "field", "field_name": "membership_level"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter().route("怎么知道一个用户是不是连锁的L3以上会员", context)

        self.assertEqual(result.intent, "schema_explain")

    def test_routes_unsupported_question_to_reject_workflow(self):
        context = RetrievalContext(query="天气对门店收入的影响")

        result = IntentRouter().route("天气对门店收入的影响", context)

        self.assertEqual(result.intent, "unsupported")
        self.assertGreaterEqual(result.confidence, 0.5)
        self.assertEqual(result.workflow, "reject")

    def test_routes_metric_query_to_nl2sql(self):
        context = RetrievalContext(
            query="最近30天门店核销收入TOP10",
            metrics=[
                RetrievalHit(
                    document="指标：核销收入",
                    metadata={"asset_type": "metric", "canonical": "execution_income"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
            examples=[
                RetrievalHit(
                    document="样例问题：最近30天各门店核销收入 TOP10",
                    metadata={"asset_type": "demo_query", "template_id": "store_income_top10_30d"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter().route("最近30天门店核销收入TOP10", context)

        self.assertEqual(result.intent, "nl2sql")
        self.assertEqual(result.query_shape, "ranking")
        self.assertFalse(result.is_ambiguous)

    def test_routes_diagnosis_to_capability_boundary(self):
        context = RetrievalContext(query="为什么昨天门店收入下降")

        result = IntentRouter().route("为什么昨天门店收入下降", context)

        self.assertEqual(result.intent, "diagnosis")
        self.assertEqual(result.workflow, "diagnosis_boundary")

    def test_ambiguous_route_does_not_generate_sql_when_llm_is_disabled(self):
        context = RetrievalContext(
            query="昨天核销收入和支付GMV有什么区别",
            metrics=[
                RetrievalHit(
                    document="指标：核销收入",
                    metadata={"asset_type": "metric", "canonical": "execution_income"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter().route("昨天核销收入和支付GMV有什么区别", context)

        self.assertEqual(result.intent, "caliber_explain")
        self.assertTrue(result.is_ambiguous)
        self.assertIn("nl2sql", result.candidates)
        self.assertFalse(result.llm_used)

    def test_llm_only_resolves_ambiguous_route_with_whitelisted_json(self):
        client = FakeRouterClient(
            {
                "intent": "caliber_explain",
                "query_shape": "",
                "confidence": "high",
                "reason": "用户在询问两个指标的口径区别",
            }
        )
        context = RetrievalContext(
            query="昨天核销收入和支付GMV有什么区别",
            metrics=[
                RetrievalHit(
                    document="指标：核销收入",
                    metadata={"asset_type": "metric", "canonical": "execution_income"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter(enabled=True, model="router-test", client=client).route(
            "昨天核销收入和支付GMV有什么区别", context
        )

        self.assertEqual(result.intent, "caliber_explain")
        self.assertFalse(result.is_ambiguous)
        self.assertTrue(result.llm_used)
        self.assertEqual(client.calls, 1)

    def test_llm_is_not_called_for_a_clear_deterministic_query(self):
        client = FakeRouterClient({})
        context = RetrievalContext(
            query="最近30天门店核销收入TOP10",
            metrics=[
                RetrievalHit(
                    document="指标：核销收入",
                    metadata={"asset_type": "metric", "canonical": "execution_income"},
                    distance=0.1,
                    rerank_score=20.0,
                )
            ],
        )

        result = IntentRouter(enabled=True, model="router-test", client=client).route(
            "最近30天门店核销收入TOP10", context
        )

        self.assertEqual(result.intent, "nl2sql")
        self.assertFalse(result.llm_used)
        self.assertEqual(client.calls, 0)


if __name__ == "__main__":
    unittest.main()
