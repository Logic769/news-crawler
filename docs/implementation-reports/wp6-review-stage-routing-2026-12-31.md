# WP6 独立只读审查报告：分阶段引擎路由、shadow 与离线评估

- 审查时间：2026-12-31 04:12–04:48（Asia/Shanghai）
- Timeline：tree=`tree-beec32e3d5753222`，任务=`wp6`，共享任务=`task-59`（已 claim）
- 审查对象：`E:\news-insight` 工作区（HEAD `2a4c55c`，含既有未提交 WP1–WP10 改动与 WP6 增量）
- 依据：`E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` §3/WP6/§6；`E:\news-insight\docs\implementation-reports\wp6-report.md`；WP4/WP5/WP7/WP8/WP10 复核报告；`E:\news-insight\AGENTS.md` §23
- 约束：只读审查；未修改 `E:\news-insight` 或 `E:\news` 任何代码/配置/生产/提交；未调用真实 LLM/网络；临时脚本和临时 DB 全部在 `%TEMP%`；唯一写入为本文件
- 快照：审查开始与结束（04:12 与 04:46）19 个 WP6 关键文件 SHA-256 前 16 位完全一致（如 `stage_routing.py 4287ED91D27EFCEB`、`pipeline.py CE342883A37481E0`、`stage_executors.py 52C9A8B18C88AFC4`、`stage_worker.py 440D3172CC0BB322`、`eval_stage_strategies.py 5CFDAE98BA69C14C`、`tests/test_wp6_routing.py 799FF04C7369F854`），审查期间无并行改动

## 1. 结论

**CHANGES REQUIRED（6 个 Must-fix，8 条 Should/观察）。**

门禁全绿、legacy 默认与 shadow 正式输出等价、shadow 脱敏/写入失败隔离、canary/回滚、other 短路、评估器手算指标与合成自测均经独立脚本复现通过。但独立故障/边界复现发现以下 WP6 核心语义问题：

1. **M1**：WP7 阶段缓存（默认开启）命中时，shadow 模式不再写入该文章的 shadow 行——同内容第二篇文章全部走 cache，shadow 覆盖缺失；与“shadow 候选只在影子模式记录”及 WP7 兼容要求冲突。
2. **M2**：WP4 投影路径 `build_projection_metadata` 把 classify 的 category/industry 两维都套用 stage 行的单一 `rule_version`；实测 rules 模式下 industry 元数据被记为 `category-rules-v1`（应为 `industry-rules-v1`），且缺一维时会把另一维的 engine 套到缺失维度上。
3. **M3**：WP7 cache hit 时 `analyzed_articles.engine_metadata_json.value.engine` 被记为 `cache`（正式 `value_engine=llm`），且 cache 行 `rule_version=''`、`confidence=NULL`；可追溯元数据与正式字段矛盾。
4. **M4**：`prune.py` 的 dry-run 分支调用 `db.prune_old_data` 时**未传** `shadow_retention_days`；实测 10 天前的 shadow 行，正确 shadow 保留期 7 天的 dry-run 应计 1、直接调用计 1，而 `prune.prune(..., dry_run=True)` 计 **0**，随后真实 prune 却删除 1——dry-run 与真实清理不一致，且与报告/AGENTS “计入 dry-run 计数”描述不符。
5. **M5**：评估器把“缺失 tags 预测”的行当作空集合预测；实测覆盖 3/4（coverage=0.75）时，恰好漏掉空标签 gold 行即可得到 `micro_f1=1.0`、`exact_match=1.0`，违反缺失预测不静默、不得虚高验收指标的要求。
6. **M6**：`backfill_relevance` / `backfill_industries` / `backfill_value` 在 rules/shadow 路由下只更新正式列，不更新 `engine_metadata_json`；实测规则回填后正式列为 `rules/rules/rules`，元数据仍为 `{"relevance":{"engine":"llm"},"industry":{"engine":"llm"}}`（或为空），追溯信息与实际引擎矛盾。

真实 500 篇人工 gold、冻结 LLM 基线、业务非劣阈值与线上 canary 观察仍是验收前置阻塞（报告 §6 已如实披露），不计为代码 Must；本轮未触生产/真实 LLM。

## 2. 门禁命令与真实结果

统一用 `%TEMP%\wp6_gate.py` 启动：在 Python 进程内 `os.environ.pop` 掉所有名字含 `proxy`（不区分大小写）的变量后启动子进程，并断言剩余为空；实际移除 `['HTTPS_PROXY','HTTP_PROXY','NODE_USE_ENV_PROXY','NO_PROXY']`，`remaining=[]`。使用 `E:\news-insight\.venv\Scripts\python.exe -X utf8`，cwd=`E:\news-insight`。

| 门禁 | 实际命令（摘要） | 真实结果 |
| --- | --- | --- |
| 全量 pytest | 清代理后 `python -m pytest -q -p no:cacheprovider` | **861 passed in 147.13s**，exit 0（≥861；报告 861/153.98s 一致，耗时差异为环境波动） |
| WP6 定向 | 同环境 `pytest tests/test_wp6_routing.py` | **13 passed in 2.69s**，exit 0 |
| 评估定向 | 同环境 `pytest tests/tools/test_eval_stage_strategies.py` | **5 passed in 2.14s**，exit 0 |
| ruff | `python -m ruff check app tests tools --no-cache` | **All checks passed!**，exit 0 |
| mypy | `python -m mypy app tools` | **Success: no issues found in 69 source files**，exit 0 |
| YAML lint | `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

报告 §3 门禁数字与实测一致；WP6 测试确实为 13+5=18 项（AGENTS §23 第 883 行写 `12 项`，为文档小误差）。

## 3. 独立复现：通过的 WP6 行为

脚本：`%TEMP%\wp6_probe1.py`、`wp6_probe2.py`、`wp6_probe3.py`、`wp6_probe4.py`、`wp6_probe5.py`、`wp6_probe6.py`（合成数据、临时 DB；未回显真实正文/密钥）。

| 场景 | 独立实测输出（摘要） | 结论 |
| --- | --- | --- |
| legacy 默认与 shadow 正式输出等价 | 同一 FakeLLM 分别跑 legacy/shadow 两个独立 DB，4 篇 `analyzed=4, errors=0`；LLM calls 排序完全一致（每篇 classify/relevance/tags/value/extract 各一次）；18 个正式列 `formal_diff_cols=[]`；`tags_equal=True`；`values_equal=True` | 通过 |
| shadow 行数量/内容 | legacy shadow 0 行；shadow 20 行（classify 8、relevance 4、tags 4、value 4）；candidate_engine=rules，版本为 5 个 rule version；`analysis_shadow_results` 不含 title/url/body/article_id/evidence 列 | 通过 |
| shadow 脱敏 | 全 4 篇文章逐篇检查：所有 title/url/body 前缀/article_id 在 shadow 表 JSON 中 `sensitive_hits=[]`；`article_ref` 恰为 16 位十六进制伪名、`ref_equals_id=False`、`refs_match=True`；`baseline_value_json`/`candidate_value_json` 键集合仅 `{label,confidence,score,tags,value_score,value_band}`，无正文/证据/prompt | 通过（伪名强度见 S6） |
| shadow 写入失败不阻断 | 在临时库建 `BEFORE INSERT ... RAISE(ABORT)` 触发器（真实 SQLite 异常，非 monkeypatch）后跑 shadow 批：`analyzed=4, errors=0, articles=4, shadow=0`；主事务完整提交 | 通过 |
| rules 模式与回滚 | rules 全开：LLM calls 仅 `['extract',...]`（4 个 WP6 阶段均不调用 LLM）；正式 engine 为 rules（other 篇 value=deterministic）；metadata 中 `relevance/tags/value` 均 `rule_version=*-rules-v1, fallback_reason=rules_mode`；shadow=0。改回 legacy 重分析 `force=True` 后 4 篇全部回到 llm，shadow 仍 0 | 通过 |
| canary 确定性分桶/来源/阶段独立 | 独立按 `sha256('wp6:'+stage+':'+article_id)[:8] % 10000 / 100` 重算 2000 条完全一致；20,000 条在 25% 阈值下选中比例 0.2459；同 id 重复稳定；classify/tags 分桶不同；来源白名单命中 rules、未命中 legacy；仅 classify 开 rules 时 relevance 仍 legacy；shadow 路由 `primary=legacy, shadow=True, canary_applied=True`；改 legacy 即 `reason=legacy` | 通过 |
| other 价值分短路 | `value_engine_mode=rules` 与 `shadow` 两种：分类 other 时 LLM 调用仅 `['classify','relevance']`（tags 走 other 规则、value 不调 LLM）；`value_engine=deterministic`；`scoring_mode=other_cap_short_circuit`；value metadata `fallback_reason=other_cap_short_circuit`；shadow 行只有 relevance/tags、无 value；tags shadow 复用 baseline hits 未重复规则 | 通过 |
| shadow 保留期真实清理 | `shadow_retention_days=7` 时直接 `db.prune_old_data` dry-run 计 1、real 删 1；`prune.prune(..., days=90)` 真实删除 1 行（10 天前 shadow 行） | 真实清理通过（dry-run 见 M4） |
| 评估器手算指标 | 4 条冻结合成 gold：category acc=0.75、macro_f1=0.733333、混淆矩阵正确；industry acc=1.0；tags micro F1=0.75/exact=0.75；relevance MAE=42.5（缺失按 100 惩罚）、mae_non_null=23.3333、coverage=0.75、Spearman=0.5、Kendall=0.3333、MRR=0.5；value band acc=0.5、band_mae=0.3333、数值目标 MAE=0.0；CI 存在；输出 JSON 无 `sentinel-body` | 通过 |
| 合成自测 | CLI `--bootstrap 20` exit 0：`kind=builtin_synthetic, acceptance_eligible=false, final_report_eligible=false, blockers=19`（含 synthetic/sample/source/层级不足）；relevance coverage=0.916667；输出 JSON/MD 无 synthetic 正文 sentinel | 通过 |
| 评估门槛（正常 500） | 500 条、50 来源、每来源 10、每层≥10 的合成结构性 gold：`acceptance_eligible=True, blockers=[]` | 通过（预测覆盖率缺口见 S2） |
| 重分析与 value 版本 | `tests/test_wp6_routing.py::test_value_version_retention_and_latest_materialization` 及全量测试通过：旧 `score_version` 保留，可 `get_value_score(score_version=...)` 查询，物化列/API 取最新 value-v2 | 通过 |

## 4. Must-fix（均附独立复现证据）

### M1 WP7 阶段缓存命中导致 shadow 模式下整篇文章不写 shadow 行

- 位置：`app/stage_worker.py:553-571`（cache_hit 分支构造 `StageExecutionResult` 时未设置 `extra`/shadow 候选）；`app/stage_worker.py:390-421` 仅透传 `execution.extra.get('shadow_rows')`；`app/stage_queue.py:818-824` 只有在传入 shadow_rows 时才写表；`app/stage_executors.py:456-509, 571-589, 742-771, 939-959` 候选只在正常执行路径计算；`app/stage_cache.py:410-427` 缓存仅限 primary llm（非 degraded），默认开启见 `app/settings.py:486`（`STAGE_CACHE_ENABLED` 默认 True）。
- 复现（`%TEMP%\wp6_probe3.py`，settings：live + stage_cache_enabled=True + 四个阶段均 `shadow`）：先 ingest 文章 c 并跑 worker，再 ingest 同内容、不同 article_id 的文章 d 并跑 worker；结果：
  - `shadow_cache: total_rows=5 distinct_refs=1 expected_refs=['984dc577b2af7beb','b32c25a47f1872b9'] d_ref_present=False llm_d_calls=[] route_d=True`
  - d 的 stage runs 全为 `cache`：`[('classify','cache'),('embedding','local'),('extract','cache'),('normalize','cache'),('relevance','cache'),('tags','cache'),('value','cache')]`；d 的 canary route 明确为 shadow=True。
- 影响：默认缓存开启时，重复/同内容文章在 shadow 模式下完全不产生任何 shadow 对比行（不报错、无日志），影子覆盖率系统性偏向首次出现的文章，无法据此计算各阶段一致性/覆盖率/节省比例；报告 §2.2“shadow 行写入/隔离”和 AGENTS §23“shadow 候选”均未披露此交互。
- 建议修复：cache hit 分支在 `route.shadow` 时从 cached result 重建 shadow 候选（规则候选计算无需 LLM），或把 shadow 候选随缓存 result/meta 保存并在命中时恢复；也可在 shadow 模式下让受影响阶段跳过内容缓存；补充“WP7 cache 开启 + shadow + 同内容第二篇必须写 shadow 行”的回归测试（当前 `test_stage_worker_persists_shadow_rows...` 只测单篇、无 cache 命中）。

### M2 WP4 投影的 classify 元数据维度归属错误（industry 被记成 category-rules-v1）

- 位置：`app/stage_routing.py:188-210` `build_projection_metadata` 在 classify 维度循环中，对 category 与 industry 两个维度都使用 `rule_version=str(classify_row.get('rule_version') or '')`；而 `app/stage_executors.py:447-455` 的 stage 级 `rule_version` 在两维都 rules 时固定优先取 `category-rules-v1`；第 196 行 `engine = str(classify_res.get(engine_key) or classify_row.get('engine') or '')` 在某维度未产出时会把另一维/阶段行的 engine 套到缺失维度。
- 复现（`%TEMP%\wp6_probe4.py`，WP4 worker，`classify_engine_mode=rules`，缓存关闭，FakeLLM 仅 extract 调用）：
  - `meta_classify.industry.rule_version == 'category-rules-v1'`（同时 category 也为 `category-rules-v1`；预期 industry 为 `industry-rules-v1`）；`meta_classify.industry.engine='rules', fallback_reason='rules_mode', confidence=0.35`。
  - stage 行 `classify.rule_version='category-rules-v1'`（stage 级可选代表值，但不应扩散给 industry 维元数据）。
- 影响：rules 模式下 WP4 路径的 `analyzed_articles.engine_metadata_json.classify.industry.rule_version` 全部错标为 category 规则版本，无法据此追溯真实规则版本；缺一维词表时会伪造不存在维度的 engine。
- 建议修复：在维度循环内按 `rule_version_for('classify', dim)` 且仅当 `dim_engine == 'rules'` 时填版本；镜像版本用 `res` 中该维 engine（不要用 row.engine 回填缺失维度）；补 WP4 rules 模式 industry 元数据断言（现有 `test_stage_executor...` 只测 pipeline/legacy，worker test 只检查 engine/confidence）。

### M3 WP7 cache hit 时 value 元数据 engine 被记为 `cache`，正式引擎仍是 `llm`

- 位置：`app/stage_routing.py:213-241` 的 `('value','value_engine','value_score')` 分支；`score_article_value` 返回的 payload 使用 `engine` 键（`app/valuation.py:570-582`）而非 `value_engine`，因此 `res.get('value_engine')` 为 None，回落到 `row.get('engine')`；cache hit 行的 `engine` 被 `app/stage_worker.py:563` 设为 `'cache'`。同时 `build_stage_metadata`（`app/stage_routing.py:139,141`）在 engine != llm 时丢弃 `model_version`/`prompt_version`；cache hit 行 `rule_version=''`、`confidence=NULL`（`%TEMP%\wp6_probe3.py` 的 `b_runs` 已显示）。
- 复现（`%TEMP%\wp6_probe3.py`，同内容第二篇 b 命中 WP7 缓存）：
  - 正式列：`category_engine=llm, relevance_engine=llm, tag_engine=llm, value_engine=llm`
  - `engine_metadata_json`：`classify=(llm,llm), relevance='llm', tags='llm', value='cache'`（预期 value 也为 `llm`，并保留 model_version）。
  - `analysis_stage_runs` cache 行：`('classify','cache','',None) ... ('value','cache','',None)`。
- 影响：`engine_metadata_json` 是 WP6 的核心可追溯产物；cache 命中后 value 阶段记录了不存在的引擎名 `cache`，且丢失模型/提示词版本及 stage 行 rule_version/confidence，监控/审计按 engine 聚合会错分。
- 建议修复：value 元数据优先从结果 payload 的 `engine` 取值（并让 build_stage_metadata 对 `cache` 使用结果真实 engine 或显式保留 cached_engine）；把 rule_version/confidence/model/prompt_version 随缓存 meta 保存并在 cache hit 恢复（或明确 cache 行不承担 WP6 元数据并单独标注）。补 WP7 cache hit 的 engine_metadata 回归测试。

### M4 `prune.py` dry-run 遗漏 `shadow_retention_days`，与真实清理计数不一致

- 位置：`app/prune.py:132` `_dry_run` 调用 `db.prune_old_data(conn, retention_days=retention, dry_run=True)`，未传 `shadow_retention_days=settings.analysis_shadow_retention_days`；真实路径 `app/prune.py:37-42` 已传。`app/db.py:2749-2752` 默认 `shadow_retention_days is None` 时使用 `retention_days`（默认 90），而不是 shadow 默认 7。
- 复现（`%TEMP%\wp6_probe2.py`，临时库插入一条 10 天前的 shadow 行，settings `analysis_shadow_retention_days=7`）：
  - 正确口径：`db.prune_old_data(conn, retention_days=90, dry_run=True, shadow_retention_days=7)` → `analysis_shadow_results=1`
  - 包装器 dry-run：`prune.prune(st_p, days=90, dry_run=True)` → `analysis_shadow_results=0`
  - 随后真实 `prune.prune(st_p, days=90)` → 删除 1，remaining=0。
- 影响：运维按 dry-run 预览会误以为没有 shadow 数据将被删除，真实执行却删除 7–90 天之间的行；违反报告 §2.2“计入 dry-run 计数”和 AGENTS §23 第 880 行描述。现有测试 `tests/test_wp6_routing.py:388-409` 用 2020 年行（超过 90 天）规避了差异，且对包装器 dry-run 仅断言 key 存在（408-409 行），未捕获该 bug。
- 建议修复：`_dry_run` 传入 `shadow_retention_days=settings.analysis_shadow_retention_days`；测试改用“7–90 天之间”的 shadow 行并断言包装器 dry-run 计数=真实计数=1。

### M5 评估器把缺失 tags 预测当作空集合，coverage 不足时仍可拿满分 tags 指标

- 位置：`tools/eval_stage_strategies.py:760-763` 缺失字段时 `pred_tags` 默认空集合；`tags_metrics`（280-363）的微/宏 F1、exact 都按全部 n 行计算，`present` 只用于 coverage/available 判断（289-360）；`_eval_stages` 对缺失行同样传入空集合预测。
- 复现（`%TEMP%\wp6_probe3.py`，4 条合成 gold，第 4 条 gold tags=[] 且预测行缺 `tags` 字段）：
  - `tags_missing_row: present=3 missing=1 coverage=0.75 micro_f1=1.0 exact_match=1.0`（预期缺失不得计为正确；若缺失不参与，至少应显式标注/排除或按错误惩罚）。
- 关联口径：category/industry/value band 的缺失行被计为 `<null>` 类（保守惩罚，混淆矩阵可见），value_score 缺失从数值对中排除（有 coverage）、relevance 缺失按 100 惩罚；唯独 tags 缺失默认空集合会在“gold 为空标签”的行上**奖励**缺失预测，口径不一致且可虚高验收。
- 影响：候选策略若只覆盖部分文章（尤其漏掉空标签行），tags 指标仍可能显示 micro_f1=1.0/exact=1.0；该工具是 WP6 分流/验收报告入口，属于缺失预测语义缺陷。
- 建议修复：缺失 `tags` 时按缺失策略处理（从指标分母排除并显式返回 `metrics_non_missing`/`missing_policy`，或统一按错误惩罚/空集但不得让缺失获 exact 分）；在结果 notes 中写清每阶段缺失策略；补缺失 tags + 空 gold 的回归测试。

### M6 三个 backfill 入口不更新 `engine_metadata_json`，规则回填后与实际引擎矛盾

- 位置：`app/backfill_relevance.py:119-165`（只 `db.set_relevance` + 写 shadow）；`app/backfill_industries.py:112-156`（只 `db.set_industry` + shadow）；`app/backfill_value.py:236-278`（只 `db.save_value_score` + shadow）；`app/db.py:3268-3307` 的 `set_industry`/`set_relevance` 只 UPDATE 正式列，`save_value_score` 只更新 value 列/版本表，均不读写 `engine_metadata_json`。
- 复现（`%TEMP%\wp6_probe6.py`，预置文章 `engine_metadata_json={"relevance":{"engine":"llm"},"industry":{"engine":"llm"}}`，三个阶段 modes=rules）：
  - 回填结果 `rel={'rules':1} ind={'rules':1} val={'rules':1}`；
  - 正式列 `relevance_engine=industry_engine=value_engine=rules`，但 `engine_metadata_json` 仍为 `{"relevance":{"engine":"llm"},"industry":{"engine":"llm"}}`（value 缺失），即同一行正式字段 rules、元数据 llm。
- 影响：WP6 报告 §2.4 声称回填入口遵守 rules/shadow 路由；当 rules 回填改写正式引擎时，`engine_metadata_json` 缺失/过期，无法满足计划“存储实际 engine/version/confidence/fallback reason”的可追溯要求，且误导审计。
- 建议修复：三个 backfill 在写入正式列/价值分时同步合并对应 stage 的 `build_stage_metadata`（含 engine/rule_version/confidence/fallback_reason/route）到 `engine_metadata_json`；若产品约定回填不属于 metadata 责任范围，需在报告/AGENTS 明确，且不应保留旧 llm 元数据与 rules 正式列并存。补回填 rules/shadow 的 metadata 断言。

## 5. Should / 观察（非阻断但建议修复）

- **S1 评估器接受 `article_hash` 作为预测键却从不匹配**：`_load_predictions`（`tools/eval_stage_strategies.py:989-1005`）允许 `record_id or article_hash` 作 key，但 `_eval_stages`（754-758）只用 `preds.get(record_id)`。复现（`wp6_probe2.py`）：4 行 article_hash 预测文件 `_load_predictions` 加载 4 行，但 evaluate 结果 `category available=False, coverage=0.0, reason=no_predictions`。建议统一用 record_id 匹配并回退 article_hash，或加载时明确拒绝 article_hash 键。
- **S2 评估器 `acceptance_eligible/final_report_eligible` 不考虑预测覆盖率**：`evaluate`（1397-1400 行）先按 dataset 计算 checks，未结合策略 coverage。复现（`wp6_probe3.py`）：500 条合格 gold 仅 1 条预测时 `acceptance_eligible=True, blockers=[]`，而 `category coverage=0.002, present=1`。建议为 `final_report_eligible` 增加预测覆盖率/记录完整性阻断（如要求 baseline 与 candidate 覆盖冻结 test 的全部记录，或在 blockers 报告 coverage 不足）。
- **S3 canary 来源白名单非法项 fail-open**：`app/settings.py:117-134` 丢弃非法来源项；若已配置的 token 全部非法（例如换行而不是逗号分隔 `bad\nentry`），返回空 tuple，语义退回“全部来源”。复现（`wp6_probe1.py`）：`CLASSIFY_ENGINE_MODE=rules, CLASSIFY_CANARY_SOURCES='bad\nentry'` → `sources=() primary=rules reason=canary_matched`（任意来源命中 rules）。建议：raw 非空但解析后为空时视为“不选中/禁用 canary”并保留 warning，避免误配置放大 canary 范围；阶段级非法配置也不应回落到统一全局白名单。
- **S4 `RETENTION_DAYS<=0` 时 shadow 保留期完全不生效**：`app/prune.py:21-27` 在 retention<=0 时直接返回 skipped，未进入 `prune_old_data`。复现（`wp6_probe2.py`）：10 天前 shadow 行、`analysis_shadow_retention_days=7`、`retention_days=0` → `skipped=True`，行仍保留。若 shadow 保留期独立于文章保留期，建议在提前返回前单独清理 shadow 表或明确文档化该耦合。
- **S5 评估结果缺少 baseline 版本/提示词/温度/数据快照可追溯字段**：计划 WP6 步骤 1 要求记录 LLM baseline 的版本、温度/参数与数据快照；当前结果 `config` 仅含 bootstrap/seed/ndcg_k/threshold/tolerance，`dataset` 仅计数/去标识 source（`tools/eval_stage_strategies.py:1431-1464`），不支持 `--baseline-version/--prompt-version/--temperature` 或输入文件 SHA-256。建议增加可选 provenance 字段与快照 hash，便于验收报告绑定冻结预测。
- **S6 `article_ref` 伪名强度与“不可逆”表述**：`app/telemetry.py:254-259` 为 `sha256('article:'+article_id).hexdigest()[:16]`（无盐、64-bit 截断）；已知候选 article_id（其本身由 source+url 哈希派生）即可复算确认是否在 shadow 表，且 64-bit 存在碰撞空间。若需要严格不可逆/抗确认，建议使用带服务端盐/secret 的 HMAC 或保留更长摘要；否则在报告/AGENTS 将“不可逆伪名”改为“去标识化哈希伪名（可被已知 id 确认）”。
- **S7 评估器部分指标无 CI / 文档小误差**：`tags_metrics` 的 `macro_precision`/`macro_recall`（356-357 行）与 `relevance_metrics` 的 `exact_match`（559 行）没有 bootstrap CI（仅有 value、CI 为 null）；报告 §2.5 写“切片指标同样带 bootstrap 95% CI”，实际是多数指标带 CI。另 AGENTS §23 第 883 行写 `tests/test_wp6_routing.py（12 项）`，实际 13 项。建议补齐 CI 或文档注明哪些指标无 CI，并修正测试计数。
- **S8 缺失预测口径不统一（观察项，与 M5 同源）**：classification 的缺失预测被当作 `<null>` 类进入混淆矩阵/宏微指标（保守惩罚），`value_score` 缺失从数值对排除但 `band` 缺失按 `<null>` 类处理，tags 缺失当空集；建议统一成一套显式 `missing_policy`（每阶段在 notes/JSON 明确）并提供“仅非缺失”对照指标，避免不同阶段不可比。

## 6. 报告/测试真实性核对

- 报告 §3 的 861 passed、13/5 定向、ruff/mypy 69 files/yaml 2 文件均实测复现；未发现伪造测试或空壳断言。
- 报告 §2.2/§2.3/§2.4 的 shadow 脱敏、写入失败隔离、canary/回滚、rules/other 语义、value 旧版本保留与实测一致；`tests/test_wp6_routing.py` 的 13 项与 `tests/tools/test_eval_stage_strategies.py` 的 5 项均为真实断言。
- 报告与实现不一致/未披露处：M1（shadow×WP7 缓存丢行未披露，报告称 shadow 行按次追加保留）、M2/M3（metadata 归属错误，报告称分维记录 rule_version 与重建 metadata）、M4（报告 §2.2 与 AGENTS 第 880 行称 dry-run 计入，实际包装器 dry-run 未传 shadow 保留期）、M6（报告 §2.4 称回填遵守路由但未写 metadata）。
- 测试缺口（建议补回归）：WP7 cache hit + shadow 同内容第二篇；WP4 rules 模式 industry rule_version；cache hit engine_metadata value engine；`prune.prune(..., dry_run=True)` 对 7–90 天 shadow 行的计数；评估器缺失 tags 预测（空 gold 行）；`article_hash` 预测键；backfill rules/shadow 的 engine_metadata。

## 7. 未验证 / 剩余风险 / 验收阻塞

- 真实 500 篇人工盲标冻结 test、冻结 LLM 基线预测、业务非劣阈值/自动回滚阈值、线上 canary 观察周期均未提供（与报告 §6 一致），因此 `acceptance_eligible` 在真实 gold 上仍为 false，不能宣称质量达标、成本下降或 canary 通过。
- 未调用真实 LLM/embedding/网络，未在生产 DB/容器/.env 上演练迁移、回滚与 prune；未验证真实 fastembed 模型与多进程并发（本次仅 FakeLLM/FakeRuntime + 临时 SQLite）。
- 未执行 WP10 安全扫描/生产部署；本审查仅做只读代码、门禁与临时脚本复现，未修改任何仓库文件（除本报告）或提交。

## 8. 复现命令速查

```powershell
# 门禁（启动器内部先 pop 所有含 proxy 的大小写环境变量并断言清空）
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m pytest -q -p no:cacheprovider
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m ruff check app tests tools --no-cache
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' -m mypy app tools
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_gate.py' tools/yaml_lint.py
# 独立复现（临时 DB，无网络/真实 LLM）
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_probe1.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_probe2.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_probe3.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_probe4.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 '%TEMP%\wp6_probe6.py'
```

