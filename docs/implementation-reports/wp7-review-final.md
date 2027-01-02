# WP7 最终复核报告

> 复核时间：2026-12-31 03:12–03:15（Asia/Shanghai）  
> Timeline：tree=`tree-beec32e3d5753222`；共享任务：task-53（WP7 最终复核；task-54 为 WP10 修复写任务，误 claim 后已 release 回 pending）  
> 仓库：`E:\news-insight`（HEAD `2a4c55c` + 未提交 WP7 及并行 WP 改动）  
> 依据：`wp7-review.md`、`wp7-review-addendum.md`、`wp7-fix-report.md` §6（task-52）  
> 约束：只读复核；未改代码/配置/生产/提交；未触真实 LLM/embedding/生产流量；临时脚本/临时 DB 在 `%TEMP%`；唯一写入为本文件。

## 1. 结论

**PASS（无 Must；无阻断 Should）。**

task-52 针对上一轮残留 Must/Should 的修复全部经独立脚本复现通过：
1. 显式 `STAGE_BUDGET_EXTRACT_CHARS/TOKENS` 在默认 legacy（未开 segmented）下走可回溯分段、保留含截止/联系/金额的尾段，规则抽出 4 字段；未配置预算的默认 legacy 仍把完整正文交给规则，LLM prompt 仍按 6000 字旧截断。
2. `STAGE_CACHE_TTL_SECONDS=0` 读取存量未过期行也不命中（`skip/ttl_disabled`），新写入返回 False；query cache TTL=0 清空并每次重算，不读存量。
3. query cache key 加入实际嵌入文本 hash，空白/全角变体不再共享条目，各自按原始 query 嵌入；重复同 query 命中缓存、开/关与旧实现顺序一致。
4. 离线 `wp7_cache_report`（无 settings）读取 `STAGE_BUDGET_EMBEDDING_{CHARS,TOKENS}`（含别名）计算 effective 预算与 `reuse_ready/stale`。

上一轮修复的 M1 默认 legacy 规则全文、M2 embedding token 预算、M3 normalize 独立生效、M4 降级不缓存/provider 恢复重试，以及 similarity/namespace/prune/报表等 Should 均在当前 38 个 WP7 测试与全量套件中继续通过，未见新回归。

## 2. 并行快照与门禁实跑结果

并行情况：另一子代理 wp10-fix 在本次窗口内修改 telemetry/main/prune/analysis_contract/nginx/tests（非 WP7）。复核起止（03:12:39 与 03:15:24）快照中 `telemetry.py 3EB4968A89D2B8AF`、`main.py 02DC07DDADF671A7`、`prune.py 912A7343D6DC27AC`、`db.py 6C2FA4F005E95048`、`analysis_contract.py 0FC0F5B9C29A9616` 未变化；`tests/test_wp10_security.py` 仍有 10 处 xfail 标记，本次 9 xfailed 均来自该文件（WP10 并行测试，不计入 WP7）。若 wp10-fix 后续释放 xfail，全量计数会再变，以本次实际结果为准。

清代理方式：Python 进程内 `[os.environ.pop(k, None) for k in list(os.environ) if 'proxy' in k.lower()]` 后再 `pytest.main`。

| 门禁 | 命令（摘要，cwd=`E:\news-insight`） | 实际结果 |
| --- | --- | --- |
| 全量 pytest | 清 `*proxy*` 后 `.venv/Scripts/python.exe -X utf8 -c "...pytest.main(['-q','-p','no:cacheprovider'])"` | **825 passed, 9 xfailed in 142.57s**，exit 0 |
| WP7 定向 | 4 个 WP7 测试文件（16+10+10+2=38） | **38 passed in 8.85s**，exit 0 |
| ruff | `.venv/Scripts/python.exe -m ruff check app tests tools --no-cache` | All checks passed!，exit 0 |
| mypy | `.venv/Scripts/python.exe -m mypy app tools --cache-dir %TEMP%\wp7-final-mypy-cache` | Success: no issues found in 66 source files，exit 0 |
| YAML lint | `.venv/Scripts/python.exe tools/yaml_lint.py` | all 2 YAML files parsed，exit 0 |

计数核对：上一轮 822 passed + 9 xfailed；WP7 测试 35→38（新增 3 例）→ 本次 **825 passed + 9 xfailed**；`9 xfailed` 全部来自 `tests/test_wp10_security.py`（并发 WP10 修复尚未去标记），WP7 38 例全部 passed。

## 3. 独立复现结果（task-52 四项残留）

脚本：`%TEMP%\wp7_final_probe.py`（仓库外，合成 7,052 字公告与临时 DB）。

| 项目 | 独立实测输出（摘要） | 结论 |
| --- | --- | --- |
| M1r 默认 legacy（无预算覆盖） | `body_for_extract` len=7052、无分段标记、含尾段；`execute_stage('extract', NoLLM, prior.category=project_application)` fields=`['contact','deadline','deadline_raw','funding_amount']` | 通过 |
| M1r 显式 chars（legacy，未开 segmented） | `STAGE_BUDGET_EXTRACT_CHARS=2000`：body_len=1979、marker=true、tail=true；规则 fields 同上 4 项 | 通过 |
| M1r 显式 tokens（legacy） | `STAGE_BUDGET_EXTRACT_TOKENS=500`：body_len=993、marker=true、tail=true；规则 fields 同上 4 项 | 通过 |
| M1r pipeline 显式预算 | monkeypatch 捕获 `pipeline._analyze_one` 传给 `extract_article` 的正文：len=1979、marker=true、tail=true | 通过 |
| M1r segmented + tokens 对照 | body_len=993、marker=true、tail=true、fields 4 项 | 通过 |
| M1r LLM prompt 默认旧截断 | legacy 下 `<article>` 内 article_chars=6000（=`extract_body_chars`），尾段电话 `88886666` 不在 prompt | 通过 |
| TTL=0 存量行（stage cache） | 先以默认 TTL 写入未过期行，再以 `stage_cache_ttl_seconds=0` lookup：`existing_hit_with_ttl0=false`，记录 `skip/ttl_disabled`；TTL=0 新 store 返回 false | 通过 |
| TTL=0 query cache | 已有条目后 `ttl_seconds=0`：两次 `get_or_compute` 均重新计算（总 calls 3，entries=0，r1=[2.0,0.0]、r2=[3.0,0.0] 体现两次计算） | 通过 |
| S2r key/嵌入一致性 | `query_embedding_cache_key(query='补贴  政策', embed_text='补贴  政策')` ≠ 同 query 但 `embed_text='补贴 政策'`；`embed_query_vector` 对两种空白变体分别向 runtime 发送原始字符串 `['补贴  政策','补贴 政策']`，得到 v1=[1,0]、v2=[0,1]，重复第一 query 返回 [1,0] 且不再调用 runtime（runtime_texts 仍 2 条） | 通过 |
| S6r 离线报表 env 预算 | 以 tokens=50 生成 embedding 后，`settings=None`：env `STAGE_BUDGET_EMBEDDING_TOKENS=50` → `reuse_ready=1, stale=0`；=60 → `reuse_ready=0, stale=1`；未设置 env（默认 500）→ `ready=0, stale=1` | 通过 |

## 4. 复核快照（文件 SHA-256 前 16 位）

复核窗口首尾一致：

- WP7：`input_budget.py A665EEDA809287D4`、`stage_cache.py A8FC7D35DFBEEE1A`、`query_cache.py 8BAAB71A1083549C`、`similarity.py 9A1DDA194F0E003D`、`stage_worker.py 60DA216586ECD18A`、`pipeline.py 4200C73A09E8EE2A`、`wp7_cache_report.py 4055444FF0668FC8`。
- 并行文件（窗口内未变，不属 WP7）：`telemetry.py 3EB4968A89D2B8AF`、`main.py 02DC07DDADF671A7`、`prune.py 912A7343D6DC27AC`、`db.py 6C2FA4F005E95048`、`analysis_contract.py 0FC0F5B9C29A9616`。

## 5. 非阻断观察

- `query_cache.put`（`app/query_cache.py:215-217`）与 `invalidate`（`357-361`）未传 `embed_text`，仍按规范化文本计算 key；而 `embed_query_vector` 通过 `key_embed_text=raw_query` 写入原始文本 key。因此对 `raw_query != normalize_query(raw_query)` 的条目，`put`/`invalidate` 无法寻址由 `embed_query_vector` 生成的 key。生产代码中 `invalidate`/`put` 无调用方（仅 `embed_query_vector` 走 `get_or_compute`），不影响当前搜索；后续若启用按 query 失效建议同步增加 `embed_text` 参数。

## 6. 未做/不宣称

- 未执行真实 LLM/embedding/rerank、生产数据库、生产流量、HTTP 20 并发/2 小时稳定性、500 篇盲测；仍需批准后在隔离/灰度环境验证。
- 未修改任何仓库代码/配置/测试或提交；`git status --short` 的现有变更均为并行工作区原有改动；唯一新增文件为本报告。
