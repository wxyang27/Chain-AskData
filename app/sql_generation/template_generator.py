import re

from app.business.item_progress import (
    ITEM_INCOME_PROGRESS_TEMPLATE,
    extract_item_name,
    is_item_income_progress_question,
    item_income_progress_sql,
)
from app.models.query import QueryPlan


EXECUTION_METRIC_EXPRESSIONS = {
    "execution_income": ("SUM(a.exe_income)", "核销收入"),
    "execution_gmv": ("SUM(a.exe_amount)", "核销GMV"),
    "execution_service_point_count": ("SUM(a.exe_cnt)", "核销服务点数"),
    "execution_order_count": ("COUNT(DISTINCT a.main_order_id)", "核销订单数"),
    "execution_user_count": ("COUNT(DISTINCT a.customer_id)", "核销人数"),
    "execution_visit_count": ("COUNT(DISTINCT a.verify_date_id)", "核销人次"),
    "execution_aov_by_visit": (
        "SUM(a.exe_income) / NULLIF(COUNT(DISTINCT a.verify_date_id),0)",
        "核销客单价",
    ),
    "income_per_service_point": (
        "SUM(a.exe_income) / NULLIF(SUM(a.exe_cnt),0)",
        "单服务点收入",
    ),
    "service_points_per_user": (
        "SUM(a.exe_cnt) / NULLIF(COUNT(DISTINCT a.customer_id),0)",
        "人均核销服务点",
    ),
}

PAYMENT_METRIC_EXPRESSIONS = {
    "payment_gmv": ("SUM(a.pay_gmv)", "支付GMV"),
    "payment_order_count": ("COUNT(DISTINCT a.main_order_id)", "支付订单数"),
    "payment_user_count": ("COUNT(DISTINCT a.uid)", "支付人数"),
    "payment_visit_count": (
        "COUNT(DISTINCT CONCAT(CAST(a.uid AS STRING), '_', CAST(a.pay_date AS STRING)))",
        "支付人次",
    ),
    "payment_aov_by_user_day": (
        "SUM(a.pay_gmv) / NULLIF(COUNT(DISTINCT CONCAT(CAST(a.pay_date AS STRING), '_', CAST(a.uid AS STRING))),0)",
        "支付客单价",
    ),
}

UPGRADE_METRIC_EXPRESSIONS = {
    "upgrade_execution_income": ("SUM(a.exe_income)", "升单核销收入"),
    "upgrade_order_count": ("COUNT(DISTINCT a.main_order_id)", "升单订单数"),
    "upgrade_user_count": ("COUNT(DISTINCT a.customer_id)", "升单人数"),
    "upgrade_visit_count": ("COUNT(DISTINCT a.verify_date_id)", "升单人次"),
}

UNVERIFIED_METRIC_EXPRESSIONS = {
    "unverified_amount": ("SUM(a.left_gmv)", "待核销金额"),
    "unverified_service_point_count": ("SUM(a.left_num)", "待核销服务点数"),
    "unverified_order_count": ("COUNT(DISTINCT a.main_order_id)", "待核销订单数"),
}

ITEM_GROSS_MARGIN_EXPRESSIONS = {
    "item_gross_margin_amount": ("SUM(a.gross_margin_amt)", "品项毛利额"),
    "item_total_cost": ("SUM(a.ware_manual_cost)", "品项总成本"),
    "item_manual_fee": ("SUM(a.manual_fee)", "医护手工费"),
    "item_ware_cost": ("SUM(a.ware_cost)", "高值耗材成本"),
}

PARAMETERIZED_TEMPLATE_SPECS = {
    "execution_summary_yesterday": {
        "domain": "execution",
        "metrics": [
            "execution_income",
            "execution_gmv",
            "execution_visit_count",
            "execution_user_count",
            "execution_aov_by_visit",
        ],
        "dimensions": [],
        "qualified_metrics": False,
    },
    "execution_income_summary_30d": {
        "domain": "execution",
        "metrics": ["execution_income"],
        "dimensions": [],
        "qualified_metrics": False,
    },
    "execution_metric_summary_30d": {
        "domain": "execution",
        "metrics": ["execution_income"],
        "dimensions": [],
        "qualified_metrics": True,
    },
    "store_income_top10_30d": {
        "domain": "execution",
        "metrics": ["execution_income"],
        "dimensions": ["sy_hospital_name"],
        "top_n": 10,
        "qualified_metrics": False,
    },
    "area_execution_30d": {
        "domain": "execution",
        "metrics": ["execution_income"],
        "dimensions": ["area_name"],
        "qualified_metrics": True,
    },
    "private_new_customer_income_this_week": {
        "domain": "execution",
        "metrics": ["execution_income"],
        "dimensions": [],
        "qualified_metrics": False,
    },
    "channel_execution_30d": {
        "domain": "execution",
        "metrics": [
            "execution_income",
            "execution_visit_count",
            "execution_aov_by_visit",
        ],
        "dimensions": ["cx_first_channel"],
        "qualified_metrics": False,
    },
    "new_old_customer_execution_30d": {
        "domain": "execution",
        "metrics": [
            "execution_income",
            "execution_visit_count",
            "execution_aov_by_visit",
        ],
        "dimensions": ["is_new"],
        "qualified_metrics": False,
    },
    "payment_gmv_summary_30d": {
        "domain": "payment",
        "metrics": ["payment_gmv"],
        "dimensions": [],
        "qualified_metrics": False,
    },
    "payment_metric_summary_30d": {
        "domain": "payment",
        "metrics": ["payment_gmv"],
        "dimensions": [],
        "qualified_metrics": True,
    },
    "new_customer_payment_30d": {
        "domain": "payment",
        "metrics": [
            "payment_gmv",
            "payment_user_count",
            "payment_aov_by_user_day",
        ],
        "dimensions": [],
        "qualified_metrics": False,
    },
    "area_payment_30d": {
        "domain": "payment",
        "metrics": ["payment_gmv"],
        "dimensions": ["area_name"],
        "qualified_metrics": True,
    },
    "payment_gmv_store_topn_30d": {
        "domain": "payment",
        "metrics": ["payment_gmv"],
        "dimensions": ["sy_hospital_name"],
        "top_n": 10,
        "qualified_metrics": True,
    },
    "unverified_inventory_summary": {
        "domain": "unverified",
        "metrics": ["unverified_amount"],
        "dimensions": [],
        "qualified_metrics": True,
    },
    "unverified_amount_store_top10": {
        "domain": "unverified",
        "metrics": ["unverified_amount"],
        "dimensions": ["sy_hospital_name"],
        "top_n": 10,
        "qualified_metrics": False,
    },
    "upgrade_execution_30d": {
        "domain": "upgrade",
        "metrics": ["upgrade_execution_income"],
        "dimensions": [],
        "qualified_metrics": True,
    },
    "item_gross_margin_summary": {
        "domain": "item_gross_margin",
        "metrics": ["item_gross_margin_amount"],
        "dimensions": ["standard_name"],
        "qualified_metrics": False,
    },
}


SQL_TEMPLATES = {
    "miracle_collagen_income_progress_mtd": """WITH actual_income AS (
    SELECT  DATE_FORMAT(CAST(CURRENT_DATE() AS TIMESTAMP), 'yyyy-MM') AS month,
            '奇迹胶原' AS standard_name,
            COALESCE(SUM(exe_income), 0) AS actual_exe_income
    FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
    WHERE   dp = DATE_SUB(CURRENT_DATE(), 1)
    AND     is_valid = 1
    AND     standard_name REGEXP '奇迹胶原'
    AND     executed_date BETWEEN DATE_FORMAT(CAST(CURRENT_DATE() AS TIMESTAMP), 'yyyy-MM-01')
                              AND DATE_SUB(CURRENT_DATE(), 1)
),
target_income AS (
    SELECT  month,
            third_level_hierarchy AS standard_name,
            SUM(target_absolute_value) AS target_exe_income
    FROM    soyoung_dw.dim_channel_month_income_target
    WHERE   month = DATE_FORMAT(CAST(CURRENT_DATE() AS TIMESTAMP), 'yyyy-MM')
    AND     first_level_hierarchy = '货'
    AND     second_level_hierarchy = '大单品'
    AND     third_level_hierarchy REGEXP '奇迹胶原'
    AND     fourth_level_hierarchy = '整体'
    AND     target_type = '收入'
    GROUP BY month, third_level_hierarchy
)
SELECT  a.actual_exe_income,
        t.target_exe_income,
        DAY(DATE_SUB(CURRENT_DATE(), 1)) AS elapsed_days,
        DAY(LAST_DAY(CURRENT_DATE())) AS month_days,
        a.actual_exe_income / NULLIF(t.target_exe_income, 0) AS target_completion_rate,
        1.0 * DAY(DATE_SUB(CURRENT_DATE(), 1)) / NULLIF(DAY(LAST_DAY(CURRENT_DATE())), 0) AS time_progress_rate,
        (a.actual_exe_income / NULLIF(t.target_exe_income, 0))
        / NULLIF(1.0 * DAY(DATE_SUB(CURRENT_DATE(), 1)) / NULLIF(DAY(LAST_DAY(CURRENT_DATE())), 0), 0) AS time_progress_achievement_rate
FROM    actual_income a
LEFT JOIN target_income t
       ON  a.month = t.month
       AND a.standard_name = t.standard_name;""",
    "execution_summary_yesterday": """SELECT  SUM(exe_income) AS 核销收入,
        SUM(exe_amount) AS 核销GMV,
        COUNT(DISTINCT verify_date_id) AS 核销人次,
        COUNT(DISTINCT customer_id) AS 核销人数,
        SUM(exe_income) / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date = DATE_SUB(CURRENT_DATE(),1);""",
    "store_income_top10_30d": """SELECT  b.sy_hospital_name AS 门店,
        SUM(exe_income) AS 核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY b.sy_hospital_name
ORDER BY 核销收入 DESC
LIMIT 10;""",
    "execution_income_summary_30d": """SELECT  SUM(exe_income) AS 核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1);""",
    "area_execution_30d": """SELECT  b.area_name AS 大区,
        SUM(a.exe_income) AS 核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY b.area_name
ORDER BY 核销收入 DESC;""",
    "private_new_customer_income_this_week": """SELECT  SUM(exe_income) AS 私域新客核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date >= DATE_SUB(CURRENT_DATE(), WEEKDAY(CAST(CURRENT_DATE() AS DATETIME)))
AND     executed_date <= DATE_SUB(CURRENT_DATE(),1)
AND     is_new = 1
AND     cx_first_channel = '私域';""",
    "channel_execution_30d": """SELECT  cx_first_channel AS channel_l1,
        SUM(exe_income) AS 核销收入,
        COUNT(DISTINCT verify_date_id) AS 核销人次,
        SUM(exe_income) / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
AND     cx_first_channel IN ('私域','公域','老带新')
GROUP BY cx_first_channel;""",
    "new_old_customer_execution_30d": """SELECT  CASE WHEN is_new = 1 THEN '新客' ELSE '老客' END AS 新老客类型,
        SUM(exe_income) AS 核销收入,
        COUNT(DISTINCT verify_date_id) AS 核销人次,
        SUM(exe_income) / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY CASE WHEN is_new = 1 THEN '新客' ELSE '老客' END;""",
    "revenue_category_execution_30d": """SELECT  revenue_category AS product_revenue_category,
        SUM(exe_income) AS 核销收入,
        SUM(exe_income) / NULLIF(SUM(SUM(exe_income)) OVER(),0) AS 核销收入占比
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
AND     revenue_category IN ('大单品','常规品','大师团')
GROUP BY revenue_category;""",
    "standard_item_income_top20_30d": """SELECT  standard_name AS standard_item_name,
        SUM(exe_income) AS 核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY standard_name
ORDER BY 核销收入 DESC
LIMIT 20;""",
    "standard_item_income_share_top20_30d": """SELECT  standard_name AS standard_item_name,
        SUM(exe_income) AS 核销收入,
        SUM(exe_income) / NULLIF(SUM(SUM(exe_income)) OVER(),0) AS 核销收入占比
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY standard_name
ORDER BY 核销收入 DESC
LIMIT 20;""",
    "baoli_newold_execution_mtd": """SELECT  b.sy_hospital_name AS 门店,
        CASE WHEN a.is_new = 1 THEN '新客' ELSE '老客' END AS 新老客类型,
        SUM(a.exe_income) AS 核销收入,
        COUNT(DISTINCT a.verify_date_id) AS 核销人次
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     b.city_name LIKE '%北京%'
AND     b.sy_hospital_name LIKE '%保利%'
GROUP BY b.sy_hospital_name, CASE WHEN a.is_new = 1 THEN '新客' ELSE '老客' END;""",
    "baoli_daily_execution_30d": """SELECT  a.executed_date,
        b.sy_hospital_name AS 门店,
        SUM(a.exe_income) AS 核销收入,
        COUNT(DISTINCT a.verify_date_id) AS 核销人次,
        SUM(a.exe_income) / NULLIF(COUNT(DISTINCT a.verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
AND     b.city_name LIKE '%北京%'
AND     b.sy_hospital_name LIKE '%保利%'
GROUP BY a.executed_date, b.sy_hospital_name
ORDER BY a.executed_date;""",
    "baoli_item_execution_mtd": """SELECT  b.sy_hospital_name AS 门店,
        a.standard_name AS 品项,
        SUM(a.exe_income) AS 核销收入,
        COUNT(DISTINCT a.verify_date_id) AS 核销人次,
        SUM(a.exe_income) / NULLIF(COUNT(DISTINCT a.verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     b.city_name LIKE '%北京%'
AND     b.sy_hospital_name LIKE '%保利%'
AND     a.standard_name REGEXP '新一代热玛吉|热玛吉'
GROUP BY b.sy_hospital_name, a.standard_name;""",
    "standard_item_penetration_90d": """WITH base AS (
    SELECT  customer_id,
            standard_name
    FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
    WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
    AND     is_valid = 1
    AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),90) AND DATE_SUB(CURRENT_DATE(),1)
),
agg AS (
    SELECT  COUNT(DISTINCT customer_id) AS 总核销人数,
            COUNT(DISTINCT CASE WHEN standard_name REGEXP '奇迹胶原' THEN customer_id END) AS 品项核销人数
    FROM    base
)
SELECT  品项核销人数,
        总核销人数,
        品项核销人数 / NULLIF(总核销人数,0) AS 品项渗透率
FROM    agg;""",
    "zero_income_orders_30d": """SELECT  COUNT(DISTINCT main_order_id) AS 0元单量,
        COUNT(DISTINCT customer_id) AS 0元核销人数
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
AND     exe_income = 0;""",
    "zero_income_summary_mtd": """SELECT  COUNT(DISTINCT verify_date_id) AS 0元核销人次,
        COUNT(DISTINCT customer_id) AS 0元核销人数,
        SUM(exe_income) AS 0元核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     exe_income = 0;""",
    "nonzero_execution_summary_mtd": """SELECT  SUM(exe_income) AS 核销收入,
        COUNT(DISTINCT verify_date_id) AS 核销人次,
        SUM(exe_income) / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     exe_income > 0;""",
    "nonzero_beijing_store_aov_top10_mtd": """SELECT  b.sy_hospital_name AS 门店,
        SUM(a.exe_income) AS 核销收入,
        COUNT(DISTINCT a.verify_date_id) AS 核销人次,
        SUM(a.exe_income) / NULLIF(COUNT(DISTINCT a.verify_date_id),0) AS 核销客单价
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     a.exe_income > 0
AND     b.city_name LIKE '%北京%'
GROUP BY b.sy_hospital_name
ORDER BY 核销客单价 DESC
LIMIT 10;""",
    "zero_income_visit_rate_mtd": """SELECT  COUNT(DISTINCT CASE WHEN exe_income = 0 THEN verify_date_id END) AS 0元核销人次,
        COUNT(DISTINCT verify_date_id) AS 总核销人次,
        COUNT(DISTINCT CASE WHEN exe_income = 0 THEN verify_date_id END)
        / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 0元单人次占比
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1);""",
    "zero_income_visit_rate_newold_mtd": """SELECT  CASE WHEN is_new = 1 THEN '新客' ELSE '老客' END AS 新老客类型,
        COUNT(DISTINCT CASE WHEN exe_income = 0 THEN verify_date_id END) AS 0元核销人次,
        COUNT(DISTINCT verify_date_id) AS 总核销人次,
        COUNT(DISTINCT CASE WHEN exe_income = 0 THEN verify_date_id END)
        / NULLIF(COUNT(DISTINCT verify_date_id),0) AS 0元单人次占比
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY CASE WHEN is_new = 1 THEN '新客' ELSE '老客' END;""",
    "unverified_amount_store_top10": """SELECT  b.sy_hospital_name AS 门店,
        SUM(left_gmv) AS 待核销金额
FROM    soyoung_dw.dm_opt_qy_order_info_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.left_num > 0
GROUP BY b.sy_hospital_name
ORDER BY 待核销金额 DESC
LIMIT 10;""",
    "new_customer_payment_30d": """SELECT  SUM(pay_gmv) AS 支付GMV,
        COUNT(DISTINCT uid) AS 支付人数,
        SUM(pay_gmv) / NULLIF(COUNT(DISTINCT CONCAT(CAST(pay_date AS STRING), '_', CAST(uid AS STRING))),0) AS 支付客单价
FROM    soyoung_dw.dm_opt_qy_order_info_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_paydate_cash = 0
AND     is_pay_new = 1
AND     pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1);""",
    "payment_gmv_summary_30d": """SELECT  SUM(pay_gmv) AS 支付GMV
FROM    soyoung_dw.dm_opt_qy_order_info_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_paydate_cash = 0
AND     pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1);""",
    "area_payment_30d": """SELECT  b.area_name AS 大区,
        SUM(a.pay_gmv) AS 支付GMV
FROM    soyoung_dw.dm_opt_qy_order_info_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_paydate_cash = 0
AND     a.pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY b.area_name
ORDER BY 支付GMV DESC;""",
    "payment_gmv_store_topn_30d": """SELECT  b.sy_hospital_name AS 门店,
        SUM(a.pay_gmv) AS 支付GMV
FROM    soyoung_dw.dm_opt_qy_order_info_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_paydate_cash = 0
AND     a.pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
GROUP BY b.sy_hospital_name
ORDER BY 支付GMV DESC
LIMIT 10;""",
    "pay_to_verify_rate_30d": """WITH pay_base AS (
    SELECT  main_order_id,
            uid,
            pay_date,
            pay_gmv
    FROM    soyoung_dw.dm_opt_qy_order_info_all_d
    WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
    AND     is_paydate_cash = 0
    AND     pay_date BETWEEN DATE_SUB(CURRENT_DATE(),59) AND DATE_SUB(CURRENT_DATE(),30)
),
verify_base AS (
    SELECT  main_order_id,
            executed_date,
            exe_income
    FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
    WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
    AND     is_valid = 1
    AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),59) AND DATE_SUB(CURRENT_DATE(),1)
)
SELECT  COUNT(DISTINCT p.main_order_id) AS 支付订单数,
        COUNT(DISTINCT CASE WHEN v.main_order_id IS NOT NULL THEN p.main_order_id END) AS 30日内核销订单数,
        COUNT(DISTINCT CASE WHEN v.main_order_id IS NOT NULL THEN p.main_order_id END)
        / NULLIF(COUNT(DISTINCT p.main_order_id),0) AS 支付后30日核销率
FROM    pay_base p
LEFT JOIN verify_base v
ON      p.main_order_id = v.main_order_id
AND     v.executed_date BETWEEN p.pay_date AND DATE_ADD(p.pay_date,30);""",
    "upgrade_execution_30d": """SELECT  COUNT(DISTINCT customer_id) AS 升单人数,
        COUNT(DISTINCT verify_date_id) AS 升单核销人次,
        SUM(exe_income) AS 升单核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)
AND     is_up = 1;""",
    "upgrade_beijing_store_income_top10_mtd": """SELECT  b.sy_hospital_name AS 门店,
        SUM(a.exe_income) AS 升单核销收入
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a
LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b
ON      a.tenant_id = b.tenant_id
AND     b.dp = DATE_SUB(CURRENT_DATE(),1)
WHERE   a.dp = DATE_SUB(CURRENT_DATE(),1)
AND     a.is_valid = 1
AND     a.is_up = 1
AND     a.executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)
AND     b.city_name LIKE '%北京%'
GROUP BY b.sy_hospital_name
ORDER BY 升单核销收入 DESC
LIMIT 10;""",
    "laodaixin_new_customer_income_compare_mtd": """SELECT  SUM(CASE WHEN executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1) THEN exe_income ELSE 0 END) AS 本月核销收入,
        SUM(CASE WHEN executed_date BETWEEN DATEADD(DATETRUNC(CURRENT_DATE(), 'MONTH'), -1, 'mm') AND DATEADD(DATE_SUB(CURRENT_DATE(),1), -1, 'mm') THEN exe_income ELSE 0 END) AS 上月同期核销收入,
        SUM(CASE WHEN executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1) THEN exe_income ELSE 0 END)
        - SUM(CASE WHEN executed_date BETWEEN DATEADD(DATETRUNC(CURRENT_DATE(), 'MONTH'), -1, 'mm') AND DATEADD(DATE_SUB(CURRENT_DATE(),1), -1, 'mm') THEN exe_income ELSE 0 END) AS 收入差额,
        (SUM(CASE WHEN executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1) THEN exe_income ELSE 0 END)
        - SUM(CASE WHEN executed_date BETWEEN DATEADD(DATETRUNC(CURRENT_DATE(), 'MONTH'), -1, 'mm') AND DATEADD(DATE_SUB(CURRENT_DATE(),1), -1, 'mm') THEN exe_income ELSE 0 END))
        / NULLIF(SUM(CASE WHEN executed_date BETWEEN DATEADD(DATETRUNC(CURRENT_DATE(), 'MONTH'), -1, 'mm') AND DATEADD(DATE_SUB(CURRENT_DATE(),1), -1, 'mm') THEN exe_income ELSE 0 END),0) AS 变化率
FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d
WHERE   dp = DATE_SUB(CURRENT_DATE(),1)
AND     is_valid = 1
AND     is_new = 1
AND     cx_first_channel = '老带新';""",
}


class SqlGenerator:
    """根据 QueryPlan 生成 MaxCompute SQL。"""

    def generate(self, query_plan: QueryPlan) -> str:
        template_id = self._specialized_template_id(query_plan)
        if template_id == ITEM_INCOME_PROGRESS_TEMPLATE:
            return item_income_progress_sql(extract_item_name(query_plan.original_question))
        if template_id in PARAMETERIZED_TEMPLATE_SPECS:
            sql = self._generate_parameterized_sql(query_plan, template_id)
            return self._apply_question_overrides(sql, query_plan)
        sql = SQL_TEMPLATES.get(
            template_id,
            SQL_TEMPLATES["store_income_top10_30d"],
        )
        sql = self._apply_time_overrides(sql, query_plan)
        sql = self._apply_contract_predicate_overrides(sql, query_plan)
        return self._apply_question_overrides(sql, query_plan)

    def _specialized_template_id(self, query_plan: QueryPlan) -> str:
        question = query_plan.original_question
        if is_item_income_progress_question(question):
            return ITEM_INCOME_PROGRESS_TEMPLATE
        if "北京" in question and "保利" in question and "新一代热玛吉" in question:
            return "baoli_item_execution_mtd"
        if "北京" in question and "保利" in question and "新客" in question and "老客" in question:
            return "baoli_newold_execution_mtd"
        if "北京" in question and "保利" in question and "按天" in question:
            return "baoli_daily_execution_30d"
        if "老带新" in question and "新客" in question and ("6月同期" in question or "较6月" in question):
            return "laodaixin_new_customer_income_compare_mtd"
        if "0元" in question or "0 元" in question:
            if "剔除" in question and "北京" in question and "门店" in question and "客单价" in question:
                return "nonzero_beijing_store_aov_top10_mtd"
            if "剔除" in question:
                return "nonzero_execution_summary_mtd"
            if "新客" in question and "老客" in question and "占比" in question:
                return "zero_income_visit_rate_newold_mtd"
            if "占核销人次" in question or "人次占比" in question:
                return "zero_income_visit_rate_mtd"
            if "核销人次" in question and "核销人数" in question and "核销收入" in question:
                return "zero_income_summary_mtd"
        if "升单" in question and "北京" in question and "门店" in question and "TOP" in question:
            return "upgrade_beijing_store_income_top10_mtd"
        return query_plan.template_id

    def _generate_parameterized_sql(self, query_plan: QueryPlan, template_id: str) -> str:
        """Render common SQL shapes from SemanticContract parameters."""
        contract = query_plan.semantic_contract
        spec = PARAMETERIZED_TEMPLATE_SPECS[template_id]
        domain = str(spec["domain"])
        if domain == "payment":
            table = "soyoung_dw.dm_opt_qy_order_info_all_d"
            expressions = PAYMENT_METRIC_EXPRESSIONS
            business_date_field = "pay_date"
            default_predicates = ["is_paydate_cash = 0"]
        elif domain == "unverified":
            table = "soyoung_dw.dm_opt_qy_order_info_all_d"
            expressions = UNVERIFIED_METRIC_EXPRESSIONS
            business_date_field = ""
            default_predicates = ["left_num > 0"]
        elif domain == "upgrade":
            table = "soyoung_dw.dm_opt_qy_user_execution_record_all_d"
            expressions = UPGRADE_METRIC_EXPRESSIONS
            business_date_field = "executed_date"
            default_predicates = ["is_valid = 1", "is_up = 1"]
        elif domain == "item_gross_margin":
            table = "soyoung_dw.dws_opt_qy_gross_margin_stats_all_d"
            expressions = ITEM_GROSS_MARGIN_EXPRESSIONS
            business_date_field = ""
            default_predicates = []
        else:
            table = "soyoung_dw.dm_opt_qy_user_execution_record_all_d"
            expressions = EXECUTION_METRIC_EXPRESSIONS
            business_date_field = "executed_date"
            default_predicates = ["is_valid = 1"]

        metrics = self._parameterized_metrics(query_plan, spec)
        selected_metrics = [metric for metric in metrics if metric in expressions]
        if not selected_metrics:
            selected_metrics = [str(spec["metrics"][0])]

        dimensions = self._parameterized_dimensions(query_plan, spec)
        tenant_fields = {"sy_hospital_name", "area_name", "city_name"}
        needs_tenant_dim = any(field in tenant_fields for field in dimensions)
        qualified_metrics = bool(spec.get("qualified_metrics"))
        fact_alias = "a" if qualified_metrics or needs_tenant_dim else ""
        select_parts, group_by_parts, _ = self._dimension_select_parts(
            dimensions,
            fact_alias=fact_alias,
            alias_standard_name=domain != "item_gross_margin",
        )
        for metric in selected_metrics:
            expression, alias = expressions[metric]
            if not qualified_metrics:
                expression = expression.replace("a.", "")
            select_parts.append(f"{expression} AS {alias}")
        first_metric_alias = expressions[selected_metrics[0]][1]

        from_clause = f"FROM    {table}" + (f" {fact_alias}" if fact_alias else "")
        sql_lines = [
            "SELECT  " + ",\n        ".join(select_parts),
            from_clause,
        ]
        if needs_tenant_dim:
            sql_lines.extend([
                "LEFT JOIN soyoung_dw.dim_qy_tenant_info_all_d b",
                "ON      a.tenant_id = b.tenant_id",
                f"AND     {self._snapshot_clause(query_plan, 'b')}",
            ])

        fact_prefix = f"{fact_alias}." if fact_alias else ""
        filters = [self._snapshot_clause(query_plan, fact_alias)]
        fact_predicates, tenant_predicates = self._parameterized_predicates(
            query_plan,
            default_predicates=default_predicates,
            fact_alias=fact_alias,
        )
        filters.extend(fact_predicates)
        if business_date_field:
            filters.append(
                self._business_time_clause(
                    query_plan,
                    business_date_field,
                    fact_alias=fact_alias,
                )
            )
        if tenant_predicates and needs_tenant_dim:
            filters.extend(
                self._render_predicate(predicate, "b")
                for predicate in tenant_predicates
            )
        elif tenant_predicates:
            tenant_conditions = [
                self._snapshot_clause(query_plan, "b"),
                *[
                    self._render_predicate(predicate, "b")
                    for predicate in tenant_predicates
                ],
            ]
            filters.append(
                f"{fact_prefix}tenant_id IN ("
                "SELECT b.tenant_id FROM soyoung_dw.dim_qy_tenant_info_all_d b "
                "WHERE " + " AND ".join(tenant_conditions) + ")"
            )
        sql_lines.append("WHERE   " + "\nAND     ".join(filter(None, filters)))

        if group_by_parts:
            sql_lines.append("GROUP BY " + ", ".join(group_by_parts))
        if self._parameterized_output_shape(query_plan, spec) == "ranking":
            sql_lines.append(f"ORDER BY {first_metric_alias} DESC")
            sql_lines.append(f"LIMIT {self._parameterized_top_n(query_plan, spec)}")
        return "\n".join(sql_lines) + ";"

    def _parameterized_metrics(
        self,
        query_plan: QueryPlan,
        spec: dict[str, object],
    ) -> list[str]:
        contract_metrics = list(query_plan.semantic_contract.metrics or [])
        if contract_metrics:
            return contract_metrics
        plan_metrics = [
            metric.canonical for metric in query_plan.metrics
            if metric.canonical
        ]
        return plan_metrics or list(spec["metrics"])

    def _parameterized_dimensions(
        self,
        query_plan: QueryPlan,
        spec: dict[str, object],
    ) -> list[str]:
        contract = query_plan.semantic_contract
        if contract.dimension_requirements:
            return [
                requirement.field
                for requirement in contract.dimension_requirements
                if requirement.role == "breakdown"
            ]
        if contract.dimensions:
            return list(contract.dimensions)
        if self._has_structured_contract(query_plan):
            return []
        plan_dimensions = [
            dimension.field for dimension in query_plan.dimensions
            if dimension.field
        ]
        return plan_dimensions or list(spec["dimensions"])

    def _parameterized_predicates(
        self,
        query_plan: QueryPlan,
        *,
        default_predicates: list[str],
        fact_alias: str,
    ) -> tuple[list[str], list[object]]:
        contract = query_plan.semantic_contract
        tenant_fields = {"sy_hospital_name", "area_name", "city_name"}
        if contract.predicates:
            predicates: list[object] = list(contract.predicates)
        elif contract.filters:
            predicates = list(contract.filters)
        else:
            predicates = list(default_predicates)

        dimension_fields = {predicate.field for predicate in contract.predicates}
        for requirement in contract.dimension_requirements:
            if (
                requirement.role == "breakdown"
                and requirement.values
                and requirement.field != "is_new"
                and requirement.field not in dimension_fields
            ):
                values = ",".join(f"'{value}'" for value in requirement.values)
                predicates.append(f"{requirement.field} IN ({values})")

        fact_predicates: list[str] = []
        tenant_predicates: list[object] = []
        for predicate in predicates:
            field = self._predicate_field(predicate)
            if field in tenant_fields:
                tenant_predicates.append(predicate)
            else:
                fact_predicates.append(self._render_predicate(predicate, fact_alias))
        return fact_predicates, tenant_predicates

    def _render_predicate(self, predicate: object, alias: str) -> str:
        if isinstance(predicate, str):
            field = self._predicate_field(predicate)
            if not field or not alias:
                return predicate
            return re.sub(
                rf"^\s*{re.escape(field)}\b",
                f"{alias}.{field}",
                predicate,
                count=1,
                flags=re.IGNORECASE,
            )

        field = str(getattr(predicate, "field", ""))
        operator = str(getattr(predicate, "operator", "=")).upper()
        values = [str(value) for value in getattr(predicate, "values", [])]
        qualified_field = f"{alias}.{field}" if alias else field
        if operator == "IN":
            rendered_values = ",".join(self._sql_literal(value) for value in values)
            return f"{qualified_field} IN ({rendered_values})"
        value = values[0] if values else ""
        return f"{qualified_field} {operator} {self._sql_literal(value)}"

    @staticmethod
    def _predicate_field(predicate: object) -> str:
        if not isinstance(predicate, str):
            return str(getattr(predicate, "field", ""))
        match = re.match(r"^\s*([A-Za-z_][\w]*)", predicate)
        return match.group(1) if match else ""

    @staticmethod
    def _sql_literal(value: str) -> str:
        stripped = value.strip()
        if re.fullmatch(r"-?\d+(?:\.\d+)?", stripped):
            return stripped
        return "'" + stripped.replace("'", "''") + "'"

    def _snapshot_clause(self, query_plan: QueryPlan, alias: str) -> str:
        requirement = next(
            (
                item for item in query_plan.semantic_contract.time_constraints
                if item.field == "dp" and item.semantic_type == "snapshot_partition"
            ),
            None,
        )
        field = f"{alias}.dp" if alias else "dp"
        if requirement is None:
            return f"{field} = DATE_SUB(CURRENT_DATE(),1)"
        clause = self._time_requirement_clause(requirement)
        return clause.replace("dp", field, 1)

    def _business_time_clause(
        self,
        query_plan: QueryPlan,
        field: str,
        *,
        fact_alias: str,
    ) -> str:
        requirement = next(
            (
                item for item in query_plan.semantic_contract.time_constraints
                if item.field == field and item.semantic_type == "business_date"
            ),
            None,
        )
        qualified_field = f"{fact_alias}.{field}" if fact_alias else field
        if requirement is not None:
            return re.sub(
                rf"\b{re.escape(field)}\b",
                qualified_field,
                self._time_requirement_clause(requirement),
            )
        if self._is_this_week(query_plan):
            return (
                f"{qualified_field} >= "
                "DATE_SUB(CURRENT_DATE(), WEEKDAY(CAST(CURRENT_DATE() AS DATETIME))) "
                f"AND {qualified_field} <= DATE_SUB(CURRENT_DATE(),1)"
            )
        if self._is_this_month_mtd(query_plan):
            return (
                f"{qualified_field} BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') "
                "AND DATE_SUB(CURRENT_DATE(),1)"
            )
        time_range = (
            query_plan.semantic_contract.time_range
            or query_plan.time_range
            or "last_30d"
        )
        if time_range == "yesterday" or "昨天" in time_range:
            return f"{qualified_field} = DATE_SUB(CURRENT_DATE(),1)"
        match = re.search(r"(?:last_|最近)?(\d+)(?:d|天)?", time_range)
        days = int(match.group(1)) if match else 30
        return (
            f"{qualified_field} BETWEEN DATE_SUB(CURRENT_DATE(),{days}) "
            "AND DATE_SUB(CURRENT_DATE(),1)"
        )

    def _parameterized_output_shape(
        self,
        query_plan: QueryPlan,
        spec: dict[str, object],
    ) -> str:
        contract = query_plan.semantic_contract
        if contract.grain or contract.output.shape != "aggregate":
            return contract.output.shape
        if (
            contract.top_n
            or self._top_n(query_plan.original_question)
            or spec.get("top_n")
        ):
            return "ranking"
        return "breakdown" if spec.get("dimensions") else "aggregate"

    def _parameterized_top_n(
        self,
        query_plan: QueryPlan,
        spec: dict[str, object],
    ) -> int:
        contract = query_plan.semantic_contract
        return int(
            contract.output.top_n
            or contract.top_n
            or self._top_n(query_plan.original_question)
            or spec.get("top_n")
            or 10
        )

    @staticmethod
    def _has_structured_contract(query_plan: QueryPlan) -> bool:
        contract = query_plan.semantic_contract
        return bool(
            contract.metrics
            or contract.dimensions
            or contract.filters
            or contract.time_range
            or contract.time_constraints
            or contract.dimension_requirements
            or contract.predicates
            or contract.top_n
            or contract.grain
        )

    def _dimension_select_parts(
        self,
        dimensions: list[str],
        *,
        fact_alias: str = "a",
        alias_standard_name: bool = True,
    ) -> tuple[list[str], list[str], bool]:
        select_parts: list[str] = []
        group_by_parts: list[str] = []
        needs_tenant_dim = False
        fact_prefix = f"{fact_alias}." if fact_alias else ""
        dimension_map = {
            "sy_hospital_name": ("b.sy_hospital_name AS 门店", "b.sy_hospital_name"),
            "area_name": ("b.area_name AS 大区", "b.area_name"),
            "city_name": ("b.city_name AS 城市", "b.city_name"),
        }
        for dimension in dimensions:
            if dimension in dimension_map:
                select_expr, group_expr = dimension_map[dimension]
                select_parts.append(select_expr)
                group_by_parts.append(group_expr)
                needs_tenant_dim = True
            elif dimension == "cx_first_channel":
                select_parts.append(f"{fact_prefix}cx_first_channel AS 渠道")
                group_by_parts.append(f"{fact_prefix}cx_first_channel")
            elif dimension == "is_new":
                case_expression = (
                    f"CASE WHEN {fact_prefix}is_new = 1 "
                    "THEN '新客' ELSE '老客' END"
                )
                select_parts.append(f"{case_expression} AS 新老客类型")
                group_by_parts.append(case_expression)
            elif dimension == "standard_name":
                select_parts.append(
                    f"{fact_prefix}standard_name AS 品项"
                    if alias_standard_name
                    else f"{fact_prefix}standard_name"
                )
                group_by_parts.append(f"{fact_prefix}standard_name")
            elif dimension == "revenue_category":
                select_parts.append(f"{fact_prefix}revenue_category AS 品类")
                group_by_parts.append(f"{fact_prefix}revenue_category")
        return select_parts, group_by_parts, needs_tenant_dim

    def _looks_like_ranking(self, question: str) -> bool:
        return any(term in question for term in ("TOP", "top", "前", "排行", "排名"))

    def _apply_time_overrides(self, sql: str, query_plan: QueryPlan) -> str:
        sql = self._apply_contract_time_constraints(sql, query_plan)

        if self._is_this_week(query_plan):
            replacements = {
                "executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)": (
                    "executed_date >= DATE_SUB(CURRENT_DATE(), WEEKDAY(CAST(CURRENT_DATE() AS DATETIME))) "
                    "AND executed_date <= DATE_SUB(CURRENT_DATE(),1)"
                ),
                "pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)": (
                    "pay_date >= DATE_SUB(CURRENT_DATE(), WEEKDAY(CAST(CURRENT_DATE() AS DATETIME))) "
                    "AND pay_date <= DATE_SUB(CURRENT_DATE(),1)"
                ),
            }
            for old, new in replacements.items():
                sql = sql.replace(old, new)
            return sql

        if not self._is_this_month_mtd(query_plan):
            return sql

        replacements = {
            "executed_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)": (
                "executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)"
            ),
            "executed_date BETWEEN DATE_SUB(CURRENT_DATE(),90) AND DATE_SUB(CURRENT_DATE(),1)": (
                "executed_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)"
            ),
            "pay_date BETWEEN DATE_SUB(CURRENT_DATE(),30) AND DATE_SUB(CURRENT_DATE(),1)": (
                "pay_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)"
            ),
            "pay_date BETWEEN DATE_SUB(CURRENT_DATE(),59) AND DATE_SUB(CURRENT_DATE(),30)": (
                "pay_date BETWEEN DATETRUNC(CURRENT_DATE(), 'MONTH') AND DATE_SUB(CURRENT_DATE(),1)"
            ),
        }
        for old, new in replacements.items():
            sql = sql.replace(old, new)
        return sql

    def _apply_contract_time_constraints(self, sql: str, query_plan: QueryPlan) -> str:
        contract = query_plan.semantic_contract
        for requirement in contract.time_constraints:
            if requirement.semantic_type != "business_date":
                continue
            clause = self._time_requirement_clause(requirement)
            if not clause:
                continue
            field = re.escape(requirement.field)
            prefix = rf"(?P<field>\b(?:[A-Za-z_]\w*\.)?{field})"
            patterns = [
                (
                    prefix
                    + r"\s+BETWEEN\s+DATE_SUB\s*\(\s*CURRENT_DATE\(\)\s*,\s*\d+\s*\)"
                    + r"\s+AND\s+DATE_SUB\s*\(\s*CURRENT_DATE\(\)\s*,\s*1\s*\)"
                ),
                (
                    prefix
                    + r"\s*>=\s*DATE_SUB\s*\(\s*CURRENT_DATE\(\)\s*,\s*WEEKDAY"
                    + r"\s*\(\s*CAST\s*\(\s*CURRENT_DATE\(\)\s+AS\s+DATETIME\s*\)\s*\)\s*\)"
                    + r"\s+AND\s+(?:[A-Za-z_]\w*\.)?"
                    + field
                    + r"\s*<=\s*DATE_SUB\s*\(\s*CURRENT_DATE\(\)\s*,\s*1\s*\)"
                ),
                (
                    prefix
                    + r"\s*=\s*DATE_SUB\s*\(\s*CURRENT_DATE\(\)\s*,\s*1\s*\)"
                ),
            ]
            for pattern in patterns:
                sql, count = re.subn(
                    pattern,
                    lambda match: clause.replace(requirement.field, match.group("field"), 1),
                    sql,
                    count=1,
                    flags=re.IGNORECASE,
                )
                if count:
                    break
        return sql

    @staticmethod
    def _time_requirement_clause(requirement: object) -> str:
        field = str(getattr(requirement, "field", ""))
        operator = str(getattr(requirement, "operator", "")).lower()
        start_expr = str(getattr(requirement, "start_expr", ""))
        end_expr = str(getattr(requirement, "end_expr", ""))
        if operator == "=" and end_expr:
            return f"{field} = {end_expr}"
        if operator == "between" and start_expr and end_expr:
            if "WEEKDAY" in start_expr.upper():
                return f"{field} >= {start_expr} AND {field} <= {end_expr}"
            return f"{field} BETWEEN {start_expr} AND {end_expr}"
        return ""

    def _apply_question_overrides(self, sql: str, query_plan: QueryPlan) -> str:
        question = query_plan.original_question
        contract_fields = {
            predicate.field for predicate in query_plan.semantic_contract.predicates
        }
        if "city_name" not in contract_fields:
            sql = self._apply_city_filter(sql, question)
        if "area_name" not in contract_fields:
            sql = self._apply_area_filter(sql, question)
        if "sy_hospital_name" not in contract_fields:
            sql = self._apply_store_filter(sql, question)
        if "standard_name" not in contract_fields:
            sql = self._apply_item_filter(sql, question)
        if "cx_first_channel" not in contract_fields:
            sql = self._apply_channel_filter(sql, question)
        if (
            query_plan.semantic_contract.output.top_n is None
            and query_plan.semantic_contract.top_n is None
        ):
            sql = self._apply_top_n(sql, question)
        return sql

    def _apply_contract_predicate_overrides(self, sql: str, query_plan: QueryPlan) -> str:
        for predicate in query_plan.semantic_contract.predicates:
            if predicate.field != "revenue_category" or not predicate.raw_expression:
                continue
            sql = re.sub(
                r"(?:\b\w+\.)?revenue_category\s*(?:IN\s*\([^)]*\)|=\s*'[^']*')",
                predicate.raw_expression,
                sql,
                count=1,
                flags=re.IGNORECASE,
            )
        return sql

    def _apply_city_filter(self, sql: str, question: str) -> str:
        city = self._named_city(question)
        if not city:
            return sql
        if "city_name LIKE" in sql:
            return re.sub(
                r"city_name LIKE '%[^']+%'",
                f"city_name LIKE '%{city}%'",
                sql,
                count=1,
            )
        if "city_name REGEXP" in sql:
            return re.sub(
                r"city_name REGEXP '[^']+'",
                f"city_name REGEXP '{city}'",
                sql,
                count=1,
            )
        if "dim_qy_tenant_info_all_d" in sql:
            alias = "b." if " b\nON" in sql or " b\r\nON" in sql else ""
            return self._add_where_condition(sql, f"{alias}city_name LIKE '%{city}%'")

        if (
            "dm_opt_qy_user_execution_record_all_d" not in sql
            and "dm_opt_qy_order_info_all_d" not in sql
        ):
            return sql

        table_alias = self._primary_table_alias(sql)
        tenant_field = f"{table_alias}.tenant_id" if table_alias else "tenant_id"
        city_condition = (
            f"{tenant_field} IN ("
            "SELECT b.tenant_id FROM soyoung_dw.dim_qy_tenant_info_all_d b "
            "WHERE b.dp = DATE_SUB(CURRENT_DATE(),1) "
            f"AND b.city_name LIKE '%{city}%')"
        )
        return self._add_where_condition(sql, city_condition)

    def _apply_area_filter(self, sql: str, question: str) -> str:
        area = self._named_area(question)
        if not area:
            return sql
        if "area_name LIKE" in sql:
            return re.sub(
                r"area_name LIKE '%[^']+%'",
                f"area_name LIKE '%{area}%'",
                sql,
                count=1,
            )
        if "dim_qy_tenant_info_all_d" in sql:
            alias = "b." if " b\nON" in sql or " b\r\nON" in sql else ""
            return self._add_where_condition(sql, f"{alias}area_name LIKE '%{area}%'")

        if (
            "dm_opt_qy_user_execution_record_all_d" not in sql
            and "dm_opt_qy_order_info_all_d" not in sql
        ):
            return sql

        table_alias = self._primary_table_alias(sql)
        tenant_field = f"{table_alias}.tenant_id" if table_alias else "tenant_id"
        area_condition = (
            f"{tenant_field} IN ("
            "SELECT b.tenant_id FROM soyoung_dw.dim_qy_tenant_info_all_d b "
            "WHERE b.dp = DATE_SUB(CURRENT_DATE(),1) "
            f"AND b.area_name LIKE '%{area}%')"
        )
        return self._add_where_condition(sql, area_condition)

    def _apply_store_filter(self, sql: str, question: str) -> str:
        store = self._named_store(question)
        if not store:
            return sql
        if "sy_hospital_name LIKE" in sql:
            return re.sub(
                r"sy_hospital_name LIKE '%[^']+%'",
                f"sy_hospital_name LIKE '%{store}%'",
                sql,
                count=1,
            )
        if "dim_qy_tenant_info_all_d" in sql:
            alias = "b." if " b\nON" in sql or " b\r\nON" in sql else ""
            return self._add_where_condition(sql, f"{alias}sy_hospital_name LIKE '%{store}%'")

        if (
            "dm_opt_qy_user_execution_record_all_d" not in sql
            and "dm_opt_qy_order_info_all_d" not in sql
        ):
            return sql

        table_alias = self._primary_table_alias(sql)
        tenant_field = f"{table_alias}.tenant_id" if table_alias else "tenant_id"
        store_condition = (
            f"{tenant_field} IN ("
            "SELECT b.tenant_id FROM soyoung_dw.dim_qy_tenant_info_all_d b "
            "WHERE b.dp = DATE_SUB(CURRENT_DATE(),1) "
            f"AND b.sy_hospital_name LIKE '%{store}%')"
        )
        return self._add_where_condition(sql, store_condition)

    def _apply_item_filter(self, sql: str, question: str) -> str:
        item = self._named_item(question)
        if not item:
            return sql
        if "standard_name REGEXP" in sql:
            return re.sub(
                r"standard_name REGEXP '[^']+'",
                f"standard_name REGEXP '{item}'",
                sql,
                count=1,
            )
        if (
            "standard_name" not in sql
            and "dm_opt_qy_user_execution_record_all_d" not in sql
            and "dm_opt_qy_order_info_all_d" not in sql
        ):
            return sql
        alias = "a." if (
            "FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a" in sql
            or "FROM    soyoung_dw.dm_opt_qy_order_info_all_d a" in sql
        ) else ""
        return self._add_where_condition(sql, f"{alias}standard_name REGEXP '{item}'")

    def _apply_channel_filter(self, sql: str, question: str) -> str:
        channel = self._named_channel(question)
        if not channel:
            return sql
        if "cx_first_channel = '" in sql:
            return re.sub(
                r"cx_first_channel = '[^']+'",
                f"cx_first_channel = '{channel}'",
                sql,
                count=1,
            )
        if "cx_first_channel IN" in sql:
            return re.sub(
                r"cx_first_channel IN \([^)]+\)",
                f"cx_first_channel = '{channel}'",
                sql,
                count=1,
            )
        if "dm_opt_qy_user_execution_record_all_d" not in sql:
            return sql
        alias = "a." if "FROM    soyoung_dw.dm_opt_qy_user_execution_record_all_d a" in sql else ""
        return self._add_where_condition(sql, f"{alias}cx_first_channel = '{channel}'")

    def _apply_top_n(self, sql: str, question: str) -> str:
        top_n = self._top_n(question)
        if top_n is None:
            return sql
        if re.search(r"\bLIMIT\s+\d+", sql, flags=re.IGNORECASE):
            return re.sub(
                r"\bLIMIT\s+\d+",
                f"LIMIT {top_n}",
                sql,
                count=1,
                flags=re.IGNORECASE,
            )
        if "ORDER BY" in sql:
            return sql.rstrip().rstrip(";") + f"\nLIMIT {top_n};"
        return sql

    def _named_city(self, question: str) -> str:
        for city in (
            "北京", "上海", "广州", "深圳", "武汉", "杭州", "成都", "重庆",
            "天津", "南京", "苏州", "西安", "郑州", "长沙", "青岛", "宁波",
            "合肥", "佛山", "东莞",
        ):
            if city in question:
                return city
        return ""

    def _named_item(self, question: str) -> str:
        for item in ("奇迹胶原", "奇迹童颜", "BBL HERO", "新一代热玛吉", "热玛吉"):
            if item.upper() in question.upper():
                return item
        return ""

    def _named_channel(self, question: str) -> str:
        for channel in ("私域", "公域", "老带新"):
            if channel in question and not all(
                term in question for term in ("私域", "公域", "老带新")
            ):
                return channel
        return ""

    def _named_area(self, question: str) -> str:
        for area in ("华北", "华东", "华南", "华中"):
            if area in question:
                return area
        return ""

    def _named_store(self, question: str) -> str:
        if (
            any(term in question for term in ("各门店", "各店", "门店TOP", "门店排行"))
            or (
                "门店" in question
                and (
                    any(term in question for term in ("排行", "排名", "从高到低"))
                    or re.search(r"(?i)top\s*\d+", question)
                    or re.search(r"前\s*\d+", question)
                )
            )
            or re.search(r"(?i)top\s*\d+\s*门店", question)
            or re.search(r"前\s*\d+\s*门店", question)
        ):
            return ""
        if "保利" in question:
            return "保利"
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
        if any(term in store for term in ("本周", "本月", "最近", "核销", "支付", "收入", "GMV", "TOP", "top")):
            return ""
        return store if store and store not in {"门", "门店"} else ""

    def _top_n(self, question: str) -> int | None:
        match = re.search(r"(?i)top\s*(\d+)", question)
        if match:
            return int(match.group(1))
        match = re.search(r"前\s*(\d+)", question)
        if match:
            return int(match.group(1))
        return None

    def _is_this_month_mtd(self, query_plan: QueryPlan) -> bool:
        if "本月MTD" in query_plan.time_range:
            return True
        return any(
            step.query_semantics.time_type == "this_month_mtd"
            for step in query_plan.query_plan_cot
        )

    def _is_this_week(self, query_plan: QueryPlan) -> bool:
        if "本周" in query_plan.time_range:
            return True
        semantic_contract = getattr(query_plan, "semantic_contract", None)
        if semantic_contract and semantic_contract.time_range == "this_week":
            return True
        return any(
            step.query_semantics.time_type == "this_week"
            for step in query_plan.query_plan_cot
        )

    def _primary_table_alias(self, sql: str) -> str:
        pattern = re.compile(
            r"FROM\s+soyoung_dw\.(?:dm_opt_qy_user_execution_record_all_d|dm_opt_qy_order_info_all_d)\s+(?:AS\s+)?(\w+)",
            re.IGNORECASE,
        )
        match = pattern.search(sql)
        if not match:
            return ""
        alias = match.group(1)
        if alias.upper() in {"WHERE", "GROUP", "ORDER", "LIMIT", "LEFT", "RIGHT", "INNER"}:
            return ""
        return alias

    def _add_where_condition(self, sql: str, condition: str) -> str:
        if not condition or condition in sql:
            return sql

        stripped = sql.rstrip()
        semicolon = ";" if stripped.endswith(";") else ""
        if semicolon:
            stripped = stripped[:-1].rstrip()

        boundary = re.search(
            r"\b(GROUP\s+BY|ORDER\s+BY|HAVING|LIMIT)\b",
            stripped,
            re.IGNORECASE,
        )
        insert_at = boundary.start() if boundary else len(stripped)
        head = stripped[:insert_at].rstrip()
        tail = stripped[insert_at:].lstrip()

        if re.search(r"\bWHERE\b", head, re.IGNORECASE):
            head = f"{head}\nAND     {condition}"
        else:
            head = f"{head}\nWHERE   {condition}"

        return f"{head}\n{tail}".rstrip() + semicolon
