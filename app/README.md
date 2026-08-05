# app 模块导览

`app/` 是 Chain-AskData 的在线问答主链路。当前项目不是把 LLM 直接接到 SQL，而是把自然语言取数拆成一条可观测、可回退的 Text2SQL Pipeline。

## 一句话主链路

```text
API / Web
  -> AnswerComposer
  -> AskDataPipeline
  -> Memory Resolution
  -> Knowledge Retrieval
  -> Semantic Contract
  -> Schema Retrieval / SchemaGraph
  -> Intent Route
  -> QueryPlanCoT
  -> Template SQL + LLM SQL
  -> SQL Safety Gate / Static Repair
  -> MCP Router / Execution
  -> Result Validation / Repair Attempt
  -> QueryResponse
```

## 入口层

| 模块 | 职责 |
|---|---|
| `main.py` | 创建 FastAPI 应用，挂载 API / Web / static |
| `api/` | 对外 REST API，核心入口是 `/api/query` |
| `web/` | 轻量调试页面路由 |
| `answer/` | 响应组装层，把 PipelineRunResult 转成 QueryResponse |

`answer/` 不再负责主链路编排。主链路已经收敛到 `askdata_pipeline/`。

## 编排层

| 模块 | 职责 |
|---|---|
| `askdata_pipeline/objects.py` | PipelineRunResult、PipelineTrace、PipelineStageLog |
| `askdata_pipeline/pipeline.py` | AskDataPipeline 主编排，每个 `_stage_*` 对应一个可观测阶段 |

`askdata_pipeline/` 是项目骨架核心：它定义一个问题进入系统后依次经过哪些阶段，以及每个阶段如何写入 trace。

## 记忆与追问层

| 模块 | 职责 |
|---|---|
| `memory/conversation.py` | 统一封装短期记忆和显式长期记忆，供入口层在每轮问答前后读写上下文 |
| `memory/storage.py` | SQLite 存储原始消息、摘要和长期记忆 |
| `memory/short_term.py` | 按 `user_id + session_id` 维护滑动窗口，并在窗口溢出后异步生成摘要 |
| `memory/long_term.py` | 只在用户显式保存时写入个人长期记忆，并支持向量召回 |
| `followup/resolver.py` | 在检索前做追问补全，把“那上海呢 / 本周呢 / top3 / 公域呢”解析为完整问题 |

记忆层只负责提供上下文，不直接改 SQL。追问补全由 `FollowUpResolver` 在 `memory_resolution` 阶段完成；语义约束和 SQL 约束仍由后续 `semantic_contract`、模板 SQL、LLM SQL 和 Safety Gate 消费。

## 检索层

| 模块 | 职责 |
|---|---|
| `schema_indexing/` | 离线 schema index 构建与加载，连接知识导入和 Chroma 构建 |
| `knowledge_indexer/` | 通用 RAG 检索，融合知识块、字段、指标、样例和风险信息 |
| `schema_retrieval/` | AskData 风格 Schema 检索入口，把检索结果转成 SchemaGraph |
| `schema_graph/` | 构建可给 CoT/SQL 使用的结构化 Schema 子图，并补全依赖字段 |

这几层的关系：

```text
knowledge_indexer 负责召回证据
schema_indexing 负责构建/读取离线索引
schema_retrieval 负责选择相关 schema
schema_graph 负责组织成可用的表字段关系图
```

## 规划层

| 模块 | 职责 |
|---|---|
| `cot_planning/` | 判断意图、归一语义契约、生成 QueryPlan，并接入 QueryPlanCoT |
| `metric_registry/` | 指标口径注册与读取 |

规划层解决的问题不是写 SQL，而是先判断：

- 用户到底是不是在取数。
- 这是什么业务域。
- 需要哪些指标、维度、过滤条件。
- 哪些字段是高风险必需字段。

## SQL 层

| 模块 | 职责 |
|---|---|
| `sql_generation/` | SQL 生成层，包含确定性模板 SQL 与 LLM SQL |
| `sql/` | SQL safety gate / validator / repairer |
| `execution/` | SQL 执行层接口，包含本地 MCP 风格 database router，支持 disabled/mock/sqlite/maxcompute |
| `reflection/` | 执行结果校验、失败归因与修复策略，把执行反馈转成 reflection/repair/fallback 动作 |

当前策略是双轨：

```text
Template SQL 始终可用
LLM SQL 只有通过 Safety Gate 才被采用
失败时回退到 Template SQL
Execution 默认 disabled；本地调试可切 mock 返回样例结果
MCP Router 根据 `database` 找已注册 executor，未注册数据库直接 blocked
Result Validation 负责检查执行失败、空结果、列缺失、全 NULL 和 TOP 形态
Repair Attempt 负责静态修复和模板回退
```

## 模型与配置层

| 模块 | 职责 |
|---|---|
| `llm/local_client.py` | OpenAI-compatible Chat Client |
| `cot_planning/query_plan_cot_generator.py` | QueryPlanCoT 生成与修复 |
| `cot_planning/query_plan_cot_validator.py` | QueryPlanCoT 本地约束校验 |
| `model_clients/` | Embedding / Rerank 抽象接口，预留 DashScope 切换 |
| `core/config.py` | 环境变量配置 |

`model_clients/` 当前主要是 Embedding / Rerank 接口抽象；SQL 执行接口收敛在 `execution/`，便于讲清“生成 SQL”和“执行 SQL”的边界。

## 资产层

| 模块 | 职责 |
|---|---|
| `assets/` | YAML / JSON 资产加载 |
| `knowledge_importer/` | 从 Word / Excel / reviewed yaml 导入结构化知识 |
| `models/` | Pydantic API 模型和 QueryPlan 数据结构 |

## 新手阅读顺序

建议按这个顺序读代码：

1. `api/routes.py`：看请求如何进入系统。
2. `answer/composer.py`：看最终响应如何组装。
3. `askdata_pipeline/pipeline.py`：看完整主链路。
4. `askdata_pipeline/objects.py`：看 trace 和 run result。
5. `memory/conversation.py` 和 `followup/resolver.py`：看短期上下文如何进入追问补全。
6. `schema_indexing/README.md`：看离线索引层。
7. `schema_retrieval/askdata_style_retriever.py`：看 SchemaGraph 如何生成。
8. `cot_planning/planner.py`：看 QueryPlan / CoT 如何生成。
9. `sql/README.md`：看 SQL 为什么能被采纳、修复或拒绝。
10. `execution/factory.py`：看 `MCPExecutionRequest` 如何按 database 路由到 executor。

## 开发者速读

主链路的核心边界是：记忆层负责补齐“当前问题是什么”，语义层负责把问题变成标准指标和维度约束，检索层负责给出可信 schema 证据，规划层负责生成可审计 QueryPlan，SQL 层负责生成候选并过门禁，执行层只消费已校验的 `database + sql`，Reflection 负责把执行反馈转成可归因、可修复、可回灌的结果。
