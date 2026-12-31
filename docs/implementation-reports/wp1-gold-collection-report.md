# WP1 金标准样本采集与双盲标包交付报告

- 日期：2026-12-31（Asia/Shanghai）
- 任务：tree-beec32e3d5753222 / tasks=wp1 / shared task-62
- 仓库：E:\news-insight；报告：E:\news\docs\implementation-reports\wp1-gold-collection-report.md
- 规则版本：wp1-gold-rules-1；工具版本：wp1-gold-collect-1 / wp1-blind-1 / wp1-arbiter-1
- 状态：**样本采集与盲标资源已交付；人工标注未执行，全部 pending；不存在人工 gold，gold_frozen=false。**

## 1. 输入核验与可行性

只读 SQLite（mode=ro + query_only）实际聚合核验结果：

| 输入 | analyzed 行数 | 来源数 | 说明 |
| --- | --- | --- | --- |
| 备份库 | 6388 | 49 | 历史 analyzed 备份 |
| 生产副本 | 475 | 30 | 与备份重叠 47 个 article_id |
| 并集 | 6816 | 50 | 50/50 来源可覆盖 |

- 分类分布（并集）：other 4651、project_application 1139、industry_policy 611、enterprise_certification 144、talent_application 149、funding_subsidy 122。
- 时间分布（并集）：near_2026q4 5754、mid_2026jan_sep 235、far_pre2026 827。
- 来源规模：原始 50 来源中仅 27 个 ≥10 行；23 个低量来源合计 65 行（1–9 行）。**无法同时满足“每来源≥10 且覆盖 50 来源”**；因此将来源覆盖下限与分层下限分离：来源下限 1、分层下限 10，并逐来源记录可用量与样本数（见第 5 节）。
- 低产/类别×时间可行性：far_pre2026 中 industry_policy 仅 1 行、enterprise_certification 6 行，mid_2026jan_sep 中 talent_application 3 行；**6 类 × 3 时间层无法每格≥10**。采用口径：每个类别整体≥10、每个时间层整体≥10，并如实报告 category×time 交叉表（第 4 节）。
- 内容去重：标准化标题+正文 SHA-256 得 5291 个唯一指纹；541 个重复组（组内 2066 行），丢弃重复 1525 行；14 个重复组跨来源。为 2 个仅存在于共享 hash 组的低量来源预留代表组，去重后仍覆盖 50/50 来源。
- 未使用 news backup news.db 补采：并集已满足 50 来源与各类/各时间层下限；没有修改生产/备份 DB，没有运行真实 LLM。

## 2. 抽样规则与实现

- 候选：只读 analyzed_articles；每篇生成 article_hash = sha256(NFKC标准化 title + chr(31) + NFKC标准化 body，空白折叠)。
- 去重与来源覆盖：先按 hash 分组；对仅出现在共享组的来源预留一组（2 组），其余每组取确定性的一个代表；保证 hash 全局唯一且 50 来源都在池中。
- 抽样：seed=20261230，samples=600。23 个低量来源（去重后 <10 条）全部纳入（61 条）；27 个高量来源在来源目标配额下按 5 个维度做确定性贪心平衡（类别、时间层、长度、HTML 噪声、内容质量），单来源 10–60 条。
- 来源盐：随机 32 hex 保存于受控本地 source-salt.private.txt；source_id = src- + sha256(salt|source)[:10]；仓库 summary 不含盐、真实来源名、标题、正文、URL。
- 分层启发式（仅用于抽样分层，不是人工 gold）：
  - length_bucket：short <300 字符；medium 300–999；long >999。
  - html_noise：body_html 为空或标签数>40 → high；标签数≤4 → low；其余 → medium。
  - content_quality：正文<200 字符或结尾截断 → partial；含替换符/控制符、无中文字符或长 ASCII 串 → noisy；其余 clean。
  - time_band：near_2026q4 ≥2026-10-01；mid_2026jan_sep 2026-01-01..2026-09-30；far_pre2026 <2026-01-01。
  - category/industry 分层来自只读分析库既有机器分析元数据；只作抽样配额，不是人工 gold，且不进入盲标包输入。
- 切分：按来源整组 60/20/20（同源绝不跨 split，article_hash 全局唯一）；用确定性搜索（4000 trials）在行数平衡之外兼顾 dev/test 六类≥10 与 test 时间层覆盖。实际 split：train 347 / dev 120 / test 133。
- 采集工具：tools/wp1_gold_collect.py（新增；复用 eval_schema.validate_record、build_eval_manifest 的 source 伪匿名/汇总/校验扩展、DIMENSION_VALUES）。
- 校验扩展：tools/build_eval_manifest.py validate_manifest / validate 命令新增可选 --min-per-source（默认仍等于 min-per-stratum，不改变既有行为）。

## 3. 样本总体结果

- 总数 **600**；来源 **50**；split：train 347 / dev 120 / test 133；article_hash 唯一 600。
- 类别：enterprise_certification 70、funding_subsidy 75、industry_policy 108、other 172、project_application 109、talent_application 66（全部≥10，最低 66）。
- 时间层：far_pre2026 59、mid_2026jan_sep 40、near_2026q4 501（全部≥10）。
- 长度：long 193、medium 239、short 168。
- HTML 噪声：high 294、low 55、medium 251。
- 内容质量：clean 457、noisy 37、partial 106。
- 来源可用量/样本数：低量全覆盖 23 来源 61 条；配额分配 27 来源 539 条；单来源 1–60 条。完整匿名明细见第 5 节及 fixtures/eval/wp1-gold-summary.json。
- 人工标签状态：全 600 条 annotation.status=pending，annotator_a/b=null，arbitration=null，gold=null，gold_frozen=false；summary.human_gold_present=false。

## 4. 分层交叉表

### category × time_band（样本数）

| time_band | project_application | industry_policy | talent_application | enterprise_certification | funding_subsidy | other |
| --- | --- | --- | --- | --- | --- | --- |
| far_pre2026 | 14 | 0 | 32 | 0 | 13 | 0 |
| mid_2026jan_sep | 1 | 3 | 3 | 10 | 17 | 6 |
| near_2026q4 | 94 | 105 | 31 | 60 | 45 | 166 |

说明：受总体可用量限制，mid 时间层的 industry_policy/other/project 等格与 far 时间层的多类低于 10；未伪造或重复计数，按实际交付。

### category × split（样本数）

| split | project_application | industry_policy | talent_application | enterprise_certification | funding_subsidy | other |
| --- | --- | --- | --- | --- | --- | --- |
| train | 70 | 75 | 17 | 46 | 41 | 98 |
| dev | 16 | 14 | 16 | 14 | 19 | 41 |
| test | 23 | 19 | 33 | 10 | 15 | 33 |

- 时间层 × split：{"train": {"mid_2026jan_sep": 39, "near_2026q4": 308}, "dev": {"near_2026q4": 120}, "test": {"far_pre2026": 59, "mid_2026jan_sep": 1, "near_2026q4": 73}}；test 含 far_pre2026 59、mid 1、near 73。
- dev/test 六类均≥10；train 六类均≥17。

## 5. 每来源可用量、样本数与切分（匿名 source_id）

| source_id | 原始行数 | 可用唯一 hash | 去重后池 | 样本数 | split | 选择方式 |
| --- | --- | --- | --- | --- | --- | --- |
| src-00559ee35c | 1 | 1 | 1 | 1 | test | low_volume_full_coverage |
| src-0d6921918d | 23 | 23 | 23 | 17 | train | quota_allocated |
| src-105bccbf62 | 199 | 196 | 196 | 60 | train | quota_allocated |
| src-13dfd5225c | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-1d0a4c352a | 12 | 12 | 12 | 9 | train | quota_allocated |
| src-1e47eb22bb | 7 | 7 | 7 | 7 | train | low_volume_full_coverage |
| src-1f06118502 | 6 | 6 | 6 | 6 | dev | low_volume_full_coverage |
| src-207e574f02 | 9 | 9 | 9 | 9 | test | low_volume_full_coverage |
| src-2d62c480d7 | 5060 | 3555 | 3555 | 60 | dev | quota_allocated |
| src-3a5d2d2f2d | 15 | 15 | 14 | 10 | train | quota_allocated |
| src-3c4dbb30d7 | 3 | 3 | 3 | 3 | train | low_volume_full_coverage |
| src-4b08d11513 | 32 | 32 | 32 | 24 | train | quota_allocated |
| src-4f3b70687b | 11 | 11 | 11 | 8 | test | quota_allocated |
| src-50cb90eb14 | 4 | 4 | 4 | 4 | train | low_volume_full_coverage |
| src-52556428a3 | 847 | 847 | 840 | 60 | test | quota_allocated |
| src-5366aca75e | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-5d29d1ff63 | 12 | 12 | 12 | 9 | train | quota_allocated |
| src-5d5349a110 | 22 | 22 | 22 | 16 | dev | quota_allocated |
| src-5fb0f742cb | 2 | 2 | 2 | 2 | train | low_volume_full_coverage |
| src-602078b34e | 23 | 23 | 23 | 17 | test | quota_allocated |
| src-65d7b47236 | 16 | 16 | 16 | 12 | dev | quota_allocated |
| src-6fc753eff6 | 15 | 15 | 15 | 11 | train | quota_allocated |
| src-722750a71a | 6 | 6 | 6 | 6 | train | low_volume_full_coverage |
| src-7bfacf4ca4 | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-7c0278f82b | 18 | 18 | 17 | 12 | train | quota_allocated |
| src-8d5ac7b03f | 10 | 10 | 10 | 7 | dev | quota_allocated |
| src-8d89090c9f | 2 | 2 | 2 | 2 | test | low_volume_full_coverage |
| src-94e6b73a17 | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-99c0545a9e | 21 | 21 | 21 | 15 | train | quota_allocated |
| src-9c64351a85 | 3 | 3 | 2 | 2 | train | low_volume_full_coverage |
| src-a2feebc1c9 | 25 | 25 | 25 | 19 | test | quota_allocated |
| src-a8fca7c13d | 2 | 2 | 2 | 2 | train | low_volume_full_coverage |
| src-b0728e141e | 1 | 1 | 1 | 1 | test | low_volume_full_coverage |
| src-b14c25c5fc | 10 | 10 | 10 | 7 | train | quota_allocated |
| src-b5ba729d86 | 1 | 1 | 1 | 1 | test | low_volume_full_coverage |
| src-ba80dbcf46 | 8 | 8 | 5 | 5 | train | low_volume_full_coverage |
| src-c435946826 | 11 | 11 | 11 | 8 | train | quota_allocated |
| src-cfb893da21 | 38 | 37 | 37 | 28 | train | quota_allocated |
| src-d09ea63ef5 | 13 | 13 | 13 | 9 | train | quota_allocated |
| src-d4f249616e | 2 | 2 | 2 | 2 | train | low_volume_full_coverage |
| src-d6d39392ed | 1 | 1 | 1 | 1 | dev | low_volume_full_coverage |
| src-d7ab8ea6e8 | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-dda6dc40db | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-dfb39c56fe | 10 | 10 | 10 | 7 | train | quota_allocated |
| src-e4c977fc7c | 24 | 24 | 24 | 18 | dev | quota_allocated |
| src-eaaf59fa55 | 1 | 1 | 1 | 1 | train | low_volume_full_coverage |
| src-ef5c927ba0 | 234 | 233 | 233 | 60 | train | quota_allocated |
| src-efafb00955 | 16 | 16 | 16 | 12 | train | quota_allocated |
| src-f36bdbf19e | 22 | 22 | 20 | 15 | test | quota_allocated |
| src-f59636abeb | 12 | 12 | 12 | 9 | train | quota_allocated |

## 6. 双盲标包与仲裁资源

- 本地目录 E:\news-insight\.local\eval\gold\（受控、.gitignore）。
- annotator-a/packet.jsonl：600 行；annotator-b/packet.jsonl：600 行；两包顺序不同（order digest：a sha256:64f576db55eae95eba3fd784dcd6d830899a3d9e1f786d36d0ebeed4ad36d822；b sha256:b160c9b755099592a1b136b181748a2790f6fcfa4c567fd76ea5076c8a4b2178）。
- 每个盲标包每行仅含 packet_version/annotator_id/presentation_index/record_id/article_hash/input(title,body,body_html,published_at)/annotation 模板；**不含**模型 category/industry/tags/relevance/value/extractions、真实来源、split、抽样分层、另一标注者标签。
- annotation 模板：annotator_id + annotated_at=null + labels=null；当前 filled_counts：annotator-a 0 / annotator-b 0。
- 每包附 label-schema.json（从 app/vocab 生成的字段级闭集/类型/空值三态说明）、label-empty.template.json、README.md。
- arbiter/arbitration-template.jsonl：600 行；当前双方标注 null、仲裁为空模板；双方完成后可运行 arbiter 子命令填充标签与 disagreements（category/industry/value_band/relevance/tags/clean_body/逐抽取字段）。
- 合并/一致性/仲裁/冻结工具：tools/build_annotation_packets.py（build/validate/merge/agreement/arbiter/apply-arbitration）；agreement 复用 tools/eval_agreement.py；评分复用 tools/score_quality_eval.py。

## 7. 交付物路径

受控本地（含真实正文/来源映射，勿提交）：

- E:\news-insight\.local\eval\gold\articles.private.jsonl（600 篇完整样本）
- E:\news-insight\.local\eval\gold\manifest.private.jsonl（600 行，local_locator 指向本地 articles）
- E:\news-insight\.local\eval\gold\hash-manifest.jsonl（600 行 input_sha256 清单）
- E:\news-insight\.local\eval\gold\candidate-pool.private.jsonl（5291 条去重候选元数据）
- E:\news-insight\.local\eval\gold\source-map.private.json（50 个 source_id→真实来源）
- E:\news-insight\.local\eval\gold\source-salt.private.txt
- E:\news-insight\.local\eval\gold\dataset-meta.json、stratification-report.json、README.md、SHA256SUMS
- E:\news-insight\.local\eval\gold\annotator-a\（packet.jsonl、label-schema.json、label-empty.template.json、README.md）
- E:\news-insight\.local\eval\gold\annotator-b\（同上）
- E:\news-insight\.local\eval\gold\arbiter\（arbitration-template.jsonl、README.md）

仓库脱敏产物（无正文/标题/URL/真实来源名/盐）：

- E:\news-insight\fixtures\eval\wp1-gold-manifest.jsonl（600 行 gold-1；local_locator=null；annotation 全 pending）
- E:\news-insight\fixtures\eval\wp1-gold-summary.json（聚合/匿名每来源统计/规则/检查）
- E:\news-insight\fixtures\eval\wp1-annotation-guide.md（标注规范/盲评流程/人时/非人工约束）
- E:\news-insight\fixtures\eval\label-schema.template.json、arbitration.template.json
- E:\news-insight\tools\wp1_gold_collect.py、tools\build_annotation_packets.py
- E:\news-insight\tools\build_eval_manifest.py（仅新增可选 --min-per-source）
- E:\news-insight\tests\tools\test_wp1_gold_collect.py、test_annotation_packets.py

关键校验和（完整清单见本地 SHA256SUMS）：

- wp1-gold-manifest.jsonl：sha256:d1a0a5376005dde8815c0ab939514bae1744c93deda234ef6ff025349efe7228
- wp1-gold-summary.json：sha256:5cb4603130ad93fbaae15b6622437d28d503141449f6da71d450fd6569f30319
- articles.private.jsonl：sha256:d5e360a274a806f020fc62a94d2c51f8f2219d77afd7fc2e433eed1b0a7fa308
- annotator-a/packet.jsonl：sha256:740fd920745568322e0e0dd1bcb2c15c6d68d9efa249756e8aca4200caacfee9
- annotator-b/packet.jsonl：sha256:cd8d7cfee578de1860daa1f658a539e6cd5a01b62a6b48538289da671755be6e
- arbiter/arbitration-template.jsonl：sha256:52e22910792a1d6fff67cdc2abcd0845cdb532555b5b722199dff8616550f3d8

## 8. 校验命令与真实结果

在 E:\news-insight 下使用 .venv\Scripts\python.exe：

- python tools/eval_schema.py --validate fixtures/eval/wp1-gold-manifest.jsonl → `OK: 600 条记录符合 gold-1 schema`
- python tools/build_eval_manifest.py validate fixtures/eval/wp1-gold-manifest.jsonl --min-samples 600 --min-sources 50 --min-per-stratum 10 --min-per-source 1 → `OK: 600 条，50 个来源，每层最小 10 条，每来源最小 1 条，split={'train': 347, 'dev': 120, 'test': 133}`
- python tools/wp1_gold_collect.py validate --manifest fixtures/eval/wp1-gold-manifest.jsonl --summary fixtures/eval/wp1-gold-summary.json --local-dir .local/eval/gold → ok=true；summary_consistent=true；local_hashes_verified=true；public_leak_scan=clean；public_local_locator_null=true；all_pending=true；source_map_size=50。
- python tools/build_annotation_packets.py validate --manifest .local/eval/gold/manifest.private.jsonl --local-dir .local/eval/gold → ok=true；packet_count=600；filled_counts={annotator-a:0, annotator-b:0}；orders_differ=true；inputs_match_local=true；model_outputs_present=false；arbiter_rows=600。
- python -m pytest -q tests/tools → **71 passed**（含新增 5 项）。
- 全量 python -m pytest -q：在 Python 进程内清除 *_proxy 环境变量后 **877 passed in 221.26s**（872 既有基线 + 5 新增；无失败）。未清代理时环境内 httpx 读取代理变量出现 76 个既有测试失败（InvalidURL ':1]'），与本次改动无关；清代理即恢复。
- 未调用真实 LLM/网络；测试中的合成 labels 只写入 pytest 临时目录，不进入交付物。

## 9. 仍需人工完成与估计人时

当前没有任何人工标签；以下步骤必须由授权人员完成，工具已备好流程但不能替代人工：

1. 负责人确认来源使用授权/访问名单，分发 annotator-a / annotator-b 目录并本地留存别名→人员签核表。
2. 两位标注者各自先做 20 篇 pilot（各 2–3h）校准口径，再独立完成 600 篇盲标；按加权约 5–7 分钟/篇，**各 45–70 小时**（other 类约 170 篇较快，其余含 9–12 个抽取字段）。
3. 格式验收 --allow-filled、merge、跑 eval_agreement（一致率/Cohen kappa）与低一致字段复核：2–4h。
4. 第三方仲裁冲突记录（假设 20–35% 记录，120–210 篇 ×5–8 分钟）：**10–25 小时**。
5. apply-arbitration --freeze-test 冻结 test、QA/审计/报告：4–8h。
6. 合计约 **110–180 人时**（不含模型基线预测生成与评审）；若 clean_body 逐字誊写再加 30–50%。建议先用 pilot 实测校准。
7. 另行授权后由模型基线生成 predictions.jsonl，再运行 score_quality_eval.py；冻结 test 前不得报告最终质量指标。

`非人工禁止伪装 human gold`：不得把 LLM/规则/分析库输出写成 annotator_a/annotator_b 或仲裁 gold；模型基线必须单独存放为 predictions；任何模型辅助试标应用 nonhuman 身份记录且不得冻结为最终测试金标准。

## 10. 限制与未做事项

- 未执行双人盲标、仲裁、冻结 test；无人工 gold 或质量分数。
- 类别×时间层未全部达 10（总体可用量不足，已如实列出）；来源样本数按 1–60 分布，部分低量来源只有 1–9 条，按来源统计波动大。
- 抽样类别分层来自机器分析元数据，不是金标签；盲标可能改变类别分布，最终评分应按 gold 类别重新汇总。
- 未修改生产/备份 DB/.env；未 git commit/push/stash/reset/clean；未调用真实 LLM。
