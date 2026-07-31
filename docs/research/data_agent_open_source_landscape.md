# Data Agent / NL2SQL / 语义层开源项目学习笔记

检索日期：2026-07-30

这份笔记面向 `Chain-AskData` 后续优化，重点关注四类能力：

- Data Agent / AskData / NL2SQL 主链路
- Semantic Layer / Metrics Layer 指标与语义建模
- Context Layer 面向 Agent 的上下文封装
- Eval Harness / Feedback Loop 评测、修复和持续学习闭环

Star 数来自 2026-07-30 的 GitHub API 检索，只作为热度参考，不代表项目质量排序。

## 1. 最推荐先读的项目

| 项目 | Stars | 定位 | 对 Chain-AskData 的参考价值 |
|---|---:|---|---|
| [vanna-ai/vanna](https://github.com/vanna-ai/vanna) | 23.8k | 面向数据库的 Text-to-SQL / Chat with Data 框架 | 学习 training data 抽象、DDL/文档/问答样例召回、SQL 修正闭环 |
| [Canner/WrenAI](https://github.com/Canner/WrenAI) | 16.7k | GenBI / governed Text-to-SQL / open context layer | 学习 governed context layer、语义资产治理、自然语言到 SQL/图表/看板 |
| [cube-js/cube](https://github.com/cube-js/cube) | 20.5k | 面向 AI、BI、嵌入式分析的开源 semantic layer | 学习 cube、measure、dimension、pre-aggregation、语义 API 边界 |
| [dataease/SQLBot](https://github.com/dataease/SQLBot) | 6.5k | 中文智能问数系统，LLM + RAG + Text-to-SQL | 学习中文问数产品形态、知识库管理、业务用户交互 |
| [dbt-labs/metricflow](https://github.com/dbt-labs/metricflow) | 1.7k | metrics as code / dbt semantic layer 相关执行引擎 | 学习指标定义、实体、维度、时间粒度、指标编译与校验 |
| [Kaelio/ktx](https://github.com/Kaelio/ktx) | 1.5k | 面向数据分析 Agent 的 executable context layer | 学习如何把公司数据上下文封装成 Agent 可执行能力 |
| [getnao/nao](https://github.com/getnao/nao) | 1.5k | analytics agent，先构建 context，再提供 chat 界面 | 学习离线 context build 与在线 agent runtime 分离 |
| [agno-agi/dash](https://github.com/agno-agi/dash) | 2.2k | self-learning data agent，多层 context grounding | 学习查询日志、反馈、上下文层与持续学习闭环 |

## 2. 语义层 / 指标层参考项目

### 2.1 Cube

项目：[cube-js/cube](https://github.com/cube-js/cube)

Cube 是最值得研究的规范语义层项目之一。它的核心不是“让 LLM 猜 SQL”，而是先把数据建模成稳定的业务对象：

- `cube`：业务分析对象，通常对应事实表或宽表
- `measures`：指标，例如收入、订单数、人数
- `dimensions`：维度，例如门店、城市、品项、渠道
- `segments`：可复用过滤条件
- `joins`：模型之间的关系
- `pre-aggregations`：预聚合与性能优化
- API：BI、应用、Agent 都通过统一语义接口访问

对 `Chain-AskData` 的启发：

- 当前 `core_metrics.yaml`、`core_dimensions.yaml`、`core_fields.yaml` 可以逐步收敛成类似 `metric / dimension / entity / relation` 的规范模型。
- 不要只把语义层当“同义词字典”；更重要的是把指标计算、可用维度、日期口径、过滤约束和可 join 关系固定下来。

### 2.2 MetricFlow

项目：[dbt-labs/metricflow](https://github.com/dbt-labs/metricflow)

MetricFlow 更偏 metrics as code。值得重点看：

- 指标定义应该可版本化、可 review、可编译、可测试。
- 指标不只是 `SUM(field)`，还要声明时间维度、实体、可切分维度、过滤条件。
- 指标变更会影响下游查询、报表、看板和测试集，因此需要变更管理。

对 `Chain-AskData` 的启发：

- 为每个指标补充 `owner`、`status`、`version`、`valid_from`、`deprecated_by`、`required_filters`、`allowed_dimensions`。
- 新增指标后，必须同时补充 golden eval case、schema retrieval eval case 和示例问法。

### 2.3 WrenAI

项目：[Canner/WrenAI](https://github.com/Canner/WrenAI)

WrenAI 值得作为“LLM 问数时代的语义层 + context layer”重点参考。它强调 governed Text-to-SQL through open context layer。

对 `Chain-AskData` 的启发：

- 语义资产不只是给 BI 用，也应该给 LLM / Agent 用。
- context layer 应该包含表、字段、指标、关系、业务术语、示例问题、SQL 示例、权限、可视化意图。
- 最终输出不一定只是 SQL，还可以是解释、图表、仪表盘草稿、可审计 trace。

### 2.4 Malloy / mprove

项目：

- [malloydata/malloy](https://github.com/malloydata/malloy)
- [mprove-io/mprove](https://github.com/mprove-io/mprove)

Malloy 是一种用于描述数据关系和转换的语义建模语言。mprove 则把 Malloy 用在 Agentic BI 方向。

对 `Chain-AskData` 的启发：

- 可以学习“用建模语言表达分析意图”，而不是每次都直接拼 SQL。
- 对复杂分析，如占比、趋势、对比、下钻，语义模型比 prompt 更稳定。

### 2.5 Lightdash / Evidence / Synmetrix

项目：

- [lightdash/lightdash](https://github.com/lightdash/lightdash)
- [evidence-dev/evidence](https://github.com/evidence-dev/evidence)
- [synmetrix/synmetrix](https://github.com/synmetrix/synmetrix)

这些项目更偏 BI as code / dashboard as code / semantic layer 产品化。它们不一定都直接解决 NL2SQL，但适合学习：

- 指标和看板如何工程化管理
- 分析资产如何进入 Git 工作流
- 指标变更如何影响下游可视化
- 如何把 SQL、Markdown、配置、图表组合成可维护的数据产品

## 3. Context Layer 参考项目

### 3.1 ktx

项目：[Kaelio/ktx](https://github.com/Kaelio/ktx)

ktx 的关键词是 executable context layer。它把数据上下文包装成 AI Agent 可以直接使用的能力，而不仅是静态文档。

值得学习：

- Agent 如何知道有哪些数据库、表、指标、维度可以用
- 如何把 context 暴露成命令、工具或 MCP 能力
- 如何让 Codex、Claude Code 等 coding/data agent 带着公司上下文执行分析

### 3.2 nao

项目：[getnao/nao](https://github.com/getnao/nao)

nao 的思路是先用 CLI 创建 context，再部署 chat interface。这个分层很适合 `Chain-AskData`：

```text
离线层：导入文档 / 解析 schema / 构建指标 / 建索引 / 生成 context package
在线层：用户问题 / intent route / retrieval / plan / SQL / execution / answer
```

### 3.3 Dash

项目：[agno-agi/dash](https://github.com/agno-agi/dash)

Dash 的描述重点是 self-learning data agent 和多层 context grounding。适合学习：

- query log 如何回流
- 用户反馈如何沉淀
- 哪些上下文应该短期保存，哪些应该进入长期语义资产
- 如何让系统“越用越懂业务”

### 3.4 Databao Agent

项目：[JetBrains/databao-agent](https://github.com/JetBrains/databao-agent)

Databao Agent 是一个开源 data agent，支持文本、图表、表格回答。适合看：

- data context 如何服务自然语言分析
- SQL、表格、图表如何在一次回答中编排
- agentic analytics 的产品边界

## 4. NL2SQL / Data Agent 主链路参考项目

| 项目 | Stars | 重点学习点 |
|---|---:|---|
| [vanna-ai/vanna](https://github.com/vanna-ai/vanna) | 23.8k | RAG + training data + SQL 生成/修正 |
| [dataease/SQLBot](https://github.com/dataease/SQLBot) | 6.5k | 中文智能问数产品化 |
| [Dataherald/dataherald](https://github.com/Dataherald/dataherald) | 3.6k | 服务化 NL2SQL 架构 |
| [FalkorDB/QueryWeaver](https://github.com/FalkorDB/QueryWeaver) | 1.1k | graph-powered schema understanding |
| [antgroup/Agentar-Scale-SQL](https://github.com/antgroup/Agentar-Scale-SQL) | 444 | 多候选、搜索、可扩展计算提升 Text-to-SQL |
| [wbbeyourself/MAC-SQL](https://github.com/wbbeyourself/MAC-SQL) | 344 | 多 Agent 协作式 Text-to-SQL |

对 `Chain-AskData` 当前主链路的映射：

```text
用户问题
  -> memory_resolution
  -> knowledge_retrieval
  -> semantic_contract
  -> schema_retrieval / SchemaGraph
  -> intent_route
  -> query_plan
  -> template_sql + llm_sql
  -> sql_selection
  -> sql_safety_gate
  -> execution
  -> result_validation
  -> repair_attempt
```

下一步可以重点补：

- 多候选 SQL：template、LLM、example-nearest、semantic-rebuilt、static-repaired
- 候选评分：语义覆盖、字段覆盖、约束覆盖、安全校验、执行结果、结果形态
- 失败归因：把失败类型直接映射到语义资产更新建议

## 5. 规范语义层应该长什么样

一个比较规范的语义层，不应该只是“字段别名表”或“指标口径文档”，而应该是一套可治理、可验证、可编译、可被 Agent 使用的业务数据模型。

### 5.1 核心对象

建议 `Chain-AskData` 的语义层至少包含这些对象：

| 对象 | 说明 | 示例 |
|---|---|---|
| Metric 指标 | 业务关心的可计算数值 | 核销收入、支付 GMV、核销人数、客单价 |
| Dimension 维度 | 指标可以被切分的观察角度 | 门店、城市、大区、品项、新老客、渠道 |
| Entity 实体 | 分析对象或 join 粒度 | 订单、用户、门店、品项、服务 |
| Measure 原子度量 | 指标底层聚合字段 | `SUM(exe_income)`、`COUNT(DISTINCT customer_id)` |
| Time Spine 时间语义 | 时间字段、粒度、默认周期 | `executed_date`、`pay_date`、最近 30 天、本月 |
| Filter / Segment 过滤片段 | 可复用业务约束 | `is_valid = 1`、`dp = yesterday`、新客 |
| Relationship 关系 | 表之间或实体之间的关系 | 门店维表 join、品项维表 join |
| Synonym / Alias 同义词 | 自然语言到规范概念映射 | “流水/收款/支付金额” -> 支付 GMV |
| Example 示例 | 问法、SQL、结果解释样例 | TOP 门店、趋势、占比、对比 |
| Policy 策略 | 权限、安全、默认限制 | 只读、禁止全表、默认 LIMIT |

### 5.2 指标定义建议字段

一个指标至少建议包含：

```yaml
id: M001
name: 核销收入
canonical: executed_income
description: 已核销且有效订单产生的收入
business_domain: 核销
owner: 经管数据组
status: active
version: 1.0.0

calculation:
  expression: SUM(exe_income)
  source_table: dws_xxx
  measure_field: exe_income
  aggregation: sum

time_semantics:
  default_time_field: executed_date
  allowed_time_fields:
    - executed_date
  default_grain: day

required_filters:
  - is_valid = 1
  - dp = ${bizdate}

allowed_dimensions:
  - hospital
  - city
  - area
  - item
  - customer_type

required_fields:
  - exe_income
  - executed_date
  - is_valid
  - dp

aliases:
  - 核销金额
  - 核销收入
  - 消耗收入

quality_rules:
  - amount_should_not_all_null
  - top_query_requires_order_by_limit

examples:
  - question: 最近30天北京核销收入TOP5门店
    expected_template_id: metric_by_dimension_topn
```

### 5.3 语义层的判断标准

一个语义层是否合格，可以用这些问题自检：

- 指标有没有唯一 canonical id？
- 指标有没有 owner 和版本？
- 指标有没有明确计算公式？
- 指标有没有默认时间字段？
- 指标有没有必带过滤条件？
- 指标能不能声明哪些维度可切、哪些不可切？
- 字段变更后，能不能知道影响了哪些指标和 eval case？
- 指标新增后，能不能自动进入召回、规划、SQL 生成、校验？
- Agent 是否可以通过稳定 API 查询它，而不是读散落的 Markdown？

## 6. 指标新增 / 变动时，语义层应该怎么变

### 6.1 新增指标

建议流程：

```text
业务提出指标
  -> 填写指标定义草案
  -> 数据负责人补计算逻辑、源表、字段、时间口径、过滤条件
  -> 校验可切维度和 join 路径
  -> 补自然语言别名和示例问法
  -> 生成或补充 SQL 示例
  -> 加入 schema/metric retrieval eval
  -> 加入 golden query eval
  -> rebuild indexes
  -> 通过 eval gate 后发布
```

需要更新的资产：

- `knowledge/metrics/core_metrics.yaml`
- `knowledge/metrics/metric_assets.yaml`
- `knowledge/dimensions/core_dimensions.yaml`
- `knowledge/schema/core_fields.yaml`
- `knowledge/relations/table_relations.yaml`
- `knowledge/examples/demo_queries.json`
- `eval/golden_eval_set*.json`
- `eval/schema_retrieval_eval.json`
- `knowledge/generated/manifest.json`
- `knowledge/generated/indexes/*`

### 6.2 修改指标口径

口径变更比新增更危险，因为会影响历史答案和业务信任。

建议流程：

```text
提出变更原因
  -> 标记 breaking / non-breaking
  -> 新旧口径并存一段时间
  -> 给出 deprecated_by 或 supersedes
  -> 生成影响分析报告
  -> 更新 SQL 模板和语义契约
  -> 跑回归评测
  -> 更新口径解释和用户可见说明
  -> 发布新版本
```

需要记录：

- 旧口径是什么
- 新口径是什么
- 从哪天开始生效
- 旧指标是否保留
- 历史查询是否按旧口径还是新口径解释
- 哪些看板、模板、eval case 受影响

### 6.3 字段或表变更

字段变更应该触发语义层影响分析：

```text
字段新增 / 删除 / 重命名 / 类型变化
  -> schema diff
  -> affected metrics
  -> affected dimensions
  -> affected SQL templates
  -> affected golden eval cases
  -> rebuild schema index
  -> run schema retrieval eval
  -> run SQL safety tests
```

### 6.4 别名 / 业务术语变更

例如业务开始把“核销收入”叫成“消耗收入”，这不一定改变 SQL，但会影响召回和 intent。

建议更新：

- metric aliases
- field aliases
- query examples
- keyword index
- rerank text
- semantic contract tests
- memory follow-up eval

### 6.5 反馈闭环进入语义层

当前 `Chain-AskData` 已经有 `reflection`、`feedback_loop`、`eval_backfill`。建议把反馈闭环再往前推一步：

```text
用户反馈 / 执行失败 / 结果校验失败
  -> failure taxonomy
  -> repair candidate
  -> reviewed correction
  -> asset update proposal
  -> 人工审核
  -> semantic asset patch
  -> rebuild indexes
  -> eval gate
  -> promoted
```

也就是说，真正长期有价值的不是“这次 SQL 修好了”，而是“这次修复沉淀成了指标、字段、关系、示例或测试资产”。

## 7. Semantic Layer 和 Context Layer 的区别

### 7.1 一句话区别

Semantic Layer 是“业务数据口径的规范模型”。

Context Layer 是“让 LLM / Agent 正确使用这些模型和工具的上下文包”。

### 7.2 更具体地说

| 维度 | Semantic Layer | Context Layer |
|---|---|---|
| 主要目标 | 统一业务口径 | 让 Agent 在具体任务中有足够上下文 |
| 服务对象 | BI、报表、数据产品、Agent | LLM、Agent、工具调用、对话系统 |
| 核心内容 | 指标、维度、实体、关系、过滤、时间口径 | 语义层 + schema + 示例 + 工具说明 + 权限 + 历史反馈 + prompt contract |
| 稳定性 | 应该相对稳定、严格治理 | 更动态，可能随任务、用户、会话、工具变化 |
| 变更方式 | 版本化、review、测试、发布 | 可组装、可裁剪、可检索、可注入 |
| 典型问题 | “核销收入怎么算？” | “这个 Agent 现在回答这个问题需要知道什么？” |
| 输出形态 | metric spec、semantic model、SQL API | prompt context、tool context、MCP resources、retrieval package |

### 7.3 在 Chain-AskData 里的对应关系

可以这样理解：

```text
Semantic Layer
  = core_metrics
  + core_dimensions
  + core_fields
  + table_relations
  + metric_registry
  + semantic_contract

Context Layer
  = Semantic Layer
  + schema indexes
  + retrieval context
  + example queries
  + query plan contract
  + execution capabilities
  + SQL safety rules
  + memory / feedback / eval traces
```

所以语义层是 context layer 的核心底座，但 context layer 更大，包含 Agent 执行任务所需的全部上下文和能力边界。

## 8. 给 Chain-AskData 的落地优先级

### P0：把指标资产补成规范 schema

先不要追求大而全，优先把最常用 10-20 个指标补齐：

- canonical id
- owner
- calculation
- source table
- required fields
- required filters
- default time field
- allowed dimensions
- aliases
- examples
- quality rules

### P1：做指标变更影响分析

新增脚本或服务：

```text
metric change
  -> affected fields
  -> affected templates
  -> affected eval cases
  -> affected indexes
```

### P2：把 eval gate 接到语义层发布

语义层变更后自动跑：

- schema retrieval eval
- semantic contract tests
- golden query eval
- memory follow-up eval
- SQL safety tests

### P3：把 context layer 工具化

面向 Agent 暴露稳定能力：

- `search_schema(question)`
- `get_metric(metric_id)`
- `get_dimension(dimension_id)`
- `get_examples(intent_or_metric)`
- `validate_sql(sql)`
- `execute_sql_readonly(sql, database)`
- `propose_asset_update(feedback_trace)`

这一步可以参考 ktx / WrenAI / nao 的 context layer 思路，后续再演进成 MCP server。

## 9. 建议阅读顺序

1. [Cube](https://github.com/cube-js/cube)：先理解规范 semantic layer。
2. [MetricFlow](https://github.com/dbt-labs/metricflow)：再理解 metrics as code 和指标变更治理。
3. [WrenAI](https://github.com/Canner/WrenAI)：看 AI 问数时代的 open context layer。
4. [ktx](https://github.com/Kaelio/ktx)：看 executable context layer。
5. [Vanna](https://github.com/vanna-ai/vanna)：看 NL2SQL 的 training data / retrieval / correction loop。
6. [SQLBot](https://github.com/dataease/SQLBot)：看中文问数产品体验。
7. [Dash](https://github.com/agno-agi/dash) / [nao](https://github.com/getnao/nao)：看 data agent 自学习和 context build/runtime 分层。

