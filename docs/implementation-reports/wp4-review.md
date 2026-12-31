# WP4 独立审查报告（LLM 降本、要素抽取、模型评估与准入门）

- 审查日期：2026-12-31（Asia/Shanghai）
- 审查角色：WP4 独立审查子代理 `reviewer-wp4`（fresh context，只读实现，仅写本报告）
- 共享任务：task-12（tree-3415291689184691，任务别名 wp4 / wp4-gold / wp4-extract / wp4-localmodel / wp4-stage-eval）
- 审查对象：`E:\news\docs\implementation-reports\wp4-implementation-report.md` 所述 WP4 实现；`E:\news-insight` 相关源码/测试/工具与 `.local\eval\gold\single-test\wp4\` 评估产物（受控、未外传正文）。
- **最终结论：FAIL（不通过当前版本独立审查；需修复 2 项 Must 并更正报告后复审。核心实现、主指标与安全边界可通过，见 §6/§7。）**

## 1. 审查范围与方法

必读材料全部已读：

- `E:\news\docs\superpowers\plans\2026-12-31-system-wide-optimization-handoff.md`（全局规则、WP4、§1.3、§4）
- `E:\news\docs\implementation-reports\system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、`wp4-implementation-report.md`、`wp5-wp6-single-ref-eval-report.md`
- `E:\news-insight\docs\implementation-reports\wp4-local-model-gate.md`
- `E:\news-insight\.local\eval\gold\single-test\wp4\` 下 JSON/Markdown 报告与受控预测文件；`.local\eval\gold\README.md` 标注口径。

代码与测试核对（只读）：`app/extractors/{organizations,amounts,registry,router,adapters}.py`、`app/extraction.py`、`app/stage_routing.py`、`app/settings.py`、`app/pipeline.py`（清单/默认值部分）、`tools/{score_quality_eval,eval_extraction_rules,local_model_admission}.py`、`tests/test_extraction_field_extractors.py`、`tests/test_extraction_routing.py`、`tests/test_wp6_routing.py`、`tests/tools/{test_score_quality_eval,test_local_model_admission,test_eval_extraction_rules}.py`、`fixtures/eval/local-model-admission.example.json`。

独立复算方法（未改动任何实现/测试/gold；不打印正文/标题/URL/密钥）：

1. 用自写只读 Python 脚本按 gold/prediction 重新计算 54 字段计数、P/R/F1、exact、coverage、span 指标、来源/长度/类别切片，与 JSON 产物和报告逐项对照。
2. 用当前代码重跑 `eval_extraction_rules.py --out-pred`，与产物 `rules_v2_predictions.jsonl` 做字节级比较。
3. 用当前代码重跑 `score_quality_eval.py`（与产物同参数），与 `baseline_quality_eval.json`、`rules_v2_quality_eval.json` 做整份 JSON 比较。
4. 在内存中临时禁用 `OrganizationExtractor` 复算 rules-v2 macro F1，验证提升来源。
5. 校验 gold spans 与 `single-test-filled.jsonl` 的 `input.body`/`gold.clean_body` 对应关系（仅统计长度与匹配数，不输出文本）。
6. 全量/定向 pytest、ruff、mypy、准入 CLI 退出码；pytest 在 Python 进程内清除所有名字含 `proxy` 的环境变量后运行。

## 2. 逐项验收表

| 验收项 | 结果 | 证据与说明 |
| --- | --- | --- |
| 54 字段主指标口径与报告数字一致 | **通过** | 独立复算与 `wp4` JSON 一致：baseline macro P/R/F1=21.10/17.05/18.33%、micro=24.53/18.57/21.14%、exact=88.60%、583 pred/770 gold、coverage=8.12%；rules-v2 macro=16.76/9.18/11.57%、micro=38.04/9.09/14.68%、exact=90.21%、184/770、coverage=2.56%。微宏分母、归一化、字段级数字（见 §5）均复核一致。 |
| timeout 缺失预测口径 | **通过** | `baseline/results.jsonl` 按 `article_hash` 取最新 extract：gold 133 篇为 success=98/not_applicable=14/failure:timeout=21；21 篇按整条 extraction 置空计缺失，每字段 `missing_prediction_count=21`、n 不减；gold/预测文件未被改写。 |
| exact / coverage / bootstrap CI | **部分通过（见 Must M2）** | 点估计与主指标 CI 正确、300 次 bootstrap 可复现；但新增 `span_present_rate` 的 bootstrap CI 用了错误分母，20/20 有预测字段的 CI 不含点估计（M2）。 |
| 证据 span 存在/重叠/格式指标 | **不通过（Must M1/M2）** | rules 预测 100% 带 in-bounds span、格式正确率 100%；但 gold spans 基准是 `input.body`，rules spans 基准是 `gold.clean_body`，56/133 篇两者不一致，指标跨坐标比较；详见 M1。 |
| 来源/长度/类别切片 | **通过（有口径说明）** | 报告切片数字与产物 JSON 完全一致（长度 short 17.60/5.04、medium 21.21/11.26、long 14.54/12.21；4/10 来源 rules 高于 baseline，最大来源 n=60 15.64 vs 11.19；类别 5 项均一致）。切片 CI 为 200 次而非 300 次（S1）；切片 macro 分母为切片内字段并集（S8）。 |
| 规则提升数字与限制表述诚实 | **通过（附披露建议 S3）** | 报告明示 rules 11.57% 仍远低于 LLM 18.33% 与规范 ≥90%，不能切换主路，生产保持 legacy；复算确认移除机构规则后 rules-v2 macro F1=6.2232%（旧 WP5 6.22%），本轮提升全部来自新增 `OrganizationExtractor`。报告称“未据此调参”属同集诊断、无法证明未看诊断集迭代，建议改述（S3）。 |
| 规则新增回归（负例/多来源/长文/格式错误） | **通过（附补充建议 S4）** | `tests/test_extraction_field_extractors.py:533-588` 覆盖机构标签/红头/落款、收文机关/泛称/企业个人负例、联合/多候选/长文；`316-357` 多来源 schema 用例含 `industry_policy.issuing_authority`；`591-628` 覆盖大写金额/百分比、非法日期/格式错误金额/文号/联系人/长文。机构规则自身缺少格式错误/超长候选专门用例（S4）。 |
| 未在测试集调阈值/泄漏标签 | **通过（附说明 S3）** | 测试/应用/工具代码无任何对 `.local/eval`、`single-test`、gold/prediction 产物的引用（grep 0 命中）；阈值固定为 `EXTRACTION_RULE_MIN_CONFIDENCE=0.75`、`EXTRACTION_LOCAL_MIN_CONFIDENCE=0.80`。但 gold 为 unfrozen 单人参考、无冻结 test；规则使用 gold category 路由（报告已披露，属 field-level 隔离口径），新机构规则与本评估同集，属同集诊断而非泛化证据（S3）。 |
| 未把单人参考当 gold / 未改 acceptance_eligible | **通过** | gold 文件 133 条：`gold_frozen=false` 全部、`annotation.status=annotator_a_done`、`annotator_b/arbitration=null`、`annotator_id=ai-codex`；`eval_extraction_rules` 输出 `acceptance_eligible=false`，blockers 含 unfrozen/133<500/10<50/来源不足/层不足；gold 记录无 `acceptance_eligible` 字段。gold/single-test-filled mtime 14:35-14:38，早于 WP4 产物 16:40-16:42；未发现改动。 |
| 本地模型准入门阻断未审查下载 | **通过（附加固建议 S5/S7）** | `tools/local_model_admission.py` 离线 fail-closed：不联网/不下载，拒绝运行时下载/联网、缺 license 评审/离线权重 hash/路径穿越/资源预算/冻结 test ≥500 篇 ≥50 来源/acceptance_eligible；示例 manifest CLI 默认 exit 0、`--require-admitted` exit 1；`LocalModelAdapter` 默认 backend/path 空即 unavailable，`_LOCAL_LOADERS` 默认空、无第三方 loader 注册；准入工具不写镜像/Dockerfile。准入门未接入运行时/loader 注册（S5），`verified_files` 计数有偏差（S7）。 |
| 未触碰生产/自动清单/禁止文件 | **通过** | 代码默认 `EXTRACTION_ENGINE_MODE=legacy`、各 stage `*_ENGINE_MODE=legacy`、local backend/path 默认空（`app/settings.py:295-343`）；`pipeline.py:669-675` 仅对非项目文章清旧清单、不自动生成；`checklist_service.py` 明确按需生成；WP4 报告称未连接生产/未调付费 LLM/未联网下载模型，产物与源码未见生产/密钥/.env 改动。共享脏工作区导致个别文件所有权无法由 git 归因（见 §8），但 WP4 文件清单内未见越界。 |
| 兼容与 fallback 测试 | **通过** | `test_extraction_routing.py`：legacy 默认保留 LLM 结果；shadow 不改正式字段且只写脱敏摘要；hybrid 低置信规则回退 legacy LLM（新增回归 `231-245`）；LLM 失败/无 LLM 回退规则；非法模式回退 legacy；本地模型不可用/加载失败/推理异常/部分失败隔离且不泄漏本地字段。`stage_routing.py` 的 `rules` 主路模式目前无按置信度自动回退（报告 §4 已承认，S6）。 |
| 报告隐私与受控产物边界 | **通过** | 对 `wp4` 下 JSON/MD、`wp4-implementation-report.md`、`wp4-local-model-gate.md`、示例 manifest 做 24 字正文 n-gram 扫描，命中 0；报告仅含聚合指标、字段名、去标识 source_id 与计数；原始预测/正文留在 `.local` 受控目录。 |
| 独立测试可复现 | **通过** | 定向 116 passed；全量 917 passed（进程内清 proxy 后）；ruff/mypy 通过；评估产物可逐字节/整份 JSON 复现（见 §6）。 |

## 3. Must（必须修复后才能通过）

### M1（Must）证据 span 指标跨坐标基准比较，重叠/完全一致率结论无效

- **文件/行号**：
  - `.local/eval/gold/README.md:64`：标注规范写明 `spans 基准 input.body（Unicode 码点，左闭右开）`。
  - `tools/eval_extraction_rules.py:701-707`：规则在 `gold.clean_body` 上运行；`:156-164` 只在 `end <= len(text)`（即 clean_body 长度）时保留 span。
  - `tools/score_quality_eval.py:205-234`：`_valid_spans/_spans_equal/_spans_overlap` 直接比较字符偏移，不校验文本边界，也不做坐标映射。
  - `E:\news\docs\implementation-reports\wp4-implementation-report.md:59` 把低重叠率解释为“gold 可能标整段”。
- **证据（均为聚合计数，未输出正文）**：
  - 133 篇中 `input.body == gold.clean_body` 仅 77 篇，56 篇不同；752 个 gold span 在 `input.body` 中与 `raw_text` 匹配 752/752，在 `clean_body` 中仅 441/752；21 个 gold span 超出 `clean_body` 长度（涉及 18 篇、7 个字段；最长超出约 94 字符），但全部在 `input.body` 范围内。
  - 按坐标是否一致分组：body 相同组（66 个可比较预测）span 重叠率 78.79%、exact 35；body 不同组（115 个）重叠率 45.22%、exact 4。总聚合 57.60% 被坐标失配系统性拉低。
  - 报告引用的 `project_application.issuing_authority` 重叠率 12.5% 同样可能主要来自坐标差异，而非“gold 标整段”。
- **影响**：新交付的 span 存在率/重叠率/完全一致率与报告 §2.2 对该指标的解释不可作为证据定位质量结论；`_valid_spans` 对越界 span 静默接受，无法发现此类数据/口径错误。主指标 P/R/F1/exact 基于值比较，不受此问题影响。
- **建议**：统一文本基准（例如规则在 `input.body` 上运行，或将 gold spans 按同一规范化映射到 `clean_body`；或对 56 篇差异记录标注不可比较并从 span 指标剔除）；`score_quality_eval` 接收正文长度/文本校验 `0 <= start < end <= len(text)`，对越界 span 单列/报错；重算并更新 span 指标与报告；补充“坐标不一致”回归测试。

### M2（Must）`span_present_rate` 的 bootstrap CI 分母错误，20/20 字段 CI 与点估计矛盾

- **文件/行号**：`tools/score_quality_eval.py:544` 点估计 = `span_present.sum() / pred_count`（条件于预测非空）；`:586` bootstrap = `span_present[idx].mean(axis=1)`（除以全部 n，包含预测为空记录）。
- **证据**：`rules_v2_quality_eval.json` 中 20 个有预测字段 `span_present_rate` 点估计均为 1.0，但其 `span_present_rate_ci_95` 全部不包含 1.0；例如 `enterprise_certification.issuing_authority` 点估计 1.0，CI `[0.090226, 0.203008]`（pred=19/133）；`project_application.deadline` 点估计 1.0，CI `[0.015038, 0.082707]`（pred=6/133）。`tests/tools/test_score_quality_eval.py:469-488` 只断言 `span_present_rate_ci_95 in field`，未校验 CI 一致性，故未暴露。
- **影响**：报告 §2.1 宣称“所有指标为 300 次 bootstrap 95% CI”，此新指标 CI 实际是“全体记录中带 span 的比例”的 CI，与点估计不是同一统计量，误导区间解释。
- **建议**：改为条件 bootstrap，例如 `safe_div(span_present[idx].sum(axis=1), pp[idx].sum(axis=1))`（分母为每次重采样中预测非空数）；补“点估计=1.0 时 CI 必须包含/接近 1.0”的回归测试与分母为 0 的用例；重生成产物。

## 4. Should（建议修复/披露，不单独阻断结论）

| ID | 位置 | 证据与问题 | 建议 |
| --- | --- | --- | --- |
| S1 | `wp4-implementation-report.md:44`；`tools/score_quality_eval.py:890,959-970` | 报告称“所有指标为 300 次 bootstrap”，但产物 `slices_bootstrap.samples=200`；`score_slices` 内部 `min(bootstrap,200)` 还会静默截断显式 `--slice-bootstrap >200`。 | 报告改为“总体 300 / 切片 200”；去掉显式参数被静默截断或写明上限。 |
| S2 | `tools/score_quality_eval.py:188-192`；`tests/tools/test_score_quality_eval.py:453-466` | `_load_predictions` 对缺 `schema_version` 的预测行放行，只拒绝非空且不符；报告/测试表述为“gold/预测 schema_version 必须为当前 gold-1”。 | 预测行强制要求 `schema_version==gold-1`（或报告明确缺省兼容），补缺字段测试。 |
| S3 | `wp4-implementation-report.md:21,44`；`tools/eval_extraction_rules.py:701`；`gold.single-ai.diagnostic.jsonl` | 无冻结 test；新 `OrganizationExtractor` 在本轮新增后于同一 133 篇单参考集报告 6.22%→11.57%（复算全部提升来自该规则），属同集/样本内提升；报告称“未据此调阈值/调参”无法由产物证明。规则使用 gold category 路由而 baseline 使用自身预测分类（`other` 切片 baseline macro F1=0.0、rules=None），报告只披露前者未披露后者对比不对称。 | 将 11.57% 明确定位为“同集开发诊断上界，非泛化估计”；披露 baseline/rules schema 路由不对称；在具备独立 label 的 dev 或冻结 test 上复评后再评估路由。 |
| S4 | `tests/test_extraction_field_extractors.py:533-588` | 新机构规则有负例、多来源、长文、联合/多候选，但无专门格式错误/超长机构候选/标签带句读回归；`131-150,605-628` 的格式错误用例未覆盖 issuing_authority。 | 补机构规则格式错误与超长/异常标签用例，满足 WP4“每条规则都有格式错误回归”。 |
| S5 | `app/extractors/adapters.py:60-72,94-113`；`tools/local_model_admission.py` | 准入门是独立离线脚本，运行时/`register_local_loader` 不读取准入结果；未来接入只需注册 loader 即可绕过 manifest/hash 校验。 | 在启用本地模型前把 loader 注册/加载绑定到已准入 manifest/hash 校验（fail-closed）；至少加 CI 检查禁止未准入模型进入镜像/注册。 |
| S6 | `app/stage_routing.py:110-112`；`wp4-implementation-report.md:82` | `rules` 主路模式按 canary 直接输出 rules，未实现按置信度自动回退 legacy（extraction 的 hybrid 有回退）。报告已承认；默认全 legacy、rules 未获批，当前不生效。 | 在允许 rules canary 前补低置信回退与测试；加入启用前门禁。 |
| S7 | `tools/local_model_admission.py:112-118` | `_check_weights` 在 size/hash 不匹配时已置 `ok=false`，但随后仍无条件 `verified += 1`，`verified_files` 会虚报已校验文件数。 | 仅当 size 与 hash 均匹配才递增 `verified`，补断言。 |
| S8 | `tools/score_quality_eval.py:878-915`；`wp4_54field_report.md:107-112` | 切片 macro 在切片内字段并集上平均（非固定 54 字段），导致 `other` 切片 baseline 0.0 与 rules `None` 不可比；报告未说明切片分母。 | 在报告/JSON 注明切片字段分母与 None 语义，或统一固定 54 字段重算切片并注明。 |
| S9 | `tests/tools/test_eval_extraction_rules.py`；`tools/eval_extraction_rules.py:834-838,981` | 新增 `--out-pred` 未被任何测试引用（grep 无 out-pred/out_pred）；本次独立复现正常，但缺回归保护。 | 增加 `--out-pred` 写出 schema_version/record_id/predictions/spans 的测试。 |
| S10 | `wp4-implementation-report.md:41`；`wp4_54field_summary.json` | 报告称工具输出 `acceptance_eligible=false`，但 `score_quality_eval.py` 只输出 `final_report_eligible=false`；`acceptance_eligible` 来自 `eval_extraction_rules` 与手写 summary JSON。 | 统一输出字段来源说明或在 summary 注明计算来源。 |

## 5. 报告数字逐项复核（独立复算结果）

全量 133 篇、54 字段（gold 非空字段总数 770）：

| 方案 | macro P / R / F1 | macro F1 CI | micro P / R / F1 | micro F1 CI | exact | pred / gold | coverage |
| --- | --- | --- | --- | --- | --- | --- | --- |
| baseline（21 timeout 缺失） | 21.10% / 17.05% / 18.33% | [14.09%, 21.11%] | 24.53% / 18.57% / 21.14% | [17.69%, 24.46%] | 88.60% | 583/770 | 8.12% |
| rules-v2 | 16.76% / 9.18% / 11.57% | [9.15%, 13.29%] | 38.04% / 9.09% / 14.68% | [11.55%, 17.82%] | 90.21% | 184/770 | 2.56% |

- 独立复算的 TP：baseline 143（micro P=143/583=24.53%，R=143/770=18.57%）；rules-v2 70（P=70/184=38.04%，R=70/770=9.09%）。
- 独立复算的字段级：rules-v2 `enterprise_certification.issuing_authority` support20/pred19/tp17（P 89.47/R 85.00/F1 87.18）、`project_application.issuing_authority` 14/8/8（100/57.14/72.73）、`industry_policy.effective_date` 5/3/3（100/60/75）、`project_application.deadline` 12/6/6（100/50/66.67）、`industry_policy.document_number` 7/6/4（66.67/57.14/61.54）、`funding_subsidy.issuing_authority` 9/4/3（75/33.33/46.15）、`talent_application.issuing_authority` 34/13/10（76.92/29.41/42.55）、`industry_policy.issuing_authority` 22/8/6（75/27.27/40.00）、`talent_application.contact` pred28/TP0；baseline 的 `talent_application.issuing_authority` support34/pred27/tp24（88.89/70.59/78.69）、`funding_subsidy.deadline` 9/4/4（100/44.44/61.54）、`funding_subsidy.funding_standard` 6/4/3（75/50/60）、`project_application.deadline` 12/12/7（58.33/58.33/58.33）、`industry_policy.document_number` 7/7/4（57.14/57.14/57.14）——与报告一致。
- 切片与报告一致：长度 short/medium/long：baseline 17.60/21.21/14.54%，rules 5.04/11.26/12.21%；来源 4 个 rules 高于 baseline、6 个低/平，最大来源 n=60：15.64 vs 11.19%；类别 enterprise 2.63→7.27、project 12.51→19.50 高于，industry 21.64→19.62、funding 12.01→7.91、talent 7.15→6.47 低于（均在产物中）。
- WP6 阶段数字复核（`baseline_vs_rules_stage_eval.json`）：category 75.188/44.361%、macro F1 74.140/44.717%、industry 79.699/55.639%、relevance MAE 18.211/28.837、±10 60.902/18.797%、tags micro P/R/F1=58.019/32.199/41.414% 与 46.218/43.194/44.655%、macro F1 21.952/26.752%、value acc 57.143/23.308% —— 与 `wp5-wp6-single-ref-eval-report.md` 和 WP4 报告 §2.3 一致；`acceptance_eligible=false`、`final_report_eligible=false`。
- `base-map.json`：133 条、与 `single-test-filled.jsonl` 的 `input.published_at` 日期全部一致（0 缺失/0 不符）。
- 额外验证：内存中禁用 `OrganizationExtractor` 后 rules-v2 macro F1=6.2231%、micro=5.765%、P=9.0456%、R=4.8844%，与旧 WP5 报告 6.22% 一致，确认本轮提升 6.22%→11.57% 全部来自新增机构规则（报告表述“主要来自”偏保守但诚实）。

## 6. 实际测试命令与结果

环境：`E:\news-insight\.venv\Scripts\python.exe`（Python 3.14 venv）；所有命令在 `E:\news-insight` 下执行；pytest 进程内清除环境变量名含 `proxy` 的变量（本机存在小写 `http_proxy/https_proxy/no_proxy`）。

| 命令（摘要） | 实际结果 |
| --- | --- |
| `python -m pytest -q tests/test_extraction_field_extractors.py tests/test_extraction_routing.py tests/tools/test_score_quality_eval.py tests/tools/test_eval_extraction_rules.py tests/tools/test_eval_stage_strategies.py tests/tools/test_local_model_admission.py tests/test_wp6_routing.py`（清 proxy） | **116 passed in 8.71s**（与报告 116 一致；耗时差异正常） |
| 全量 `pytest -q`（Python 进程内清空所有含 proxy 环境变量） | **917 passed in 249.22s**（与报告 917 一致）。说明：首次直接 PowerShell `Remove-Item Env:HTTP_PROXY...` 未清除小写代理变量，导致 52 failed/865 passed，失败为 `httpx.InvalidURL: Invalid port: ':1]'`（`test_llm/test_pipeline/test_api` 等）；改为进程内清理后全通过。该首次失败与 WP4 代码无关。 |
| `python -m ruff check app tests tools` | `All checks passed!`（exit 0） |
| `python -m mypy app tools` | `Success: no issues found in 77 source files`（exit 0） |
| `python tools/local_model_admission.py --manifest fixtures/eval/local-model-admission.example.json` | exit 0，`gate_ok=true`，`any_eligible=false`，候选 `eligible=false`，blockers 含 revision/license/weights/runtime_requires_network/资源/benchmark 等 20 项 |
| 同上加 `--require-admitted` | exit 1（未准入阻断） |
| `python tools/eval_extraction_rules.py --gold .local/eval/gold/single-test/gold.single-ai.diagnostic.jsonl --split test --include-unfrozen --base-map .local/eval/gold/single-test/wp4/base-map.json --bootstrap 300 --seed 20261230 --out-pred <tmp>/rules_pred.jsonl ...` | 新生成预测与产物 `rules_v2_predictions.jsonl` **字节级完全一致**；`rules_macro_f1=0.115679`，`acceptance_eligible=False`；blockers：含 unfrozen、133<500、10<50、6 个来源样本<10、content_quality=noisy 层 9<10 |
| `python tools/score_quality_eval.py --gold <gold> --pred baseline_test_predictions.jsonl --split test --include-unfrozen --bootstrap 300 --seed 20261230 --extract-results .local/eval/gold/baseline/results.jsonl --out-json <tmp>/base.json ...` | 新 JSON 与产物 `baseline_quality_eval.json` **整份相等**（`identical=True`） |
| 同命令（pred=rules_v2_predictions.jsonl，不带 `--extract-results`；带 baseline results 会把 baseline 的 21 篇 timeout 错误套用到 rules，macro F1 降至 0.10139） | 新 JSON 与产物 `rules_v2_quality_eval.json` **整份相等**；说明规则评估产物确为“无 timeout 缺失”口径 |
| 自写只读复核脚本 | 见 §5；另核对 span 统计（见 M1/M2）与 body 泄漏扫描（0 命中） |

## 7. 通过项与安全边界摘要

- 主指标与报告一致、可逐字节/整份 JSON 复现；单参考 133 篇、unfrozen、acceptance=false 的口径未被破坏。
- 限制表述诚实：rules/hybrid 不主路、生产默认 legacy、未启用自动清单、未调用付费 LLM/未联网下载模型；本地模型无候选通过。
- `pipeline.py:669-675` 仅删除非项目文章旧清单，无自动生成；`checklist_service.py` 为按需清单。
- 未改 gold/prediction/acceptance 标志；gold 关键文件 mtime 早于 WP4 产物；无 `.local/eval` 引用进入 tests/app/tools。
- 报告/产物无正文泄漏（24 字 n-gram 扫描 0 命中）。
- 本次审查未 commit/push/reset/clean，未改业务代码/测试/gold/生产配置，仅新增本报告；测试正常更新 `.pytest_cache`/缓存；临时复现目录位于 `%TEMP%` 并已清理。

## 8. 未验证项与边界

1. **未连接/读取生产**：未检查生产容器环境、`.env`、实际 `EXTRACTION_ENGINE_MODE`/stage mode/local backend 环境变量与镜像；只核对代码默认 legacy/空与报告声明。若生产环境变量显式覆盖，本审查无法发现（WP0 已记录生产快照为 legacy，但本轮未复核实时值）。
2. **无规范 gold/冻结 test**：133 篇仅单人 AI 辅助参考（unfrozen），未做双人盲标/仲裁；规则泛化能力、WP4 报告“未调参”声明无法用独立留出集验证。
3. **未重跑真实 LLM baseline**：沿用既有冻结预测产物（未调用付费 provider）；仅校验 baseline/results/latest extract 状态与 JSON 一致性。
4. **共享脏工作区归属**：四仓库共享脏工作区；`app/settings.py`、`pipeline.py`、`main.py`、`search_semantic.py`、`db.py` 等在 16:30-16:40 有并行工作包改动，无法仅凭 git 判断 WP4 是否间接触碰；本审查只确认 WP4 报告文件清单、默认值、清单行为与评估产物一致。
5. **未运行真实模型/OCR/生产 HTTP/容器重启**（按计划免授权不做）。
6. `rules_v2_vs_baseline_extraction.json/md` 未逐字段复核，仅核对与主指标一致的部分；`wp4_54field_summary.json` 的 acceptance 字段为手工汇总，已核对其与工具计算一致。

## 9. 最终判定

**FAIL（不通过独立审查，需复审）**。

- 通过部分：54 字段主指标/字段级/切片数字可复现且与报告一致；timeout 缺失口径、单人参考边界、规则仍远低于 LLM/≥90% 的诚实声明、默认 legacy/不触生产/不恢复自动清单/不改 acceptance 标志、本地模型离线 fail-closed 门槛、定向 116 与全量 917 测试、ruff/mypy 均通过。
- 阻断项：**M1（span 基准错位导致 span 指标不可信）**、**M2（span_present_rate bootstrap CI 分母错误，20/20 字段 CI 不含点估计）**。二者均属 WP4 本轮明确交付的评估器修复/证据指标，需修复并重生成评估产物与报告后复审。
- 建议随复审一并处理 S1（CI 次数表述）、S2（预测 schema_version 缺失放行）、S3（同集诊断/路由不对称披露）、S4（机构格式错误回归）、S5（准入门运行时绑定）、S7（verified_files 计数）。核心代码与安全边界无需回滚，可保留；在质量门槛与复审通过前继续维持 legacy。

> **复审更新（2026-12-31 17:48）：以上 §9 FAIL 为初审结论，已被 §10 复审取代；修复后最终结论为 PASS（无剩余 Must）。**

---

## 10. 复审（2026-12-31 17:30–17:48）：M1/M2 与 S1–S10 修复核验

### 10.1 复审结论

**最终结论：PASS（通过独立复审；无剩余 Must）**。前次两项 Must（M1 证据 span 跨坐标、M2 span_present 条件 CI）均已实质修复并独立复核；S1–S5、S7–S10 已关闭，S6（stage rules 低置信回退）按报告明示保留为“启用 rules canary 前必须补齐”的前置门禁，当前全部默认 legacy、rules 未启用，不阻断本次 WP4 验收。仍保留 4 条非阻断 Should（见 §10.4）。

### 10.2 M1 / M2 复核

**M1（已修复，关闭）**

- 代码：`tools/eval_extraction_rules.py:179-257` 新增 `--packet` 读取盲标 packet 的 `input.body`，按忽略空白子序列把 clean_body 坐标 span 重映射到 `input.body`（映射失败 fail-closed 丢弃并计数）；预测行写 `span_reference`。`tools/score_quality_eval.py:211-229,275-289` 新增 `--span-lengths`，强制 `0<=start<end<=len(input.body)`，越界/负值/非法 span 不计入有效 span 并分别计入 `gold_span_invalid_count` / `pred_span_invalid_count`。
- 产物与独立复算：`span-lengths.json` 133 条，全部等于 `single-test-filled.jsonl` 的 `len(input.body)`；`rules_v2_predictions.jsonl` 133 行 `span_reference=input.body`；`rules_v2_vs_baseline_extraction.json` 的 `span_reference=input.body`、`span_remap={records_with_body:133, records_remapped:56, spans_dropped:0}`。独立扫描：gold 752 个 span、pred 184 个 span 在 `input.body` 下越界均为 **0**；所有字段 `gold_span_invalid_count=pred_span_invalid_count=0`（未越界）。
- 指标：重算后 macro span 重叠率 **77.75%**、字段级 span 完全一致率均值 **7.44%**、span 存在率/格式正确率 100%。独立复算（macro）：overlap 0.777547、exact 0.074430；micro 口径为 overlap **76.24%**（138/181）、exact **8.51%**（64/752），与 JSON 一致（见 R2 措辞建议）。`project_application.issuing_authority` 重叠率仍为 12.5%（已在正确坐标下），报告 §2.2/§9 与合并报告已更正为“不再归因为 gold 标整段定论、需人工核对标注口径”，归因表述已更正。
- 结论：M1 关闭。

**M2（已修复，关闭）**

- 代码：`tools/score_quality_eval.py:633-642` 的 `span_present_rate` bootstrap 改为条件分母：`span_present[idx].sum(axis=1) / pp[idx].sum(axis=1)`（`_safe_div_arr`，每次重采样分母为预测非空数）。
- 产物：`rules_v2_quality_eval.json` 中所有有预测字段（20 个）`span_present_rate` 点估计与 CI 一致，**不一致字段数=0**；点估计=1.0 的字段 CI 均为 `[1.0, 1.0]`（如 `enterprise_certification.issuing_authority`、`project_application.deadline`）。
- 测试：`tests/tools/test_score_quality_eval.py:488-512` 断言点估计 0.5 时 CI 为 `[0.5, 0.5]`、全 1 时 CI 为 `[1.0, 1.0]`；独立运行通过。
- 结论：M2 关闭。

### 10.3 S1–S10 核验

| 项 | 状态 | 独立核验证据 |
| --- | --- | --- |
| S1 切片 bootstrap | **通过** | 产物 `baseline_quality_eval.json` 与 `rules_v2_quality_eval.json` 的 `slices_bootstrap.samples=300`，总体 `bootstrap.samples=300`；`score_quality_eval.py:962` 切片 bootstrap 等于总体参数；报告 §2.1/§2.2 已统一写 300。 |
| S2 schema_version 严格 | **通过** | `score_quality_eval.py:181-198` 默认拒绝缺失/不符的 `schema_version`；独立对 `baseline_test_predictions.jsonl` 不带兼容开关调用得到 `ScoreError: 预测第 1 行缺少 schema_version`；baseline 产物使用显式 `--allow-missing-schema-version` 可复现；rules 预测 133 行均带 `schema_version=gold-1`；新增测试 `473-485`。 |
| S3 同集/路由不对称披露 | **通过** | 实施报告 §2.1:42、合并报告头、`wp4_54field_summary.json`、`rules_v2_vs_baseline_extraction.json.dataset`、54 字段报告均明示“同集开发诊断上界、非泛化、非规范验收；rules 用 gold.category 路由而 baseline 用自身预测分类；无法证明未看过诊断集迭代”。 |
| S4 机构格式错误回归 | **通过** | `tests/test_extraction_field_extractors.py:591-612` 新增超长机构（>34）、带“关于”、悬空分隔符、无效联合、缺冒号、双盖章后缀用例；`app/extractors/organizations.py:57-105` 增加长度上限、悬空分隔符/伪机构拒绝逻辑；定向测试通过。 |
| S5 准入门运行时绑定 | **通过（附 R3 建议）** | `app/extractors/adapters.py:71-177`：`register_local_loader` 强制 `admission` 并校验 manifest_version/eligible/license approved/离线权重 path+sha256+size/禁止运行时下载联网/冻结 test ≥500 篇 ≥50 来源/acceptance_eligible/evidence_path；`:237-242` 加载前复核权重存在/大小/sha256，篡改即 `admission_weight_*` 且不调用 loader；`tests/test_extraction_routing.py:385-420` 断言缺失/拒绝/样本不足/运行时下载均 ValueError、篡改后 zero-load。默认 backend/path 空，无真实 loader；独立运行 admission CLI 仍 exit 0/加 `--require-admitted` exit 1。 |
| S6 stage rules 低置信回退 | **保留（非本次阻断）** | 报告 §4:79、§6:97、§9:127 明示未实现（需改 pipeline/stage_executors，范围外）；`app/stage_routing.py:110-112` 仍直接输出 rules；作为启用 rules canary 前必须补齐的门禁，当前未启用、默认 legacy。 |
| S7 verified_files 虚报 | **通过** | `tools/local_model_admission.py:95-124` 仅 `file_ok` 为真时 `verified += 1`；`tests/tools/test_local_model_admission.py:123-130` 断言正确文件为 1、hash 不匹配为 0；定向测试通过。 |
| S8 切片固定 54 字段 | **通过** | `score_quality_eval.py:502-506,1050-1059` 透传总体 `field_keys`；独立检查 baseline/rules 的 source/length_bucket/category 每个切片 `extraction.fields` 数量均为 **54**；`other` 切片 baseline/rules macro F1 均为 0.0；报告 §2.2 切片数字已更新并与固定 54 字段独立复算一致（short 14.66/4.01、medium 21.21/11.26、long 14.54/12.21；来源仅 3 个 rules 高于 baseline，最大来源 12.74/6.84；类别仅 enterprise 1.02→1.61 高于，其余均更低）。 |
| S9 --out-pred 测试 | **通过** | `tests/tools/test_eval_extraction_rules.py:447-475` 新增 clean_body→input.body 映射/丢弃测试；`:478-520` 新增 `--packet/--out-pred/--out-span-lengths` 端到端测试（schema_version/record_id/span_reference/边界/raw_text/长度文件/remap 元数据）；本次独立重跑预测字节级一致。 |
| S10 acceptance 来源 | **通过** | 报告 §2.1:41 明示 `acceptance_eligible` 来自 `eval_extraction_rules` 关卡、`score_quality_eval` 仅输出 `final_report_eligible`；`wp4_54field_summary.json` 增 `acceptance_eligible_source`；合并报告头与 `eval_extraction_rules` dataset 元数据一致。 |

### 10.4 复审后剩余 Should（均非阻断）

- **R1（低）span 重映射贪心对齐在重复字符场景会加宽 3/184 个 span**：独立检查 pred span 的 `input.body` 子串与 `raw_text` 对比，181/184 归一化相同；3 个不同（`talent_application.contact` ×2、`industry_policy.document_number` ×1），body 段比 raw 分别宽 47/66/92 字符，但归一化 `raw_text` 仍被包含在映射 span 中，且三者与 gold 的 overlap 均为 true、exact 为 false（不改变本指标结论）。建议用 raw_text 最近匹配/词边界锚定替代纯贪心子序列，补充重复字符回归；或在报告脚注说明。
- **R2（低）重叠率/精确率宏微口径措辞**：报告“整体重叠率 77.75%”与“字段级完全一致率均值 7.44%”均为 **macro 均值**（overlap 分母为 20 个有可比重叠的字段，exact 分母为 54 字段）；micro 口径为 overlap 76.24%（138/181）、exact 8.51%（64/752）。数字正确、与 JSON 一致；建议统一标注 macro/micro，避免“整体”被误读为 micro。
- **R3（低）运行时准入校验是离线准入门字段的子集**：`adapters._validate_admission` 未复核 `policy`、runtime 资源预算、benchmark 分数区间、`weights.offline_verified` 等字段；实际权重文件 hash/size 在加载前已强制校验。建议未来共享完整校验函数（避免两处规则漂移）并继续按报告要求人工批准。
- **R4（前置门禁）S6 stage rules 低置信自动回退仍未实现**：当前默认 legacy 且 rules 未获批；启用 rules canary 前必须补 pipeline/stage_executors 回退与测试。

### 10.5 复审实测命令与结果

- 定向测试（Python 进程内清 proxy）：7 文件 **124 passed in 8.85s**（报告称 124 passed / 9.39s，计数一致）。
- 全量测试（同环境）：**932 passed in 326.10s**（报告 932 passed / 189.19s；计数一致，耗时受并行负载影响）。
- `ruff check app tests tools`：**All checks passed!**（exit 0）；`mypy app tools`：**Success: no issues found in 77 source files**（exit 0）。
- 准入 CLI：示例 manifest 默认 exit 0（eligible=false），`--require-admitted` exit 1。
- 产物复现（临时目录，未写入仓库/受控产物）：
  - `eval_extraction_rules.py --gold gold.single-ai.diagnostic.jsonl --pred baseline_test_predictions.jsonl --split test --include-unfrozen --base-map wp4/base-map.json --packet single-test-filled.jsonl --bootstrap 300 --seed 20261230 --out-pred ... --out-span-lengths ... --out-json ...`：新 predictions 与 `rules_v2_predictions.jsonl` **字节级一致**（86939 B）；`span-lengths.json` 字节级一致（3914 B）；vs JSON 的 dataset/rule_version/bootstrap/rules.fields/macro/micro/normalization 与产物一致。
  - `score_quality_eval.py --gold ... --pred baseline_test_predictions.jsonl --split test --include-unfrozen --bootstrap 300 --seed 20261230 --extract-results baseline/results.jsonl --span-lengths wp4/span-lengths.json --allow-missing-schema-version --out-json ...`：新 JSON 与 `baseline_quality_eval.json` **整份相等**。
  - `score_quality_eval.py --gold ... --pred rules_v2_predictions.jsonl --split test --include-unfrozen --bootstrap 300 --seed 20261230 --span-lengths wp4/span-lengths.json --out-json ...`：新 JSON 与 `rules_v2_quality_eval.json` **整份相等**。
  - 独立复算主指标不变：baseline macro P/R/F1=21.10/17.05/18.33%（CI [14.09,21.11]）、micro P/R/F1=24.53/18.57/21.14%、exact 88.60%、583/770、coverage 8.12%；rules-v2 macro=16.76/9.18/11.57%（CI [9.15,13.29]）、micro=38.04/9.09/14.68%、exact 90.21%、184/770、coverage 2.56%。
- 本次复审仅追加本报告；未改代码/测试/gold/生产配置，未 commit/push；临时复现目录已清理。未验证边界同 §8：仍未读取生产实时环境、无 held-out/冻结 gold、未重跑真实 LLM baseline。

