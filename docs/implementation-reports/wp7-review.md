# WP7 独立只读审查报告

> 审查时间：2026-12-31（Asia/Shanghai）  
> Timeline：tree=`tree-beec32e3d5753222`；共享任务：task-48（wp7）  
> 审查对象：`E:\news-insight` WP7 改动（工作区未提交状态，HEAD `2a4c55c`）  
> 约束：只读审查；未修改代码/配置/生产/提交；唯一写入为本文件；未触真实 LLM/embedding/生产流量；临时脚本与临时 SQLite 均在 `%TEMP%`，未回显真实正文或密钥。

## 1. 结论

**CHANGES REQUIRED（4 个 Must-fix，7 条 Should）。**

门禁与主路径独立复现均通过：全量 `pytest` **804 passed**（131.84s）、4 个 WP7 测试文件 **22 passed**（5.57s）、`ruff` 通过、`mypy` 66 files 通过、YAML 2 文件通过；独立脚本复现了缓存键 8 要素失效、TTL/容量/LRU、坏 JSON/坏哈希删除回退、按文章共享撤销/独占删除/隐私 purge、缺表 fallback 不抛错、query single-flight 只算一次且失败不缓存、legacy 下 5 个阶段逐字节 `body[:limit]`、普通 query 新旧语义结果一致且缓存命中一致。

但独立复现发现 4 个会破坏默认兼容/预算/规范化/质量恢复语义的 Must：

1. **M1（默认 legacy 抽取语义被改变）**：`pipeline`/`stage_executors` 在默认 legacy 下先把正文截到 6000 字再传给 `extract_article`，WP5 规则/本地字段抽取此前看到完整正文；实测 7,052 字合成公告的 contact/deadline/funding_amount 在完整正文可抽出，经 `body_for_stage` 后全部丢失。违反“默认 legacy 与旧截断语义完全兼容、不缩小既有默认预算”。
2. **M2（embedding token 预算完全未生效）**：`stage_budget('embedding')` 声明 `effective_chars=min(chars, tokens*2)`，但实际 `_stage_embedding`、`backfill_embeddings`、`missing_embedding_ids` 只用 `effective_embed_chars`（仅 chars）。设 `STAGE_BUDGET_EMBEDDING_TOKENS=50` 时声明 effective=100，实际送入 runtime 的文本 482 字并发生模型调用。
3. **M3（`STAGE_INPUT_NORMALIZE_MODE` 在默认 legacy 下完全无效）**：`prepare_stage_input` 在 legacy 分支提前 return，根本不调用 `normalize_text`；默认预算模式就是 legacy，用户只开启 `STAGE_INPUT_NORMALIZE_MODE=text|html|auto` 不会有任何效果（阻止/脚版权行仍在、`normalized=False`）。
4. **M4（瞬时 LLM 故障的降级结果被持久缓存 7 天）**：worker 对任何 `status=succeeded` 的结果写缓存，包含 `degraded=1` 的规则兜底；缓存键只含静态配置，不含运行时 provider 可用性。实测首次 provider 失败得到 classify `rules/degraded=1` 并写入缓存；随后 LLM 恢复正常、同内容新文章运行时 **0 次 LLM 调用**直接命中 `engine=cache, degraded=1`，整个 TTL 内不再重试。

## 2. 门禁实跑结果

代理清理方式：在 Python 进程内执行 `[os.environ.pop(k, None) for k in list(os.environ) if 'proxy' in k.lower()]` 后再启动 pytest（未依赖 PowerShell 空串赋值）。

| 门禁 | 命令（摘要，cwd=`E:\news-insight`） | 实际结果 |
| --- | --- | --- |
| 全量 pytest | 清 `*proxy*` 后 `.venv/Scripts/python.exe -X utf8 -c "...pytest.main(['-q','-p','no:cacheprovider'])"` | **804 passed in 131.84s**，exit 0 |
| WP7 定向 | 同环境 `tests/test_wp7_cache.py tests/test_wp7_input_budget.py tests/test_wp7_embeddings.py tests/tools/test_wp7_cache_report.py` | **22 passed in 5.57s**，exit 0 |
| ruff | `.venv/Scripts/python.exe -m ruff check app tests tools --no-cache` | **All checks passed!**，exit 0 |
| mypy | `.venv/Scripts/python.exe -m mypy app tools --cache-dir %TEMP%\wp7-review-mypy-cache` | **Success: no issues found in 66 source files**，exit 0 |
| YAML lint | `.venv/Scripts/python.exe tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |

测试数核对：804 = 前序基线 782 + WP7 新增 22；4 个文件收集 22 例，与报告一致。

审查范围：计划 `E:\news\docs\superpowers\plans\2026-12-30-llm-cost-system-optimization.md` §3/WP7；`wp7-report.md`；`wp8-insight-review.md`、`wp4-review.md`、`wp5-review.md`；`E:\news-insight\AGENTS.md`；新文件 `stage_cache.py`/`input_budget.py`/`similarity.py`/`query_cache.py`/`tools/wp7_cache_report.py`/4 个测试文件；WP7 接线 diff（`settings.py`、`db.py`、`stage_queue.py`、`stage_worker.py`、`stage_executors.py`、`tagging.py`、`relevance.py`、`valuation.py`、`pipeline.py`、`backfill_embeddings.py`、`search_semantic.py`、`main.py`、`ingest.py`、`telemetry.py`、`.env.example`、`docker-compose.yml`、README/AGENTS）。

## 3. 独立复现结果（通过项与证据）

临时脚本：`%TEMP%\wp7_review_probe.py`、`wp7_review_probe2.py`、`wp7_review_probe3.py`、`wp7_review_probe4.py`（均在仓库外，临时 DB 位于 `%TEMP%`）。合成文本均为审查自造。

| 场景 | 独立实测输出（摘要） | 结论 |
| --- | --- | --- |
| 缓存键 7 要素 + hash_version | 对 `content_hash/stage/stage_version/schema_version/prompt_version/model_version/config_hash/hash_version` 逐一变异，8/8 键均变化 | 通过 |
| TTL/容量/LRU | `max_entries=2` 连续写入淘汰最旧；命中后 `last_hit_at` 更新使被命中项保留、未命中项被淘汰；`max_bytes` 与过期清理路径存在 | 通过（0 值语义见 S1） |
| 损坏回退 | 坏 JSON 与篡改结果（哈希不匹配）lookup 均返回 `None` 并删除行、记录 `corrupt`；容量测试中无效 schema 不落库 | 通过 |
| 撤销/隐私/prune | 共享条目撤销首篇 `{unlinked:1, deleted:0}` 且保留 1 行；撤销末篇 `deleted:1` 后 0 行；`purge` 删共享条目返回 1；prune 级联测试通过 | 通过 |
| 缺表/锁回退 | 将 `stage_cache` 改名模拟缺表：`lookup` 不抛错返回 `None`，`store` 不抛错返回 `False` | 通过 |
| 写入失败/满回退 | worker 集成测试 monkeypatch `store_stage_cache` 抛 `RuntimeError`，7 阶段仍全部成功；测试名中的“full”并未真正触发 SQLite 满写入（见测试质量） | 通过（覆盖有限） |
| query single-flight/失败重试 | 8 线程同 query 仅 `computes=1`、结果一致；注入失败时 4 个并发等待者均收到同一异常、`compute_failures=1`，随后重试成功且缓存恢复 | 通过 |
| 预算 legacy 逐字节兼容 | 默认 legacy 下 tag/relevance/extract/value/embedding 5 个阶段的 `prepare_stage_input` 文本均 `== body[:limit]`（1200/4000/6000/4000/500） | 通过（仅该层；抽取规则接线见 M1） |
| 普通 query 语义等价 | 从 `git show HEAD:app/search_semantic.py` 载入旧模块对照：普通 query `"补贴 政策"` 旧实现 == 新实现（缓存开/关均 true），新实现首次 == 缓存命中（runtime 仅 1 次调用） | 通过 |
| 迁移/只读 | 测试覆盖旧库补三列+四张表+7 索引、重复 init 幂等、完整只读库可启动、只读缺 `stage_cache` 抛含表名 `RuntimeError` | 通过 |

## 4. Must-fix（均需修复后复审）

### M1 默认 legacy 下抽取规则看到的正文被预截断到 6000 字，旧行为改变

- 位置：`app/pipeline.py:245-277`（先 `body_for_stage(... extract_limit=6000)`，再把 `extract_body` 传给 `extract_article`）；`app/stage_executors.py:532-553`（同样的先裁剪再调用）；`app/extractors/router.py:68-98, 208-210`（legacy 规则与 hybrid 的本地规则直接使用传入的完整 `body`，LLM 分支才用 `body[:body_chars]`）。
- 对照：HEAD 的 `pipeline.py` 旧调用为 `extract_article(..., art.title, art.body, ...)`（见 `git diff -- app/pipeline.py`），即规则/本地字段抽取此前看到全文；WP7 默认 `STAGE_INPUT_BUDGET_MODE=legacy` 也在调用前截断，等于把“LLM prompt 截断上限”错误地施加到了规则/本地抽取。
- 独立复现（`wp7_review_probe.py`）：合成正文 7,052 字，结尾包含“申报截止时间为2026年12月31日，资助经费500万元，联系人：王工 电话：010-88886666。”，默认 legacy、`NoLLM`：
  - `extract_article(..., body=完整正文, category='project_application')` → fields=`['contact','deadline','deadline_raw','funding_amount']`；
  - 经 `body_for_stage(..., 'extract', ...)`（6000 字）→ fields=`[]`。
- 影响：默认配置下超过 6,000 字的公告字段抽取结果相对旧版本只剩前 6,000 字可用；WP5 的规则/hybrid 高置信直写同样被静默削掉。违反验收“默认 legacy/off 与旧截断语义完全兼容”“不缩小既有默认预算”。
- 建议：legacy 模式下把原文 `body` 传给规则/本地抽取，仅对 LLM 分支应用 `extract_body_chars`（router 已按 `body_chars` 截取 LLM prompt）；只有在显式 `segmented`（或显式覆盖预算且确认语义变化）时才预裁剪。补充回归：>6,000 字正文在 legacy 默认下规则字段与 HEAD 等价。

### M2 embedding token 预算配置被忽略，声明预算与实际输入不一致

- 位置：`app/input_budget.py:300-327`（`stage_token_limit`/`stage_budget` 计算 `effective_chars=min(chars, tokens*2)`，但 `effective_embed_chars` 只取 `stage_char_limit`）；`app/stage_executors.py:659-660`（`_stage_embedding` 用 `effective_embed_chars`；`db.article_embed_text` 只用 max_chars）；`app/backfill_embeddings.py:51,109,138,171` 同样；`app/db.py:3559-3561`、`app/ingest.py:224` 也只用 `effective_embed_chars`。
- 独立复现：`stage_budget_embedding_tokens=50`、其余默认：`stage_budget('embedding')['effective_chars'] == 100`；执行 `execute_stage('embedding', ...)` 时假 runtime 收到的文本长度 **482**（标题 1 + 换行 + 480 正文字符），`engine=local` 且 runtime 被调用。
- 影响：`STAGE_BUDGET_EMBEDDING_TOKENS`（以及任何小于 char 上限的 token 预算）对 embedding 输入完全无效；报告 §2.2 声称“token 预算独立于字符预算，两者同时生效”不成立；`stage_budget`/`ingest.stage_versions` 也按未生效的 budget 计算版本。
- 建议：让 `effective_embed_chars` 返回 `stage_budget('embedding')['effective_chars']`（或显式 `min(stage_char_limit, stage_token_limit*2)`），并确保 `backfill_embeddings`、`missing_embedding_ids`、`_stage_embedding`、`ingest.stage_versions` 共用同一函数；补 token 预算导致重算/截断的测试。

### M3 `STAGE_INPUT_NORMALIZE_MODE` 在默认 legacy 预算模式下是空开关

- 位置：`app/input_budget.py:564-596`：`if chosen_mode == 'legacy' or base < 64:` 在 `normalize_text(...)`（592 行）之前直接返回 `budgeted text = body[:base]`，且硬编码 `normalized=False, normalization_mode='off'`。`app/settings.py:415-423` 默认 `input_budget_mode=legacy`。
- 文档/报告：README WP7 与 `wp7-report.md` 将 `STAGE_INPUT_NORMALIZE_MODE=text|html|auto` 描述为独立可选开关，未说明必须同时把预算模式改成 `segmented`。
- 独立复现（`wp7_review_probe.py`）：`input_budget_mode='legacy', input_normalize_mode='text'`，正文含 `版权所有：示例` 且 1300 字，`prepare_stage_input('tags')` 返回 `method='legacy_slice', normalized=False, contains_boilerplate=True`。
- 影响：默认配置下开启规范化没有任何效果；仅 `segmented` 且 `base>=64` 才生效。
- 建议：`chosen_norm != 'off'` 时先规范化再按模式截取（默认 `off` 保持逐字节兼容）；`base<64` 时是否规范化也需明确。补 legacy×off/text/html/auto 与 segmented×text/html/auto 组合测试，并同步文档。

### M4 瞬时 LLM 故障产生的 degraded/规则兜底结果被持久缓存，恢复后不重试

- 位置：`app/stage_worker.py:579-595`（仅判断 `execution.status == 'succeeded'` 与 `validate_stage_result`，不看 `execution.degraded`）→ `stage_queue.complete_stage` 写缓存；`app/stage_cache.py:283-321` 的 config hash 只含 `llm_configured`/`llm_kill_switch` 等静态项，不含运行时 provider 是否刚失败；`app/settings.py:381-383` 默认 TTL 7 天。
- 独立复现（`wp7_review_probe2.py`）：
  - 第一篇：注入 `FailLLM`（每次 `chat_json` 抛 `LLMError('provider down')`），5 个 LLM 阶段降级，classify 记录 `engine='rules', degraded=1, fallback_reason='rules'`，`stage_cache` 存入 `engine='rules', degraded=1`。
  - 第二篇同内容新 article：注入健康 `OkLLM`，worker 运行后 `OkLLM.calls == []`，classify 记录 `engine='cache', degraded=1, fallback_reason='rules'`。
- 影响：provider 一次短暂故障会把规则兜底结果按内容 hash 钉死在缓存 7 天；同一公告/同内容重放与后续新文章持续返回降级结果，LLM 恢复后也不会重试，与“失败不拖累质量/失败可重试”的成本与质量目标冲突。
- 建议：默认不缓存 `degraded=True` 的结果（至少不缓存 `engine` 为 rules/deterministic/local 的降级结果）；如确需缓存，应显著缩短其 TTL 或在 provider 恢复/健康检查后失效。补“首次 provider 失败→恢复后第二次必须重试 LLM”的测试。

## 5. Should（非阻断建议）

- **S1 TTL=0 被解释为永不过期且未文档化**：`settings.py:381-383, 400-402` 允许 0；`stage_cache.py:926-929` 与 `query_cache.py:216-217, 305-311` 在 `ttl>0` 为假时把 `expires_at` 置 `None`。独立复现：query TTL=0 时时钟 +1e9 秒仍 `hits=1`；stage TTL=0 时 `expires_at=NULL` 且 2099 年仍命中。若 0 意为“不过期”应写入配置文档并测试；若意为立即过期/关闭，应改判据。
- **S2 query embedding 缓存开关会改变实际参与嵌入的 query 文本，默认结果相对旧实现变化**：`query_cache.py:436-438` 关闭缓存/`runtime is None` 时直接对原始 `raw_query` 调 `runtime.embed_texts([raw_query])`；开启时 `get_or_compute` 先 `normalize_query` 并只把规范化文本传给 `compute`（`252-256, 448-452`）。独立复现（`wp7_review_probe3.py`，假 runtime 按文本返回不同向量）：普通 query `"补贴 政策"` 旧/新与缓存命中完全一致；全角空格 query `"补贴　政策"` 旧实现与 `cache_enabled=False` 一致（s2,s1），`cache_enabled=True` 发送规范化文本并得到相反顺序（s1,s2）。默认 `QUERY_EMBED_CACHE_ENABLED=1` 会改变该类 query 的检索结果，且缓存开/关不一致。建议在关闭缓存与 runtime 缺失路径也走同一预处理（或缓存键按规范化 query 但嵌入原始 query），并补候选顺序测试。
- **S3 近重复提示的 `exact_match` 与空文本边界不正确**：`similarity.py:228-252` 的 `detect_for_article` 把当前文章 `content_hash` 固定为 `""`，因此任何对的 `exact_match` 都只能是 false；且该函数未填写 `article_content_hash/candidate_content_hash`，`_record_hint`（`176-203`）落库为空，后续 upsert 也不回填这两列。独立复现：两篇相同正文且 `content_hash` 同为 WP3 哈希的 `y1/y3`，`detect_for_article` 得到 `pair.exact_match=false`，落库 `exact_match=0, article_content_hash='', candidate_content_hash=''`；而 `scan_near_duplicates` 对 `y1/y2` 能得 `exact_match=true`。另 `simhash64("")==0`，两篇空正文/空标题文章距离 0、`similarity=1.0`，`scan_near_duplicates` 会产生假近重复对（复现 `x1/x2`）。建议 `detect_for_article` 接收或从 DB 读取 `content_hash`，补齐两列并跳过无有效 shingle 的文章对。
- **S4 部分 WP7 配置/维护入口未接线**：`NEAR_DUPLICATE_HINTS_ENABLED` 与 `NEAR_DUPLICATE_SIMHASH_THRESHOLD`（`settings.py:455-461`）在 `app/` 中无任何读取点，只有 `tools/wp7_cache_report.py` 的手动 `--near-duplicate-scan` 才会写提示；`prune_stage_cache`（`stage_cache.py:1059-1084`）全仓库无调用方，`db.prune_old_data`（`db.py:2550-2683`）不清理 `stage_cache_events`，因此 `STAGE_CACHE_EVENT_RETENTION_DAYS=30` 实际不生效、事件表无界增长。建议把近重复检测/阈值接入明确入口（或删掉死配置），并在 prune/启动维护中调用 `prune_stage_cache`。
- **S5 pipeline 的 `other` 兜底打标绕过阶段预算与规范化**：`pipeline.py:213-223` 直接把 `art.body` 与 `settings.tag_body_chars` 传给 `tag_with_rules`，未使用 `input_budget.stage_char_limit('tags')` / `body_for_stage`；WP4 worker 的同类路径在 `stage_executors.py:461-469` 使用预算。默认配置无差异，但设置 `STAGE_BUDGET_TAG_CHARS` 或 `segmented`/规范化后，legacy jobs 路径与 stage worker 路径的 other 标签结果会不同。且 `strict_content_hash`（`similarity.py:95-115`）不接受 `list_title`，当 title 为空、WP3 使用 list_title fallback 时与 ingest snapshot 哈希不同（复现 `wp7_review_probe.py`：`equal=false`）；该 helper 目前也未被生产代码使用。
- **S6 报表工具口径与只读连接细节**：`tools/wp7_cache_report.py:68-81` 的 `reuse_ready=with_pv` 只数 `preprocess_version` 非空，未校验 `text_hash/content_hash` 是否匹配，会把实际会被 `missing_embedding_ids` 判为缺失的行计为 ready；`query_embedding` 报表来自 CLI 进程自身的 `query_cache_stats()`（`98, 381-422`），对离线 DB 报表恒为空，不能代表服务进程缓存命中；`_readonly_connect`（`189-194`）直接拼接 `file:{as_posix()}?mode=ro` 未对 `?/#/%/空格` 转义；`prune_old_data` dry-run 的 `stage_cache` 计数包含与存活文章共享的条目，而实际删除保留共享条目（`db.py:2585-2591` vs `2648-2665`），预览数会高估。
- **S7 缓存键/清理未包含 namespace**：`stage_cache.build_stage_cache_key`（`stage_cache.py:147-169`）没有 namespace，而 WP3 `stage_key` 与 `stage_cache_articles` 主键都含 namespace；同一 DB 多 namespace 下同内容会共享缓存，`purge_stage_cache(namespace=...)` 删除共享 `stage_cache` 行时只删本 namespace 关联，会在其他 namespace 留下悬挂 `stage_cache_articles`。结果本身是纯文章级、不含个性化，若确认单 namespace 部署可仅文档化；否则建议键或清理纳入 namespace。
- **S8 测试质量/覆盖缺口**：22 例覆盖主路径，但未覆盖上述 M1–M4/S1–S3 边界；`test_wp7_cache.py:471` 的 `test_worker_cache_corrupt_and_full_...` 中“full”只 monkeypatch 抛 `RuntimeError`，没有真正制造容量/字节上限的 SQLite 写失败回退；无 `prune_stage_cache`/事件保留测试、无 embedding token 预算测试、无 legacy×normalize 测试、无 degraded 缓存重试测试、无 cache on/off 等价测试、无 `detect_for_article` exact/空文本测试。

## 6. 未做/不宣称

- 未触真实 LLM/provider、真实 embedding 模型、生产数据库或生产流量；未测线上缓存命中率、真实 token usage、成本降幅与真实质量非劣；
- 未执行 HTTP 20 并发/2 小时稳定性与真实 500 篇 blind 质量回归（属后续隔离环境验收）；
- 未修改任何仓库代码/配置/测试或提交；`git status --short` 在审查结束时与开始时一致；临时脚本和临时 DB 仅在 `%TEMP%`。
