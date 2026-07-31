"""Lightweight business semantic contract for Chain-AskData.

The contract is a deterministic guardrail layer, not a new agent.  It
normalizes high-risk business wording into metrics, dimensions, filters,
and template hints that the existing planner and SQL gate can consume.
"""

import re
from dataclasses import dataclass, field
from typing import Any

from app.knowledge_indexer.retrieval_context import RetrievalContext
from app.business.item_progress import (
    ITEM_INCOME_PROGRESS_METRIC,
    ITEM_INCOME_PROGRESS_TEMPLATE,
    is_item_income_progress_question,
)
from app.models.query import (
    DimensionRequirement,
    OutputRequirement,
    PredicateRequirement,
    SemanticContract,
    TimeRequirement,
)


AREA_NAMES = ("华北", "华东", "华南", "华中")
EXECUTION_SERVICE_POINT_TERMS = ("核销服务点", "核销点数", "消耗点数", "消耗服务点", "服务点数", "服务点", "点数")
UNVERIFIED_SERVICE_POINT_TERMS = ("待核销服务点", "未核销服务点", "剩余服务点", "待消耗点数", "未消耗点数", "还剩多少点", "剩余点数")
EXECUTION_ORDER_TERMS = ("核销订单数", "核销单量", "消耗订单数", "核销了多少单")
PAYMENT_ORDER_TERMS = ("支付订单数", "支付单量", "成交订单数", "下单数")
PAYMENT_VISIT_TERMS = ("支付人次", "支付用户人次", "支付日用户数")
UNVERIFIED_ORDER_TERMS = ("待核销订单数", "未核销订单数", "剩余订单数")


@dataclass
class SemanticState:
    """Normalized business meaning before it becomes SQL constraints.

    The class stays local to the existing contract module so the pipeline gets
    a real semantic layer without growing a new package too early.
    """

    domain: str = ""
    metrics: list[str] = field(default_factory=list)
    dimensions: list[str] = field(default_factory=list)
    filters: list[str] = field(default_factory=list)
    time_range: str = ""
    top_n: int | None = None
    grain: str = ""
    calculation: str = ""


class SemanticContractBuilder:
    """Build a small deterministic contract from the raw question."""

    def build(
        self,
        question: str,
        retrieval_context: RetrievalContext | None = None,
        *,
        delta: Any | None = None,
        previous_state: Any | None = None,
    ) -> SemanticContract:
        q = question.strip()

        if self._is_schema_explain(q):
            return SemanticContract(
                intent="schema_explain",
                domain="schema",
                dimensions=self._dimensions(q),
                required_fields=self._required_fields_for_schema_question(q),
                template_id=self._template_hint(q, []),
            )

        if self._is_caliber_explain(q):
            return SemanticContract(
                intent="caliber_explain",
                domain="caliber",
                metrics=self._metrics(q),
                required_fields=self._required_fields(q),
                template_id=self._template_hint(q, self._metrics(q)),
            )

        if self._is_unsupported_boundary(q):
            return SemanticContract(
                intent="unsupported",
                domain="unsupported_boundary",
                reject_reason="预测类问题超出当前版本支持范围",
            )

        if self._is_diagnosis_boundary(q):
            return SemanticContract(
                intent="diagnosis",
                domain="diagnosis_boundary",
                reject_reason="预测、原因诊断或问题归因类问题不应在当前版本强行生成 SQL",
            )

        state = self._parse_state(q, delta=delta, previous_state=previous_state)
        return self._state_to_contract(q, state)

    def _parse_state(
        self,
        question: str,
        *,
        delta: Any | None = None,
        previous_state: Any | None = None,
    ) -> SemanticState:
        metrics = self._metrics(question)
        dimensions = self._dimensions(question)
        top_n = self._top_n(question)
        time_range = self._time_range(question)

        if previous_state and top_n is None:
            top_n = getattr(previous_state, "top_n", None)

        if previous_state and self._is_metric_switch_to_payment(question, delta):
            metrics = self._payment_metrics_from_question(question)
            if not metrics:
                metrics = ["payment_gmv"]
            dimensions = self._dimensions_after_delta(question, previous_state, dimensions, delta)

        if previous_state and self._is_metric_switch_to_execution(question, delta):
            metrics = ["execution_income"]
            dimensions = self._dimensions_after_delta(question, previous_state, dimensions, delta)

        if previous_state and self._removes_store_dimension(question, delta):
            dimensions = [dim for dim in dimensions if dim != "sy_hospital_name"]
            top_n = None

        filters = self._filters(question, metrics)
        if previous_state and delta and self._has_state_delta(delta):
            metrics, dimensions, filters, top_n = self._apply_follow_up_delta(
                metrics=metrics,
                dimensions=dimensions,
                filters=filters,
                top_n=top_n,
                delta=delta,
                previous_state=previous_state,
            )
        state = SemanticState(
            domain=self._domain(metrics, filters),
            metrics=metrics,
            dimensions=dimensions,
            filters=filters,
            time_range=time_range,
            top_n=top_n,
            grain=self._grain(question, dimensions, top_n),
            calculation=self._calculation(question, metrics),
        )
        return state

    def _state_to_contract(self, question: str, state: SemanticState) -> SemanticContract:
        required_fields = self._required_fields_for_state(state)
        template_id = self._template_hint_from_state(question, state)

        return SemanticContract(
            intent="nl2sql",
            domain=state.domain,
            metrics=state.metrics,
            dimensions=state.dimensions,
            filters=state.filters,
            time_range=state.time_range,
            required_fields=required_fields,
            template_id=template_id,
            time_constraints=self._time_requirements(state),
            dimension_requirements=self._dimension_requirements(question, state),
            predicates=self._predicate_requirements(state),
            output=self._output_requirement(question, state),
            top_n=state.top_n,
            grain=state.grain,
            calculation=state.calculation,
        )

    def _time_requirements(self, state: SemanticState) -> list[TimeRequirement]:
        requirements = [
            TimeRequirement(
                field="dp",
                semantic_type="snapshot_partition",
                operator="=",
                end_expr="DATE_SUB(CURRENT_DATE(), 1)",
            )
        ]

        if state.calculation == "conversion_rate":
            requirements.extend([
                TimeRequirement(
                    field="pay_date",
                    semantic_type="business_date",
                    operator="between",
                    start_expr="DATE_SUB(CURRENT_DATE(), 59)",
                    end_expr="DATE_SUB(CURRENT_DATE(), 30)",
                ),
                TimeRequirement(
                    field="executed_date",
                    semantic_type="business_date",
                    operator="between",
                    start_expr="DATE_SUB(CURRENT_DATE(), 59)",
                    end_expr="DATE_SUB(CURRENT_DATE(), 1)",
                ),
            ])
            return requirements

        business_fields: list[str] = []
        if any(metric.startswith("payment_") for metric in state.metrics):
            business_fields.append("pay_date")
        if any(
            metric.startswith("execution_")
            or metric.startswith("upgrade_")
            or metric in {
                ITEM_INCOME_PROGRESS_METRIC,
                "zero_income_order_count",
                "standard_item_penetration",
                "income_per_service_point",
                "service_points_per_user",
            }
            for metric in state.metrics
        ):
            business_fields.append("executed_date")

        if not business_fields or state.time_range == "as_of_yesterday":
            return requirements

        operator, start_expr, end_expr = self._time_expressions(state.time_range)
        for field_name in dict.fromkeys(business_fields):
            requirements.append(
                TimeRequirement(
                    field=field_name,
                    semantic_type="business_date",
                    operator=operator,
                    start_expr=start_expr,
                    end_expr=end_expr,
                )
            )
        return requirements

    @staticmethod
    def _time_expressions(time_range: str) -> tuple[str, str, str]:
        yesterday = "DATE_SUB(CURRENT_DATE(), 1)"
        if time_range == "yesterday":
            return "=", "", yesterday
        if time_range == "this_week":
            return (
                "between",
                "DATE_SUB(CURRENT_DATE(), WEEKDAY(CAST(CURRENT_DATE() AS DATETIME)))",
                yesterday,
            )
        if time_range == "this_month_mtd":
            return "between", "DATETRUNC(CURRENT_DATE(), 'MONTH')", yesterday
        match = re.fullmatch(r"last_(\d+)d", time_range)
        days = int(match.group(1)) if match else 30
        return "between", f"DATE_SUB(CURRENT_DATE(), {days})", yesterday

    def _dimension_requirements(
        self,
        question: str,
        state: SemanticState,
    ) -> list[DimensionRequirement]:
        requirements: list[DimensionRequirement] = []
        filter_fields = {
            predicate.field for predicate in self._predicate_requirements(state)
            if predicate.source == "user"
        }
        for dimension in state.dimensions:
            role = "filter" if dimension in filter_fields else "breakdown"
            shapes = ["grouped_rows"]
            if dimension == "is_new" and role == "breakdown":
                shapes.append("pivot_columns")
            values = self._dimension_values(dimension, state.filters)
            if dimension == "cx_first_channel" and role == "breakdown" and not values:
                values = [
                    channel for channel in ("私域", "公域", "老带新")
                    if channel in question
                ]
            if dimension == "is_new" and role == "breakdown" and not values:
                values = ["1", "0"]
            requirements.append(
                DimensionRequirement(
                    field=dimension,
                    role=role,
                    values=values,
                    allowed_output_shapes=shapes,
                )
            )
        return requirements

    @staticmethod
    def _dimension_values(dimension: str, filters: list[str]) -> list[str]:
        for filter_text in filters:
            if dimension not in filter_text:
                continue
            quoted = re.findall(r"'([^']+)'", filter_text)
            if quoted:
                return quoted
            match = re.search(r"(?:=|>)\s*([0-9]+)", filter_text)
            if match:
                return [match.group(1)]
        return []

    def _predicate_requirements(self, state: SemanticState) -> list[PredicateRequirement]:
        requirements: list[PredicateRequirement] = []
        metric_required_fields = {"is_valid", "is_paydate_cash", "left_num"}
        for filter_text in state.filters:
            match = re.match(
                r"^\s*([A-Za-z_][\w]*)\s*(>=|<=|=|>|<|LIKE|REGEXP|IN)\s*(.+?)\s*$",
                filter_text,
                flags=re.IGNORECASE,
            )
            if not match:
                continue
            field_name, operator, raw_value = match.groups()
            values = re.findall(r"'([^']*)'", raw_value)
            if not values:
                values = [raw_value.strip().strip("()")]
            source = "metric_required" if field_name in metric_required_fields else "user"
            requirements.append(
                PredicateRequirement(
                    field=field_name,
                    operator=operator.upper(),
                    values=values,
                    source=source,
                    raw_expression=filter_text,
                )
            )
        return requirements

    @staticmethod
    def _output_requirement(question: str, state: SemanticState) -> OutputRequirement:
        is_ranking = (
            state.top_n is not None
            or bool(re.search(r"(?i)top\s*\d+", question))
            or any(term in question for term in ("排行", "排名", "从高到低"))
        )
        if is_ranking:
            return OutputRequirement(
                shape="ranking",
                top_n=state.top_n or 10,
                order_by_metric=state.metrics[0] if state.metrics else "",
                order_direction="DESC",
            )
        if any(term in question for term in ("趋势", "每天", "每日", "按天", "逐日")):
            return OutputRequirement(shape="trend")
        if state.calculation == "compare":
            return OutputRequirement(shape="comparison")
        filter_fields = {
            match.group(1)
            for filter_text in state.filters
            if (match := re.match(r"^\s*([A-Za-z_][\w]*)", filter_text))
        }
        breakdown_dimensions = [
            dimension for dimension in state.dimensions
            if dimension not in filter_fields
        ]
        if breakdown_dimensions:
            return OutputRequirement(shape="breakdown")
        return OutputRequirement(shape="aggregate")

    def _is_diagnosis_boundary(self, question: str) -> bool:
        reject_terms = (
            "为什么",
            "原因",
            "下降",
            "上涨",
            "有问题",
            "诊断",
        )
        diagnostic_phrase = "分析哪个" in question or "帮我分析" in question
        return any(term in question for term in reject_terms) or diagnostic_phrase

    @staticmethod
    def _is_unsupported_boundary(question: str) -> bool:
        return any(term in question for term in ("预测", "预估", "下个月"))

    def _is_schema_explain(self, question: str) -> bool:
        if any(term in question for term in ("会员", "membership_level", "L3", "l3")) and any(
            term in question for term in ("怎么知道", "是不是", "哪里取", "字段")
        ):
            return True
        return any(
            term in question
            for term in ("哪个字段", "哪些字段", "用什么字段", "用哪个字段", "应该用哪个字段")
        )

    def _is_caliber_explain(self, question: str) -> bool:
        if "standard_name" in question and "product_name" in question:
            return True
        if any(term in question for term in ("口径", "区别", "差别", "分母", "分子", "定义")):
            return True
        explain_style = any(term in question for term in ("怎么看", "怎么算", "怎么计算", "如何看", "如何算", "如何计算", "应该优先使用"))
        metric_style = any(term in question for term in ("渗透率", "客单价", "占比", "核销", "支付", "GMV", "品项"))
        return explain_style and metric_style

    def _metrics(self, question: str) -> list[str]:
        metrics: list[str] = []

        def add(metric: str) -> None:
            if metric not in metrics:
                metrics.append(metric)

        payment_context = self._payment_context(question)
        execution_context = self._execution_context(question)

        if is_item_income_progress_question(question):
            add(ITEM_INCOME_PROGRESS_METRIC)

        unverified_context = self._unverified_context(question)
        if unverified_context:
            if self._has_unverified_service_point_metric(question):
                add("unverified_service_point_count")
            elif any(term in question for term in UNVERIFIED_ORDER_TERMS):
                add("unverified_order_count")
            elif any(term in question for term in ("金额", "GMV", "收入", "钱", "余额")) or not metrics:
                add("unverified_amount")

        if "0元单" in question or "0 元单" in question or "0元核销" in question or "0 元核销" in question:
            add("zero_income_order_count")
            if "客" in question or "人数" in question:
                add("execution_user_count")

        if "渗透率" in question:
            add("standard_item_penetration")

        if "升单" in question:
            if any(term in question for term in ("订单数", "订单量", "单量", "多少单")):
                add("upgrade_order_count")
            elif any(term in question for term in ("人数", "用户数", "多少人")):
                add("upgrade_user_count")
            elif "人次" in question:
                add("upgrade_visit_count")
            elif any(term in question for term in ("收入", "金额", "GMV")):
                add("upgrade_execution_income")
            else:
                add("upgrade_execution_income")

        if any(term in question for term in ("品项毛利额", "毛利额")):
            add("item_gross_margin_amount")
        if "品项总成本" in question or "总成本" in question:
            add("item_total_cost")
        if "医护手工费" in question or "手工费" in question:
            add("item_manual_fee")
        if "高值耗材成本" in question or "耗材成本" in question:
            add("item_ware_cost")

        if payment_context:
            upper_question = question.upper()
            if any(
                term in question
                for term in (
                    "支付收入", "支付金额", "支付额",
                    "收款金额", "收款", "流水", "付了多少", "付款金额",
                    "按支付日",
                )
            ) or "支付GMV" in upper_question or "支付 GMV" in upper_question:
                add("payment_gmv")
            if any(term in question for term in PAYMENT_VISIT_TERMS):
                add("payment_visit_count")
            if any(term in question for term in ("支付人数", "多少人付", "付的", "人付")):
                add("payment_user_count")
            if any(term in question for term in PAYMENT_ORDER_TERMS):
                add("payment_order_count")
            if any(term in question for term in ("客单价", "人均")):
                add("payment_aov_by_user_day")

        if execution_context:
            if any(term in question for term in EXECUTION_SERVICE_POINT_TERMS) and not unverified_context:
                add("execution_service_point_count")
            if any(term in question for term in EXECUTION_ORDER_TERMS):
                add("execution_order_count")
            if any(term in question for term in ("单服务点收入", "点均收入", "每个服务点收入", "服务点收入")):
                add("income_per_service_point")
            if any(term in question for term in ("人均核销服务点", "人均服务点", "人均消耗点数", "人均点数")):
                add("service_points_per_user")
            if any(term in question for term in ("核销收入", "核销了多少钱", "核销金额", "消耗金额", "业绩", "成交后收入", "按核销日")):
                add("execution_income")
            if "收入" in question and not payment_context:
                add("execution_income")
            if "核销GMV" in question.upper():
                add("execution_gmv")
            if "人次" in question or "人次占比" in question:
                add("execution_visit_count")
            if any(term in question for term in ("核销人数", "核销人头", "涉及多少客人", "多少客人")):
                add("execution_user_count")
            if "客单价" in question and not payment_context:
                add("execution_aov_by_visit")

        return metrics

    def _dimensions(self, question: str) -> list[str]:
        dimensions: list[str] = []

        def add(dimension: str) -> None:
            if dimension not in dimensions:
                dimensions.append(dimension)

        if any(term in question for term in ("门店", "机构", "医院", "各店", "店铺")):
            add("sy_hospital_name")
        if "城市" in question:
            add("city_name")
        if self._requests_area_breakdown(question):
            add("area_name")
        if any(term in question for term in ("渠道", "私域", "公域", "老带新")):
            add("cx_first_channel")
        if any(term in question for term in ("新老客", "新客和老客", "新客老客")):
            add("is_new")
        if any(term in question for term in ("品项", "项目")):
            add("standard_name")
        if any(term in question for term in ("大单品", "常规品", "大师团", "品类", "各品类")):
            add("revenue_category")
        return dimensions

    def _filters(self, question: str, metrics: list[str]) -> list[str]:
        filters: list[str] = []

        def add(filter_text: str) -> None:
            if filter_text not in filters:
                filters.append(filter_text)

        if any(
            metric.startswith("execution_")
            or metric.startswith("upgrade_")
            or metric in {
                "zero_income_order_count",
                "standard_item_penetration",
                "income_per_service_point",
                "service_points_per_user",
            }
            for metric in metrics
        ):
            add("is_valid = 1")
        if any(metric.startswith("payment_") for metric in metrics):
            add("is_paydate_cash = 0")
        if any(metric.startswith("upgrade_") for metric in metrics):
            add("is_up = 1")
        is_new_breakdown = any(
            term in question for term in ("新老客", "新客和老客", "新客老客")
        )
        if "新客" in question and not is_new_breakdown:
            add("is_pay_new = 1" if any(metric.startswith("payment_") for metric in metrics) else "is_new = 1")
        if self._unverified_context(question):
            add("left_num > 0")
        revenue_categories = [
            category for category in ("大单品", "常规品", "大师团")
            if category in question
        ]
        if len(revenue_categories) > 1:
            values = ",".join(f"'{category}'" for category in revenue_categories)
            add(f"revenue_category IN ({values})")
        elif revenue_categories:
            add(f"revenue_category = '{revenue_categories[0]}'")
        if "私域" in question and not all(term in question for term in ("私域", "公域", "老带新")):
            add("cx_first_channel = '私域'")
        if "公域" in question and not all(term in question for term in ("私域", "公域", "老带新")):
            add("cx_first_channel = '公域'")
        if "老带新" in question and not all(term in question for term in ("私域", "公域", "老带新")):
            add("cx_first_channel = '老带新'")
        city = self._named_city(question)
        if city:
            add(f"city_name LIKE '%{city}%'")
        area = self._named_area(question)
        if area:
            add(f"area_name LIKE '%{area}%'")
        store = self._named_store(question)
        if store:
            add(f"sy_hospital_name LIKE '%{store}%'")
        item = self._named_item(question)
        if item:
            add(f"standard_name REGEXP '{item}'")
        if "0元单" in question or "0 元单" in question or "0元核销" in question or "0 元核销" in question:
            add("exe_income = 0")
        return filters

    def _required_fields_for_state(self, state: SemanticState) -> list[str]:
        fields: list[str] = []

        def add(field: str) -> None:
            if field and field not in fields:
                fields.append(field)

        for metric in state.metrics:
            for field_name in _FIELDS_BY_METRIC.get(metric, []):
                add(field_name)
        for dimension in state.dimensions:
            add(dimension)
        for filter_text in state.filters:
            for field_name in (
                "left_num", "is_paydate_cash", "revenue_category", "is_pay_new",
                "is_new", "exe_income", "city_name", "area_name", "standard_name",
                "sy_hospital_name", "cx_first_channel", "pay_gmv", "pay_date",
                "exe_cnt", "main_order_id", "uid", "customer_id", "verify_date_id",
                "left_gmv", "is_up", "ware_manual_cost", "gross_margin_amt",
                "manual_fee", "ware_cost",
            ):
                if field_name in filter_text:
                    add(field_name)
        return fields

    def _required_fields(self, question: str) -> list[str]:
        fields: list[str] = []

        def add(field: str) -> None:
            if field not in fields:
                fields.append(field)

        for metric in self._metrics(question):
            for field in _FIELDS_BY_METRIC.get(metric, []):
                add(field)
        for dimension in self._dimensions(question):
            add(dimension)
        for filter_text in self._filters(question, self._metrics(question)):
            for field in (
                "left_num", "is_paydate_cash", "revenue_category", "is_pay_new",
                "is_new", "exe_income", "city_name", "area_name", "standard_name",
                "sy_hospital_name", "is_up", "ware_manual_cost", "gross_margin_amt",
                "manual_fee", "ware_cost",
            ):
                if field in filter_text:
                    add(field)
        return fields

    def _required_fields_for_schema_question(self, question: str) -> list[str]:
        if any(term in question for term in ("会员", "membership_level", "L3", "l3")):
            return ["membership_level", "crm_customer_id", "user_id"]
        if "门店" in question or "机构" in question:
            return ["sy_hospital_name"]
        if "核销人数" in question:
            return ["customer_id"]
        return []

    def _time_range(self, question: str) -> str:
        if "截至昨天" in question:
            return "as_of_yesterday"
        if "本月" in question or "这个月" in question or "当月" in question:
            return "this_month_mtd"
        if "本周" in question or "这周" in question:
            return "this_week"
        if "昨天" in question:
            return "yesterday"
        if "7" in question:
            return "last_7d"
        if "90" in question:
            return "last_90d"
        if "60" in question:
            return "last_60d"
        return "last_30d"

    def _top_n(self, question: str) -> int | None:
        match = re.search(r"(?i)top\s*(\d+)", question)
        if match:
            return int(match.group(1))
        match = re.search(r"前\s*(\d+)", question)
        if match:
            return int(match.group(1))
        for phrase, value in (("前十", 10), ("前五", 5), ("前三", 3)):
            if phrase in question:
                return value
        return None

    def _grain(self, question: str, dimensions: list[str], top_n: int | None) -> str:
        if "整体" in question or not dimensions:
            return "overall"
        if "sy_hospital_name" in dimensions:
            return "by_store_topn" if top_n else "by_store"
        if "area_name" in dimensions:
            return "by_area_topn" if top_n else "by_area"
        if "standard_name" in dimensions:
            return "by_item_topn" if top_n else "by_item"
        if "cx_first_channel" in dimensions:
            return "by_channel"
        if "is_new" in dimensions:
            return "by_customer_type"
        if "revenue_category" in dimensions:
            return "by_revenue_category"
        return "by_dimension"

    def _calculation(self, question: str, metrics: list[str]) -> str:
        if ITEM_INCOME_PROGRESS_METRIC in metrics or "进度达成率" in question:
            return "progress_rate"
        if "支付后" in question and "核销率" in question:
            return "conversion_rate"
        if "渗透率" in question:
            return "penetration"
        if "占比" in question:
            return "ratio"
        if any(term in question for term in ("对比", "分别", "各")):
            return "compare"
        return "aggregate"

    def _template_hint(self, question: str, metrics: list[str]) -> str:
        if ITEM_INCOME_PROGRESS_METRIC in metrics:
            return ITEM_INCOME_PROGRESS_TEMPLATE
        if "支付后" in question and "核销率" in question:
            return "pay_to_verify_rate_30d"
        if any(term in question for term in ("本周", "这周")) and "私域" in question and "新客" in question:
            return "private_new_customer_income_this_week"
        if any(metric.startswith("unverified_") for metric in metrics):
            return "unverified_amount_store_top10"
        if "payment_gmv" in metrics and "execution_income" in metrics:
            return "pay_to_verify_rate_30d"
        if "payment_gmv" in metrics and any(term in question for term in ("门店", "机构", "医院")) and any(term in question for term in ("TOP", "前", "排行")):
            return "payment_gmv_store_topn_30d"
        if any(metric.startswith("payment_") for metric in metrics):
            return "new_customer_payment_30d"
        if "standard_item_penetration" in metrics:
            return "standard_item_penetration_90d"
        if "zero_income_order_count" in metrics:
            return "zero_income_orders_30d"
        if "升单" in question:
            return "upgrade_execution_30d"
        if any(term in question for term in ("大单品", "常规品", "大师团", "品类", "各品类")):
            return "revenue_category_execution_30d"
        if "收入占比" in question and any(term in question for term in ("品项", "项目")):
            return "standard_item_income_share_top20_30d"
        if any(term in question for term in ("品项", "项目")) and any(term in question for term in ("TOP", "前", "排行", "最高")):
            return "standard_item_income_top20_30d"
        if any(term in question for term in ("门店", "机构", "医院")) and any(term in question for term in ("TOP", "前", "排行")):
            return "store_income_top10_30d"
        if "新客" in question and "老客" in question:
            return "new_old_customer_execution_30d"
        if any(term in question for term in ("私域", "公域", "老带新")):
            return "channel_execution_30d"
        if "整体" in question and "execution_income" in metrics:
            return "execution_income_summary_30d"
        return ""

    def _template_hint_from_state(self, question: str, state: SemanticState) -> str:
        metrics = state.metrics
        if ITEM_INCOME_PROGRESS_METRIC in metrics:
            return ITEM_INCOME_PROGRESS_TEMPLATE
        if state.calculation == "conversion_rate":
            return "pay_to_verify_rate_30d"
        # Time and hard filters describe a narrower intent than a generic
        # dimension/metric route, so resolve them before the fallback rules.
        if (
            state.time_range == "this_week"
            and "is_new = 1" in state.filters
            and "cx_first_channel = '私域'" in state.filters
            and "execution_income" in metrics
        ):
            return "private_new_customer_income_this_week"
        if (
            state.time_range == "yesterday"
            and state.domain == "execution"
            and state.grain == "overall"
        ):
            return "execution_summary_yesterday"
        if any(metric.startswith("item_") for metric in metrics):
            return "item_gross_margin_summary"
        if any(metric.startswith("unverified_") for metric in metrics):
            if set(metrics) == {"unverified_amount"} and "sy_hospital_name" in state.dimensions and (
                state.top_n or self._is_ranking_request(question)
            ):
                return "unverified_amount_store_top10"
            return "unverified_inventory_summary"
        if "payment_gmv" in metrics and "execution_income" in metrics:
            return "pay_to_verify_rate_30d"
        if state.domain == "payment":
            if any(metric in metrics for metric in ("payment_order_count", "payment_user_count", "payment_visit_count", "payment_aov_by_user_day")) and not (
                ("is_pay_new = 1" in state.filters or "新客" in question)
                and "payment_order_count" not in metrics
            ):
                return "payment_metric_summary_30d"
            if "area_name" in state.dimensions:
                return "area_payment_30d"
            if "sy_hospital_name" in state.dimensions and state.top_n:
                return "payment_gmv_store_topn_30d"
            if state.dimensions:
                return "payment_metric_summary_30d"
            if ("is_pay_new = 1" in state.filters or "新客" in question) and "payment_order_count" not in metrics:
                return "new_customer_payment_30d"
            return "payment_gmv_summary_30d"
        if "standard_item_penetration" in metrics:
            return "standard_item_penetration_90d"
        if "zero_income_order_count" in metrics:
            return "zero_income_orders_30d"
        if "升单" in question:
            return "upgrade_execution_30d"
        if any(
            metric in metrics
            for metric in (
                "execution_gmv",
                "execution_service_point_count",
                "execution_order_count",
                "income_per_service_point",
                "service_points_per_user",
            )
        ):
            return "execution_metric_summary_30d"
        if "revenue_category" in state.dimensions:
            return "revenue_category_execution_30d"
        if "area_name" in state.dimensions:
            return "area_execution_30d"
        if state.calculation == "ratio" and "standard_name" in state.dimensions:
            return "standard_item_income_share_top20_30d"
        if "standard_name" in state.dimensions and state.top_n:
            return "standard_item_income_top20_30d"
        if "sy_hospital_name" in state.dimensions and (
            state.top_n or self._is_ranking_request(question)
        ):
            return "store_income_top10_30d"
        if "area_name" in state.dimensions:
            return "area_execution_30d"
        if "is_new" in state.dimensions:
            return "new_old_customer_execution_30d"
        if "cx_first_channel" in state.dimensions:
            return "channel_execution_30d"
        if state.dimensions and "execution_income" in metrics:
            return "execution_metric_summary_30d"
        if any(
            metric in metrics
            for metric in (
                "execution_gmv",
                "execution_service_point_count",
                "execution_order_count",
                "income_per_service_point",
                "service_points_per_user",
                "execution_user_count",
                "execution_visit_count",
                "execution_aov_by_visit",
            )
        ):
            return "execution_metric_summary_30d"
        if state.grain == "overall" and "execution_income" in metrics:
            return "execution_income_summary_30d"
        return self._template_hint(question, metrics)

    def _is_metric_switch_to_payment(self, question: str, delta: Any | None = None) -> bool:
        if "支付后" in question and "核销率" in question:
            return False
        if delta and "domain_switch_to_payment" in getattr(delta, "operations", []):
            return True
        if not self._has_payment_alias(question):
            return False
        return any(term in question for term in ("换成", "改成", "改看", "那", "呢", "本周", "本月", "昨天"))

    def _is_metric_switch_to_execution(self, question: str, delta: Any | None = None) -> bool:
        if delta and "domain_switch_to_execution" in getattr(delta, "operations", []):
            return True
        if not any(term in question for term in ("核销收入", "核销金额", "核销GMV")):
            return False
        return any(term in question for term in ("换成", "改成", "改看", "那", "呢"))

    def _payment_metrics_from_question(self, question: str) -> list[str]:
        metrics: list[str] = ["payment_gmv"]
        if any(term in question for term in ("支付人数", "多少人付", "人付")):
            metrics.append("payment_user_count")
        if any(term in question for term in ("客单价", "人均")):
            metrics.append("payment_aov_by_user_day")
        return metrics

    def _dimensions_after_delta(
        self,
        question: str,
        previous_state: Any,
        dimensions: list[str],
        delta: Any | None,
    ) -> list[str]:
        if self._removes_store_dimension(question, delta):
            return [dim for dim in dimensions if dim != "sy_hospital_name"]
        if dimensions:
            return dimensions
        previous_dimensions = list(getattr(previous_state, "dimensions", []) or [])
        return previous_dimensions

    def _removes_store_dimension(self, question: str, delta: Any | None = None) -> bool:
        if delta and "sy_hospital_name" in getattr(delta, "remove_dimensions", []):
            return True
        return "整体" in question and any(
            term in question
            for term in ("不要门店", "不用门店", "不看门店", "去掉门店", "不按门店")
        )

    def _has_state_delta(self, delta: Any) -> bool:
        return bool(
            getattr(delta, "remove_filters", [])
            or getattr(delta, "remove_dimensions", [])
            or getattr(delta, "add_dimensions", [])
            or getattr(delta, "output_grain", "")
        )

    def _apply_follow_up_delta(
        self,
        *,
        metrics: list[str],
        dimensions: list[str],
        filters: list[str],
        top_n: int | None,
        delta: Any,
        previous_state: Any,
    ) -> tuple[list[str], list[str], list[str], int | None]:
        remove_fields = set(getattr(delta, "remove_filters", []) or [])
        remove_fields.update(getattr(delta, "remove_dimensions", []) or [])
        add_dimensions = list(getattr(delta, "add_dimensions", []) or [])

        if not metrics:
            metrics = list(getattr(previous_state, "metrics", []) or [])

        previous_filters = list(getattr(previous_state, "filters", []) or [])
        filters = self._merge_unique(
            self._remove_filters_by_fields(filters, remove_fields),
            self._remove_filters_by_fields(previous_filters, remove_fields),
        )

        if not dimensions:
            dimensions = list(getattr(previous_state, "dimensions", []) or [])
        dimensions = [dim for dim in dimensions if dim not in remove_fields]
        for dimension in add_dimensions:
            if dimension not in dimensions:
                dimensions.append(dimension)

        if getattr(delta, "output_grain", "") == "overall":
            dimensions = []
            top_n = None

        return metrics, dimensions, filters, top_n

    def _remove_filters_by_fields(self, filters: list[str], fields: set[str]) -> list[str]:
        if not fields:
            return list(filters)
        return [
            filter_text for filter_text in filters
            if not any(field in filter_text for field in fields)
        ]

    def _merge_unique(self, primary: list[str], secondary: list[str]) -> list[str]:
        result = list(primary)
        for item in secondary:
            if item not in result:
                result.append(item)
        return result

    def _domain(self, metrics: list[str], filters: list[str]) -> str:
        has_payment = any(metric.startswith("payment_") for metric in metrics)
        has_execution = any(metric.startswith("execution_") for metric in metrics)
        if any(metric.startswith("unverified_") for metric in metrics):
            return "unverified_inventory"
        if any(metric.startswith("upgrade_") for metric in metrics):
            return "upgrade"
        if any(metric.startswith("item_") for metric in metrics):
            return "item_gross_margin"
        if has_payment and has_execution:
            return "payment_execution_mixed"
        if has_payment:
            return "payment"
        if has_execution:
            return "execution"
        return "chain_business"

    def _payment_context(self, question: str) -> bool:
        return self._has_payment_alias(question) or any(term in question for term in ("付了", "付的", "人均", "按支付日", *PAYMENT_ORDER_TERMS, *PAYMENT_VISIT_TERMS))

    def _has_payment_alias(self, question: str) -> bool:
        return any(
            term in question
            for term in (
                "支付", "付款", "收款", "流水", "支付GMV", "支付 GMV",
                "支付收入", "支付金额", "支付额", "收款金额",
            )
        )

    def _execution_context(self, question: str) -> bool:
        if self._unverified_context(question):
            return False
        return any(
            term in question
            for term in ("核销", "消耗", "业绩", "成交后", "按核销日", "收入", "0元单", "升单", "服务点", "点数")
        )

    def _unverified_context(self, question: str) -> bool:
        return any(term in question for term in ("待核销", "没核销", "未核销", "待消耗", "未消耗", "剩余"))

    def _has_unverified_service_point_metric(self, question: str) -> bool:
        return any(term in question for term in UNVERIFIED_SERVICE_POINT_TERMS) or (
            self._unverified_context(question)
            and any(term in question for term in ("服务点", "点数", "多少点"))
        )

    def _named_city(self, question: str) -> str:
        for city in (
            "北京", "上海", "广州", "深圳", "武汉", "杭州", "成都", "重庆",
            "天津", "南京", "苏州", "西安", "郑州", "长沙", "青岛", "宁波",
            "合肥", "佛山", "东莞",
        ):
            if city in question:
                return city
        return ""

    def _named_area(self, question: str) -> str:
        for area in AREA_NAMES:
            if area in question:
                return area
        return ""

    def _requests_area_breakdown(self, question: str) -> bool:
        if self._named_area(question):
            return False
        return any(
            term in question
            for term in (
                "各大区", "各地区", "各区域", "各战区",
                "按大区", "按地区", "按区域", "按战区",
                "分大区", "分地区", "分区域", "分战区",
                "大区对比", "地区对比", "区域对比", "战区对比",
            )
        )

    def _named_item(self, question: str) -> str:
        upper_question = question.upper()
        for item in ("奇迹胶原", "奇迹童颜", "BBL HERO", "新一代热玛吉", "热玛吉"):
            if item.upper() in upper_question:
                return item
        return ""

    def _named_store(self, question: str) -> str:
        if any(term in question for term in ("各门店", "各店", "门店排行")):
            return ""
        if "保利" in question:
            return "保利"
        if "门店" in question and self._is_ranking_request(question):
            return ""
        cleaned = question
        for city in (
            "北京", "上海", "广州", "深圳", "武汉", "杭州", "成都", "重庆",
            "天津", "南京", "苏州", "西安", "郑州", "长沙", "青岛", "宁波",
            "合肥", "佛山", "东莞",
        ):
            cleaned = cleaned.replace(city, "")
        cleaned = re.sub(r"(想看|看一下|看下|只看|单看|那|那个|如果是|换成|改成|呢|的)", "", cleaned)
        match = re.search(r"([\u4e00-\u9fa5A-Za-z0-9 ]{2,20})店", cleaned)
        if not match:
            return ""
        store = match.group(1).strip()
        return store if store and store not in {"门", "门店"} else ""

    def _is_ranking_request(self, question: str) -> bool:
        return bool(
            re.search(r"(?i)top\s*\d+", question)
            or re.search(r"前\s*\d+", question)
            or any(term in question for term in ("排行", "排名", "从高到低", "前十", "前五", "前3", "前5", "前10"))
        )


_FIELDS_BY_METRIC = {
    "item_execution_income_time_progress_rate": [
        "exe_income", "executed_date", "standard_name", "dp", "is_valid",
        "target_absolute_value", "month", "first_level_hierarchy",
        "second_level_hierarchy", "third_level_hierarchy",
        "fourth_level_hierarchy", "target_type",
    ],
    "miracle_collagen_execution_income_time_progress_rate": [
        "exe_income", "executed_date", "standard_name", "dp", "is_valid",
        "target_absolute_value", "month", "first_level_hierarchy",
        "second_level_hierarchy", "third_level_hierarchy",
        "fourth_level_hierarchy", "target_type",
    ],
    "execution_income": ["exe_income", "executed_date", "dp", "is_valid"],
    "execution_gmv": ["exe_amount", "executed_date", "dp", "is_valid"],
    "execution_service_point_count": ["exe_cnt", "executed_date", "dp", "is_valid"],
    "execution_order_count": ["main_order_id", "executed_date", "dp", "is_valid"],
    "execution_visit_count": ["verify_date_id", "executed_date", "dp", "is_valid"],
    "execution_user_count": ["customer_id", "executed_date", "dp", "is_valid"],
    "execution_aov_by_visit": ["exe_income", "verify_date_id", "executed_date", "dp", "is_valid"],
    "income_per_service_point": ["exe_income", "exe_cnt", "executed_date", "dp", "is_valid"],
    "service_points_per_user": ["exe_cnt", "customer_id", "executed_date", "dp", "is_valid"],
    "payment_gmv": ["pay_gmv", "pay_date", "dp", "is_paydate_cash"],
    "payment_order_count": ["main_order_id", "pay_date", "dp", "is_paydate_cash"],
    "payment_user_count": ["uid", "pay_date", "dp", "is_paydate_cash"],
    "payment_visit_count": ["uid", "pay_date", "dp", "is_paydate_cash"],
    "payment_aov_by_user_day": ["pay_gmv", "uid", "pay_date", "dp", "is_paydate_cash"],
    "upgrade_execution_income": ["exe_income", "is_up", "executed_date", "dp", "is_valid"],
    "upgrade_order_count": ["main_order_id", "is_up", "executed_date", "dp", "is_valid"],
    "upgrade_user_count": ["customer_id", "is_up", "executed_date", "dp", "is_valid"],
    "upgrade_visit_count": ["verify_date_id", "is_up", "executed_date", "dp", "is_valid"],
    "item_gross_margin_amount": ["gross_margin_amt", "standard_name", "dp"],
    "item_total_cost": ["ware_manual_cost", "standard_name", "dp"],
    "item_manual_fee": ["manual_fee", "standard_name", "dp"],
    "item_ware_cost": ["ware_cost", "standard_name", "dp"],
    "zero_income_order_count": ["main_order_id", "exe_income", "customer_id", "executed_date", "dp", "is_valid"],
    "standard_item_penetration": ["standard_name", "customer_id", "executed_date", "dp", "is_valid"],
    "unverified_amount": ["left_gmv", "left_num", "dp"],
    "unverified_service_point_count": ["left_num", "dp"],
    "unverified_order_count": ["main_order_id", "left_num", "dp"],
}
