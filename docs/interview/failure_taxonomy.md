# AskData Agent 标准化失败类型

本文定义 AskData Reflection 层使用的标准 failure taxonomy。目标是把 Safety Gate、Execution、Result Validation 中散落的错误字符串，统一归因成稳定类型，便于修复、评测回灌和面试讲述。

## 1. 为什么要标准化失败类型

如果只保留原始错误，例如：

```text
missing_question_filter:city_name
order_by_without_limit
sqlite_execution_failed: no such column: bad_field
business_semantics:payment_must_use_order_info
```

系统只能知道“哪里报错了”，但很难回答：

1. 这是语义层问题、检索问题、SQL 生成问题，还是执行层问题？
2. 应该走静态修复、模板回退，还是新增 eval case？
3. 这类问题是否由 LLM SQL 覆盖了稳定模板导致？
4. 面试时如何证明项目具备 Reflection 闭环？

因此新增标准 taxonomy：

```text
raw signal -> FailureTaxonomy -> failure_type / owner_module / severity / reason
```

## 2. 标准失败类型

| failure_type | 含义 | 常见来源 | owner module | 修复方向 |
|---|---|---|---|---|
| `memory_base_error` | 继承错历史上下文 | 飞书引用、短期记忆窗口 | `app.memory` / `app.feishu_bot` | 引用消息优先级、message_id 状态持久化 |
| `delta_parse_error` | 没理解追问修改点 | FollowUpDelta | `app.memory` | 补 delta 规则和 memory eval |
| `semantic_mapping_error` | 指标/维度/业务域映射错 | `business_semantics:*` | `app.cot_planning` | 修语义层、指标簇、模板路由 |
| `retrieval_recall_error` | schema/metric 召回不足 | retrieval trace | `app.knowledge_indexer` | 补资产、关键词、closure、rerank |
| `template_route_error` | 选错模板 | template_id / sql_source | `app.cot_planning` | 修 template hint 和 route eval |
| `sql_constraint_missing` | SQL 丢失关键约束 | Safety Gate / Result Validation | `app.sql` | 补过滤、日期、TopN、GROUP BY、NULLIF |
| `sql_schema_error` | SQL 引用未知表字段 | `unknown_field` / `unknown_table` | `app.schema_graph` | 用 SchemaGraph 修复或重生成 |
| `sql_dialect_error` | SQL 方言不兼容 | `mc_syntax` / `DATE_TRUNC` | `app.sql` | 改 MaxCompute 兼容函数 |
| `execution_error` | 执行层失败 | executor error | `app.execution` | 静态修复后重试，或回退模板 |
| `result_validation_gap` | 返回结果形态可疑 | 空结果、缺列、全 NULL | `app.reflection` | 检查指标公式、别名、过滤过严 |
| `llm_override_error` | LLM SQL 引入失败 | `sql_source=llm*` 且有失败 | `app.sql_generation` | 回退模板或强化约束 prompt |
| `feishu_entry_error` | 飞书入口消息解析问题 | quote/card/session | `app.feishu_bot` | 引用上下文、卡片消息、日志补强 |
| `safety_gate_gap` | 门禁规则覆盖不足 | 人工复盘发现 | `app.sql` | 增加 Safety Gate 规则和 eval |

当前代码已落地的模块：

```text
app/reflection/failure_taxonomy.py
```

`RepairPolicy` 会在旧的 `categories` 之外，新增：

```json
{
  "failure_types": ["sql_constraint_missing", "llm_override_error"],
  "failure_findings": [
    {
      "failure_type": "sql_constraint_missing",
      "source": "result_validation",
      "raw_signal": "missing_question_filter:city_name",
      "owner_module": "app.sql",
      "severity": "high",
      "reason": "SQL dropped a required business, safety, or shape constraint."
    }
  ]
}
```

## 3. Reflection 链路中的位置

```text
SQL Candidate
  -> Safety Gate
  -> Execution
  -> Result Validation
  -> FailureTaxonomy
  -> RepairPolicy
  -> Static Repair / Template Fallback
  -> Eval Case / Trace / Feedback
```

旧链路只知道：

```text
validation failed
```

新链路要知道：

```text
validation failed
  failure_type = sql_constraint_missing
  source = result_validation
  raw_signal = missing_question_filter:city_name
  owner_module = app.sql
  suggested_action = restore_missing_business_constraints
```

## 4. 不同失败类型的修复策略

当前 `RepairPolicy` 会输出两个关键字段：

```json
{
  "repair_strategy": "static_repair_then_template_fallback",
  "repair_steps": [
    "static_repair",
    "validate_repaired_sql",
    "execute_repaired_sql",
    "template_fallback_if_repair_fails"
  ]
}
```

策略矩阵：

| failure_type | repair_strategy | repair_steps | 设计理由 |
|---|---|---|---|
| `sql_constraint_missing` | `static_repair_then_template_fallback` | 静态补约束 -> 校验 -> 执行 -> 失败则模板回退 | 缺城市、品项、TopN、日期等问题通常可确定性修复 |
| `sql_schema_error` | `static_repair_then_template_fallback` | SchemaGraph 修复 -> 校验 -> 执行 -> 失败则模板回退 | 未知字段/表不能盲跑，优先按可信 schema 修复 |
| `sql_dialect_error` | `static_repair_then_template_fallback` | MaxCompute 方言修复 -> 校验 -> 执行 -> 失败则模板回退 | `DATE_TRUNC`、`DATEADD` 等可通过规则修复 |
| `execution_error` | `static_repair_then_template_fallback` | 静态修复 -> 重试执行 -> 失败则模板回退 | 执行失败可能来自字段、方言或函数问题 |
| `semantic_mapping_error` | `semantic_rebuild_then_template_fallback` | 基于 SemanticContract 重建 -> 校验 -> 执行 -> 失败则模板回退 | 支付/核销/待核销跨域错误不能只补字符串 |
| `result_validation_gap` + LLM SQL | `template_fallback` | 模板回退 -> 执行模板 -> 校验模板结果 | LLM SQL 结果空、缺列、全 NULL 时，优先回到稳定模板 |
| `result_validation_gap` + template SQL | `keep_current_with_reflection` | 记录 findings -> 保留当前 SQL | 模板本身已是稳定路径，没有替代模板时不伪装 fallback |
| `llm_override_error` | `template_fallback` 或随主错误策略 | 模板回退 / 约束修复 | 说明 LLM 候选引入了失败，最终采纳要更谨慎 |

这里的关键不是“所有失败都修”，而是：

1. 可确定性修的，走 static repair。
2. 语义域错的，回到 SemanticContract 重建。
3. LLM 结果形态可疑的，优先回退模板。
4. 模板也可疑但没有替代路径的，保留当前 SQL 并明确记录 reflection findings。

## 5. 面试讲法

可以这样说：

> 我把 Reflection 层拆成了两步：第一步收集原始反馈信号，包括 Safety Gate 错误、执行错误、结果校验错误；第二步用 FailureTaxonomy 把这些信号归因成稳定失败类型，比如 `sql_constraint_missing`、`semantic_mapping_error`、`llm_override_error`。这样系统不是只知道 SQL 失败，而是知道失败归属哪个模块、应该怎么修、是否要回灌 eval。

如果面试官追问 “Reflection 和普通异常处理有什么区别”，可以回答：

> 普通异常处理只处理本次失败；Reflection 要把失败变成可学习的资产。我的链路会记录 failure_type、raw_signal、owner_module、repair action 和最终 sql_source，后续可以统计哪类失败最多，并把高频失败补成规则或 eval case。

如果面试官追问 “不同失败类型怎么处理”，可以回答：

> 我没有把所有失败都丢给同一个修复器。比如缺 TopN、城市、品项这类约束缺失，走静态修复再校验；支付/核销跨域错，回到 SemanticContract 重建；LLM SQL 执行后结果为空或缺列，优先模板回退；如果稳定模板本身结果可疑，就不假装修复成功，而是保留 SQL 并记录 reflection findings，作为后续人工复盘和 eval 回灌。

## 6. 当前优先补强

短期优先补 4 类：

1. `sql_constraint_missing`
   这是问数场景最常见问题：城市、品项、大区、TopN、日期、GROUP BY 丢失。

2. `semantic_mapping_error`
   用来抓支付/核销/待核销跨域混用，尤其是 `pay_date`、`executed_date`、快照 `dp` 混淆。

3. `llm_override_error`
   用来解释为什么 LLM SQL 生成了但没有被采纳。

4. `result_validation_gap`
   用来支撑执行后的 Reflection，不止校验 SQL 静态结构，也检查结果是否空、缺列、全 NULL。
