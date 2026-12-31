# WP4 实施报告：LLM 降本、要素抽取与模型评估（2026-12-31）

> 交接模板字段
>
> **WP 编号 / owner：** WP4 / `wp4-quality`（task-6；tree-3415291689184691；lead 调度）  
> **开始 HEAD + 工作区状态：** `E:\news-insight` HEAD `2a4c55c`，branch `feat/semantic-search`；开工时已有大量未提交改动（WP5/WP6/WP7/WP8/WP1 等并行工作），本轮只做增量，未 commit/push/reset/clean/stash，未修改既有 gold/预测原文件。  
> **是否触碰生产：** 否。未连接/修改生产 DB、`.env`、运行配置/镜像；未调用付费 LLM；未联网下载模型。

## 1. 修改/新增文件

### 规则与抽取（rules-v2，仅 shadow/hybrid 使用；默认 legacy 不变）

| 文件 | 变更 |
| --- | --- |
| `app/extractors/organizations.py`（新增） | `issuing_authority` 机构抽取：标签/红头/落款；排除收文对象、泛称、企业/个人；联合发文、多候选降置信；机构名长度上限 34；拒绝悬空分隔符/带「关于」的伪机构候选（复审 S4）。 |
| `app/extractors/registry.py` | 注册 `OrganizationExtractor`。 |
| `app/extractors/amounts.py` | 中文大写金额/百分比（壹贰叁肆伍陆柒捌玖拾佰仟）；金额 regex 边界防格式错误截取。 |
| `app/extractors/adapters.py` | 复审 S5：`register_local_loader(..., admission=...)` 强制绑定准入 manifest（license approved、离线权重 sha256/size、禁止运行时下载/联网、冻结 test ≥500 篇/≥50 来源/acceptance_eligible）；加载前复核权重文件存在/大小/hash，失败 fail-closed 且不调用 loader。 |
| `tests/test_extraction_field_extractors.py` | 机构正负例/联合/多候选/长文/格式错误/超长/悬空分隔符；大额中文大写；非法日期/格式错误金额/文号/联系人/长文回归；多来源补 `industry_policy.issuing_authority`。 |
| `tests/test_extraction_routing.py` | 低置信规则回退 legacy LLM；本地 loader 准入绑定/权重篡改 zero-load 回归；既有 loader 测试补 admission。 |

### 评估器与工具

| 文件 | 变更 |
| --- | --- |
| `tools/score_quality_eval.py` | ① 证据 span：支持 `--span-lengths` 校验 `0<=start<end<=len(input.body)`，越界/负值/start>=end 计入 `gold_span_invalid_count`/`pred_span_invalid_count`；② M2 修复：`span_present_rate` bootstrap 改为条件分母（预测非空）；③ `--extract-results` 识别 21 篇 extract timeout 并按缺失预测计分；④ 来源/长度/类别切片改用**固定 54 字段集合**（S8）且切片 bootstrap 与总体一致（默认= `--bootstrap`，S1）；⑤ 预测 schema_version 严格校验（S2），旧 baseline 产物可显式 `--allow-missing-schema-version`；⑥ 新增 span 存在/重叠/格式指标、pred_null_reasons、字段级缺失计数；⑦ Markdown/JSON 含边界校验与固定字段集口径。 |
| `tools/eval_extraction_rules.py` | 新增 `--out-pred`、`--packet`、`--out-span-lengths`：把 clean_body 坐标的规则 span 按忽略空白的子序列对齐重映射到 `input.body`（与 gold 标注同一基准），映射失败 fail-closed 丢弃并计数；预测行写 `schema_version/span_reference`；输出“同集诊断/路由不对称/acceptance 来源”元数据；`--out-pred` 补测试（S9）。 |
| `tools/local_model_admission.py`（新增） | 离线 fail-closed 准入门；复审 S7：`verified_files` 仅在 size+sha256 均匹配时 +1。 |
| `fixtures/eval/local-model-admission.example.json`（新增） | 准入 manifest 模板（必须 eligible=false）。 |
| `docs/implementation-reports/wp4-local-model-gate.md`（新增/更新） | 准入门槛、候选现状（全部未准入）、运行时绑定说明（S5/S7）。 |
| `tests/tools/test_score_quality_eval.py` | 新增 timeout/切片、固定 54 字段、span 边界/越界、M2 条件 CI、schema_version 严格/兼容、span_lengths 文件测试。 |
| `tests/tools/test_eval_extraction_rules.py` | 新增 clean_body→body 映射、`--packet/--out-pred/--out-span-lengths` 端到端测试（S9）。 |
| `tests/tools/test_local_model_admission.py` | 模板 fail-closed、完整候选、权重 hash/缺失/路径穿越、联网拒绝、license/资源/benchmark、verified_files 计数、CLI 退出码；S7 断言。 |

未修改：`app/main.py`、`app/db.py`、`app/settings.py`、`app/pipeline.py`、`app/jobs.py`、`app/ingest.py`、`app/search*.py`、`app/checklist*.py`、既有 `.local/eval/gold/single-test` gold/baseline 预测文件、生产任何配置。

## 2. 评估口径与结果（单参考诊断，不宣称达标）

### 2.1 数据与口径

- 评估集：`E:\news-insight\.local\eval\gold\single-test\gold.single-ai.diagnostic.jsonl`，133 篇 test split；`annotator_id=ai-codex`、`gold_frozen=false`、单人参考，**不是规范双人盲标+仲裁 gold**；未修改任何 gold/标注/acceptance 标志。**acceptance_eligible=false 来自 `eval_extraction_rules` 的 acceptance 关卡（冻结 test + ≥500 篇 + ≥50 来源 + 每来源/每层 ≥10）；`score_quality_eval` 仅输出 `final_report_eligible=false`**（S10）。
- **诊断定位（S3）**：本轮是**同集开发诊断上界，不是泛化估计/规范验收**；规则（含本轮新增机构规则）与评估集同集，无法证明未看过诊断集迭代；仅确认未在流程中做阈值调参。**路由不对称**：rules 使用 gold.category 路由 schema；baseline/LLM 按其自身预测分类路由（如 other 类 baseline 有预测字段路径、rules 无 schema 抽取）；两者对比仅作诊断参考。
- 基线：`baseline_test_predictions.jsonl` + `baseline/results.jsonl` 最新 extract 状态：success=98、not_applicable=14、**failure:timeout=21**；21 篇按缺失预测处理（整条 extraction 置空、不删记录），每字段 `missing_prediction_count=21`。baseline 旧产物无 `schema_version`（显式兼容开关）且不含 spans。
- rules-v2：gold category 路由、在 clean_body 上运行；预测前把 span 从 clean_body 坐标重映射到 **input.body**（gold 标注基准，`.local/eval/gold/README.md:64`）：133 篇全部有 body，56 篇 body!=clean_body 重映射，0 span 丢弃；gold/pred 均做 `0<=start<end<=len(input.body)` 边界校验（越界 0）。span 指标现为同一坐标基准下的真实比较。
- 总体与切片均为 **300 次 bootstrap** 95% 百分位 CI（S1）；切片与总体使用固定 54 字段集合（S8）；未调用真实 LLM（沿用冻结预测）。

### 2.2 54 字段总体结果（n=133；21 timeout 计缺失）

| 方案 | macro P | macro R | macro F1 [95% CI] | micro P | micro R | micro F1 [95% CI] | exact | 预测数 / gold 非空数 | 字段覆盖率 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 冻结 LLM baseline（21 timeout 缺失） | 21.10% | 17.05% | **18.33%** [14.09%, 21.11%] | 24.53% | 18.57% | 21.14% [17.69%, 24.46%] | 88.60% | 583 / 770 | 8.12% |
| rules-v2（本轮增强；无超时缺失） | 16.76% | 9.18% | **11.57%** [9.15%, 13.29%] | 38.04% | 9.09% | 14.68% [11.55%, 17.82%] | 90.21% | 184 / 770 | 2.56% |

- rules-v2 macro F1 11.57% 仍显著低于 LLM 18.33%，更远低于规范 ≥90%；exact 偏高是规则稀疏（真阴性多）所致；micro P 高但 recall 9.09%、覆盖 2.56%。**不得替代 LLM 主路。**
- 字段级（完整 54 行见证据）：rules-v2 较好的有 `enterprise_certification.issuing_authority` P 89.47/R 85.00/F1 87.18%（support 20）、`project_application.issuing_authority` P 100/R 57.14/F1 72.73%（14）、`industry_policy.effective_date` 100/60/75（5）、`project_application.deadline` 100/50/66.67（12）、`industry_policy.document_number` 66.67/57.14/61.54（7）；其他机构字段 F1 46.15/42.55/40.00%。弱项：`talent_application.contact` 28 预测 TP=0（仅报告，未调参）。baseline 在 `talent_application.issuing_authority` F1 78.69%、`funding_subsidy.deadline` 61.54%、`funding_subsidy.funding_standard` 60.00% 等仍占优。
- **证据 span（修复 M1/M2 后重算）**：rules-v2 184 个非空预测全部带合法 span（存在率/格式正确率 100%），重映射后整体 span 重叠率 **77.75%**、字段级 span 完全一致率均值 **7.44%**（旧值 57.60%/4.56% 受跨坐标与错误 CI 影响，已作废）；gold/pred 越界 0。`project_application.issuing_authority` 重叠率在正确坐标下仍为 12.5%（未变化），说明该字段低重叠不是坐标失配，具体是 gold 标段更宽还是规则只标机构名需人工核对，**不再归因为“gold 可能标整段”定论**。baseline 预测产物不含 spans（指标为 0，不代表 LLM 无证据）。
- **切片（固定 54 字段，macro F1；完整逐字段见 JSON）**：
  - 正文长度：short n=26（baseline 14.66% vs rules 4.01%）、medium n=55（21.21% vs 11.26%）、long n=52（14.54% vs 12.21%）；三层 baseline 均优于 rules。
  - 来源（10 个去标识来源，n=1…60）：rules 仅在 3 个来源高于 baseline（src-005…/207…/f36…），其余持平或更低；最大来源 n=60：baseline 12.74% vs rules 6.84%。
  - 类别：rules 仅在 `enterprise_certification` 高于 baseline（1.61% vs 1.02%）；`project_application` 3.61% vs 4.87%、`industry_policy` 3.27% vs 6.01%、`funding_subsidy` 1.76% vs 5.34%、`talent_application` 1.32% vs 3.31%，`other` 两者均 0.0%（固定 54 字段口径；旧报告的类别/来源切片数字因字段并集分母已作废）。

### 2.3 分阶段结论（沿用既有 WP6 单参考诊断，未重跑 LLM）

- 冻结 LLM baseline：category accuracy 75.19%、industry 79.70%、relevance MAE 18.21、tags F1 41.41%、value_band accuracy 57.14%；WP6 rules 候选：category 44.36%、industry 55.64%、relevance MAE 28.84、tags F1 44.65%、value_band 23.31%（`acceptance_eligible=false`）。数字来自既有 `wp5-wp6-single-ref-eval-report.md`；**rules/hybrid 不替代 LLM 主路，生产保持 legacy，未恢复自动清单。**

## 3. 本地模型候选准入（未准入，不联网/不入镜像）

- 新增 `tools/local_model_admission.py` + 模板 + `wp4-local-model-gate.md` + 测试；示例/现有候选全部 `eligible=false`（无 license 评审/离线权重/资源实测/≥500 篇 benchmark）。
- **运行时绑定（S5）**：`register_local_loader` 强制要求 admission manifest，加载前复核权重 hash/size（fail-closed，篡改后不调用 loader）；无真实 loader 注册、未安装包、未下载权重、未改 Dockerfile/compose/镜像；默认 backend/path 空 → unavailable。
- **S7**：`verified_files` 仅在 size+sha256 均匹配时 +1，测试断言不匹配为 0。

## 4. 评估器/工具缺口修复（含复审修复）

- timeout 缺失：`--extract-results` 精确识别 21 篇 timeout，按缺失预测计分/计数。
- 证据 span：`--packet + --out-pred + --out-span-lengths + --span-lengths` 统一 input.body 坐标并强制边界校验；保留干净失败计数（映射失败/越界丢弃并计数）。
- 切片：固定 54 字段集合、来源/长度/类别切片、总体与切片均 300 bootstrap、含 macro/micro/exact/coverage/CI/缺失计数。
- schema_version：预测缺省/不符默认拒绝（旧 baseline 显式兼容开关），gold/预测不符即 fail。
- shadow/fallback：shadow 返回 legacy 正式结果并只写脱敏摘要；hybrid 低置信规则字段不直写、回退 legacy LLM/旧规则；本地模型不可用/失败隔离；collectors 低置信回退有测试覆盖。
- **保留缺口（阻塞）**：`stage_routing` 的 `rules` 主路模式仍无按置信度自动回退 LLM（涉及 `pipeline.py`/`stage_executors.py`，不在本包范围；rules 模式未获批、生产 legacy）；启用 rules canary 前需补回退与测试（S6）。

## 5. 测试与门禁（实际执行）

环境：`E:\news-insight\.venv`；pytest 进程内清理所有名字含 `proxy` 的环境变量；离线、无付费 LLM。

| 门禁 | 命令（摘要） | 结果 |
| --- | --- | --- |
| 定向测试 | 7 个测试文件（extraction_field_extractors / extraction_routing / score_quality_eval / eval_extraction_rules / eval_stage_strategies / local_model_admission / wp6_routing） | **124 passed**（9.39s） |
| 全量 pytest | `pytest -q` | **932 passed**（189.19s） |
| ruff | `ruff check app tests tools` | **All checks passed!** |
| mypy | `mypy app tools` | **Success: no issues found in 77 source files** |

## 6. 未达标、阻塞与后续人工需求

1. **规范 gold 仍阻塞**：无双人独立盲标 + 第三方仲裁；133 篇仅负责人接受的单人参考（unfrozen、`acceptance_eligible=false`），不得称 gold；需 ≥500 篇/≥50 来源/每来源每层 ≥10 并冻结 train/dev/test。
2. **质量门槛远未达成**：抽取 macro F1 baseline 18.33% / rules-v2 11.57%，各阶段均低于 90%；不能切 rules/hybrid/shadow 为生产主路，不能宣称降本/质量达标；维持 legacy。
3. **本地模型未准入**：无候选通过 license/离线权重 hash/资源/benchmark；未下载/未入镜像；运行时绑定已 fail-closed。
4. **待人工/后续**：双人盲标+仲裁冻结规范 test；确认 span 标注口径；批准路由阈值与低置信策略；补 stage rules 低置信回退（需改 pipeline/stage_executors）；本地模型若评估需提供候选/许可/离线权重/实测/benchmark；更新真实 LLM baseline 需授权并计成本。
5. **S3 泛化限制**：11.57% 是同集开发诊断上界，不能作为独立验证/泛化证据；需在独立 dev 或冻结 test 复评。

## 7. 证据路径（受控本地/报告）

- 逐字段合并报告：`E:\news-insight\.local\eval\gold\single-test\wp4\wp4_54field_report.md`
- 汇总 JSON：`...\wp4\wp4_54field_summary.json`
- baseline 逐字段/切片报告：`...\wp4\baseline_quality_eval.json` / `.md`
- rules-v2 逐字段/切片报告：`...\wp4\rules_v2_quality_eval.json` / `.md`
- rules-v2 预测（input.body 坐标、带 spans，受控本地）：`...\wp4\rules_v2_predictions.jsonl`；span 长度映射：`...\wp4\span-lengths.json`；发布时间映射：`...\wp4\base-map.json`；rules vs LLM 抽取对比：`...\wp4\rules_v2_vs_baseline_extraction.json` / `.md`
- 本地模型准入门：`E:\news-insight\docs\implementation-reports\wp4-local-model-gate.md`、`E:\news-insight\fixtures\eval\local-model-admission.example.json`
- 既有单参考报告：`E:\news\docs\implementation-reports\wp5-wp6-single-ref-eval-report.md`（未改）

## 8. 隐私、迁移、部署影响与回滚

- 无 DB schema/迁移；无生产/环境/镜像改动；无新增运行时依赖。
- 报告只含聚合指标、去标识 source_id、字段名与计数，不含正文/标题/URL/密钥；原始 133 篇与预测仅在受控本地 `.local`。
- 回滚：默认 `EXTRACTION_ENGINE_MODE=legacy` 不变；未启用新规则主路；新增工具/文档/测试可删除；本地模型准入/运行时绑定只在显式注册 loader 时生效。**是否触碰生产：否。**

## 9. 独立审查（FAIL）修复记录（2026-12-31 复审）

| 项 | 修复 | 验证 |
| --- | --- | --- |
| **M1** span 跨坐标 | `eval_extraction_rules --packet` 将 clean_body 坐标规则 span 按忽略空白子序列对齐重映射到 input.body（56/133 篇重映射、0 丢弃）；`score_quality_eval --span-lengths` 校验 `0<=start<end<=len` 并统计 gold/pred 越界；重算全部报告与 span 指标（overlap 57.60%→**77.75%**，exact 4.56%→**7.44%**；project_application.issuing_authority 仍 12.5%，更正归因）；新增映射/越界/负值测试。 | 新 JSON：`span_reference=input.body`、`span_remap={records_with_body:133,records_remapped:56,spans_dropped:0}`、越界 0；124 定向 + 932 全量通过 |
| **M2** span_present CI 分母 | bootstrap 改为条件分母 `sum(span_present[idx]) / sum(pred_present[idx])`；测试：点估计 0.5 时 CI=[0.5,0.5]（旧口径会 0.25）、全 1 时 CI=[1,1]；重算后所有 20 个有预测字段的不一致数=0。 | `tests/tools/test_score_quality_eval.py::test_span_present_rate_ci_uses_conditional_denominator`；产物检查 inconsistent=0 |
| S1 切片 bootstrap | 切片默认=总体 bootstrap，移除 200 静默截断；产物 `slices_bootstrap.samples=300`；报告统一写 300。 | 产物与 Markdown 注明 |
| S2 缺 schema_version | `_load_predictions` 默认强制 gold-1；baseline 旧产物用显式 `--allow-missing-schema-version`；缺/错版本测试。 | 新增测试通过 |
| S3 同集/路由不对称 | 报告、合并报告、工具 dataset 元数据均明示“同集开发诊断上界、非泛化、rules 用 gold category 路由而 baseline 用自身预测分类、无法证明未看诊断集迭代”；不再把 11.57% 作为泛化/可签核证据。 | 文档/JSON 核验 |
| S4 机构格式错误回归 | 增加超长机构（>34）、带「关于」/悬空分隔符/无效联合/缺冒号/盖章后缀用例；机构长度上限与悬空分隔符/无效联合拒绝逻辑。 | `test_organization_malformed_and_overlong_candidates_rejected` 通过 |
| S5 准入门运行时绑定 | `register_local_loader` 强制 admission manifest；加载前校验权重存在/大小/sha256，篡改 fail-closed 不调用 loader；准入门文档更新。 | `test_local_loader_registration_requires_admission_and_verifies_weights` 通过 |
| S6 stage rules 低置信回退 | 未实现（需改 pipeline/stage_executors，范围外）；保留为阻塞并明示启用前门禁。 | 报告 §4/§6 |
| S7 verified_files 虚报 | 仅 size+sha256 均匹配才 +1；测试断言不匹配为 0。 | 准入测试通过 |
| S8 切片字段分母 | 切片改用总体固定 54 字段（`field_keys` 透传），other 切片 baseline/rules 均为 0.0；报告说明固定 54 字段口径并更新切片数字。 | 测试断言各切片字段集合=总体；产物 54 字段 |
| S9 out-pred 无测试 | 新增 `test_out_pred_with_packet_maps_spans_and_writes_lengths`：校验 schema_version/record_id/span_reference/映射后 span 落在 body、raw_text 对齐、span-lengths 与 dataset 元数据。 | 测试通过 |
| S10 acceptance 来源 | 报告/合并报告/summary JSON 注明：acceptance_eligible 来自 eval_extraction_rules 关卡，score_quality_eval 仅 final_report_eligible；summary 写 `acceptance_eligible_source`。 | 产物/文档核验 |

重算关键数字：baseline macro P/R/F1 = 21.10/17.05/**18.33%**（[14.09,21.11]），micro F1 21.14%，exact 88.60%，583/770，覆盖 8.12%；rules-v2 = 16.76/9.18/**11.57%**（[9.15,13.29]），micro F1 14.68%，exact 90.21%，184/770，覆盖 2.56%；rules span 存在率 100%、重叠率 77.75%、精确率均值 7.44%、格式正确率 100%、越界 0。全量门禁 932 passed；ruff/mypy 通过。
