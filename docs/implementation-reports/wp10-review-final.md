# WP10 最终确认报告（task-58）

- 任务：`task-58`（tree `tree-beec32e3d5753222`）；复核对象：`wp10-fix-report.md` 第 5 节（task-57）与工作区当前状态。
- 核验时点：2026-12-31 03:59–04:07（Asia/Shanghai）；开始门禁快照 04:04:05，结束快照 04:06:50。
- 仓库 HEAD：`E:\news` `ab3f4fd`；`E:\news-insight` `2a4c55c`；`E:\insight-web` `397533e`；`E:\androidapp` `97fbf75`。
- 约束遵守：未修改任何代码/既有测试/生产目录/生产 DB/`.env`；未 git commit/push/stash/reset/clean；未触外网/未下载模型/未调用真实 LLM/未启动真机或真实浏览器；未回显真实 secret（探针均用合成 canary）。本文件为唯一写入交付；临时探针脚本、日志与 `insight-web/dist` 已清理。

## 0. 结论：**PASS**（附残余风险，见第 6 节）

- 上一轮复核的 3 个阻断问题（Nginx 模板多余 `}`、M2 JSON/dict/Digest 脱敏泄漏、S2 chunked 400/500）均已修复并通过独立探针复现确认。
- M1 保留期、M3 后端鉴权、M4 jobs 鉴权、S3 health 缓存、S4 HTML 控制字符、S6 模型清单字段均保持通过；非 ASCII 服务 key 不再 500。
- 原 xfail/expectedFailure 已全部移除，定向与全量门禁真实通过。

## 1. 核验快照与并行改动来源（wp6-routing）

开始快照（04:04:05）WP10 关键文件 SHA-256 前 12 位 / mtime：
```text
551C33587FE9 03:52:50 E:\news-insight\app\main.py
F37E16B5C9FF 03:50:32 E:\news-insight\app\telemetry.py
3C3D7720A342 03:50:32 E:\news\analysis_contract.py
7E789797E3A3 03:50:24 E:\insight-web\deploy\nginx.conf.template
788E891D7409 03:52:32 E:\news-insight\tests\test_wp10_security.py
6C7EB6EDFA4A 03:51:56 E:\news\regression\test_wp10_security.py
```
结束快照（04:06:50）上述 6 个文件哈希与 mtime **完全一致**，说明门禁期间 WP10 文件未被改动。

并行 WP6 改动（`wp6-routing`，均在 WP10 范围之外）：
- 03:44–03:47 修改 `app/db.py`、`app/prune.py`、`app/stage_queue.py`、`app/stage_worker.py`、`app/ingest.py`、`app/stage_executors.py`、`app/shadow_results.py`、`app/stage_routing.py`、`app/pipeline.py`。
- 门禁期间/之后 04:05–04:06 又修改 `app/backfill_relevance.py`、`app/backfill_industries.py`、`app/backfill_value.py`、`tests/test_wp6_routing.py`；此前 03:57–03:59 还新增/修改 `tools/eval_stage_strategies.py`、`tests/tools/test_eval_stage_strategies.py`、`tests/test_wp6_routing.py`、`docker-compose.yml`、README/AGENTS。
- 归因结论：本次全量门禁 **无失败项**；insight `860 passed` 包含 WP6 新增测试（高于 WP10 的 >=843 基线）。但 WP6 在 04:05–04:06 仍有文件变更，当前工作区的最终集成状态建议由 lead 在 WP6 冻结后再跑一次全量门禁确认；WP10 相关文件与测试哈希未变。

## 2. Nginx 模板语法与 map 逻辑（PASS）

- 模板：`E:\insight-web\deploy\nginx.conf.template` 已删除多余 `}`；花括号 `{`=17、`}`=17。
- 独立结构探针（自写引号/注释感知扫描，不依赖项目测试）：`independent brace balance 0 top_blocks 4 negative False raw_counts 17 17`；`proxy headers 2` 均为 `$insight_api_key_header`；`map_rule_present True`；`rendered_placeholder_left False`。
- map 语义独立模拟（值 `$http_authorization:$http_x_api_key`，`~^:$` 匹配才回落服务 key，否则返回 `$http_x_api_key`）：
```text
MAP '' '' -> 'SVC'
MAP 'Bearer tok' '' -> ''
MAP 'Basic abc' '' -> ''
MAP '' 'client-key' -> 'client-key'
MAP 'Bearer tok' 'client-key' -> 'client-key'
MAP 'Digest user="u"' '' -> ''
MAP '   ' '' -> ''
```
- compose：`E:\insight-web\docker-compose.yml:17` 为 `INSIGHT_API_KEY: ${WEB_INSIGHT_API_KEY:-}`（默认空）；独立探针 `compose_web_key_default_empty True`。
- 测试增强：`tests/nginxTemplate.spec.ts` 新增渲染后花括号平衡/顶层块数检查（识别孤立 `}`）与 map/compose 断言；`npm test` 通过（31 files / 458 tests）。
- 限制：本机无 `nginx` 二进制（`nginx_present=False`），未运行 `nginx -t` 或容器启动；已用独立括号/结构/引号扫描替代并说明。

## 3. 脱敏 canary 独立探针（PASS）

用合成 canary 构造 26 个输入，覆盖：Authorization Bearer 大小写/多行/token 前缀/带引号与 `response=` 参数（Digest 形态）、Proxy-Authorization Basic 与 Digest、单/双引号 dict 与 JSON 的 `api_key/password/X-API-Key`、含空格值、嵌套花括号值、未闭合引号、`id_token/session_id/passwd`、URL 凭据、独立 `sk-` key。实际输出：
```text
INSIGHT redact_text cases 26 leaks 0
CRAWLER sanitize_error_summary cases 26 leaks 0
INSIGHT stored_error leaks 0
INSIGHT stored_detail leaks 0
```
- 另以合成 canary 写入临时库的 `analysis_jobs.error`（`JobQueueFull: {'password': '<canary> with space'}`）与 `runs.detail`（`UpstreamError: Authorization: Basic <canary>, response=...`），以服务 key 读取 `/v1/jobs/{id}`、`/v1/runs`：`api canary leak? False False`。
- 两份 WP10 测试文件仅剩注释提及 xfail 历史，无 `xfail`/`expectedFailure` 标记；新增 JSON/dict/参数化 header 与 Proxy-Authorization 测试均真实通过。

## 4. 请求体上限：chunked/Content-Length 与 8MiB 边界（PASS）

独立 TestClient/ASGI 探针（临时 DB）：
```text
login CL 9MiB              413 code=41301 msg=请求体过大
login chunked 9MiB         413 code=41301 msg=请求体过大
ingest CL 9MiB             413 code=41301 msg=请求体过大
ingest CL-json 9MiB        413 code=41301
ingest chunked 9MiB        413 code=41301 msg=请求体过大
login exact 8MiB (8388608) 422   (放行后字段校验失败，非 413)
login 8MiB+1 (8388609)     413 code=41301
ingest exact 8MiB          422 code=42201 (放行后业务校验失败)
ingest 8MiB+1              413 code=41301
chunked 8388607/8388608/8388609 -> 422 / 422 / 413 (41301)
CL      8388607/8388608/8388609 -> 422 / 422 / 413 (41301)
small login 200 / small chunked login 200
health 200, 200; collect_llm_stats calls=1
404 -> 404 code=40400; 422 -> 422 code=42201; bad-json jobs -> 422 code=42201
```
- 结论：Content-Length 快拒与 chunked 流式计数均返回统一信封 413（`41301`），未再出现 400/500/ExceptionGroup；8MiB 边界放行、8MiB+1 拒绝；正常/小请求、404/422/401 信封与 health 缓存均未被 ASGI 中间件吞掉。

## 5. 其余 Should 项（PASS）

- **HTML 控制字符**：独立探针 `href="#\x00x"` / `href="#\x0cx"` / `href="\x00x"` 均输出不含 href 的安全标签（`<a>x</a>`）；`href="#ok"` 正常保留；`java\tscript:` 被拒绝。
- **非 ASCII 服务 key**：配置 `INSIGHT_API_KEY=服务key`（合成），错误 `X-API-Key: wrong` 与 `Authorization: Bearer wrong` 均返回 **401**（非 500）；`_api_key_ok` 已改为 UTF-8 字节比较。
- **模型清单字段**：假 fastembed 类调用 `download_models`（不下载），`MODEL_MANIFEST.json` 存在且字段 `cache_dir/embed_model/embed_revision/embed_sha256/rerank_model/rerank_revision/rerank_sha256/seconds` 与配置一致（`manifest True [...] True`）。

## 6. 全量门禁与命令结果（清全部大小写代理 + Python pop `*proxy*`）

代理清理：PowerShell 先删除所有名称匹配 `(?i)proxy` 的环境变量；Python 命令经包装器 `env={k:v for k,v in os.environ.items() if "proxy" not in k.lower()}` 启动子进程；npm 在同一清理 shell 中运行。

```text
# 定向 WP10
E:\news-insight: pytest tests/test_wp10_security.py -q => 23 passed in 5.53s
E:\news: python -X utf8 -m unittest regression.test_wp10_security => Ran 6 tests / OK

# insight 全量（E:\news-insight，04:04:05 快照，WP10 文件哈希全程未变）
python -m pytest -q -p no:cacheprovider => 860 passed in 153.26s   [>=843，0 xfailed]
python -m ruff check .                  => All checks passed!
python -m mypy                          => Success: no issues found in 69 source files
python tools/yaml_lint.py               => all 2 YAML files parsed

# news 全量（E:\news）
python -m compileall -q ...             => exit 0
python -X utf8 -m unittest discover -s regression -t . -p "test_*.py"
                                        => Ran 607 tests in 29.836s / OK (skipped=1)   [>=607]
python -X utf8 smoke_test.py            => SMOKE TEST PASSED
python -X utf8 api_smoke.py             => API SMOKE TEST PASSED
python -m ruff check .                  => All checks passed!
python -m mypy                          => Success: no issues found in 81 source files

# insight-web（E:\insight-web）
npm test                                => Test Files 31 passed (31), Tests 458 passed (458)   [>=458]
npx eslint . --ext .ts,.vue             => exit 0
npm run build                           => 成功（vue-tsc + vite build，built in 1.11s；dist 已清理）
```

说明：WP6 在 04:05–04:06 继续修改 `app/backfill_*.py` 与 `tests/test_wp6_routing.py`（不在 WP10 范围）；本次门禁 860 passed 无失败，若需严格对应 WP6 最终冻结快照，建议 lead 在 WP6 收尾后补跑一次全量集成门禁。

## 7. 残余风险（已披露/接受）

1. news `article_outbox`（增量游标）、`crawl_runs`/`crawl_run_sources`、`archive_trash`/配置备份无自动清理；需业务/运维确认游标与取证保留策略。
2. S6 revision/sha256 仅写入 `MODEL_MANIFEST.json`，未传给 fastembed 强制绑定、未校验实际权重哈希；仍建议受信构建流水线固定 revision 并校验。
3. S7 本地 gitignored `.env` 真实形态密钥未改动（约束禁止）；建议负责人确认权限/备份范围并按流程轮换。
4. S8 news 管理端异常文本含本地路径、归档响应未统一 `nosniff` 等低风险项未改。
5. 未执行真实 `nginx -t`/容器启动（无 nginx 二进制）；未触真实外网/LLM/模型下载/浏览器/真机；生产未验证。

## 8. 总结

WP10 复核整改已闭环：Nginx 模板结构与 map 逻辑正确、两类脱敏 canary 全通过、chunked/大请求 413 与 8MiB 边界正确、HTML 控制字符与非 ASCII key 边角修复、原 xfail 全部转为真实通过、三仓库全部门禁通过。**结论：PASS**（残余风险见第 7 节）。
