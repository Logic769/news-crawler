# WP1 冻结 LLM Baseline 运行报告

---

## 运行收尾记录（2026-12-31 13:07，lead 补充）

- **test split（最终验收用）已跑完一轮 + 两轮有限重试**：133 篇全部至少尝试；**112/133 全阶段完成**。classify 133 success、relevance 133 success、tags 119 success + 14 other deterministic、extract 98 success + 14 not_applicable(other) + **21 failure（均为上游 60s timeout，已保留 failure，不伪造成功）**、value 119 success + 14 other deterministic。
- **train+dev 可选续跑在 train 125/347（dev 0/120）处停止**：上游单请求 60s 超时导致吞吐约每 9 分钟 3 篇，剩余 292 篇预计十余小时；规范最终质量指标只用冻结 test split，因此停止可选续跑以释放资源。checkpoint `E:\news-insight\.local\eval\gold\baseline\`（results.jsonl/progress.json/config.json）已保留，可用命令 `python tools/run_frozen_baseline.py --split all --concurrency 4` 断点续跑，或 `--split test --stages extract --retry-failed` 重试 test 的 21 个 extract timeout。
- 报告其余配置/用量/延迟/限制以文件前文（wp1-baseline 子代理生成）为准；本记录不改变 test split 的真实统计与失败保留口径。


- 日期：2026-12-31（Asia/Shanghai）
- Timeline：tree=tree-beec32e3d5753222 / tasks=wp1 / shared task-65
- 仓库：E:\news-insight（报告：E:\news\docs\implementation-reports\wp1-frozen-llm-baseline-report.md）
- baseline_version：wp1-frozen-llm-baseline-1；runner：tools/run_frozen_baseline.py（tool_version=wp1-frozen-baseline-runner-1）
- 状态：**test split 已跑完 133 篇（112 篇全阶段完成；21 篇仅 extract 为真实上游 timeout，保持 failure）；train+dev 已后台续跑（checkpoint/resume），截至本报告生成尚未跑完 600 篇。无任何伪造结果。**

## 1. 约束与数据边界

- 只读 E:\news-insight\.local\eval\gold\articles.private.jsonl 与 manifest.private.jsonl；真实样本/输出只写 E:\news-insight\.local\eval\gold\baseline\（受控本地，.gitignore 已忽略 .local，不提交）。
- 未修改生产 E:\newsdocker\v3、生产 DB、生产 .env、容器或生产 API；未调用其他真实外部服务；未下载模型。
- 未执行任何 git commit/push/stash/reset/clean。仓库内仅新增：
  - E:\news-insight\tools\run_frozen_baseline.py
  - E:\news-insight\tests\test_run_frozen_baseline.py
  - 本报告 E:\news\docs\implementation-reports\wp1-frozen-llm-baseline-report.md
- 报告/日志/配置均不含正文、标题、URL、真实来源名、API key、LLM_BASE_URL 值；error_detail 只记录类型/HTTP 状态；输出结构仅保存解析后的结构化字段与短证据片段（受控本地）。

## 2. 冻结配置元数据（完整记录见 baseline/config.json）

| 项 | 值 |
| --- | --- |
| 模型 | group/freemodel |
| 温度 | 0.1 |
| timeout | 60.0s（v3 .env LLM_TIMEOUT） |
| 并发 | 运行参数 --concurrency 3/4（上限 4，未采用生产 LLM_MAX_CONCURRENCY） |
| env 来源 | E:\newsdocker\v3\.env（与 E:\news-insight\.env 的 LLM_API_KEY/LLM_BASE_URL/LLM_MODEL/LLM_TEMPERATURE 值一致；只读取到进程内存） |
| env 中存在的 LLM_* 键名（仅名称） | LLM_API_KEY、LLM_BASE_URL、LLM_MAX_CONCURRENCY、LLM_MODEL、LLM_TEMPERATURE、LLM_TIMEOUT |
| 实际使用键名（仅名称） | LLM_API_KEY、LLM_BASE_URL、LLM_MODEL、LLM_TEMPERATURE、LLM_TIMEOUT |
| 冻结 settings | extraction_engine_mode=legacy；classify/relevance/tags/value_engine_mode=legacy；input_budget_mode=legacy；input_normalize_mode=off；max_tags_per_article=5；tag_body_chars=1200；relevance_body_chars=4000；value_body_chars=4000；extract_body_chars=6000；value_score_active=legacy；news_source_mode=live |
| 代理处理 | Python 内 pop 所有包含 proxy 的环境变量；httpx.Client(trust_env=False)；Settings 构造期间屏蔽宿主 LLM_/NEWS_/STAGE_ 等环境干扰 |

### 2.1 Prompt / Rubric / Schema / 规则版本

| 阶段 | 冻结实现 | prompt_version / version |
| --- | --- | --- |
| 分类+行业（组合） | app.tagging.classify_article_and_industry / CLASSIFY_SYSTEM_PROMPT | classify-445c8998 |
| 分类/行业单维度常量（仅记录，基线走组合） | CATEGORY/INDUSTRY_SYSTEM_PROMPT | category-ada6eacb / industry-d9d70700 |
| 相关性 | app.relevance.score_relevance / RELEVANCE_SYSTEM_PROMPT | relevance-689b7b53 |
| 标签 | app.tagging.tag_article / SYSTEM_PROMPT（other 用 tag_with_rules + tags_for_unclassified，不调 LLM） | tags-af8090a7 |
| 抽取 | app.extraction.extract_article → FieldRouter(legacy) → extract_with_llm / SYSTEM_PROMPT（other 无 schema 跳过） | extract-48c3c185 |
| 价值分（非 other） | app.valuation.score_article_value / rubric.system_prompt；other deterministic 短路不调 LLM | value-v2.1（PROMPT_VERSION）；SCORE_VERSION=value-v2 |
| value rubric | app/vocab/value_rubrics.json | version=value-v2 / prompt_version=value-v2.1；sha256:f108c5420956cb41e8a6d326fe68d44cb1e8f0d4f7061a2556ad90f9272e3151 |
| 抽取规则版本（仅 other 确定性路径/记录） | app/extractors/base.py | RULE_VERSION=rules-v2 |
| 各阶段规则版本（冻结记录） | app/stage_routing.py | category-rules-v1、industry-rules-v1、relevance-rules-v1、tags-rules-v1、value-rules-v1 |

Schemas（只记录 schema_id / category / 字段数 / sha256）：

| schema_id | category | fields | sha256 |
| --- | --- | --- | --- |
| enterprise_certification | enterprise_certification | 12 | sha256:a4d697b992b4acc90c77ce55abfa87c7ba421c6271bfa998d3a0870a94ba67b2 |
| funding_subsidy | funding_subsidy | 12 | sha256:2ffff9d57645d8ebe1c9ce824fab62302d8057f965832a4f34a760f91df9a39b |
| industry_policy | industry_policy | 9 | sha256:d5c5a335e8b7de9979048b0f25c8f3c319768e9ed904b3a614a0a19ae4feb4c4 |
| project_application | project_application | 10 | sha256:c47598b8b35ff3b55648bee50d9447265933e73c420e3adb74391472244a23d0 |
| talent_application | talent_application | 11 | sha256:35d7dd2f48bac7f28cbf2d9e6078d50ee174bf5cb43dd5e50887e83d6a260670 |

Vocab sha256：categories.json=sha256:4f60f8d11632cf05bd41f9ecb42c445a171bf5239429a482765014c0da3f7db0；industries.json=sha256:620ecf40ded3e94addd0536bb4e4dd8489a1f585b154f84d022b292e6699eda8；tags.json=sha256:bf7d84e2fae13461f402abd41d9f0a3fb125fd21521b5a03a905d4fe5ddfbfa6。

### 2.2 代码工作区状态（首个真实运行快照，完整哈希见 config.json）

- E:\news-insight git HEAD：2a4c55cf64e6b743396b82924d0f2fb8f58be3ef；工作区 dirty 计数 92（共享工作区存在其他 WP 的未提交改动，未提交/未回滚）。
- 关键冻结文件 sha256：
  - app\tagging.py：sha256:7af0cd48d1b2ebca406b4aefd79e84d2e31a3046ac6f87166913f35940ead26c
  - app\relevance.py：sha256:b27a3514000b7ce2930924b6ba957d68dc5dfe4509486d34abe773aa5ad6b357
  - app\extraction.py：sha256:0d765b33363b07f9b0c7bc7e39424116e64fa35aff1fc69bcef1b3d8f135f48a
  - app\valuation.py：sha256:ee332833c10f0334f8264f60567d345c6e9451668a0df29cd3b340b0b04d1cf9
  - app\llm.py：sha256:82b7ec22bb64bde78378445b3de1f2433ed900ff98181eea84f1502f0f394364
  - app\settings.py：sha256:4ea445b926e6b1b7bed101fb784cfbb15fe970ebee83e1f52902ed9cba84bdd3
  - app\input_budget.py：sha256:a665eeda809287d43e82ed6ef243ade02ae64256c5d49e9813441b8f0536c8cc
  - app\extractors\router.py：sha256:5b1736ff7f22586a5f402209c2b0322e4bdbd66ca0f781de56b58089cd762ff0
  - app\extractors\base.py：sha256:9c2cfef3253fe6a11b678ea8c1ccffba49f55bb1ea6dfed84badd5d774e380e3
  - app\pipeline.py：sha256:c1bd573fba042d56d5056382955c6b8a9e6b58b0c9e4b864fe4597bd2bd9b07e
  - app\telemetry.py：sha256:f37e16b5c9ff9e6c42c9433667e52e444ad89ac912c0bd307b727354bdf867f1
- 金标准样本/清单 sha256：articles.private.jsonl=sha256:d5e360a274a806f020fc62a94d2c51f8f2219d77afd7fc2e433eed1b0a7fa308；manifest.private.jsonl=sha256:00a7c010cd2a67ebdd9c6c2c81bb40888a668e325bb571a747469398869fd8f7。
- 报告生成前复核：上述 17 个 SHA 文件均未变化（mismatches=0）。runner 在真实运行期间仅调整过“单篇 HTTP 400 不中止整批”的容错逻辑并补单测；未改任何生产 prompt/规则/解析代码。

## 3. Runner 实现要点

- **忠实复用冻结路径**：直接 import 并调用前文列出的生产函数与常量；HTTP 传输层 RecordingLLM 按 app.llm.LLMClient.chat_json 语义复刻（相同 payload/model/temperature/response_format、429/5xx/timeout/network/parse_failed 重试、Retry-After/指数退避+抖动、4xx 不重试），并逐 attempt 记录 status/http_status/latency_ms/input_chars/usage(provider 或 estimated)/error_category；不写 telemetry 表/生产 DB。
- **阶段与顺序**：每篇串行执行 classify → relevance → tags → extract → value（文章间并发 2–4）；分类成功后 relevance 独立评分；other 的 tags 走规则、extract 跳过（not_applicable）、value 走 deterministic 短路（不调 LLM，明确 engine=deterministic，不伪装 llm）；非 other 标签仅用该大类白名单，抽取按大类 schema 路由，价值分带抽取字段但 LLM prompt 不依赖抽取结果。
- **失败不伪装**：LLMError/重试耗尽、HTTP 错误或结构校验失败（缺字段、闭集外 id、tags 非 list、extract fields 非法、value_score 非数值等）一律写 status=failure, engine=failure, parse_ok=false, output=null 并附 error_category（timeout/429/5xx/schema_invalid/network_error/client_error/unavailable/...）；若分类阶段失败，下游 4 阶段写 status=blocked, error_category=upstream_classify_failed，不用规则分类冒充。
- **断点续跑**：results.jsonl 追加写，按 (article_hash, stage) 取最后一条为准；已有记录默认跳过；--retry-failed 仅重试 failure/blocked（可配合 --stages/--article-hash 单阶段/单篇重试）；支持 --split、--limit、--dry-run；每次运行原子更新 progress.json 与 config.json（保留 runs 历史与首次开始时间）。
- **熔断/停止**：missing key 或非法配置返回 2 且不写结果；401/403/404 或连续 5 次 classify transport 失败停止并记录 last_error；单篇 400/413 等文章级 client_error 只记 failure 不中断整批（已补测试）。
- **指标**：每条 stage 记录 attempts（逐次）、attempt_count、latency_ms、usage（input/output/cache tokens；provider 缺失时 estimated=true 且标 provider_usage=false，另有 provider_attempts/estimated_attempts/missing_usage_attempts 汇总）。progress.json 同时给 latest 记录状态计数与全部历史记录（含重试）usage 汇总。

## 4. 离线验证与真实冒烟

- python -m pytest tests/test_run_frozen_baseline.py -q：**8 passed**（fake LLM 注入，无真实网络）：
  env 解析/缺 key、RecordingLLM 429+重试/usage/401 不重试/timeout 重试、端到端 5 阶段+other deterministic/not_applicable、无正文与 prompt 落盘、无密钥落盘、断点续跑零调用、failure 不伪装+retry-failed 单阶段恢复、schema_invalid 阻断下游、dry-run 不写盘、missing key 不写假结果、单篇 HTTP 400 不中止整批。
- ruff check tools/run_frozen_baseline.py tests/test_run_frozen_baseline.py：All checks passed。
- 真实 dry-run（--split test）：133 篇，按 stratum 估算 566 次调用（other 33 篇×2 + 非 other 100 篇×5；实际按模型分类结果动态决定）。
- 真实冒烟（test 前 2 篇，concurrency 2）：10 次真实调用全部 success，provider 返回真实 usage（input 23,724 / output 16,060 / cache 12,288 tokens），约 205s；确认 API 可用、模型/温度/config 正确、无密钥泄露。

## 5. 真实运行结果（point-in-time）

### 5.1 运行时间线（UTC，来自 config.json runs）

| started_at | finished_at | status | split | retry_failed | records_written |
| --- | --- | --- | --- | --- | --- |
| 00:35:34 | 00:38:59 | scope_completed | test (limit 2 smoke) | false | 10 |
| 00:39:14 | 01:59:43 | failed | test | false | 515 |
| 02:00:38 | — | running（被手动停止以切换 400 容错修复） | test | false | — |
| 02:01:54 | 02:23:55 | partial | test | false | 140 |
| 02:24:32 | 02:52:37 | partial | test | true | 53 |
| 02:53:08 | 03:12:21 | partial | test | true（--stages extract） | 27 |
| 03:12:35 | 进行中 | running | all（实际续跑 train+dev） | false | 进行中 |

说明：第一次 test 主轮在 01:59:43 因单篇 classify 返回 HTTP 400 触发旧的 client_error 即停逻辑而中止（已修复：只有 401/403/404 立即停，单篇 400 记 failure 继续）；随后从断点续跑补齐全部 133 篇，再对 failure 做了两轮有限重试（先是全阶段 retry-failed，再做一轮仅 extract）。

### 5.2 Test split 最终结果（133 篇，全部至少执行过一次）

| 指标 | 值 |
| --- | --- |
| 全阶段完成文章 | **112 / 133** |
| 仅 extract 失败文章 | **21 / 133**（两轮有限重试后仍 timeout；failure 保留，未伪造） |
| classify | success 133 |
| relevance | success 133 |
| tags | success 119；deterministic 14（other 规则标签，不调 LLM） |
| extract | success 98；not_applicable 14（other 无 schema）；failure 21（全部 timeout） |
| value | success 119；deterministic 14（other 短路，不调 LLM） |
| blocked / schema_invalid / client_error / 429 / 5xx / network_error | 0（最终态） |
| 错误类别（最终态） | timeout 21（全部在 extract） |

尝试级用量统计（截至 test 完成 03:12，results.jsonl 885 行含所有重试/失败尝试；含 estimated 尝试）：

| 指标 | 值 |
| --- | --- |
| LLM 物理尝试失败/无 usage 统计 | provider_usage attempts 728；estimated attempts 458（失败尝试 provider 未返回 usage，input token 为字符估算并标 estimated=true） |
| provider 返回 usage 汇总 | input 3,662,500 / output 673,366 / cache 2,775,744 tokens |
| estimated 用量（失败/无 usage） | input 660,375 / output 0 tokens（不计为 provider 实际计费） |
| latency（latest stage 记录） | avg 35,852 ms / p95 147,341 ms / max 180,777 ms（含重试的 stage 总耗时） |
| 累计 latency（全部 885 行 records） | 39,199,583 ms（约 10.9 小时并发累计调用等待，不是墙钟） |

### 5.3 Train + Dev 全量（后台进行中）

- 已启动后台命令（工作目录 E:\news-insight，concurrency 4，断点续跑）：
  .venv\Scripts\python.exe tools\run_frozen_baseline.py --split all --concurrency 4
- 截至本报告快照（2026-12-31 11:17:41 +08:00 / 03:17:41 UTC）：
  - overall 全阶段完成 **117 / 600**；其中 test 112 / 133，train 5 / 347，dev 0 / 120。
  - counts：success 632、failure 23（test 21 + train 新产生 2，均为 extract timeout）、deterministic 30、not_applicable 15、blocked 0、pending 2300（=460 篇×5 阶段）。
  - 本次 train+dev run 已处理 7 / 467 篇，写入 35 条记录；仍在运行。
- 未完成/剩余：
  - train+dev 还剩约 460 篇（约 2,300 条 stage 记录；预计 1,800–2,200 次 LLM 调用，视分类/other 比例）。
  - test 保留 21 条 extract timeout failure，可后续单独重试：
    .venv\Scripts\python.exe tools\run_frozen_baseline.py --split test --stages extract --retry-failed --concurrency 4
  - 依据 test 实测（133 篇首次阶段耗时约 108 分钟，含重试总墙钟约 157 分钟；并发 4 下约 0.8 分钟/篇，上游单次 30–60s+ 且 extract 常触及 60s timeout），train+dev 其余 460 篇预计还需约 5–7 小时（上游变慢时更久）；可随时中断后按同一命令断点续跑。
- 全量完成后的状态/统计以实时文件为准：E:\news-insight\.local\eval\gold\baseline\progress.json（每次文章完成原子更新）、results.jsonl（追加式全历史）、config.json（运行/代码哈希/配置元数据）、run.log（脱敏进度日志）。

## 6. 输出与复跑命令

受控本地输出（默认 E:\news-insight\.local\eval\gold\baseline\）：
- results.jsonl：每行一条 (article_hash, stage) 结果；含 status/engine/llm_called/model/prompt_version/parse_ok/output/error_category/error_detail/attempts/attempt_count/latency_ms/usage/finished_at/baseline_version；不含正文/标题/URL/原始 prompt。
- progress.json：实时总体/分 split/分 stage 计数、错误分布、usage（全部历史与 latest）、latency、scope、run_progress、last_error、abort_reason；overall_complete 表示 600 篇是否全部完成。
- config.json：baseline_version/tool_version/model/temperature/timeout/env 来源与键名/prompt/rule/rubric/schema/vocab 版本哈希、冻结 settings、code_state、runs 历史。
- run.log：脱敏运行日志（仅计数/状态/错误类别，无正文/密钥）。

常用命令（在 E:\news-insight 下）：

    $py = "E:\news-insight\.venv\Scripts\python.exe"
    # 计划检查（不调用 LLM、不写盘）
    & $py tools\run_frozen_baseline.py --split test --concurrency 4 --dry-run
    # test split（默认跳过已有记录）
    & $py tools\run_frozen_baseline.py --split test --concurrency 4
    # 仅重试 test 的 extract 失败阶段（或去掉 --stages 重试所有失败阶段）
    & $py tools\run_frozen_baseline.py --split test --stages extract --retry-failed --concurrency 4
    # 全量 train+dev+test 续跑（后台建议用 run_in_background / Start-Process 重定向日志）
    & $py tools\run_frozen_baseline.py --split all --concurrency 4
    # 单篇/单阶段调试（--article-hash sha256:... --stages classify,extract --retry-failed --limit 1）

## 7. 明确未完成事项

1. train+dev 全量尚未跑完（后台任务继续，checkpoint 可恢复；预期 5–7 小时，报告不虚报完成）。
2. test 仍有 21 篇仅 extract 阶段为真实上游 timeout failure（已两轮有限重试），未用规则回退填充；可按上文命令继续有限重试。
3. 人工 gold 尚未冻结（wp1-gold-collection 报告：gold_frozen=false，人工标注未执行），因此未运行 score_quality_eval；本 baseline 仅产出机器冻结输出，不是人工 gold，也不得写入 gold。
4. 未对失败文章自动用规则输出替代；后续若需全 600 篇基线，可先续跑 train+dev，再对 failure 做有限重试，最终统计以 progress.json 为准。
