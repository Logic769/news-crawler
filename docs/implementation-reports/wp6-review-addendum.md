# WP6 修复复核附录（task-61）

- 复核时间：2026-12-31 05:14–05:35（Asia/Shanghai）
- Timeline：tree=`tree-beec32e3d5753222`，任务=`wp6`，共享任务=`task-61`（已 claim → complete）
- 被审仓库：`E:\news-insight`（HEAD `2a4c55c` + 未提交工作区；起始/结束关键文件 SHA-256 前 16 位完全一致）
- 依据：`E:\news-insight\docs\implementation-reports\wp6-fix-report.md`（task-60）、原审查 `E:\news\docs\implementation-reports\wp6-review.md`、`E:\news-insight\AGENTS.md` §23、计划 WP6/§3/§6
- 约束：只读复核；未修改 `E:\news-insight` 代码/配置/测试或 `E:\news` 代码；未提交/推送；未触真实 LLM/网络/生产；临时脚本与临时 DB 均在 `%TEMP%`；唯一写入为本文件

## 1. 结论

**PASS**（无 Must；无阻断 Should；3 条非阻断文档/边角观察见 §5）。

task-60 对原审查 6 个 Must 与 8 条 Should 的修复均已独立复现通过：
- M1：WP7 缓存开启时，shadow 模式同内容第二篇 5 个 LLM 阶段全走 cache、无 LLM 调用，shadow 表 10 行、2 个 `article_ref` 各 5 行，与缓存前结果逐字段等价（忽略伪名）。
- M2：WP4 rules 模式 classify 元数据 category=`category-rules-v1`、industry=`industry-rules-v1`；缺维不伪造、不借用另一维。
- M3：cache hit 后正式 `*_engine=llm`，metadata 各阶段 engine 仍为底层 `llm` 且 `cache_hit=true`，model/prompt/confidence 保留；cache 阶段行 confidence 非空（rule_version 为空在 llm 结果下符合预期）；`cached_stage_extra` 可恢复非空 `rule_version/confidence`。
- M4：`prune.prune(days=90, dry_run=True)` 对 7–90 天窗口 shadow 行计数=1 且不删；真实 prune 删 1；直接 `db.prune_old_data` dry-run=1；`days=0` 时仍独立清理 shadow 而文章保留。
- M5：缺失 tags 预测计入 `<missing>` 错误哨兵：coverage=0.75 时 micro P=0.8、R=1.0、F1=8/9、exact=0.75，不再满分；全部缺失时 `available=false, reason=no_predictions`。
- M6：三个 backfill 在 rules 回填后正式列与 `engine_metadata_json` 均为 rules，rule_version/fallback_reason 正确，旧扁平/llm 元数据不残留；shadow 回填后 metadata 同步为 llm 并保留 model/prompt。
- Should：article_hash 映射、预测覆盖完整性门槛、canary 非法来源 fail-closed、RETENTION_DAYS<=0 独立 shadow 清理、provenance（版本/提示词/温度/文件 SHA-256）、article_ref 32 hex/HMAC、CI 补齐、缺失策略字段均实测通过。

## 2. 门禁命令与真实结果

启动器 `%TEMP%\wp6_gate.py` 在 Python 进程内 `os.environ.pop` 所有名字含 `proxy`（不区分大小写）的变量后启动子进程；实际移除 `['HTTPS_PROXY','HTTP_PROXY','NODE_USE_ENV_PROXY','NO_PROXY']`，`remaining=[]`。使用 `E:\news-insight\.venv\Scripts\python.exe -X utf8`，cwd=`E:\news-insight`。

| 门禁 | 实际命令（摘要） | 真实结果 |
| --- | --- | --- |
| 全量 pytest | 清代理后 `python -m pytest -q -p no:cacheprovider` | **872 passed in 148.68s**，exit 0（≥872；报告 129.80s，耗时差异为环境波动） |
| WP6 定向 | `pytest tests/test_wp6_routing.py` | **20 passed in 4.46s**，exit 0 |
| 评估定向 | `pytest tests/tools/test_eval_stage_strategies.py` | **9 passed in 2.29s**，exit 0 |
| ruff | `python -m ruff check app tests tools --no-cache` | **All checks passed!**，exit 0 |
| mypy | `python -m mypy app tools` | **Success: no issues found in 69 source files**，exit 0 |
| YAML lint | `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

报告 §4 的 20/9/872 计数与实测一致；新增测试为真实断言（见 §4 测试核对）。

## 3. 独立复现：M1–M6（脚本 `%TEMP%\wp6_fix_probe1..3.py`，合成数据/临时 DB，无网络/真实 LLM）

| 项目 | 关键位置 | 独立实测输出（摘要） | 结论 |
| --- | --- | --- | --- |
| M1 缓存命中 shadow | `stage_worker.py:554-589`、`stage_executors.py:1110-1437`、`stage_cache.py:285-301` | 两篇同内容不同 id、keyed ref：article0 LLM calls=`['classify','extract','relevance','tags','value']`，article1 LLM calls=`[]`；`shadow_total=10, refs_ok=True, per_ref=[5,5], ref_len=[32]`；两篇每篇 stage 计数 `{classify:2, relevance:1, tags:1, value:1}`；忽略 ref 后两篇行内容完全相同 `cache_shadow_equivalent_ignoring_ref=True`；`shadow_redaction_hits=[]`、无 evidence 列；config hash 在 legacy/shadow/rules 三模式互不相同 | 通过 |
| M2 分维元数据 | `stage_routing.py:177-228` | WP4 rules worker、cache 关闭：正式 `category_engine=rules, industry_engine=rules`；metadata category=`('rules','category-rules-v1','rules_mode')`、industry=`('rules','industry-rules-v1','rules_mode')`；缺 industry engine 时 meta 仅 `['category']`，缺 category engine 时仅 `['industry']` | 通过 |
| M3 cache engine/版本保留 | `stage_routing.py:125-154,229-272`、`stage_executors.py:1110-1437`、`stage_worker.py:563-589,636-649` | cache hit 篇正式 `llm llm llm llm llm`；metadata classify category/industry=`('llm', cache_hit=True, 'fake-wp6-model', prompt, 0.9/0.8)`，relevance=`('llm',True,'fake-wp6-model','relevance-689b7b53',0.8)`，tags=`('llm',True,...,0.9)`，value=`('llm',True,...,0.35)`；stage runs `classify/relevance/tags/value` engine=cache 且 confidence=0.9/0.8/0.9/0.35 非空；cache `meta_json` 含 wp6.engine=llm/model/prompt/confidence；直接 `cached_stage_extra`（rules meta）恢复 `rule_version=relevance-rules-v1, confidence=0.7`，metadata cache_hit=True，shadow_rows=1 | 通过 |
| M4 prune dry-run/真删 | `prune.py:105-156`、`db.py:2787-2816,2989-3025` | 2 行 shadow（10 天前 + 新行）：`wrapper_dry=1` 且 dry 后仍 2 行；`direct_dry=1`；`wrapper_real deleted=1`，余 1 行 | 通过 |
| M4 独立 shadow 清理（RETENTION<=0） | `prune.py:21-29,159-207` | `retention_days=0, shadow=7`、1 条 10 天前 shadow + 1 篇 2020 文章：dry `skipped=True, deleted_shadow=1, rows=1, articles=1`；real `skipped=True, deleted_shadow=1, rows=0, articles=1` | 通过 |
| M5 缺失 tags 计分 | `eval_stage_strategies.py:293-396` | gold tags 总数 4、缺第 4 行 tags 预测：`present=3 missing=1 coverage=0.75 policy=missing_prediction_counted_as_wrong_sentinel P=0.8 R=1.0 F1=0.888889 exact=0.75`；`per_tag['<missing>']={'support':0,'pred_count':1,'precision':0,'recall':0,'f1':0}`；全部行缺 tags → `available=False, reason=no_predictions, coverage=0.0` | 通过 |
| M6 backfill 元数据 | `db.py:1193-1241`、`backfill_relevance.py:140-168`、`backfill_industries.py:129-158`、`backfill_value.py:255-277` | rules 回填：`engines={'rules':1}` ×3，正式 `rules rules rules`；metadata `classify.industry=('rules','industry-rules-v1','rules_mode')`、`relevance=('rules','relevance-rules-v1','rules_mode')`、`value=('rules','value-rules-v1','rules_mode')`；metadata 中无 `llm` 残留，旧扁平 `category/industry` 键已清理。shadow 回填：正式 `llm llm llm`，metadata 三阶段 engine=llm、model=`fake-wp6-model`、prompt 非空；shadow 3 行，ref 长度 32，无正文/标题/URL/article_id 泄漏 | 通过 |

## 4. 独立复现：关键 Should

| Should | 独立实测输出（摘要） | 结论 |
| --- | --- | --- |
| article_hash 预测键映射 | 4 条预测用 article_hash 键 + 1 条未知键：`prediction_key_map={'mapped_article_hash_keys':4,'unmatched_prediction_keys':1}`，`prediction_rows=4`，`category coverage=1.0, accuracy=0.75`；record_id 与 article_hash 指向同一记录但 payload 冲突时抛 `EvalError 预测键冲突...rec-0001` | 通过 |
| 预测覆盖完整性门槛 | 500 条合格结构 gold + 仅 1 行预测：`acceptance=False`，blockers 含 `prediction_rows_incomplete:llm` 及 5 个 `prediction_coverage_incomplete:llm:<stage>`（category coverage=0.002）；500 行全阶段预测：`acceptance=True, blockers=[], 5 阶段 coverage 均=1.0` | 通过 |
| canary 非法来源 fail-closed | `CLASSIFY_ENGINE_MODE=rules, CLASSIFY_CANARY_SOURCES='bad\nentry', STAGE_ENGINE_CANARY_SOURCES='src-a'`：classify sources 为含 NUL 哨兵元组，route `primary=legacy, reason=invalid_canary_sources`（不回落全局 src-a）；全局非法同样 legacy/invalid_canary_sources；合法 `src-a` → `primary=rules, canary_matched` | 通过 |
| provenance | CLI `--baseline-version llm-v9 --prompt-version prompt-v7 --temperature 0.15 --slice-map --value-targets`：provenance baseline 字段正确；gold/baseline_pred/slice_map/value_targets 的 SHA-256 与独立计算全部 `True`；`snapshot_hash == dataset.snapshot_hash`；输出 JSON 不含临时目录路径；`--temperature nan` 返回 2 | 通过 |
| CI 补齐 | bootstrap=50：category per-class precision/recall `ci_low` 非空、tags `macro_precision/recall` `ci_low` 非空、relevance `exact_match` `ci_low` 非空（全部 True） | 通过 |
| 缺失策略显式化 | 5 阶段均输出 `missing_policy`：category/industry=`missing_or_null_prediction_is_null_class`，relevance=`missing_prediction_penalised_as_100_for_MAE_excluded_from_ranking`，tags=`missing_prediction_counted_as_wrong_sentinel`，value=`missing_or_null_band_is_null_class_value_score_excluded_from_numeric_pairs`；notes 写明各阶段口径 | 通过 |
| article_ref 强度 | 默认 `article_ref('x'*32)` 为 32 hex 且等于 `sha256('article:'+id)[:32]`；带 key 等于 HMAC-SHA256 前 32 hex，与默认不同；缓存命中实测 keyed ref 均为 32 位且与独立 HMAC 计算集合相等 | 通过 |
| 合成自测 | CLI `--bootstrap 20` exit 0：`builtin_synthetic, acceptance_eligible=False, blockers=20`（含 `prediction_coverage_incomplete:synthetic_rules_candidate:relevance`），relevance coverage=0.916667 | 通过 |

## 5. 残余风险 / 非阻断观察

1. **验收前置阻塞仍在（与报告 §5 一致，不计代码 Must）**：真实 500+ 篇人工盲标冻结 test、冻结真实 LLM baseline 预测、真实数值 value targets、业务非劣/自动回滚阈值、线上 canary 观察周期均未提供；不能在真实 gold 上宣称质量达标/降本/canary 通过。未触生产/真实 LLM/网络/模型。
2. **文档小项（非阻断）**：`app/shadow_results.py:4` 模块 docstring 仍写 “irreversible article pseudonym”，而同文件 `article_ref()` 与 AGENTS/README 已改为“去标识化/哈希伪名（无密钥时已知 article_id 可确认）”，建议同步措辞；`AGENTS.md:880` 写 `ANALYSIS_SHADOW_RETENTION_DAYS` 范围 “7-3650”，`app/settings.py:377-378` 实际为 1–3650（默认 7），建议修正。
3. **显式 null 预测的边角观察（非本轮要求、非阻断）**：`_payload_presence` 以字段键存在判定 present；例如 `{"relevance": null}` 会计入 coverage=1.0 且 `missing=0`（但 MAE 按 100 惩罚、排名指标仅用有效值，`mae_present_count/ranking_present_count` 为 0），`{"tags": null}` 等价空集合预测。若未来要求“显式 null 也按缺失处理”，可将 presence 判定收紧为有效值存在并补测试；本轮不阻塞。
4. **`snapshot_hash` 口径**：`_gold_snapshot_hash` 仅哈希 `record_id/article_hash` 列表，不含 gold 标签/注释内容；完整数据文件内容已由 `provenance.inputs.gold` 的 SHA-256 覆盖，因此不影响本轮的快照可追溯性，仅提示两者语义不同。

## 6. 测试与报告真实性核对

- `tests/test_wp6_routing.py` 20 项与 `tests/tools/test_eval_stage_strategies.py` 9 项均真实通过；覆盖了新增的 cache 命中 shadow/metadata、分维 projection、缺失 tags、article_hash 映射、覆盖门槛、provenance、canary fail-closed、RETENTION=0 shadow 清理、backfill metadata 等断言。
- 全量 872 passed、20/9 定向、ruff、mypy 69 files、yaml 2 files 与报告 §4 一致（仅全量耗时 148.68s 与报告 129.80s 有环境差异）；未发现测试弱化或空壳断言。
- 审查起止 WP6 关键文件哈希完全一致（`stage_routing.py 479F473F3B3A61BA`、`shadow_results.py 5894120D90280721`、`stage_executors.py 96E3DC3F6C57A9B7`、`stage_worker.py EAAC4D16AD1B32C9`、`stage_cache.py D1CA1CED36A3B4C5`、`db.py 0FA3F4E8A51AEFCA`、`prune.py 554BE86651CE5A42`、`backfill_relevance.py DB18A91D46A1C743`、`backfill_industries.py 418AF510E434E888`、`backfill_value.py A956587F3FB2E73A`、`eval_stage_strategies.py 5B29E8C0A62074CE`、`tests/test_wp6_routing.py 4377E53BB72E76D0`、`tests/tools/test_eval_stage_strategies.py B4F2AC6C8D98DD70`）。

## 7. 复现命令速查

```powershell
# 门禁（启动器内部先 pop 所有含 proxy 的大小写环境变量并断言清空）
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m pytest -q -p no:cacheprovider
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m ruff check app tests tools --no-cache
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m mypy app tools
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' tools/yaml_lint.py
# 独立复现（临时 DB，无网络/真实 LLM）
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_fix_probe1.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_fix_probe2.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_fix_probe3.py'
```

