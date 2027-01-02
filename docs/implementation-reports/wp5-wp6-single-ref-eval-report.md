# WP5/WP6 单参考标签对照评估报告（2026-12-31）

## 0. 标签来源与口径（重要）

- 评估集：`E:\news-insight\.local\eval\gold\single-test\single-test-filled.jsonl`，**133 篇 test split**，`annotator_id=ai-codex`、同一分钟导出；用户确认“AI 只是把自己的标注结果处理了一下”，按用户要求作为**单人参考金标**用于本次候选对照。
- 它不是规范要求的双人独立盲标 + 第三方仲裁金标；schema 仅允许以 `gold_frozen=false` 诊断使用，评估工具输出 `acceptance_eligible=false`、`final_report_eligible=false`（blockers：`unfrozen_gold_included`、`sample_size_below_500`、`sources_below_50`、`min_per_source_below_10`、`min_per_layer_below_10:content_quality:noisy`）。本报告所有数字均为**单参考标签下的诊断指标**，不替代规范验收。
- 冻结 LLM baseline：`group/freemodel`，temperature 0.1，timeout 60s，concurrency 4；prompt versions classify-445c8998 / relevance-689b7b53 / tags-af8090a7 / extract-48c3c185 / value-v2.1；test split 112/133 完整（21 篇仅 extract 真实上游 timeout，作为缺失预测参与评分，故 baseline 抽取指标偏保守）。
- WP5 规则抽取使用 gold category 路由 schema（隔离类别误差、评估字段能力）；body 用 `articles.private.jsonl` 原文，base date 取文章 published_at；legacy=`extract_with_rules`，v2=`extract_with_rules_v2`。
- WP6 规则候选为完整 rules 模式自洽输出：category_with_rules → industry_with_rules → tag_with_rules → rule_relevance_hit（用 rules 分类作先验）→ extract_with_rules_v2 → 无 LLM 的 value 规则分；对应生产 shadow/rules 候选。生产默认仍全部 legacy，未改任何运行配置/生产库。

## 1. WP6 阶段级对照（冻结 LLM baseline vs rules 候选，n=133，覆盖率均 100%）

| 阶段/指标 | 冻结 LLM baseline | rules 候选 | 差值（rules - baseline） |
|---|---:|---:|---:|
| category accuracy | 75.19% | 44.36% | **-30.83pp** |
| category macro F1 | 74.14% | 44.72% | -29.42pp |
| category micro/precision/recall | 75.19% | 44.36% | -30.83pp |
| industry accuracy | 79.70% | 55.64% | **-24.06pp** |
| industry macro F1 | 70.60% | 40.58% | -30.03pp |
| relevance MAE（越低越好） | 18.21 | 28.84 | +10.63（变差） |
| relevance ±10 内命中率 | 60.90% | 18.80% | -42.10pp |
| relevance Spearman | 0.5847 | 0.4611 | -0.1236 |
| relevance Kendall | 0.4408 | 0.3290 | -0.1118 |
| relevance NDCG@10 | 0.9724 | 0.9219 | -0.0505 |
| tags micro P / R / F1 | 58.02% / 32.20% / 41.41% | 46.22% / 43.19% / 44.65% | P -11.80pp；R +10.99pp；F1 +3.24pp |
| tags macro F1 | 21.95% | 26.75% | +4.80pp |
| tags exact match | 4.51% | 6.77% | +2.26pp（仍极低） |
| value_band accuracy | 57.14% | 23.31% | **-33.83pp** |
| value_band macro F1 | 56.57% | 17.06% | -39.51pp |

### 结论（WP6）
- 规则候选在 **category / industry / relevance / value** 上显著低于冻结 LLM baseline，远未达到规范≥90% 或任何合理非劣门槛；**不得切换 rules/hybrid/canary 为主路径**，生产继续默认 legacy。
- tags 规则召回略高、F1 略好但精确率下降且 exact match 仅 6.77%，不足以替代 LLM 标签；只适合作为候选召回/兜底，不能主路替换。
- 可继续使用 shadow 模式收集候选与 LLM 的对照（不影响正式输出），但任何灰度都需新的、合格的人工金标准与业务批准。

## 2. WP5 规则抽取对照（字段级，54 个 schema 字段，gold category 路由）

| 方案 | macro Precision | macro Recall | macro F1 | micro F1 | exact match | coverage | 非零字段数 |
|---|---:|---:|---:|---:|---:|---:|---:|
| 冻结 LLM baseline（21 篇 extract timeout 计缺失） | 21.10% | 17.05% | **18.33%** | 21.14% | 88.60% | 8.12% | 30 |
| WP5 legacy rules | 5.96% | 2.72% | 3.69% | 4.25% | 89.54% | 1.73% | 5 |
| WP5 rules-v2 | 9.05% | 4.88% | **6.22%** | 5.77% | 89.60% | 1.84% | 7 |

### rules-v2 表现最好的字段（F1 / support）
| 字段 | F1 | Precision | Recall | support |
|---|---:|---:|---:|---:|
| industry_policy.effective_date | 0.750 | 1.000 | 0.600 | 5 |
| project_application.deadline | 0.667 | 1.000 | 0.500 | 12 |
| industry_policy.document_number | 0.615 | 0.667 | 0.571 | 7 |
| project_application.deadline_raw | 0.556 | 0.833 | 0.417 | 12 |
| funding_subsidy.deadline | 0.333 | 0.667 | 0.222 | 9 |
| talent_application.deadline | 0.286 | 0.385 | 0.227 | 22 |

### 结论（WP5）
- rules-v2 相对 legacy 有提升（macro F1 3.69%→6.22%，有效字段 5→7 个），但绝对质量仍很低；即使考虑 baseline 有 21 篇 extract timeout 的保守因素，LLM baseline 仍显著更强。
- 规则只在高确定性的日期/文号等少数边界字段上有效，且召回不足；**不能替代 LLM 抽取主路径**。保留在 shadow 候选/显式 hybrid 低风险字段试点（需更严格规则与人工复核），默认 `EXTRACTION_ENGINE_MODE=legacy` 不变。

## 3. 产物与复现（均只写受控本地，不提交；无正文/密钥进入仓库）

- 单参考诊断 gold：`E:\news-insight\.local\eval\gold\single-test\gold.single-ai.diagnostic.jsonl`（133 条，unfrozen）。
- baseline 预测：`baseline_test_predictions.jsonl`；WP6 规则候选预测：`wp6_rules_candidate_predictions.jsonl`。
- WP5 预测：`wp5_rules_legacy_extractions.jsonl`、`wp5_rules_v2_extractions.jsonl`。
- 报告 JSON/Markdown：`baseline_vs_rules_stage_eval.{json,md}`、`baseline_quality_eval.{json,md}`、`wp5_rules_legacy_quality_eval.{json,md}`、`wp5_rules_v2_quality_eval.{json,md}`。
- 复跑命令（E:\news-insight，确保模型/规则文件与 baseline 版本一致）：见本报告对应工具 `tools\eval_stage_strategies.py`、`tools\score_quality_eval.py`；基线/预测文件均在 `.local\eval\gold\single-test\`。

## 4. 阻塞与诚实声明

- 本报告不改变“规范双人独立标注 + 仲裁”尚未完成的事实；本次单参考标签由用户确认为其标注经 AI 处理，仍只有一组标签、无一致性统计/仲裁记录。
- 未修改生产代码/配置/数据库，未提交/推送；无真实付费 LLM 调用（baseline 为用户授权运行；规则评估纯本地）。
