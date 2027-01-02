# WP7 修复复核 addendum

> 复核时间：2026-12-31（Asia/Shanghai）  
> Timeline：tree=`tree-beec32e3d5753222`；共享任务：task-51（WP7 修复复核）  
> 仓库：`E:\news-insight`（HEAD `2a4c55c` + 未提交 WP7 修复及并行 WP 改动）  
> 依据：`E:\news\docs\implementation-reports\wp7-review.md`、`E:\news-insight\docs\implementation-reports\wp7-fix-report.md`  
> 约束：只读复核；未改代码/配置/生产/提交；未触真实 LLM/embedding/生产流量；临时脚本与临时 DB 在 `%TEMP%`；唯一写入为本文件。

## 1. 结论

**CHANGES REQUIRED（1 个 Must 残留 + 3 条非阻断 Should）。**

原审查 M1–M4 的主路径修复、关键 Should 与全部门禁均已独立验证通过；但 M1 的一个明确子场景仍未满足复核要求：**在默认 `STAGE_INPUT_BUDGET_MODE=legacy` 下设置显式 `STAGE_BUDGET_EXTRACT_CHARS` 或 `STAGE_BUDGET_EXTRACT_TOKENS` 时，`body_for_extract` 仍按头部 slice 截断（无分段标记、尾段不可见）**。7,052 字合成公告设 `STAGE_BUDGET_EXTRACT_CHARS=2000` 或 `TOKENS=500` 后，规则抽取 `fields=[]`（对比 `segmented` + 同 token 预算则保留尾段并抽出 `contact/deadline/deadline_raw/funding_amount`）。这与修复报告 §1 M1“显式 extract chars/tokens 覆盖……分段选摘保留尾段……规则仍可抽到必要字段”及 task-51“显式 segmented/预算模式按配置裁剪并保留含字段尾段”不符，且仍属“盲目截断关键信息”。

其余：M1 默认 legacy 完整正文、LLM prompt 仍按 6000 截断；M2 embedding token 预算生效且触发重算；M3 normalize 独立生效且 legacy+off 逐字节不变；M4 降级不缓存、旧降级行失效、provider 恢复重调并再缓存；TTL=0 不再永不过期（新写入禁用）、query 缓存开关全角 query 顺序一致、similarity exact_match/空文本/list_title/配置、namespace 入键与 purge、prune 事件清理、报表 reuse_ready/as_uri、dry-run 独占计数均验证通过。

## 2. 门禁实跑结果（Python 进程内 `pop *proxy*`）

| 门禁 | 命令（摘要，cwd=`E:\news-insight`） | 实际结果 |
| --- | --- | --- |
| 全量 pytest | 清 `*proxy*` 后 `.venv/Scripts/python.exe -X utf8 -c "...pytest.main(['-q','-p','no:cacheprovider'])"` | **822 passed, 9 xfailed in 142.00s**，exit 0 |
| WP7 定向 | 同环境 4 个 WP7 测试文件（16+10+8+1） | **35 passed in 9.05s**，exit 0 |
| ruff | `.venv/Scripts/python.exe -m ruff check app tests tools --no-cache` | All checks passed!，exit 0 |
| mypy | `.venv/Scripts/python.exe -m mypy app tools --cache-dir %TEMP%\wp7-review2-mypy-cache` | Success: no issues found in 66 source files，exit 0 |
| YAML lint | `.venv/Scripts/python.exe tools/yaml_lint.py` | all 2 YAML files parsed，exit 0 |

测试计数来源区分：原基线 804 passed → WP7 新增 13 例后 817 passed（对应修复报告）；并行 WP10 新增 `tests/test_wp10_security.py`（14 例，其中 5 例通过、9 例 xfail）后为 **822 passed + 9 xfailed**。9 个 xfail 全部来自 `tests/test_wp10_security.py`，不属于 WP7；WP7 35 例全部 passed，无 skip/xfail。

## 3. 独立复现结果（M1–M4 与关键 Should）

临时脚本：`%TEMP%\wp7_fix_probe1.py`、`wp7_fix_probe2.py`、`wp7_fix_probe3.py`、`wp7_fix_probe4.py`（均在仓库外，合成文本/临时 DB 均在 `%TEMP%`）。

| 项目 | 独立实测输出（摘要） | 结论 |
| --- | --- | --- |
| M1 默认 legacy 规则（pipeline） | monkeypatch 捕获 `pipeline._analyze_one` 传入 `extract_article` 的正文：`len=7052`, `has_tail=True` | 通过 |
| M1 默认 legacy 规则（stage_executors） | 7052 字合成公告，`prior.classify.category=project_application`，`NoLLM`：`engine=rules`，fields=`['contact','deadline','deadline_raw','funding_amount']` | 通过 |
| M1 LLM prompt 旧截断 | legacy 下 LLM prompt `<article>` 内 `article_chars=6000`（=`extract_body_chars`），尾段电话 `88886666` 不在 prompt | 通过 |
| M1 显式 segmented | `STAGE_INPUT_BUDGET_MODE=segmented`：body 5988≤6000、含 `[段` 与尾段，规则抽出上述 4 字段；`segmented + STAGE_BUDGET_EXTRACT_TOKENS=500`：body 993、含标记/尾段、抽出 4 字段 | 通过 |
| M1 显式预算覆盖（legacy，未开 segmented） | `STAGE_BUDGET_EXTRACT_CHARS=2000`：body_len=2000、无标记、无尾段、fields=[]；`STAGE_BUDGET_EXTRACT_TOKENS=500`：body_len=1000、无标记、无尾段、fields=[] | **失败（M1 残留）** |
| M2 embedding token 预算（stage） | `STAGE_BUDGET_EMBEDDING_TOKENS=50`：`stage_budget.effective_chars=100`、`effective_embed_chars=100`；runtime 收到文本 102 字（标题+换行+正文 100 字），`engine=local` | 通过 |
| M2 embedding token 预算（backfill/missing） | 480 字正文：首次 `embedded=1`；二次同配置 `embedded=0/skipped=1`；tokens 50→60 后 `embedded=1`、runtime 共 2 次调用、文本长度 `[102,122]`；`missing_embedding_ids` 同配置=1（旧存 60 口径）→变更后=0（新 60 口径匹配），证明预算变化触发 text_hash 重算 | 通过 |
| M3 normalize 独立于 legacy | `legacy+off`：`text == body[:tag_limit]`、`normalized=False`；`legacy+text`：`normalized=True`、`版权所有` 去除、len=1200；`body_for_extract` legacy+text 返回全文 7052 且去 boilerplate、保留尾段 | 通过 |
| M4 降级不缓存 + provider 恢复 | 首次 `FailLLM`：5 次 LLM 尝试全部降级，`stage_cache` 仅 `normalize`（无 rules 兜底）；第二篇同内容健康 LLM：调用 5 个 LLM 阶段（classify `llm/degraded=0`）；第三篇同内容：0 次 LLM、classify `engine=cache, degraded=0, fallback_reason=''`；`llm_stage_events` classify/tags `engine=cache, cache_hit=1, status=success, fallback_reason=''` | 通过 |
| M4 旧降级行失效 | 手工注入合法哈希的 `engine=rules, degraded=1` 旧行：lookup 返回 `None` 且删除行，`stage_cache_events` 记 `invalidate/degraded` | 通过 |
| Should TTL=0（新写入） | `store_stage_cache` 返回 False 并记 `skip/ttl_disabled`；query TTL=0 两次调用 `entries=0, computes=2`；query `configure(ttl=0)` 清空已有条目（hits=0） | 通过（读路径残留见 S1） |
| Should query 缓存开/关 | 全角空格 query `"补贴　政策"`：旧实现/新 enabled/新 disabled 均向 runtime 发送原始 query，三者顺序 `[s2,s1]` 一致 | 通过 |
| Should similarity | 空正文 `x1/x2` 不产生对（唯一对是 `y1-y2`）；`detect_for_article(y2)` 得 `exact_match=true` 且 pair/落库两哈希一致；`detect_with_settings(enabled=False)` 返回 0；`strict_content_hash(list_title=...)` 与 WP3 snapshot 哈希相等 | 通过 |
| Should prune/事件 | `prune_stage_cache` 删除过期条目 1、旧事件 2，剩余 0/0；worker `run_once` 与 `app/prune.py:50-59` 已调用 | 通过 |
| Should namespace | 同内容 `namespace=ns-a/ns-b` cache key 不同；删除 ns-a 关联后保留共享行且无 ns-a 悬挂链接，仅剩 ns-b 关联 | 通过 |
| Should 报表 | 匹配 embedding：`reuse_ready=1, stale=0`；改 `embedding_preprocess_version=v2` 后 `reuse_ready=0, stale=1`；含空格目录的只读连接成功 | 通过 |
| Should 近重复接线 | worker 投影后 `near_duplicate_hints` 写入 1 条（同内容两篇），`exact_match=1`，未合并文章；pipeline 同 hook 存在（`pipeline.py:643-667`），阈值/开关由 `detect_with_settings` 读取 | 通过 |

## 4. Must 残留

### M1r 显式 extract 预算在 legacy 下仍头部截断，丢失尾段关键字段

- 位置：`app/input_budget.py:354-396` `body_for_extract`：`mode == 'legacy'` 且显式预算（`has_explicit_stage_budget('extract')` 为真）时走 394-395 行 `return normalized[: effective_stage_chars('extract', settings)]`，没有分段/尾段保留；只有 `mode == 'segmented'`（388-393）走 `prepare_stage_input` 分段选摘。调用点为 `app/pipeline.py:251-273` 与 `app/stage_executors.py:532-553`。
- 报告/任务不符：`wp7-fix-report.md` §1 M1 称“显式 STAGE_INPUT_BUDGET_MODE=segmented 或显式 extract chars/tokens 覆盖……分段选摘保留尾段（截止/联系方式/金额），规则仍可抽到必要字段”；task-51 要求“显式 segmented/预算模式按配置裁剪并保留含字段尾段”。
- 独立复现（`wp7_fix_probe4.py`，7,052 字合成公告，结尾含 deadline/contact/funding_amount；`NoLLM`，`prior.classify.category=project_application`）：
  - `legacy + STAGE_BUDGET_EXTRACT_CHARS=2000` → `body_len=2000, has_marker=false, has_tail=false, fields=[]`；
  - `legacy + STAGE_BUDGET_EXTRACT_TOKENS=500` → `body_len=1000, has_marker=false, has_tail=false, fields=[]`；
  - 对照 `segmented + STAGE_BUDGET_EXTRACT_TOKENS=500` → `body_len=993, has_marker=true, has_tail=true, fields=['contact','deadline','deadline_raw','funding_amount']`。
- 影响：用户仅配置 WP7 显式 extract 预算（未同时把全局预算模式改为 segmented）时，规则/本地字段抽取看不到预算窗口外的截止日期、联系方式、金额，与计划“不得盲目截断关键信息，长文使用可回溯分段并合并证据”冲突；且旧 `EXTRACT_BODY_CHARS` 只截 LLM prompt、规则本来看全文，新显式预算反而缩小规则可见范围。
- 建议：`has_explicit_stage_budget('extract')` 为真且正文超过 effective 时，对 extract 走可回溯分段选摘（复用 `_segment_selection`/`prepare_stage_input(..., mode='segmented')` 的尾段/关键词段逻辑），或明确只把显式预算用于 LLM prompt 而规则保留全文；默认 legacy（无显式覆盖）保持当前完整正文行为。补 `legacy + STAGE_BUDGET_EXTRACT_{CHARS,TOKENS}` 的回归测试。

## 5. 残余 Should / 观察（非阻断）

- **S1r TTL=0 只禁止新写入，未绕过既有未过期行**：`store_stage_cache` 在 TTL≤0 时已 `skip/ttl_disabled` 返回 False（`stage_cache.py:962-968`），query cache `configure(ttl=0)` 已清空（`query_cache.py:122-125`）；但 `lookup_stage_cache` 不检查 settings 的 `stage_cache_ttl_seconds`，`worker._execute_claimed` 只检查 `stage_cache_enabled`。实测先以默认 TTL 写入行，再用 `stage_cache_ttl_seconds=0` 的 settings lookup 仍命中（`preexisting_stage_hit_with_ttl0=true`）。不会永不过期（原 expires_at 仍生效），但“TTL=0 禁用缓存”对存量行不彻底；建议 ttl<=0 时 lookup/worker 直接跳过或删除。
- **S2r 规范化缓存键 + 原始 query 嵌入的跨变体共享**：`query_cache.py:257-261` 用规范化 query 计算 key，而 `embed_query_vector` 的 `_compute` 嵌入原始 `raw_query`（`454-458`）。单个 query 开/关/旧实现已一致（全角 query 实测一致）；但两条仅空白/NKFC 等价的 query（如 `"补贴  政策"` 与 `"补贴 政策"`）会命中同一 key、复用首次原始文本的向量，缓存开/关在第二条上可能不同。若这是有意的 query 等价归一可接受，建议在文档/测试中明确；否则将嵌入文本一并规范化或把原始输入纳入 key。
- **S6r 离线报表无 settings 时未读取 embedding token/char 预算环境变量**：`tools/wp7_cache_report.py:58-70` 无 settings 时仅用 `EMBED_MAX_CHARS` 估算，不读 `STAGE_BUDGET_EMBEDDING_{CHARS,TOKENS}`；设置了这些预算时离线 CLI 的 `reuse_ready/stale` 可能口径偏乐观。传 `--settings`/环境完整预算或显式说明该口径即可。

## 6. 文件与范围说明

- 复核时关键文件 SHA-256 前 16 位：`input_budget.py F4711BC3E2AA6B2F`、`stage_cache.py BC117EE7603DDE6F`、`query_cache.py 59562336BAF5531A`、`similarity.py 9A1DDA194F0E003D`、`stage_worker.py 60DA216586ECD18A`、`pipeline.py 4200C73A09E8EE2A`、`wp7_cache_report.py 2483F07D1849EB39`。
- 未执行真实 LLM/embedding/rerank、生产库/生产流量、HTTP 并发/2 小时稳定性、500 篇盲测；这些仍属后续隔离环境验收；未修改任何仓库代码/配置/测试或提交。
