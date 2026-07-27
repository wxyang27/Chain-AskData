# AskData Agent 数据资产说明

本文用于面试和项目交接时解释 `data/`、`knowledge/`、`eval/` 三类目录的区别。核心结论是：

> `knowledge/` 是业务知识资产源，`data/` 是本地运行缓存和向量索引，`eval/` 是评测集与评测结果。`data/` 不是生产业务明细数据，也不是 MaxCompute 原表导出。

## 1. 三类目录的定位

| 目录 | 一句话定位 | 是否是源资产 | 是否可重建 | 面试时怎么讲 |
|---|---|---:|---:|---|
| `knowledge/` | 指标、字段、表、维度、样例 SQL 等被治理后的知识资产 | 是 | 部分可重建 | 这是项目壁垒，把数仓知识变成机器可消费资产 |
| `data/` | ChromaDB 向量库、服务日志等本地运行产物 | 否 | 是 | 这是 RAG 的本地索引缓存，不是业务原始数据 |
| `eval/` | golden case、memory case、schema recall case 和评测结果 | 是 | 结果可重跑 | 这是证明改动有效的回归评测体系 |

## 2. `/data` 里是什么

当前 `data/` 下主要有两类内容：

1. `data/chroma/`
   本地 ChromaDB 持久化目录，保存由 `knowledge/` 资产生成的 embedding、metadata 和 HNSW 向量索引。系统在线问数时，`KnowledgeSearchService` 会通过 Chroma 做 vector recall，再与 keyword、BM25、RRF、rerank 结果融合。

2. `data/uvicorn.err.log`、`data/uvicorn.out.log`
   本地 FastAPI / Uvicorn 调试日志。它们只是运行日志，不参与业务口径治理。

当前 `.env` 配置显示：

```text
EMBEDDING_PROVIDER=dashscope
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIMENSION=1024
```

因此当前主要使用的向量库目录是：

```text
data/chroma/dashscope_text_embedding_v4_1024/
```

该库当前包含 4 个 Chroma collection：

| Collection | 当前条数 | 用途 |
|---|---:|---|
| `chain_askdata_knowledge` | 895 | 综合知识块，覆盖指标、字段、表、维度、业务 playbook 等 |
| `metric_schema_collection` | 162 | 指标类资产检索 |
| `table_field_schema_collection` | 60 | 表、字段、关系类资产检索 |
| `sql_example_collection` | 13 | 样例问题和样例 SQL 检索 |

这些 embedding 的来源不是生产明细表，而是本地知识资产，包括 `knowledge/generated/`、`knowledge/metrics/`、`knowledge/schema/`、`knowledge/tables/`、`knowledge/examples/` 和 `docs/primary_knowledge/` 导入后的结构化结果。

面试时可以这样回答：

> `/data` 是本地检索层的运行缓存，核心是 ChromaDB 向量索引。真实业务数据不落在这里，真实 SQL 执行由 execution layer 路由到 MaxCompute 只读项目。`/data` 可以删除后基于 `knowledge/` 重建，所以它不是项目的源资产。

## 3. `knowledge/` 里是什么

`knowledge/` 是 AskData Agent 的业务知识层。它把业务同事口语里的“核销收入、支付金额、华北大区、门店 TOP10”等概念，整理成模型和规则都能消费的结构化资产。

当前 `knowledge/generated/manifest.json` 记录的资产规模如下：

| 资产类型 | 数量 | 说明 |
|---|---:|---|
| `metrics` | 151 | 原子指标和衍生指标 |
| `fields` | 134 | 核心字段资产 |
| `tables` | 49 | 连锁业务相关核心表 |
| `dimensions` | 10 | 常用分析维度 |
| `data_sources` | 7 | 数据源域或主题 |
| `dashboard_metrics` | 288 | 看板指标资产 |
| `business_playbooks` | 81 | 业务分析拆解方法 |
| `user_profile_fields` | 112 | 用户画像字段 |

`knowledge/` 中比较关键的分层：

| 子目录/文件 | 作用 |
|---|---|
| `knowledge/metrics/` | 指标定义、口径、别名、模板映射 |
| `knowledge/schema/` | 核心字段定义 |
| `knowledge/tables/` | 核心表结构 |
| `knowledge/dimensions/` | 城市、大区、门店、品项、渠道、新老客等维度 |
| `knowledge/relations/` | 表关系和 join key |
| `knowledge/examples/` | demo 问题和样例 SQL |
| `knowledge/generated/` | 从原始文档、Excel、YAML 合并出的结构化知识资产 |
| `knowledge/generated/indexes/` | keyword、vector、rerank、table、relation 等检索索引 JSON |

面试时要强调：

> 这个项目的核心不是 prompt，而是 `knowledge/` 中的指标口径和 schema 资产。模型不是凭空写 SQL，而是在这些可信资产约束下做规划和生成。

## 4. `eval/` 里是什么

`eval/` 是项目的评测层，用来证明每次改 prompt、语义层、检索策略、安全规则之后，链路是否真的变好。

主要包括：

| 类型 | 代表文件 | 评测目标 |
|---|---|---|
| Golden SQL Eval | `golden_eval_set_p0_v1.json`、`run_eval.py` | 问题是否路由正确、SQL 是否保留关键表字段和过滤 |
| Memory Follow-up Eval | `memory_followup_eval.json`、`run_memory_eval.py` | 多轮追问是否正确继承和改写 |
| Schema Retrieval Eval | `schema_retrieval_eval.json`、`run_schema_retrieval_eval.py` | 表、字段、关键字段、关系召回是否达标 |
| Prompt A/B Eval | `prompt_eval_before_sample10.json`、`prompt_eval_after_sample10.json` | LLM SQL 采纳率和安全门禁通过率是否提升 |
| Metric Asset Eval | `metric_asset_eval.json` | 指标解释、易混淆字段、能力边界是否清楚 |

当前可引用的评测证据：

| 评测项 | 最近结果 |
|---|---|
| LLM SQL Prompt A/B | P0 前 10 条样本生成 10/10，采纳率从 60% 提升到 80% |
| Memory P1 | 5 个 case / 13 轮，通过率 100%，resolved、memory、selected、SQL constraint 均为 100% |
| Schema Retrieval | 15 个 case 通过 14 个，critical field recall = 1.0，table recall = 0.933，field recall = 0.933 |

面试时可以这样讲：

> 我没有只凭主观感觉调 prompt，而是把典型问题沉淀成 eval case。每次改检索、语义层、SQL prompt 或安全规则，都能用同一批 case 回归，定位是 schema 召回问题、规划问题、SQL 生成问题，还是结果校验问题。

## 5. 三者如何串起来

```text
docs/primary_knowledge + reviewed YAML
  -> knowledge_importer
  -> knowledge/generated
  -> schema_indexing/build_indexes
  -> knowledge/generated/indexes
  -> ChromaDB in data/chroma
  -> online retrieval context
  -> semantic contract + schema graph
  -> QueryPlanCoT + SQL generation
  -> safety gate + execution + result validation
  -> eval regression and feedback loop
```

可以把三者理解成一条数据工程闭环：

1. `knowledge/` 负责沉淀“应该查什么、口径是什么、字段在哪张表”。
2. `data/` 负责让这些知识在运行时被快速检索。
3. `eval/` 负责验证这条链路是否真的稳定、可解释、可回归。

## 6. 哪些文件可以删，哪些不能随便删

| 类型 | 建议 |
|---|---|
| `data/chroma/` | 可删除重建，但删除后首次检索需要重新初始化向量库 |
| `data/*.log` | 可删除，属于本地运行日志 |
| `knowledge/generated/` | 不建议随便删，除非明确要从源文档和 reviewed YAML 重建 |
| `knowledge/metrics/`、`knowledge/schema/`、`knowledge/tables/` | 不要删，这是核心口径源资产 |
| `eval/golden_eval_set*.json`、`eval/memory_followup_eval.json`、`eval/schema_retrieval_eval.json` | 不要删，这是评测源资产 |
| `eval/eval_result_*.json`、`eval/memory_eval_result_*.json` | 可重跑生成，但历史结果可用于展示迭代过程 |

仓库 `.gitignore` 已经忽略 `data/`、`*.log`、`eval/eval_result_*.json`、`eval/memory_eval_result_*.json`，这也印证了 `/data` 和部分评测结果属于运行产物，而不是必须提交的源代码资产。

