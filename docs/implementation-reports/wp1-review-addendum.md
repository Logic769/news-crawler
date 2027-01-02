# WP1 修复复核报告（Addendum）

- 复核日期：2026-12-30
- Timeline：tree=tree-beec32e3d5753222；task=task-11；关联原审查 task-6 / `wp1-review.md`
- 复核范围：`E:\news-insight\tools\{benchmark_api,build_eval_manifest,generate_perf_dataset,score_quality_eval,eval_agreement,eval_schema}.py`、`fixtures/eval/{schema.json,README.md}`、`tests/tools/*`。
- 约束：只读代码并实际复跑；未修改代码/配置/生产/提交；仅写入本复核报告并在 `wp1-review.md` 末尾追加复核指引。

## 复核结论：PASS

原审查中的 Must-fix M1 与 Should-fix S1–S6 均已修复并经独立实测确认；本轮未发现新的 Must-fix/Should-fix 代码缺陷。WP1 工具链、隔离基准、评分/一致性脚本与对应测试均通过。

仍需保留的**非代码阻塞项**：真实 500 篇金标准样本、50+ 来源授权、双人盲标/仲裁、冻结 test 仍未落地（README 已明示人工待办）；默认 source salt 仍为公开固定值；`search_keyword` 基线 P95 仍明显高于 §3 的 300ms 目标；WP1 文件仍全部为 untracked 未提交。

## 逐项复核实证

### M1（原 Must-fix）：`--name` 路径穿越与最终路径守卫 —— 已修复

- 代码位置：`tools/benchmark_api.py:70-106` 新增 `_REPORT_NAME_PATTERN` 与 `_validate_report_name`（单段白名单、拒绝 `..`/路径分隔符/绝对路径/Windows 保留名）；`:815-830` `write_reports` 校验 `name` 并对 `json_path`/`md_path` 解析后确认 `commonpath` 与 `path.parent == target`；`:848` CLI 在运行前校验 `--name`。
- 实测：`write_reports(report, <tmp>/bench, "../escaped")` 抛出 `BenchError`，`<tmp>/escaped.json`、`<tmp>/escaped.md`、`<tmp>/bench/escaped.json` 均不存在。
- 实测：CLI `--name ../../data/leak` 返回 `2`，错误信息含 `name`，`<tmp>/cli-out` 未创建，`<tmp>/data` 未创建，`E:\news-insight\data\leak.json` 不存在。
- 实测：合法名称 `run-1.v2_x` 正常写入 out-dir 内且 `json_path.parent == out_dir.resolve()`。
- 对应测试：`tests/tools/test_benchmark_api.py::test_report_name_guard_and_final_path_inside_out_dir`、`::test_cli_rejects_traversal_name_before_running`。

### S1（原 Should-fix）：`--include-local-locators` 输出路径限制 —— 已修复

- 代码位置：`tools/build_eval_manifest.py:468-501` 新增 `_protected_repo_roots()`（不可变 `_CODE_ROOT` + 当前 `_ROOT`）与 `_ensure_private_output_path`；`:560-564` 在 `--include-local-locators` 时校验 `--out`；`_ensure_private_map_path` 复用同一守卫。
- 实测：将 `manifest_mod._ROOT` 伪造为临时 `fakerepo` 后执行 `build --out fakerepo/fixtures/leak.jsonl --include-local-locators`，返回 `2`，`fakerepo/fixtures/leak.jsonl` 未生成；错误信息说明仅允许仓库外或 `.local/`。
- 实测：写入仓库外临时路径 `private-ok.jsonl` 返回 `0` 并正常生成；直接调用 `_ensure_private_output_path(E:\news-insight\fixtures\eval\should-not-write.jsonl)` 被拒且文件不存在（`_CODE_ROOT` 防伪造 `_ROOT` 生效）。
- 对应测试：`tests/tools/test_build_eval_manifest.py::test_include_local_locators_restricts_out_path`。

### S2（原 Should-fix）：自托管子进程环境凭据清理 —— 已修复

- 代码位置：`tools/benchmark_api.py:70-90` 改为关键词/后缀识别 `_is_sensitive_env_key`（覆盖 `PROXY`、`API_KEY`、`APIKEY`、`PASSWORD`、`PASSWD`、`SECRET`、`TOKEN`、`CREDENTIAL`、`PRIVATE_KEY`、`ACCESS_KEY`、`AUTHORIZATION`、`AUTH`、`PASS`、`COOKIE` 以及 `*_KEY`）；`:154-168` `_sanitized_env` 过滤所有敏感键并设置 `DATA_DIR`、`NEWS_SOURCE_MODE=demo`、`SEARCH_MODE=keyword`、`LLM_BASE_URL=""`、`RETENTION_DAYS=0` 等。
- 实测：注入 `HTTP_PROXY`/`HTTPS_PROXY`/`ALL_PROXY`/`NO_PROXY`、`LLM_API_KEY`/`INSIGHT_API_KEY`/`NEWS_API_KEY`、`INSIGHT_ADMIN_PASSWORD`、`DEEPSEEK_API_KEY`、`OPENAI_API_KEY`、`GITHUB_TOKEN`、`AWS_SECRET_ACCESS_KEY`、`MY_CUSTOM_PASSWORD`、`SERVICE_CREDENTIALS`、`SESSION_COOKIE`、`SSH_AUTH_SOCK` 与安全变量 `KEEP_ME_VAR`，调用 `_sanitized_env()` 后剩余敏感键列表为 `[]`，序列化 env 中不含任何注入的敏感值；`KEEP_ME_VAR`、`DATA_DIR`、`NEWS_SOURCE_MODE=demo`、`SEARCH_MODE=keyword`、`RETENTION_DAYS=0` 均保留/正确设置。
- 对应测试：`tests/tools/test_benchmark_api.py::test_sanitized_env_drops_keys_and_proxies`（含子进程环境断言）。

### S3（原 Should-fix）：relevance 缺失预测 MAE 口径 —— 已修复

- 代码位置：`tools/score_quality_eval.py:32-38` 定义 `DEFAULT_SPLIT="test"`、`MAE_MISSING_PENALTY=100.0`；`:605-662` 新增 `mae_missing_policy`、`mae_missing_penalty`、`mae_non_null_count`、`mae_missing_count`；主 `mae` 对缺失预测按 100 惩罚并计入全部分母，`mae_non_null` 仅统计非空预测；README:122 同步说明。
- 实测：`score_relevance([(90, 90), (90, None)], idx=None)` → `mae=50.0`、`mae_non_null=0.0`、`mae_non_null_count=1`、`mae_missing_count=1`、`null_rate=0.5`、`coverage=0.5`、`mae_missing_policy='missing_prediction_penalized_as_100'`。
- 实测带 bootstrap：`mae=50.0`、`mae_non_null=0.0`，`mae_ci_95=[50.0, 50.0]`、`mae_non_null_ci_95=[0.0, 0.0]`。
- 对应测试：`tests/tools/test_score_quality_eval.py::test_relevance_missing_prediction_mae_is_explicit`。

### S4（原 Should-fix）：抽取字段 bool 与数值比较 —— 已修复

- 代码位置：`tools/score_quality_eval.py:100-122` `_norm_extract_value` 改为带类型标签归一化（`("bool", ...)`、`("number", ...)`、`("string", ...)` 等），`None`/数组/对象同样带标签。
- 实测：`True` vs `1` → `tp=0`；`1` vs `True` → `tp=0`；`1` vs `1.0` → `tp=1`、`precision=1.0`；字符串 `"1"` vs 数字 `1` → `tp=0`。
- 对应测试：`tests/tools/test_score_quality_eval.py::test_extraction_bool_is_not_equal_to_number`。

### S5（原 Should-fix）：一致性统计、schema/索引记录、默认 test split —— 已修复

- **一致性统计**：新增 `tools/eval_agreement.py`（Cohen kappa/observed agreement/expected agreement；分类字段、relevance、tags（集合完全一致率/平均 Jaccard/逐标签 kappa）、clean_body（空白归一 exact/Jaccard）、逐抽取字段 presence/value 一致率与 kappa；不输出正文）；`fixtures/eval/schema.json:444-495` 增加可选 `annotation.agreement` 与 `$defs.agreement_stats`；README 已更新。
- 实测 `compute_agreement(tea.sample_records(), computed_at="2026-12-30T00:00:00+00:00")`：`n_records=4`、category `observed_agreement=0.75`/`kappa=0.5`、industry `observed_agreement=1.0`、relevance `observed_agreement=0.5`/`mean_abs_diff=3.0`、tags `exact_agreement=0.75`、clean_body `normalized_exact_agreement=0.75`、deadline `presence_agreement=0.75`/`value_agreement=0.75`。
- 实测：将 agreement 统计写入 `annotation.agreement` 后 `eval_schema.validate_record` 通过；无效 agreement 结构会被 schema 拒绝（单测覆盖）。
- **schema/索引记录**：`tools/generate_perf_dataset.py:535-564` 新增 `_database_schema_info`（`user_version`、`journal_mode`、`sqlite_version`、`tables`、`columns`、`indexes`、计数）；`:679-685` 写入 `dataset-meta.json` 的 `sqlite_schema`。`tools/benchmark_api.py:677-678` 外部模式明确 `sqlite_schema=None` 并附 `sqlite_schema_note`；`:785-786` 自托管模式记录生成数据集的 `sqlite_schema`。
- 实测生成器 meta：`sqlite_schema` 含 `user_version=2`、`tables=20`、`indexes=33`、`journal_mode='wal'`，含 `analyzed_articles` 表、`idx_analyzed_value_score_desc` 索引及 `body_html` 列。实测 5000 行自托管基准报告 `sqlite_schema` 同样为 `user_version=2/tables=20/indexes=33`。
- **split 策略**：`tools/score_quality_eval.py:35-36` 默认 `DEFAULT_SPLIT="test"`，`:135-173` 校验 split 并为 `all` 关闭过滤，`:733-763` 写入 `final_report_eligible = (split == "test" and not include_unfrozen)` 及 `split_policy`/`warning`；CLI `--split` 默认 test（`:973-977`）。
- 实测（test+train+dev+all 样本）：默认 `split_filter='test'`、`n_scored=4`、`final_report_eligible=True` 且无 warning；`train`/`dev`/`all` 均 `final_report_eligible=False` 且有 warning；CLI 默认输出 `split_filter=test`、Markdown 含 `final_report_eligible=True`；非法 `--split bogus` 返回 `2`。
- 对应测试：`tests/tools/test_eval_agreement.py`（4 项）、`tests/tools/test_eval_fixtures.py::test_annotation_agreement_stats_are_schema_valid`、`tests/tools/test_generate_perf_dataset.py::test_generates_5000_rows_with_required_coverage`、`tests/tools/test_benchmark_api.py::test_self_hosted_isolated_smoke`、`tests/tools/test_score_quality_eval.py::test_default_split_is_test_and_all_is_not_final`。

### S6（原 Should-fix）：测试覆盖 —— 已补齐

- `tests/tools` 当前共收集 **43** 项测试（原 32 项），覆盖：`--name` 穿越与最终路径、敏感环境变量清理、locator 输出路径（含伪造 `_ROOT`/`_CODE_ROOT`）、缺失预测 MAE、bool/数值比较、默认 test split 与 `final_report_eligible`、agreement kappa/一致率与 schema 兼容、`sqlite_schema` 记录、加密/正文防泄漏。
- 相关新增测试名：`test_benchmark_api.py::{test_report_name_guard_and_final_path_inside_out_dir,test_cli_rejects_traversal_name_before_running,test_sanitized_env_drops_keys_and_proxies,test_self_hosted_isolated_smoke}`；`test_build_eval_manifest.py::test_include_local_locators_restricts_out_path`；`test_score_quality_eval.py::{test_relevance_missing_prediction_mae_is_explicit,test_extraction_bool_is_not_equal_to_number,test_default_split_is_test_and_all_is_not_final}`；`test_eval_agreement.py` 4 项；`test_eval_fixtures.py::test_annotation_agreement_stats_are_schema_valid`；`test_generate_perf_dataset.py::test_generates_5000_rows_with_required_coverage`（含 sqlite_schema 断言）。

## 本轮实际运行命令与结果

**代理变量清理说明**：本环境 PowerShell 中 `$env:HTTP_PROXY=''` 实测不能可靠删除大小写代理变量（子进程仍看到 `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`，导致 `httpx.InvalidURL: Invalid port: ':1]'` 的假失败）。因此本轮统一改用：

```powershell
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
```

并在子进程中确认代理键已完全移除后再运行测试。

### 1) WP1 定向测试

```powershell
E:\news-insight\.venv\Scripts\python.exe -m pytest tests/tools -q
```

- 结果：**43 passed in 14.24s**，exit 0（清代理变量后）。

### 2) 全量 pytest（news-insight）

```powershell
E:\news-insight\.venv\Scripts\python.exe -m pytest -q
```

- 最终结果：**602 passed in 92.54s**，exit 0。
- 过程归属说明：首次用 `$env:X=''` 清代理未真正生效，出现 73 failed（多为 `app/llm.py` 新建 `httpx.Client` 触发 `httpx.InvalidURL: Invalid port: ':1]'`）；改用 `Remove-Item` 后一度仅剩 1 failed：`tests/test_wp2_observability.py::test_pipeline_stage_events_are_pseudonymous_and_health_stats_expose_metrics`（`app/pipeline.py`/`app/telemetry.py` 的 `LLMBudgetExceeded`，属并行 WP2 修改范围）；该单测随后复跑通过，最终全量 602 passed。上述临时失败均不归属 WP1。

### 3) ruff / mypy

```powershell
E:\news-insight\.venv\Scripts\ruff.exe check app tests tools
E:\news-insight\.venv\Scripts\mypy.exe
```

- 最终结果：ruff `All checks passed!`，exit 0；mypy `Success: no issues found in 40 source files`，exit 0。
- 过程归属说明：中途全量 ruff 曾报 `tests/test_wp2_observability.py` 与 `tests/test_wp2_telemetry.py` 的 import 排序 2 项（WP2 并行文件），后续复跑已通过；WP1 定向 `ruff check tools tests/tools` 与 `ruff check app` 当时也均已通过。

### 4) 5000 行自托管基准复跑

```powershell
E:\news-insight\.venv\Scripts\python.exe -X utf8 tools\benchmark_api.py `
  --out-dir <临时目录> --rows 5000 --concurrency 20 --warmup 30 `
  --requests-total 400 --port 28991 --timeout 15
```

- 结果：exit 0；`requests=400`、`success=400`、`errors=0`、`error_rate=0.0`；`verified_rows=5000`、`llm_calls_allowed=False`、`auth_mode=none`、`data_dir_isolated_temp=True`；`dataset_digest` 与 seed=20261230 生成器摘要一致。
- 7 场景全部执行且 0 错误；分场景 P95：`list_default=126.158ms`、`list_page10=125.063ms`、`filter_category=155.708ms`、`filter_source_time=130.403ms`、`sort_value=136.634ms`、`detail=52.985ms`、`search_keyword=6196.727ms`；总体 P95=5489.711ms（由 `search_keyword` 主导）。
- 报告包含 `sqlite_schema`（`user_version=2`、20 表、33 索引）；不包含 API key 值。

## 复核后剩余风险（非本轮代码修复项）

1. 真实 500+ 篇金标准样本、50+ 来源授权、双人盲标/仲裁与冻结 test 仍未完成；仓库内仍只有 6 条合成占位 manifest，WP1 真实数据验收需人工推进。
2. `tools/build_eval_manifest.py:38` 默认 `DEFAULT_SOURCE_SALT = "wp1-eval-v1"` 为公开固定值；真实样本建议使用受控随机盐并仅在 `.local` 保存 source map。
3. `search_keyword` 基线 P95 约 6.2s，仍高于计划 §3 全文检索 300ms 目标；属后续 WP 性能优化范围。
4. WP1 文件仍为 untracked 未提交；工作区仍有其他子代理对 `app/`、顶层 `tests/` 的并行修改，合并前需 lead 审核完整 diff。

## 复核总结

- 原 M1：已修复并通过越界名称/CLI 穿越复现验证。
- 原 S1–S6：均已修复并有对应测试；本轮复现全部符合预期。
- 测试/静态检查：`tests/tools` 43 passed；全量 `pytest` 602 passed；ruff/mypy exit 0；5000 行自托管基准 400/400 成功。
- **最终结论：PASS**（代码与测试层面；人工数据/标注等非代码前置项仍待完成）。
