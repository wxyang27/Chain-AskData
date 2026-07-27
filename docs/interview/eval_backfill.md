# AskData Reflection Eval Backfill

## 1. 目标

eval 回灌的目标不是把线上失败样本直接写进正式评测集，而是把 Reflection 层发现的失败沉淀成可审核的候选样本。

当前链路：

```text
Execution / Result Validation / Safety Gate
  -> FailureTaxonomy
  -> RepairPolicy
  -> EvalBackfillWriter
  -> eval/reflection_backfill_candidates.jsonl
  -> 人工审核
  -> golden / memory / schema retrieval eval
```

这样设计有两个好处：

1. 避免把错误 SQL 或错误口径自动固化进 golden eval。
2. 每个失败样本都带有 failure_type、raw_signal、owner_module、repair_strategy，方便后续复盘和批量归因。

## 2. 回灌产物

默认写入：

```text
eval/reflection_backfill_candidates.jsonl
```

每一行是一个候选 case，核心字段包括：

| 字段 | 含义 |
|---|---|
| `candidate_id` | 基于问题、失败信号、template_id 生成的稳定 ID |
| `status` | 默认为 `candidate`，表示待审核 |
| `original_question` | 用户原始问题 |
| `resolved_question` | memory 改写后的问题 |
| `failure_types` | 标准化失败类型，如 `sql_schema_error` |
| `failure_findings` | 原始信号、来源、归因模块、严重程度 |
| `repair_strategy` | 当前选择的修复策略 |
| `repair_steps` | 策略对应的执行步骤 |
| `sql_source` | 失败 SQL 的来源，如 `llm` / `template` |
| `failed_sql_preview` | 失败 SQL 摘要 |
| `suggested_eval_type` | 建议进入哪类 eval |
| `suggested_case` | 可人工整理进正式 eval 的 case 草稿 |

## 3. 三类 eval 的分流

| failure_type | suggested_eval_type | 说明 |
|---|---|---|
| `memory_base_error` / `delta_parse_error` / `feishu_entry_error` | `memory_followup` | 追问、引用、会话上下文类问题 |
| `retrieval_recall_error` / `sql_schema_error` | `schema_retrieval` | schema 召回、字段错误、表字段证据不足 |
| 其他 SQL/语义/结果校验失败 | `golden_sql` | 常规 NL2SQL golden case |

## 4. 如何开启

默认关闭，避免本地测试或演示时产生文件。

```powershell
$env:REFLECTION_EVAL_BACKFILL_ENABLED='true'
$env:REFLECTION_EVAL_BACKFILL_PATH='eval/reflection_backfill_candidates.jsonl'
```

然后运行 API 或 pipeline。如果 `repair_attempt` 被触发，返回 payload 中会出现：

```json
{
  "eval_backfill": {
    "enabled": true,
    "written": true,
    "candidate_id": "REFL_xxxxxxxxxxxx",
    "path": "eval/reflection_backfill_candidates.jsonl",
    "reason": "written",
    "suggested_eval_type": "schema_retrieval"
  }
}
```

重复失败样本不会重复写入，writer 会根据 `candidate_id` 返回：

```json
{
  "written": false,
  "reason": "duplicate_candidate"
}
```

## 5. 面试讲法

可以这样讲：

> 我没有把 Reflection 只做成异常处理，而是做成了闭环资产生产机制。一次失败会先被标准化成 failure_type，再映射到不同 repair_strategy；同时系统会生成 eval backfill candidate，带着原始问题、失败信号、SQL 来源、修复策略和建议评测类型。候选样本不会直接污染 golden，而是进入 jsonl 待审核区，审核后再补入 golden、memory 或 schema retrieval eval。这样项目能从失败中持续补测试集，也能统计哪类失败最值得优先治理。

## 6. 当前代码位置

```text
app/reflection/eval_backfill.py
app/askdata_pipeline/pipeline.py
tests/test_eval_backfill.py
```
