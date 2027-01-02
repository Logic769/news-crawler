# WP2 跨服务契约设计：outbox seq 顺序、字节分批/413 拆分、死信重放与就绪门禁

- 文档日期：2026-12-31（Asia/Shanghai）
- 状态：设计稿（仅设计，不代表已实现；业务代码/测试/生产/Git 均未修改）
- 范围：`E:/news`（crawler/outbox/scheduler/API）↔ `E:/news-insight`（ingest/stage/readiness）跨服务事件契约，以及 outbox/crawl_runs/archive_trash 保留策略提案。
- 证据口径：以下“代码事实”均来自本轮只读源码复核（含行号）；运行状态引用 WP0 基线报告（2026-12-31 16:10 +08）并标明时点，不当作实时状态。
- 关联：`docs/implementation-reports/system-ux-baseline.md`、`wp0-open-issues-2026-12-31.md`、交接计划 WP2/§1.2/§4。

## 0. 设计结论摘要（关键决策）

| 决策 | 结论 |
|---|---|
| D1 事件版本 | 批量信封 `schema_version` 保持 1；事件以 `payload_version` 区分：1=旧客户端负载，2=带 `outbox_seq` 的顺序契约。v2 只发送给声明支持 v2 的接收端。 |
| D2 seq 语义 | `outbox_seq` 是 `article_outbox.seq` 的稳定快照；排序键为 `(namespace, article_id)`，只比较同一 namespace 内同一文章的最高有效 seq；`source` 只做身份校验，不参与排序范围。 |
| D3 接收端规则 | `seq < max_accepted_seq` → `superseded`；`seq == max_accepted_seq` 且同内容 → `duplicate`（幂等），不同内容 → `conflict`（不覆盖）；`seq > max_accepted_seq` → 按正常代际接收并推进水位。旧 v1 客户端走原逻辑。 |
| D4 413 | 客户端按请求体真实 UTF-8 字节贪心分批；单事件请求体超过 hard limit 本地直接 `dead(event_too_large)`；HTTP 413 对半二分重试，只有单条仍 413 才 dead，不牵连同批小事件。 |
| D5 dead/replay | 4xx 分类为 `fixable` / `permanent`；dead 行新增 `last_error_kind/dead_at/payload_bytes/replay_count/last_replay_at`；提供列表、dry-run replay、按 event_id 定向 replay；replay 依赖接收端 event_id + seq 幂等保证不重复业务效果。 |
| D6 readiness 门禁 | 新增 insight `GET /v1/ingest/capabilities` 与 `GET /v1/ingest/readiness`；scheduler 在每个决策周期先做门禁，不可验证即 fail-closed；引入 `scheduler_state.outbox_route_active` 锁存，切换前不阻止旧触发路线，切换后门禁失败不回落旧路线，全程禁止双路触发。 |
| D7 保留策略 | 仅提案：outbox delivered 14 天、dead 90 天、superseded 30 天；crawl_runs 180 天/失败 365 天；archive_trash 90 天（磁盘不足紧急 7 天）；删除前归档校验、dry-run/--apply 二段式、磁盘阈值与维护审计日志；待负责人批准，不在本 WP 执行。 |

## 1. 现状代码事实（本轮只读核验）

### 1.1 已确认的三个核心缺口

| 事实 | 代码证据 | 后果 |
|---|---|---|
| **现有 outbox seq 未进入实际发送 payload** | `article_outbox.seq INTEGER PRIMARY KEY AUTOINCREMENT`（`news_crawler.py:211-236`，`seq` 在 212 行）；`sync_article_analysis_state` 插入后取 `lastrowid` 并返回 `event_seq`（`news_crawler.py:440-464,482`）；但 `_build_send_batch` 组装的 payload 键仅 `event_id/payload_version/namespace/run_id/origin/article_id/source/content_hash/hash_version/body_content_hash/input_parts/trace_id/article`，**没有 seq/outbox_seq**（`outbox.py:369-383`）。 | 接收端无法按来源真实顺序比较；生产 219 条 pending（WP0 2026-12-31 16:10）即使启用 drain 也不带 seq。 |
| **同秒多版本靠 hash 字典序 tie-break，不是真实顺序** | 接收端 `_validate_event` 可读取 `outbox_seq` 或 `seq`（`app/ingest.py:331-336`），但只写入 `result_summary.source_seq`（`app/ingest.py:1361,1427,1557`），`ingest_events` 表无 source_seq 列（`app/db.py:400-415`）。排序函数 `_is_superseded` 先比 `article.updated_at`（`app/ingest.py:802-840`），时间戳相等时才比较 seq；两者都无 seq 时按 `(content_hash, hash_version)` 字典序决定谁胜出（`app/ingest.py:832-836`）。现有测试固定了这一行为：`tests/test_wp3_ingest.py:1030-1070`（hash tie-break）、`:1073-1105`（有 outbox_seq 时才覆盖 hash tie）。 | 同秒先后两次更新若新版本 hash 字典序更小，会被判为旧版本丢弃；到达顺序不同会收敛到不同结果。 |
| **HTTP 413 使整批事件 dead，且无字节预算/二分** | `PERMANENT_HTTP_STATUSES = {400, 405, 413, 415, 422}`（`outbox.py:39`）；`_post_batch` 直接把整批 `json.dumps`（`outbox.py:397-398`），没有按 UTF-8 字节分批；`_apply_results` 对 `status in PERMANENT_HTTP_STATUSES` 遍历 `send_items` 全部写 dead（`outbox.py:533-541`）。接收端有全局 8 MiB 上限：`MAX_BODY_BYTES = 8 * 1024 * 1024`（`app/ingest.py:36-37`）、ASGI 中间件 413（`app/main.py:68-138,631-633`）、ingest 路由二次检查（`app/main.py:1565-1581`）。 | 一条 5 MiB 事件加同批小事件超过 8 MiB 时，整批（含健康小事件）永久 dead，需要人工改库才能恢复。 |

### 1.2 其他相关现状

1. **接收端 schema/版本校验**：`_parse_payload` 仅接受 `schema_version == 1`、1..100 条事件（`app/ingest.py:1241-1252`）；`_validate_event` 要求 `payload_version == analysis_contract.PAYLOAD_VERSION == 1`（`app/ingest.py:287-291`，`analysis_contract.py:18-19`），否则逐条 `rejected/unsupported_payload_version` 且整体 HTTP 422（`app/ingest.py:1324-1328,1599-1609`）。`namespace` 必须等于服务端配置命名空间（`app/ingest.py:292-300`，`analysis_contract.py:51-59`）。
2. **重复 event_id 直接回放既有结果**：`ingest_batch` 先在 `ingest_events` 按 event_id 查找，存在则返回既有状态且不再处理（`app/ingest.py:1290-1309`）；校验失败 `rejected` 不落表（`app/ingest.py:1310-1332`）。
3. **发送端已可原地刷新快照并轮换 event_id，但复用同一个 seq**：`_build_send_batch` 发现文章当前 hash 与行内 hash 不同时，在同一 `seq` 上更新 `content_hash` 并生成新 `event_id`（`outbox.py:324-368`）。这与本设计“同 seq 不同内容 = conflict”冲突，必须同时修改发送端不可变规则（见 §2.3、§9）。现有回归 `regression/test_wp3_outbox.py:492-551` 固定了该行为，需要随契约更新。
4. **4xx 当前处理**：仅 `{400,405,413,415,422}` 为永久 dead；`401/403/404` 等进入重试直到 `max_attempts`（`outbox.py:533-541,560-562`）；现有测试 `regression/test_wp3_outbox.py:356-391` 断言 401 进入 pending。新分类会调整该策略并同步测试。
5. **scheduler 当前双路切换缺口**：`_legacy_trigger_enabled` 在未显式配置时返回 `not outbox_drain`（`scheduler.py:507-511`）；`execute_once` 在抓取成功后先 `_run_outbox_cycle`，再按 `_legacy_trigger_enabled` 决定是否触发旧分析（`scheduler.py:648-653`）；`run_forever` 按间隔直接 drain（`scheduler.py:777-779`）。即：启用 outbox 后同步禁用旧触发，但没有任何 ingest/worker/队列/投影健康检查，也无“切换失败保持旧路线”的状态机。
6. **readiness 依赖缺口**：当前 insight 只有 `/health` 存活检查（返回状态/LLM 指标，`app/main.py:635-666`），没有 worker 注册/心跳表；`stage_worker.py:319-327` 的 heartbeat 只给已领取的 stage 续租，`:807-834` 的 `worker_status` 仅是进程内/队列统计。`STAGE_QUEUE_MODE` 默认 `off`，默认 `STAGE_HEARTBEAT_SECONDS=20`（`app/settings.py:430-440`）。
7. **保留现状**：`article_archive.prune_expired_archives` 只把 365 天过期快照移入 `archive_trash/<日期>/` 并删索引（`article_archive.py:439-544`），没有清理 archive_trash 的代码；`news_api/jobs.py:96-99` 只触发该归档清理。全仓源码检索未见对 `article_outbox`、`crawl_runs`/`crawl_run_sources` 的删除清理；`archive_trash` 无删除路径。
8. **生产快照（WP0，2026-12-31 16:10:23 +08）**：`article_outbox` 219 行全 `pending`、seq 1–219、attempts 0；`crawl_runs` 1 行；`article_archives` 2366；`STAGE_QUEUE_MODE=off`、`OUTBOX_DRAIN_ENABLED` 空、`OUTBOX_DRAIN_BATCH_SIZE=20`、`OUTBOX_MAX_ATTEMPTS=8`；insight 最新分析 job 仍 `queued/circuit_open`。这些是设计迁移/门禁的输入，不代表现在的实时状态。

## 2. 受版本控制的出站事件 Schema 与版本协商

### 2.1 版本分层

- **批量信封（不变）**：`{"schema_version": 1, "events": [...]}`。保持 1 是为了让旧接收端仍能解析同一路由 `/v1/ingest/articles`，旧客户端也无须修改。未来若需改变信封语义，另开 `/v2/ingest/articles` 并先协商，不在本次范围。
- **事件负载版本（新增）**：`payload_version`。
  - `1`（旧客户端）：不要求 `outbox_seq`；接收端继续使用现有 `updated_at` + hash tie-break 行为，**不做行为破坏**。
  - `2`（新客户端，顺序契约）：**必须**带稳定整数 `outbox_seq`；接收端以 seq 为唯一排序依据（同一 `(namespace, article_id)`）；其余兼容字段（`event_id/article_id/source/content_hash/hash_version/input_parts/article` 等）全部保留。
- **数据库列 `article_outbox.payload_version` 保持旧值 1 不改写**：该列是旧版本 crawler 回滚时仍会读取的字段；新发送端根据协商结果决定线上 `payload_version`（见 §2.5、§9 回滚）。旧行（含生产 219 条）均具有 `seq`，升级后可作为 v2 发送。

### 2.2 v2 事件 JSON 示例

```json
{
  "event_id": "b6f0c2e4a1d94f3c8e7b5a1d2c3e4f56",
  "payload_version": 2,
  "namespace": "news",
  "outbox_seq": 42,
  "run_id": "0669d6767f3c4a9b8e1d2c3b4a596877",
  "origin": "crawl",
  "article_id": "6e0c4b7a9d2f4e1a8b3c5d7e9f0a1b2c",
  "source": "example_news",
  "content_hash": "sha256:0d7c...（news-analysis-input-v1 计算值）",
  "hash_version": "news-analysis-input-v1",
  "body_content_hash": "3f2a...（articles.content_hash，可空）",
  "input_parts": {
    "title": "sha256:...",
    "body": "sha256:...",
    "published_at": "sha256:...",
    "source": "sha256:..."
  },
  "trace_id": null,
  "article": {
    "id": "6e0c4b7a9d2f4e1a8b3c5d7e9f0a1b2c",
    "source": "example_news",
    "url": "https://example.com/news/a.html",
    "title": "示例标题",
    "list_title": "示例列表标题",
    "published_at": "2026-12-31 09:00:00",
    "published_at_utc": "2026-12-31 01:00:00",
    "timezone": "Asia/Shanghai",
    "content": "示例正文（实际请求中为完整正文，受字节预算控制）",
    "raw_content": "示例正文（保留换行）",
    "body_html": "<p>示例正文</p>",
    "content_length": 28,
    "updated_at": "2026-12-31 09:00:00"
  }
}
```

说明：`event_id` 为服务端生成 UUID hex；示例中 `content_hash`/`input_parts` 为摘要值，实际值由 `analysis_contract.compute_analysis_snapshot` 计算（`analysis_contract.py:119-163`）。`article` 字段集与现状 `_article_payload` 完全一致（`outbox.py:236-253`），不新增正文字段。

### 2.3 字段契约与不变量

| 字段 | v2 要求 | 校验/语义 |
|---|---|---|
| `event_id` | 必填 | 匹配 `^[A-Za-z0-9_.:-]{1,128}$`（现有 `_EVENT_ID_RE`）。是幂等主键；同一事件重试保持同一 `event_id`。一旦发出，`(event_id, outbox_seq, content_hash, hash_version)` 不可变。 |
| `payload_version` | 必填且 = 2 | 旧接收端会拒绝 2（422/unsupported_payload_version），因此只能发往协商确认支持 2 的接收端。 |
| `namespace` | 必填 | 匹配接收端配置的 namespace（默认 `news`），否则 `namespace_mismatch`。排序/水位/冲突隔离均以 namespace 为第一维。 |
| `outbox_seq` | 必填 | 非 bool 的整数且 `>= 1`；必须等于发送端 `article_outbox.seq`。缺失、负值、bool、字符串、浮点 → 逐条 `rejected/invalid_outbox_seq`（v2 不再静默当作 None）。仅 v1 允许省略；v1 兼容别名 `seq` 仍接受，但若同时出现 `outbox_seq` 与 `seq` 且不相等 → `invalid_outbox_seq`。 |
| `article_id` | 必填 | 与 `article.id` 一致；匹配 `^[A-Za-z0-9_.:-]{1,128}$`。排序键第二维。 |
| `source` | 必填 | 必须等于 `article.source`（现有 `source_mismatch`）；必须是合法字符串。**source 仅做文章身份/内容绑定，不是排序范围**；不同 source 即使 seq 相同也互不影响（article_id 也由 source+url 派生）。 |
| `content_hash` / `hash_version` / `input_parts` | 必填 | 保持现有重算校验（`hash_mismatch`、`input_parts_mismatch`、`unsupported_hash_version`），是“同 seq 不同内容”的比较依据之一。 |
| `body_content_hash` / `run_id` / `origin` / `trace_id` | 可选 | 保持现状；`body_content_hash` 仍不参与分析 hash 校验。 |
| `article.*` | 必填（现有约定） | 字段与现状一致；`content_length` 非负数字或省略；`updated_at` 只作展示/旧客户端兼容，v2 排序不再使用它。 |

**发送端不变量（实现必须改）**：

1. **一个 seq 只对应一个事件内容版本**。事件已经尝试发送过（当前行 `attempts > 1` 或 `replay_count > 0`）后，如果文章快照与行内 `content_hash` 不一致，**不得**复用原 seq 原地改 hash；必须把旧行标为 `superseded`（`last_error_code=superseded_by_snapshot_change`）并为当前快照插入新的 `article_outbox` 行取得新 seq。旧行不再发送。
2. 从未发送过的首次尝试（claim 后 `attempts == 1` 且 `replay_count == 0`）发现快照变化，可以原地刷新同一 seq 的 hash 并轮换 `event_id`（保留现有 `test_stale_snapshot_refresh_and_latest_event_wins` 的首次行为），因为接收端从未见过旧内容。
3. 接收端不信任发送端不变量：违反时以 `conflict` 拒绝覆盖（§3）。

### 2.4 namespace / source 边界

- **排序与水位作用域**：`(namespace, article_id)`。`ingest_article_seq_state` 主键即这两列。seq 不跨 namespace、不跨 article 比较。
- **namespace 部署约束**：同一 namespace 应只有一个 crawler outbox 数据库（`article_outbox.seq` 是单库 AUTOINCREMENT）。如果两个独立 crawler 库配置同一 `NEWS_NAMESPACE` 并投递到同一 insight，seq 可能碰撞产生误 conflict；必须为不同生产者分配不同 `NEWS_NAMESPACE`，或合并到单一 outbox 库。该约束写入配置文档与 readiness 前置检查（部署责任人确认）。
- **多 source 共用 namespace**：允许；不同 `source` 的文章 article_id 不同（`sha256(source + \x1f + url)` 派生，`news_crawler.py:322-325`），seq 相同不互相 supersede/conflict；同 article_id 的 `source` 不一致按 `source_mismatch` 拒绝。
- **旧客户端边界**：旧客户端不发送 seq，按 legacy 规则处理；一旦某 `(namespace, article_id)` 已有 v2 水位，迟到的旧事件不得在时间戳相等时覆盖 v2 代际（§3.1 规则 L）。

### 2.5 版本协商与旧接收端兼容

**接收端能力端点（新增，additive）**：`GET /v1/ingest/capabilities`，与 ingest 相同的 `_require_service` 鉴权（服务 API key；无鉴权本地模式保持现有放行逻辑）。响应经统一信封：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {
    "service": "news-insight",
    "ingest": {
      "schema_versions": [1],
      "payload_versions": [1, 2],
      "ordering": "outbox_seq",
      "max_body_bytes": 8388608,
      "max_events_per_batch": 100
    }
  }
}
```

**客户端配置 `OUTBOX_EVENT_SCHEMA`**（默认 `auto`，可选 `auto|v1|v2`）：

| 模式 | 行为 |
|---|---|
| `auto`（默认） | 在 claim 事件前探测 `GET {INSIGHT_URL}{OUTBOX_CAPABILITIES_PATH}`：HTTP 200 且 `payload_versions` 含 2 → 本进程使用 v2；HTTP 404/405 或 200 但无该字段（旧接收端）→ 使用 v1（不带 `outbox_seq`，保持旧格式）；401/403 → **中止本轮 drain**（不 claim、不改行），summary.errors 记录 `capability_auth_failed`；网络错误/超时/5xx/非法响应 → 中止本轮（可重试，不消耗 attempts）。探测结果进程内缓存 `OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS` 秒（默认 300）。 |
| `v1` | 跳过探测，强制按旧格式发送（`payload_version: 1`，不含 `outbox_seq`）；用于回滚/灰度。 |
| `v2` | 探测并要求 `payload_versions` 含 2；不支持或探测不可达时不 claim、不发送，summary.errors 记录 `receiver_supports_v1_only` 或探测错误，命令行退出码 1；不把事件标 dead。 |

**协商降级兜底**：`auto` 模式若已按 v2 发送，却收到 HTTP 422 且逐条结果原因为 `unsupported_payload_version`（例如旧接收端能力端点被网关伪装为 200），则清空缓存、对本批降级为 v1 重试一次（不标 dead、不额外消耗 attempts）；若再次失败按 4xx 分类处理。

**兼容矩阵**：

| 生产者 \ 消费者 | 旧 insight（仅 v1） | 新 insight（v1+v2） |
|---|---|---|
| 旧 crawler（v1 无 seq） | 现有行为 | v1 legacy 路径，行为与现状一致（保留现有全部测试） |
| 新 crawler auto/v1 | 探测 404 → 自动 v1，正常投递（无 seq，沿用旧排序） | 探测 → v2（或显式 v1） |
| 新 crawler 强制 v2 | 不 claim、报告 `receiver_supports_v1_only`，事件保持 pending | v2 顺序契约 |

## 3. 接收端排序、幂等与冲突规则

### 3.1 单一 `(namespace, article_id)` 状态机

接收端为每个文章维护“最高有效 seq 水位”：

```sql
CREATE TABLE IF NOT EXISTS ingest_article_seq_state (
  namespace             TEXT NOT NULL,
  article_id            TEXT NOT NULL,
  max_accepted_seq      INTEGER NOT NULL,      -- 已接受/重复确认过的最高 outbox_seq
  max_seq_event_id      TEXT NOT NULL,         -- 对应事件
  max_seq_content_hash  TEXT NOT NULL,         -- 该 seq 的内容指纹（冲突判定）
  max_seq_hash_version  TEXT NOT NULL,
  updated_at            TEXT NOT NULL,
  PRIMARY KEY (namespace, article_id)
);
```

`ingest_events` 增加 `source_seq INTEGER` 列持久化事件 seq（不要只存 `result_summary` JSON）。`max_accepted_seq` 只在结果是 `accepted` 或 `duplicate` 时推进；`superseded`/`conflict`/`rejected` 不推进。

**逐事件决策（v2，按顺序执行）**：

| 条件 | 结果状态 `status` | `reason` | 状态/副作用 |
|---|---|---|---|
| `event_id` 已存在且负载完全一致（article_id/content_hash/hash_version 相同；v2 且已有 source_seq 时 seq 相同） | 返回既有状态 | 既有 reason | 计入 `replayed`，不新建记录、不建 stage、不改 analyzed |
| `event_id` 已存在但内容/seq 不一致 | `conflict` | `event_id_payload_conflict` | 不覆盖既有记录；不建 stage；计入 `conflict` |
| 校验失败（含 v2 缺/非法 `outbox_seq`） | `rejected` | 现有/新增原因（如 `invalid_outbox_seq`） | 同现状：不落 `ingest_events`；整体 200（版本不支持类仍按现状 422） |
| `seq < max_accepted_seq` | `superseded` | `superseded_by_higher_outbox_seq` | 写入 `ingest_events(status=superseded, source_seq=seq)`；不改输入/代际/stage/水位 |
| `seq == max_accepted_seq` 且 `content_hash/hash_version` 与水位记录一致 | `duplicate` | `duplicate_seq_generation` | 写入 `ingest_events(status=duplicate, source_seq=seq)`；不建新 stage；`analysis_run_id` 取当前代际 run（若有） |
| `seq == max_accepted_seq` 且内容指纹或 hash_version 不同 | `conflict` | `outbox_seq_content_conflict` | 写入 `ingest_events(status=conflict, source_seq=seq)`；**不更新** `analysis_article_inputs`/`analyzed_articles`/水位；不退役/创建 stage；返回 `analysis_run_id=null` |
| `seq > max_accepted_seq` | `accepted`（或按内容相同/投影已完成判为 `duplicate`） | `null` 或 `duplicate_generation` | 走现有代际接收逻辑（`_upsert_article_input`、`_supersede_old_events`、`_retire_old_stages`、`ensure_stages`）；之后把水位推进到 `seq` 并记录新 hash/version；写入 `source_seq` |

**无状态行时的引导（滚动升级）**：若 `(namespace, article_id)` 没有 `ingest_article_seq_state` 行，但 `ingest_events` 已有 legacy（source_seq IS NULL）accepted/duplicate 记录：
- 传入 v2：若 `article.updated_at` 严格早于最新 legacy accepted 的 `analysis_article_inputs.source_updated_at` → `superseded`（reason `superseded_by_newer_legacy_event`），不建水位；若时间戳相等且内容指纹相同 → `duplicate` 并建立水位 `seq`；否则按新代际处理并建立水位 `seq`。
- 传入 v1：完全沿用现有 `_is_superseded` 与代际逻辑，不创建/修改水位。

**v1（legacy）规则**：
- 没有 v2 水位时：与当前代码逐行一致（`updated_at` 比较 + 同秒 hash tie-break，`app/ingest.py:802-840`），保持现有 insight 测试中相关用例通过。
- 已存在 v2 水位时：v1 事件时间戳更旧 → `superseded`；时间戳相同 → 内容相同 `duplicate`，内容不同一律 `superseded`（reason `superseded_by_outbox_seq`），不再用 hash tie-break 让旧客户端覆盖 v2；时间戳更新 → 可按 legacy 逻辑接收为最新代际，但**不得降低或改写 `max_accepted_seq` 水位**。这是滚动升级期的确定性边界；推荐切换期不要让 v1 生产者与 v2 生产者同时写同一 namespace（见 §12 风险）。

**v2 不再使用时间戳排序**：`seq > max_accepted_seq` 即最新，不再因 `updated_at` 相等或更旧而被 hash tie-break 丢弃；同秒 hash 反序问题由此消除。

### 3.2 `_is_superseded` 调用边界（实现指引）

- 对 `payload_version == 2` 的事件：跳过 `_is_superseded` 的时间戳/hash 比较，只按 §3.1 的 seq 规则决定 `superseded/duplicate/conflict/accepted`；沿用 `projected_complete`、`same_target` 判断是否仍需建 stage（内容与已分析代际完全匹配时返回 duplicate，但水位仍推进）。
- 对 `payload_version == 1` 的事件：保留 `_is_superseded`，并在函数内增加“已存在 v2 水位”的分支（规则 L）。
- `_latest_generation_event` 查询继续按 rowid 取最新 accepted/duplicate；`superseded`/`conflict`/`rejected` 不进入该查询。

### 3.3 响应结构、状态码与示例

**HTTP 200（所有事件逐条处理完毕，包括 accepted/duplicate/superseded/conflict/rejected 逐条）**：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {
    "results": [
      {"event_id": "e-1", "article_id": "a-1", "status": "accepted", "reason": null, "analysis_run_id": 12, "outbox_seq": 42},
      {"event_id": "e-2", "article_id": "a-1", "status": "duplicate", "reason": "duplicate_seq_generation", "analysis_run_id": 12, "outbox_seq": 42},
      {"event_id": "e-3", "article_id": "a-1", "status": "superseded", "reason": "superseded_by_higher_outbox_seq", "analysis_run_id": null, "outbox_seq": 40},
      {"event_id": "e-4", "article_id": "a-1", "status": "conflict", "reason": "outbox_seq_content_conflict", "analysis_run_id": null, "outbox_seq": 42},
      {"event_id": "e-5", "article_id": "a-1", "status": "rejected", "reason": "invalid_outbox_seq", "analysis_run_id": null}
    ],
    "schema_version": 1,
    "namespace": "news",
    "batch_size": 5,
    "counts": {"accepted": 1, "duplicate": 1, "superseded": 1, "conflict": 1, "rejected": 1, "replayed": 0},
    "analysis_version": "pipeline-contract-v1;...",
    "received_at": "2026-12-31T08:00:00.123Z"
  }
}
```

说明：`results[*]` 保持现有公开字段 `event_id/article_id/status/reason/analysis_run_id`；`outbox_seq` 为 additive 字段（v2 事件返回；旧客户端忽略未知字段）。`counts` 新增 `conflict`（默认 0）。旧接收端无 `conflict` 状态。

**HTTP 422（请求级/版本不支持，保持现有形状）**：

```json
{
  "code": 42202,
  "msg": "不支持的 hash/payload 版本",
  "data": {
    "results": [{"event_id": "e-1", "article_id": "a-1", "status": "rejected", "reason": "unsupported_payload_version", "analysis_run_id": null}],
    "schema_version": 1,
    "namespace": "news",
    "batch_size": 1,
    "counts": {"accepted": 0, "duplicate": 0, "superseded": 0, "conflict": 0, "rejected": 1, "replayed": 0}
  }
}
```

**HTTP 413（请求体超过 `INSIGHT_MAX_BODY_BYTES`/当前 `MAX_BODY_BYTES=8388608`，统一信封实测形状）**：

```json
{"code": 41301, "msg": "请求体过大", "data": null}
```

客户端只按 HTTP 状态 413 判断，不解析该响应体（可能来自网关/代理 HTML）。

**各状态对应 HTTP 码与客户端动作**：

| 接收端结果 | HTTP | 客户端动作（新 crawler） |
|---|---|---|
| `accepted` / `duplicate` / `superseded` | 200 | 标记 outbox `delivered` |
| `conflict` | 200 | 标记 `dead`，`last_error_code=seq_content_conflict`（或 `event_id_payload_conflict`），`last_error_kind=permanent`；不自动重试，需人工按新版本重新抓取/新 seq 或修复后 replay |
| `rejected`（fixable 原因：`unsupported_payload_version` / `unsupported_hash_version`） | 200 或 422 | `dead`，`error_kind=fixable`，保留 `rejected_<reason>` |
| `rejected`（permanent 原因：`invalid_event`/`invalid_namespace`/`namespace_mismatch`/`source_mismatch`/`hash_mismatch`/`input_parts_mismatch`/`invalid_outbox_seq`） | 200 或 422 | `dead`，`error_kind=permanent`，`last_error_code=rejected_<reason>` |
| 请求级 422（无法解析逐条结果，例如 schema_version 错误） | 422 | `dead`，`error_kind=fixable`，`last_error_code=http_422`（版本/请求契约修复后 replay）；不自动重试 |
| 请求体过大 | 413 | 进入 §4 二分歧化；单条仍 413 → `dead(event_too_large, permanent)` |
| 其余 4xx/5xx/超时 | 见 §5.4 | 按分类 retry 或 dead |

### 3.4 新增原因码汇总

| 原因码 | 类别 | 含义 |
|---|---|---|
| `invalid_outbox_seq` | rejected（permanent） | v2 缺失/非法 `outbox_seq`，或 `outbox_seq` 与 `seq` 冲突 |
| `outbox_seq_content_conflict` | conflict | 同 seq 已有不同内容/hash_version，拒绝覆盖 |
| `event_id_payload_conflict` | conflict | 同 event_id 重放但负载与已存记录不一致 |
| `duplicate_seq_generation` | duplicate | 同 seq 同内容重复确认，不重复建 stage |
| `superseded_by_higher_outbox_seq` | superseded | 旧 seq 迟到，已有更高水位 |
| `superseded_by_newer_legacy_event` | superseded | 仅滚动升级引导期：v2 事件早于已存在的 legacy accepted 代际 |
| `superseded_by_outbox_seq` | superseded | 已有 v2 水位时，旧客户端 v1 事件的同秒/更旧内容 |

### 3.5 接收端 DB 变更（additive）

```sql
-- ingest_events 增列（nullable，旧行保持 NULL；legacy 路径不依赖）
ALTER TABLE ingest_events ADD COLUMN source_seq INTEGER;
CREATE INDEX IF NOT EXISTS idx_ingest_events_source_seq
  ON ingest_events(namespace, article_id, source_seq)
  WHERE source_seq IS NOT NULL;

CREATE TABLE IF NOT EXISTS ingest_article_seq_state ( ...见 §3.1... );
```

- 迁移方式：`SCHEMA_SQL` 中同步加入 `ingest_article_seq_state` 建表语句（`app/db.py:399-417` 附近）；`source_seq` 登记到 `_TABLE_ADDED_COLUMNS`（`app/db.py:709-788` 的字典，新增 `"ingest_events": (("source_seq", "INTEGER"),)`）；索引写入 `_POST_MIGRATION_SQL`（`app/db.py:638-705`）。这样只读部署的 `_missing_schema` 会检查新表/列/索引（`app/db.py:937-979`），无需改动 `PRAGMA user_version` 语义。
- 若库中已存在带 `source_seq` 的 `ingest_events`（部分灰度/测试回填），迁移按 `(namespace, article_id)` 取最高 `source_seq` 的 accepted/duplicate 行回填 `ingest_article_seq_state`（`INSERT OR IGNORE`，幂等）；正常旧库无该列值，无需回填。
- 状态更新与事件插入必须在 `ingest_batch` 既有 `BEGIN IMMEDIATE` 事务内（`app/ingest.py:1286-1288`），同一事务串行化并发同 seq 竞争。
- 冲突事件也写入 `ingest_events`（`status=conflict`，`result_summary` 仅含 reason/analysis_version/source_seq，不含正文），便于对账与重放返回一致结果；`conflict` 不进入 `_latest_generation_event` 查询条件（现有仅 `accepted,duplicate`）。

### 3.6 边界条件与不变量

- 同一请求内多条同文章事件（seq 1、seq 2）：按请求数组顺序逐条进入状态机；无论 1 在前还是 2 在前，最终水位都收敛到 2，seq 1 为 superseded；批内顺序不影响结果（逐条事务内原子比较）。
- 相同 seq 冲突后，后续更高 seq 正常 accepted；冲突 seq 的值不推进水位；后续同一 seq 再次到达仍按冲突/同内容规则判断。
- 相同 event_id 完全重放不更新 `received_at`、不递增 stage、不创建 run；计入 `replayed`。
- `namespace` 不匹配在验证阶段 `rejected/namespace_mismatch`，不进入状态机；不同 namespace 的水位行互不可见（同一接收端当前只配置一个 namespace，多 namespace 测试可直接调用 `ingest_batch(..., namespace=...)` 或独立 DB 验证隔离）。
- v2 事件 `content_hash` 必须按 `article` 重新计算匹配；同 seq 冲突判断比较 `content_hash` 与 `hash_version`，仅 `updated_at` 不同但内容 hash 相同视为同内容 duplicate。
- 数值边界：`outbox_seq` 上限按 SQLite INTEGER（有符号 64 位）；拒绝负数、0、bool、浮点、字符串。

## 4. 客户端真实 UTF-8 字节分批、单事件 hard limit 与 413 二分重试

### 4.1 字节度量口径（唯一事实来源）

发送端新增唯一编码函数（`outbox.py` 内部公用，测量与真正 POST 必须调用同一个函数，禁止一处估算一处发送）：

```python
def _encode_batch(events: list[dict[str, Any]]) -> bytes:
    # 与现有 _post_batch 相同的语义，但固定紧凑分隔符；ensure_ascii=False 保留中文为 UTF-8
    return json.dumps(
        {"schema_version": 1, "events": events},
        ensure_ascii=False,
        separators=(",", ":"),
    ).encode("utf-8")

def _batch_bytes(events: list[dict[str, Any]]) -> int:
    return len(_encode_batch(events))
```

- 度量包含批量信封（`{"schema_version":1,"events":[...]}`）与事件之间逗号的全部字节，即 HTTP 请求体原始字节数（与 `Content-Length` 一致）；不是 `len(str)`、不是字符数、不是压缩后大小。
- `ensure_ascii=False`：中文/emoji 按实际 UTF-8 字节计算；JSON 转义会放大（引号、反斜杠、控制字符、换行等）必须计入，因为发送的是转义后的 JSON。
- 分批只在同一次 claim 的 `claimed` 行内进行，保持 `seq` 升序（现有 claim `ORDER BY seq`，`outbox.py:665-670`）；不移位、不重排、不越过尚未发送的更早事件。

### 4.2 分批算法

输入：`send_items`（按 seq 升序，已通过本地资格检查：article ok、namespace 合法等，见 `outbox.py:256-395）。新流程：

1. **本地资格与单事件 hard limit（不联网）**：
   - 对每个事件单独计算 `one = _encode_batch([event])`，`single_bytes = len(one)`。
   - 若 `single_bytes > max_event_bytes`（配置 hard limit，默认 6 MiB）：**不发送**，直接进入最终结果处理：`status=dead`、`last_error_code='event_too_large'`、`last_error_kind='permanent'`、`payload_bytes=single_bytes`、`dead_at=now`、`last_error_summary` 记为 `单事件请求体 X 字节超过硬上限 Y`（sanitize 后保存）。同一 claim 的其他事件继续正常分批发送。
   - 若 `single_bytes <= max_event_bytes`：进入贪心分批。
2. **贪心分批（按 seq 顺序）**：
   - 维护当前 `batch=[]`；对每个事件：
     - 若 `batch` 非空 且 `_batch_bytes(batch + [event]) > max_batch_bytes`：先 flush 当前 `batch` 为请求，再令 `batch=[event]`；
     - 否则 `batch.append(event)`。
   - 全部事件处理完后 flush 剩余 batch。每个请求的请求体字节数都不超过 `OUTBOX_MAX_BATCH_BYTES`。
   - 注：单事件已由步骤 1 保证不超过 `max_event_bytes`，校验配置保证 `max_event_bytes <= max_batch_bytes`，故单事件 batch 必定可放下。
3. **逐批发送**：对每个分批结果调用现有 `_post_batch`（`outbox.py:397-442`）；发送的是 `_encode_batch(events)` 产物。每次请求复用同一 lease owner；每次请求前可更新本轮已 claim 行的 `lease_until=now+lease_seconds`（防止大 batch 多次网络往返期间 lease 过期；不改变身份字段）。
4. **attempts 计数约定**：claim 时 `attempts=attempts+1` 保持现状（`outbox.py:675-687`）；同一次 drain 内的本地超限、字节拆批、413 二分与重发**不再额外递增 attempts**。只有跨 drain 周期重新 claim 才递增，避免二分重试提前耗尽 `max_attempts`。
5. **汇总**：summary 增加 `requests_sent`、`bytes_sent`、`batches_planned`、`split_requests`、`bisect_requests`、`event_schema_used`（`v1`/`v2`/`v1_fallback`）、`dead_by_kind`。`events[*]` 条目附带 `payload_bytes`、`error_kind`（有则）与 `error_code`。

### 4.3 HTTP 413 二分重试流程

`_apply_results` 把 413 从 `PERMANENT_HTTP_STATUSES` 中移除并单独处理。对任一响应 413 的 `sub_batch`（仍属于本轮 claim 的 lease）：

```text
handle_413(item_batch):
    if len(item_batch) == 1:
        mark_dead(item_batch[0], error_code="event_too_large",
                  error_kind="permanent",
                  payload_bytes=_batch_bytes([item_batch[0].payload]),
                  summary="receiver 413 for single-event payload")
        return
    mid = len(item_batch) // 2
    for part in (item_batch[:mid], item_batch[mid:]):
        response = post(part)                # 同一 lease、不再递增 attempts
        if response.status == 413:
            handle_413(part)                 # 递归；深度 <= ceil(log2(batch_size)) <= 7
        else:
            apply_normal_results(part, response)  # 成功结果立即逐条写库，不等待兄弟批次
```

规则与边界：

- **只有单条仍 413 才 dead**：单条结果 `last_error_code='event_too_large'`、`last_error_kind='permanent'`、`dead_at=now`；同批其他子批次已成功的保持 delivered，失败的可重试项按各自响应处理。
- **413 不消耗新 attempt、不重置 lease**：租约沿用 claim 时 owner；在每次子请求前刷新本轮行的 `lease_until`（续租），避免长时间二分中 lease 过期被 reaper 回收造成双发。二分最深 7 层（batch_size<=100）。
- **子批次响应独立落库**：子批次一返回正常 200/409/4xx/5xx，立即按 §5.4 映射写库（成功 delivered、rejected dead、可重试 pending 并设 next_attempt_at）。兄弟子批次的失败不影响已成功子批次。
- **接收端/网关 413 的语义**：无论来自 ASGI 中间件、ingest 路由还是反向代理，一律按 HTTP 状态 413 进入二分；不解析响应体（代理可能返回 HTML）。
- **413 循环防护**：单条再 413 即终止；不会对单条再次重试 413；因此最坏请求数为 `2*n-1`（n 为该批事件数），且总字节按二分递减。若二分过程中出现传输超时/5xx，仅该子批次按 retry 处理，不归因于 413。
- **与批次大小上限的关系**：`batch_size` 仍限制单次 claim 事件数（1..100）；`max_batch_bytes` 是额外的请求体字节上限，两者同时生效。
- **接收端 413 与本地 hard limit 的区分**：本地超限 error_code=`event_too_large`（无 HTTP 请求），接收端单条 413 同样记录 `event_too_large`，summary 中通过 `http_413_single` 计数或 `last_error_summary` 区分；两者均为 permanent，可人工调高限制后按 event_id replay。

### 4.4 客户端配置键与默认值

| 配置键（env / DrainConfig 字段） | 默认值 | 校验范围 | 说明 |
|---|---|---|---|
| `OUTBOX_MAX_BATCH_BYTES` / `max_batch_bytes` | `6291456`（6 MiB） | 1024..8388608（硬上限 8 MiB，与接收端 `MAX_BODY_BYTES` 留 2 MiB 余量） | 单个 HTTP 请求体（含信封）UTF-8 字节上限；超过则贪心拆批 |
| `OUTBOX_MAX_EVENT_BYTES` / `max_event_bytes` | `6291456`（6 MiB） | 1024..`max_batch_bytes` | 单事件请求体 hard limit；超过不发送直接 dead `event_too_large`。默认需大于 5 MiB 以容纳 2×5 MiB 场景的拆分后单条 |
| `OUTBOX_EVENT_SCHEMA` / `event_schema` | `auto` | `auto` / `v1` / `v2` | 事件 schema 协商模式（§2.5） |
| `OUTBOX_CAPABILITIES_PATH` / `capabilities_path` | `/v1/ingest/capabilities` | 以 `/` 开头且不含 `?` | 能力探测路径 |
| `OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS` / `schema_negotiation_ttl` | `300` | 0..86400 | 探测结果进程内缓存秒数；0 表示每次 drain 重新探测 |
| 现有 `OUTBOX_DRAIN_BATCH_SIZE` / `batch_size` | `20` | 1..100 | 单次 claim 事件数上限（保持） |
| 现有 `OUTBOX_MAX_ATTEMPTS` / `max_attempts` | `8` | 1..100 | 仅 retryable 类错误累计；fixable/permanent dead 不等待 max_attempts |

（新键需同步加入 `DrainConfig.from_env`（`outbox.py:129-147`）、`DrainConfig.validate`、`cmd_drain_outbox` 参数覆盖、`docker/entrypoint.sh` 与 `docker-compose.yml` 白名单透传、README/AGENTS 配置表。）

### 4.5 关键边界与示例

- **2×5 MiB**：两条事件各约 5 MiB 正文（UTF-8 编码后每条单事件请求体约 5 MiB+信封，<= 6 MiB），合并后约 10 MiB > `max_batch_bytes=6 MiB` → 贪心拆成两个单事件请求，各自 <= 6 MiB < 接收端 8 MiB，均 200 → 两条 delivered，共 2 次请求。
- **超限大 + 小 batch**：5 MiB A + 100 B B + 100 B C（同 claim）：A 单独一批，B/C 合一批；若 A 之后发现单条仍 413（例如网关限制 4 MiB），仅 A dead `event_too_large`，B/C 已 delivered，不会连带 dead。
- **本地超限单条**：事件单条编码后 6.5 MiB > `max_event_bytes` → 不发送，dead `event_too_large`；同批小事件正常发送；summary `dead`+1，`requests_sent` 不含该条。
- **字符数小但字节数超**：中文/emoji 内容字符数远小于字节数；按 UTF-8 字节拆批。含引号/换行/反斜杠的内容 JSON 转义后字节更大，按转义后序列化结果计算。
- **接收端上限更低**：客户端默认 6 MiB、服务端配置 1 MiB 时，客户端发 1.5 MiB 的多事件批 → 413 → 二分到单条 0.7 MiB 成功；若某单条 1.2 MiB → 413 单条 → dead `event_too_large`，其余正常。
- **空事件/无发送项**：所有 claimed 行都在本地资格检查阶段被 superseded/dead 时，不发 HTTP，返回 summary。
- **二进制安全**：所有内容为文本，按 UTF-8 编码；若正文含孤立代理码点（Python 字符串不可编码），按现有 JSON 序列化会抛出编码错误，属于事件构造失败，按本地 permanent dead `invalid_event` 记录，不发送。

## 5. dead 可观察、dry-run replay、按 event ID replay 与 4xx 分类

### 5.1 发送端 DB 变更（crawler schema v14）

在 `article_outbox`（`news_crawler.py:211-236`）additive 增列：

```sql
ALTER TABLE article_outbox ADD COLUMN first_attempt_at TEXT;                         -- 首次 claim 时间（观测，可空）
ALTER TABLE article_outbox ADD COLUMN last_error_kind TEXT;                          -- fixable | permanent | retryable_exhausted
ALTER TABLE article_outbox ADD COLUMN last_http_status INTEGER;                      -- 最近一次 HTTP 状态（可空）
ALTER TABLE article_outbox ADD COLUMN payload_bytes INTEGER;                         -- 最近一次尝试的单事件请求体 UTF-8 字节数（可空）
ALTER TABLE article_outbox ADD COLUMN dead_at TEXT;                                  -- 进入 dead 的时间（RFC3339 UTC）；非 dead 为 NULL
ALTER TABLE article_outbox ADD COLUMN replay_count INTEGER NOT NULL DEFAULT 0;       -- 成功/尝试 requeue 次数
ALTER TABLE article_outbox ADD COLUMN last_replay_at TEXT;                           -- 最近一次 replay 时间

CREATE INDEX IF NOT EXISTS idx_article_outbox_dead
  ON article_outbox(status, dead_at, seq);
```

- 迁移：`SCHEMA_VERSION` 13 → 14（`news_crawler.py:65,1118-1341`）；`SCHEMA_SQL` 的 `article_outbox` 建表语句同步加列（新库直接具备）；`_migrate_schema` 对 `article_outbox` 逐列 `ALTER TABLE ADD COLUMN`（幂等检查），并把新列/新索引加入早退条件（当前早退只校验 `articles` 列与 `required_tables`，`news_crawler.py:1159-1185`；需增加 `article_outbox` 列检查或 `scheduler_state` 列检查，索引由 `_PERFORMANCE_INDEX_SQL` 自动纳入）。历史行默认：`replay_count=0`，其余列 NULL；若迁移时已有 `status='dead'` 行（生产当前 dead=0，仍兼容），回填 `dead_at=COALESCE(dead_at, updated_at)` 一次。
- `updated_at` 保持现有含义；状态写入 dead 时同时写 `dead_at=now`；replay requeue 时清空 `dead_at`、`next_attempt_at`、lease 字段；`last_error_code`/`last_error_kind` 保留到下一次结果覆盖（便于审计），下一次成功 delivered 清空错误字段（现有 `_mark_event` 对 delivered 已清 `last_error_*`，`outbox.py:195-202`，扩展为同时清 `dead_at`、`last_error_kind`）。`replay_count+=1`、`last_replay_at=now` 记录。
- `attempts` 在 replay requeue 时重置为 0，让重放事件重新获得完整重试预算；`first_attempt_at` 保留原始首次时间不清空。因为 `replay_count>0` 已用于发送端不可变判定（§2.3），重置 attempts 不会导致 seq 原地改写。

### 5.2 dead 可观察性（查询字段、CLI、API）

**可观察字段**（列表每行，绝不返回正文/标题/URL）：`event_id, seq, namespace, article_id, source, content_hash, hash_version, status, attempts, replay_count, payload_bytes, last_http_status, last_error_code, last_error_kind, last_error_summary（已 sanitize，<=300）, next_attempt_at, created_at, updated_at, first_attempt_at, dead_at, last_replay_at`。summary 聚合：各状态计数、`dead_by_code`、`dead_by_kind`、`oldest_pending_age_seconds`、`oldest_inflight_age_seconds`、`recent_dead_24h`。

**CLI（扩展现有 `drain-outbox` 子命令，不新增顶层命令）**：

| 用法 | 行为 | 是否联网/改库 |
|---|---|---|
| `drain-outbox --list-dead [--event-id ID ...] [--limit N]` | 只读列出 dead 行及计数；`--limit` 默认 50（1..1000） | 只读打开 DB，不发 HTTP |
| `drain-outbox --replay-dead --dry-run [--event-id ID ...] [--all-dead]` | 打印“将被 requeue 的 dead 行”计划（含 event_id/seq/article_id/error/是否 snapshot 仍一致/不可重放原因），不修改 DB、不发 HTTP | 只读 |
| `drain-outbox --replay-dead --event-id ID [--event-id ID2 ...] [--requeue-only]` | 在单个 `BEGIN IMMEDIATE` 事务内校验并 requeue 指定 dead 行为 pending，然后（默认）执行一次 drain（受 `--max-batches` 限制）；`--requeue-only` 只 requeue 不发送 | 改库 + 可能发 HTTP |
| `drain-outbox --replay-dead --all-dead` | 仅显式 `--all-dead` 才允许不带 `--event-id` 的批量重放；否则参数错误退出码 2 | 改库 |
| 现有 `drain-outbox [--dry-run] [--max-batches N]` | 保持现有 drain 行为（新字节/413/分类逻辑） | 不变 |

- `--event-id` 可重复；只接受 `status='dead'` 的行；对不存在/非 dead 行逐项返回原因（`not_found`/`not_dead`），不报错中断其他项。
- **replay 前置校验**：在同一事务内按目标行重算当前文章快照（现有 `compute_analysis_snapshot` 逻辑）并与行内 `content_hash/hash_version` 比较；文章不存在、非 ok、或快照已变化 → 该项 `skipped_snapshot_changed`（或 `skipped_article_not_ok`），不修改行；`--all-dead` 自动跳过这些项并计数。dry-run 同样报告该结果。
- replay 输出示例（JSON）：

```json
{
  "dry_run": true,
  "requested": ["e-1", "e-2"],
  "planned": [{"event_id": "e-1", "seq": 42, "article_id": "a-1", "status": "dead", "error_code": "event_too_large", "snapshot_matches": true, "action": "requeue"}],
  "skipped": [{"event_id": "e-2", "reason": "not_dead", "status": "delivered"}]
}
```

**Crawler API（additive，鉴权沿用 `dependencies=auth`，与 `/v1/runs` 同级）**：

- `GET /v1/outbox/summary`：返回计数、最老 pending/inflight 时长、最近 24h dead 计数、`last_gate`（最近 scheduler readiness 门禁脱敏结果）。示例：

```json
{
  "data": {
    "namespace": "news",
    "status_counts": {"pending": 219, "inflight": 0, "delivered": 1024, "dead": 2, "superseded": 5},
    "oldest_pending_age_seconds": 3600,
    "dead_by_kind": {"fixable": 1, "permanent": 1, "retryable_exhausted": 0},
    "dead_by_code": {"event_too_large": 1, "http_401": 1},
    "recent_dead_24h": 2,
    "last_gate": {"ready": false, "checked_at": "2026-12-31T08:00:00.000Z", "reasons": ["stage_queue_mode_not_worker"]}
  }
}
```

- `GET /v1/outbox/dead?limit=50&event_id=...`：只返回 §5.2 可观察字段（不含正文/标题/URL）。
- `POST /v1/outbox/replay`：body `{"event_ids":["..."],"dry_run":true}`；响应同 CLI plan/result。**实际修改被配置 `NEWS_OUTBOX_REPLAY_API_ENABLED` 门控（默认 0 关闭，仅 dry_run 与读取可用）；生产启用需负责人授权**。API 重放同样走 snapshot 校验与 replay_count 递增，幂等：重复提交已 pending/inflight/delivered 的行返回 `skipped/not_dead`，不重复改库。
- 前端/管理台影响：本 WP 不改 Web/Android；后续如需展示 dead，可消费上述只读 API，按 WP9 契约冻结。

### 5.3 replay 幂等与不重复业务效果

- **依赖接收端幂等**：replay 不创建新 `event_id`、不改 `seq`，只把同一行重新置 pending。接收端按 `event_id` 回放既有结果（accepted/duplicate/superseded/conflict）；若首次发送其实已被接收端 accepted 但客户端误判 dead（超时/解析问题），replay 返回同一状态，客户端映射 delivered，不重新建 `analysis_article_inputs`/stage/run，不产生第二次 LLM 费用。测试须断言 `analysis_stage_runs`、`analysis_article_inputs`、`analysis_runs`、`llm_attempts` 行数在 replay 前后不变。
- **若接收端此前 rejected 未落表**（如版本不支持/字段校验）：修复后 replay 可重新校验并正常 accepted；不违反幂等（此前无业务效果）。
- **若该 seq 已被更高 seq superseded**：replay 发送旧事件（同 event_id/seq），接收端返回 superseded → 客户端按 delivered 归档，不覆盖当前新代际；不产生业务回退。
- **若 dead 原因为 conflict**：replay 原事件仍会得到 conflict（接收端不覆盖），不会自愈；必须修复冲突（走新内容→新 seq 抓取/重置）而非 replay。可在 CLI 输出提示 `conflict_requires_new_seq`；允许 replay 但结果仍 dead（记录清楚）。
- **event_too_large**：调高 `OUTBOX_MAX_EVENT_BYTES` / 接收端 `INSIGHT_MAX_BODY_BYTES` 后 replay 才可能成功；否则再次 dead（同 event_too_large），不改变 seq/event_id。
- **不重复业务效果**的发送端保证：replay 事务 CAS 条件 `WHERE event_id=? AND status='dead'`；并发两个 replay 只有一个成功 requeue（第二个行数为 0，返回 already_pending/not_dead）。drain 仍由 `.outbox.lock` 单实例保护。

### 5.4 HTTP 4xx 分类（fixable / permanent）与重试策略

当前：`PERMANENT_HTTP_STATUSES={400,405,413,415,422}` 整批 dead，其余（含 401/403/404/408/409/425/429）重试直到 max_attempts（`outbox.py:39,533-562`）。新分类：

| HTTP / 条件 | 类别 `last_error_kind` | 动作 | 说明 |
|---|---|---|---|
| 2xx 且逐条结果 | 按逐条 | 见 §3.3 / 下表 | 优先使用逐条结果，不做整批判定 |
| 400 Bad Request | permanent | dead `http_400` | 请求格式/契约不兼容；需修复客户端/查看 reason |
| 401 Unauthorized | fixable | dead `http_401` | API key 缺失/失效/轮换；修复密钥后 replay。**不再自动重试到 max_attempts**（行为变更，同步更新 `test_retry_after_cap_and_permanent_http_statuses`） |
| 403 Forbidden | fixable | dead `http_403` | 服务 key 权限/网关策略；修复后 replay |
| 404 Not Found | fixable | dead `http_404` | ingest 路径/版本部署不匹配；修复配置后 replay |
| 405 Method Not Allowed | fixable | dead `http_405` | 路径/代理不允许 POST；修复后 replay |
| 408 Request Timeout、425 Too Early | retryable | 退避重试，达到 max_attempts 后 dead `http_408`/`http_425`（kind=`retryable_exhausted`） | 传输层瞬时 |
| 409 Conflict | 逐条结果可解析：按 2xx 逐条映射（保持现有测试 `test_http_409_parses_per_item_results...`）；无法解析 results：dead `http_409` kind=fixable | 若含 `data.results` 则健康项 delivered、拒绝/缺失项 dead（缺失项仍 `http_409_missing_result`）；整批无 results → fixable dead | 409 表示接收端明确拒绝部分/全部事件，不无限重试 |
| 413 Payload Too Large | 特殊 | **进入 §4.3 二分**；单条仍 413 → dead `event_too_large` kind=permanent；整批无事件大小问题但网关始终 413 也会二分到单条后 dead | 不再整批 dead |
| 415 Unsupported Media Type | fixable | dead `http_415` | 代理/中间件要求不同 Content-Type；修复后 replay |
| 422 Unprocessable Entity | 逐条结果可解析：逐条 rejected 按原因分类（版本类 fixable、字段类 permanent）；不可解析：dead `http_422` kind=fixable | 版本/请求契约修复后 replay；不自动重试 | 现有 `unsupported_payload_version`/`unsupported_hash_version` 属 fixable |
| 423 Locked、其他 4xx | fixable | dead `http_<status>` | 运维/配置类，不盲目重试 |
| 429 Too Many Requests | retryable | 指数退避 + `Retry-After`（受 `backoff_max` 上限，保持现有 `outbox.py:533-541,576-588`） | 达到 max_attempts → dead `http_429` kind=retryable_exhausted |
| 5xx | retryable | 退避重试，达到 max_attempts → dead `http_5xx` kind=retryable_exhausted | 保持 |
| 网络/超时/连接异常 | retryable | 退避重试（`timeout`/`network`），达到 max_attempts → dead kind=retryable_exhausted | 保持 |

**逐条 status/reason 映射（200 或可解析的 409/422 响应）**：

| 逐条结果 | 发送端动作 |
|---|---|
| `accepted`/`duplicate`/`superseded` | delivered（清错误/dead_at） |
| `conflict` | dead，`last_error_code=seq_content_conflict`（reason 为 `event_id_payload_conflict` 时用 `event_id_payload_conflict`），`last_error_kind=permanent` |
| `rejected` reason ∈ {`unsupported_payload_version`, `unsupported_hash_version`} | dead，`last_error_code=rejected_<reason>`，`last_error_kind=fixable` |
| `rejected` 其他（`invalid_event`/`invalid_namespace`/`namespace_mismatch`/`source_mismatch`/`hash_mismatch`/`input_parts_mismatch`/`invalid_outbox_seq`） | dead，`last_error_code=rejected_<reason>`，`last_error_kind=permanent` |
| `retryable`/`error`/`failed`/`''`（且 reason 不在永久集合） | retry（现有逻辑）；达到 max_attempts → dead kind=retryable_exhausted |
| 200/409 响应中缺失某事件结果 | retry `missing_result`（现有；200）；409 缺失结果 dead `http_409_missing_result`（现有） |

**dead 结果写入**：统一点为写出 `status='dead'` 时写入 `dead_at=now`、`last_error_kind`、`last_http_status`（若有）、`payload_bytes`（最近一次尝试或本地计算值）、`last_error_summary=analysis_contract.sanitize_error_summary(...)`（保持脱敏、<=300 字符）。fixable/permanent 的 dead 不检查 `attempts >= max_attempts`；只有 retryable 达到 `max_attempts` 时转 dead 并标 `retryable_exhausted`。

## 6. Scheduler drain readiness 门禁（fail-closed，禁止双路）

### 6.1 现状问题与目标

当前启用 `OUTBOX_DRAIN_ENABLED` 后，`_legacy_trigger_enabled` 默认返回 False，旧 `trigger_analysis` 被关闭（`scheduler.py:507-511,648-653`）；但 drain 是否真的被消费没有任何检查。若 insight 的 `STAGE_QUEUE_MODE=off`（生产现状）、worker 未启动/崩溃、队列积压、投影停滞或 dead 增长，事件仍会被 drain 标 delivered（仅代表被 ingest 接收，不代表分析消费成功），旧路线又不会触发，造成“假成功、真停摆”。目标：

1. 只有完整 readiness 通过时，scheduler 才选择 outbox drain 路线；
2. 无法验证（网络错误、超时、旧 insight 无端点、解析失败、401/403）一律视为 not ready（fail-closed）；
3. 未切换/尚未进入 outbox 路线时，gate 失败保持旧触发路线，**同一轮不双路**；
4. 一旦 outbox 路线激活（自旧路线切换完成），gate 失败则既不 drain 也不触发旧路线，事件保持 pending 等待恢复，避免“回切旧路线 + 已投递事件”造成重复分析；
5. gate 判定结果可观察（scheduler 日志、`scheduler_state`、`/v1/outbox/summary` 的 `last_gate`）。

### 6.2 接收端 readiness 契约（新增端点）

**端点**：`GET /v1/ingest/readiness`，与 ingest 相同的 `_require_service` 鉴权。不修改现有 `/health`（保持存活探针语义，`app/main.py:635-666`）。

**响应 200（ready=true）**：

```json
{
  "code": 0,
  "msg": "ok",
  "data": {
    "ready": true,
    "checked_at": "2026-12-31T08:00:00.000Z",
    "reasons": [],
    "checks": {
      "ingest": {"ok": true, "db": true, "schema_versions": [1], "payload_versions": [1, 2], "max_body_bytes": 8388608, "max_events_per_batch": 100},
      "stage_worker": {"ok": true, "mode": "worker", "fresh_workers": 1, "stale_workers": 0, "latest_heartbeat_at": "2026-12-31T07:59:52.000Z", "heartbeat_age_seconds": 8, "stale_after_seconds": 60},
      "queue": {"ok": true, "queued": 0, "retryable": 0, "running": 0, "oldest_queued_age_seconds": null, "consumed_in_window": 12, "max_oldest_seconds": 300},
      "projection": {"ok": true, "pending": 0, "oldest_pending_age_seconds": null, "last_progress_at": "2026-12-31T07:59:40.000Z", "progress_age_seconds": 20, "stall_seconds": 180},
      "failures": {"ok": true, "failed_stages_in_window": 0, "window_seconds": 300, "max_failed_stages": 10},
      "legacy_handoff": {"ok": true, "active_legacy_jobs": 0, "max_active_legacy_jobs": 0}
    },
    "thresholds": {"max_body_bytes": 8388608, "max_events_per_batch": 100}
  }
}
```

**响应 503（ready=false，HTTP 503，统一信封但保留 data 供排障）**：

```json
{
  "code": 50301,
  "msg": "ingest 未就绪",
  "data": {
    "ready": false,
    "checked_at": "2026-12-31T08:00:00.000Z",
    "reasons": ["stage_queue_mode_not_worker", "worker_heartbeat_missing"],
    "checks": {
      "ingest": {"ok": true, "db": true, "schema_versions": [1], "payload_versions": [1, 2], "max_body_bytes": 8388608, "max_events_per_batch": 100},
      "stage_worker": {"ok": false, "mode": "off", "fresh_workers": 0, "stale_workers": 0, "latest_heartbeat_at": null, "heartbeat_age_seconds": null, "stale_after_seconds": 60},
      "queue": {"ok": true, "queued": 0, "retryable": 0, "running": 0, "oldest_queued_age_seconds": null, "consumed_in_window": 0, "max_oldest_seconds": 300},
      "projection": {"ok": true, "pending": 0, "oldest_pending_age_seconds": null, "last_progress_at": null, "progress_age_seconds": null, "stall_seconds": 180},
      "failures": {"ok": true, "failed_stages_in_window": 0, "window_seconds": 300, "max_failed_stages": 10},
      "legacy_handoff": {"ok": false, "active_legacy_jobs": 1, "max_active_legacy_jobs": 0}
    },
    "thresholds": {"max_body_bytes": 8388608, "max_events_per_batch": 100}
  }
}
```

**reason 码集合**：`db_unavailable`、`stage_queue_mode_not_worker`、`worker_heartbeat_missing`、`worker_heartbeat_stale`、`worker_stopped`、`queue_oldest_too_old`、`queue_no_consumption`、`projection_stalled`、`failed_stages_threshold`、`legacy_jobs_active`、`capability_unsupported_payload_version`。字段值只含数字、时间、布尔、枚举码，不含 URL/密钥/主机名/正文。

**各检查计算口径（必须在单个只读事务/一致快照内完成）**：

1. `ingest`：DB 可读、schema 版本与 `MAX_EVENTS_PER_BATCH` 可用；`payload_versions` 含 [1,2] 且 `ordering="outbox_seq"`（否则 ready=false 且 reason `capability_unsupported_payload_version`）；返回 `max_body_bytes`（当前 `MAX_BODY_BYTES=8388608`，可由新增 `INSIGHT_MAX_BODY_BYTES` 覆盖）。读 DB 抛错 → 所有检查 fail，reason `db_unavailable`，仍返回 503 JSON。
2. `stage_worker`：`STAGE_QUEUE_MODE` 必须等于 `worker`，否则 reason `stage_queue_mode_not_worker`（`enqueue_only`/`off` 都不满足）。worker 心跳必须持久化：**WP3 依赖**——新增表 `stage_worker_heartbeats`（见 §6.5），池启动时注册 `worker_id`、`started_at`、`heartbeat_at`，按 `STAGE_HEARTBEAT_SECONDS` 周期（即使空闲/无 claim）更新，正常退出写 `stopped_at`；启动失败/崩溃留下超时心跳或 `stopped_at`。判定：存在 `stopped_at IS NULL` 且 `now - heartbeat_at <= STAGE_WORKER_STALE_SECONDS` 的行 → `fresh_workers>0`；否则若存在任何行但全部过期/停止 → `worker_heartbeat_stale`（有 stopped 行且无活跃可细分为 `worker_stopped`）；表不存在或从未有行 → `worker_heartbeat_missing`。**若 WP3 尚未实现心跳表，readiness 必须返回 not ready（不能乐观放行）。**
3. `queue`：基于 `stage_queue.load_queue_stats` 同口径聚合（`app/stage_queue.py:1172`，读取 `analysis_stage_runs` 的 queued/running/retryable/succeeded/failed/skipped 与时间）。`oldest_queued_age_seconds` = `now - MIN(COALESCE(queued_at, created_at))`（queued+retryable 非空时）；若 `queued+retryable > 0` 且最老年龄 > `READINESS_QUEUE_MAX_OLDEST_SECONDS` → `queue_oldest_too_old`。消费判定：当 `queued+retryable > 0` 时，若窗口 `READINESS_QUEUE_STALL_SECONDS` 内无 stage 进入 succeeded/failed/skipped 终态、且不存在 `running` 且 `heartbeat_at` 新鲜（<= `STAGE_WORKER_STALE_SECONDS`）的 stage 行 → `queue_no_consumption`。队列为空（queued/retryable/running 均 0）时 `ok=true`（空闲不是故障）。
4. `projection`：`pending` = 已存在 accepted/duplicate 的 ingest 代际，其全部必需 stage 已 succeeded/skipped（排除 skipped due superseded）但 `analyzed_articles` 尚未满足该 `content_hash/hash_version/analysis_version` 且 `analysis_state IN ('complete','degraded')` 的数量（SQL 以现有 stage/analyzed 表计算，不引入新业务表；可由 WP3 的投影函数复用）。若 `pending>0`：`oldest_pending_age_seconds` = `now - MIN(该代际最晚 stage finished_at)`；`last_progress_at` = `MAX(analyzed_articles.analyzed_at)`（若实现增加投影时间列则以新列为准并在此文档同步）；若 `now - last_progress_at > READINESS_PROJECTION_STALL_SECONDS` 或没有 last_progress → `projection_stalled`。`pending == 0` 时 ok=true（无待投影不算停滞）。
5. `failures`：统计 `analysis_stage_runs` 中 `status='failed'` 且 `COALESCE(finished_at, updated_at) >= now - READINESS_FAILED_STAGES_WINDOW_SECONDS` 的行数；大于 `READINESS_MAX_FAILED_STAGES` → `failed_stages_threshold`。这是“dead 阈值”的接收端对应指标（分析失败 dead）。
6. `legacy_handoff`：统计 `analysis_jobs` 中 `status IN ('queued','running')` 的数量（生产当前存在 queued/circuit_open job，门禁会拒绝切换直到 WP1 清理，符合 fail-closed 预期）；大于 `READINESS_MAX_ACTIVE_LEGACY_JOBS`（默认 0）→ `legacy_jobs_active`。避免在旧分析批作业仍在跑时切到 outbox 造成双路重复分析。
7. 总体：`ready = all(check.ok)`；`reasons` 为失败检查的 reason 码去重列表。HTTP 200 当且仅当 ready=true；不 ready 返回 503。

### 6.3 Scheduler 门禁状态机

**配置与默认值**（crawler 侧，加入 `scheduler.py 的 parser 与 env，`scheduler.py:820-871`）：

| 配置键 | 默认值 | 范围/说明 |
|---|---|---|
| `OUTBOX_DRAIN_READINESS_GATE` | `1`（true） | bool；0 为回滚逃生口，恢复旧行为（仅 drain，忽略门禁） |
| `OUTBOX_READINESS_PATH` | `/v1/ingest/readiness` | 以 `/` 开头且不含 `?`；沿用 `INSIGHT_URL` 与 `INSIGHT_API_KEY` |
| `OUTBOX_READINESS_TIMEOUT_SECONDS` | `5` | 0.5..60；门禁 HTTP 超时，超时即 not ready |
| `OUTBOX_READINESS_REQUIRE_SCHEMA_V2` | `1` | bool；true 时本地还要求 readiness `checks.ingest.payload_versions` 含 2 |
| `OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS` | `1800` | 0..86400；本地 outbox 最老 pending 年龄上限；0 表示不检查年龄 |
| `OUTBOX_READINESS_MAX_PENDING_COUNT` | `1000` | 0..1000000；本地 pending 数量上限；0 不检查 |
| `OUTBOX_READINESS_DEAD_WINDOW_SECONDS` | `3600` | 0..86400；最近 dead 统计窗口 |
| `OUTBOX_READINESS_MAX_RECENT_DEAD` | `0` | 0..100000；窗口内 dead 数超过即 not ready |
| 现有 `OUTBOX_DRAIN_ENABLED` | `0` | 保持默认关闭 |

**门禁评估（每个抓取周期开始/结束与 daemon 每轮周期）**：

```text
check_gate():
  if not outbox_drain_enabled: return (not_applicable)
  if gate_disabled: return (gate_disabled)
  # 1) insight readiness HTTP
  resp = GET INSIGHT_URL + readiness_path (X-API-Key, timeout, 不跟随重定向/不跨域带凭据)
  # 2) 本地 outbox 阈值
  local = query article_outbox:
      pending_count, oldest_pending_age_seconds,
      recent_dead = count(status='dead' AND COALESCE(dead_at, updated_at) >= now-window)
  # 3) 汇总
  ready = (HTTP 200 and data.ready is True and not data.reasons
           and local.pending_count <= max_pending_count
           and (max_pending_age == 0 or oldest_pending_age <= max_pending_age)
           and recent_dead <= max_recent_dead
           and (not require_schema_v2 or 2 in checks.ingest.payload_versions))
  reasons = union(insight reasons, local reason codes:
      outbox_pending_count_threshold, outbox_pending_age_threshold, outbox_recent_dead_threshold,
      readiness_unreachable, readiness_timeout, readiness_endpoint_missing,
      readiness_auth_failed, readiness_invalid_response, receiver_schema_v2_required)
  record scheduler_state.last_outbox_readiness_json (ready/reasons/checked_at/threshold summary, no secrets)
  return (ready, reasons)
```

**路线决策与锁存（关键）**：

- `scheduler_state` 新增列：

```sql
ALTER TABLE scheduler_state ADD COLUMN outbox_route_active INTEGER NOT NULL DEFAULT 0;
ALTER TABLE scheduler_state ADD COLUMN last_outbox_readiness_json TEXT;
ALTER TABLE scheduler_state ADD COLUMN last_outbox_gate_at TEXT;
```

  这些列纳入 crawler schema v14 迁移与早退检查。`outbox_route_active` 表示“本部署已完成从旧触发到 outbox 路线的切换”；初始为 0。
- `execute_once` 抓取成功（`code == 0`）后：
  1. 若 `OUTBOX_DRAIN_ENABLED=0`：保持现状（不 drain；按 `_legacy_trigger_enabled` 触发旧分析）。
  2. 若启用且 `gate_disabled`（回滚逃生口）：保持旧代码行为：drain；`legacy_trigger` 为显式 true 时才旧触发（并记录 `gate_disabled=true`）。
  3. 若启用且门禁开启：
     - 执行 `check_gate()`；
     - **ready=true**：先将 `outbox_route_active=1` 持久化（在抓取锁之外单独短事务写 `scheduler_state`；表示本部署已选择 outbox 路线），再执行 `_run_outbox_cycle(args)`；本周期**绝不**调用 `trigger_analysis`（即使 `OUTBOX_LEGACY_TRIGGER=true` 也抑制，日志记录 `dual_trigger_blocked`）。即使本轮 claim=0 或 drain 因锁跳过，路线锁存也已生效，后续门禁失败不会再回落旧路线。
     - **ready=false 且 `outbox_route_active==0`**（尚未切换）：不 drain；若 `_legacy_trigger_enabled(args)` 为真，则按旧路线调用 `trigger_analysis`；若显式 `--no-legacy-trigger` 则两路都不走（配置方明确选择）；记录 reasons。即“切换前 fail-closed 保持旧触发路线”。
     - **ready=false 且 `outbox_route_active==1`**（已切换）：不 drain；**不回落旧触发**（避免与已投递事件双路/重复分析）；事件保持 pending，记录 `outbox_route_active=1, not_ready` 与 reasons，等待恢复。这是“切换后 fail-closed”。
  4. 无论路线如何，抓取子进程的 exit code 与 crawl_runs ledger 记录不因门禁失败改写；门禁结果只影响 drain/旧触发选择并留痕。
- `run_forever` 的周期 drain（`scheduler.py:777-779`）：同样先 `check_gate()`；ready 时锁存 `outbox_route_active=1` 并 drain；not ready 跳过并记录（不触发旧分析，因为旧分析只在抓取完成后按上面规则触发）。
- **退出码/摘要**：scheduler 日志只记录 ready/reasons/计数（不记录 API key/URL 凭据）；`/v1/outbox/summary` 的 `last_gate` 从 `scheduler_state.last_outbox_readiness_json` 读取。
- **旧触发路线保持的边界**：切换前（route_active=0）允许 legacy trigger 的窗口内，pending outbox 事件保持堆积（不删除、不发送）；这期间的 legacy 分析可能在 insight 中产生 `analysis_state=legacy` 行，切到 outbox 后同名内容事件的 ingest 是否会重复调用 LLM 取决于 WP1/WP3 对 `analyzed_articles` 已分析内容的对账；门禁的 `legacy_handoff` 只保证没有活跃 legacy job，**切换前仍需负责人按 WP1 只读对账确认 legacy 结果可复用/不会重复计费，或接受首次切换的重算成本**（见 §12 风险）。

### 6.4 readiness 配置键（insight 侧，默认值提案）

| 配置键 | 默认值 | 范围 | 说明 |
|---|---|---|---|
| `INSIGHT_MAX_BODY_BYTES` | `8388608` | 65536..33554432 | 覆盖现有 `MAX_BODY_BYTES` 常量（保持默认 8 MiB），供 ASGI 中间件/ingest 路由/capabilities 共用；未设置时行为不变 |
| `STAGE_WORKER_STALE_SECONDS` | `60` | 5..3600 | worker 心跳过期阈值；校验须 >= 2 × `STAGE_HEARTBEAT_SECONDS`（默认 20→40，60 通过） |
| `READINESS_QUEUE_MAX_OLDEST_SECONDS` | `300` | 1..86400 | 队列最老未消费年龄上限 |
| `READINESS_QUEUE_STALL_SECONDS` | `120` | 10..86400 | 有积压但窗口内无完成/活跃 running 即停摆 |
| `READINESS_PROJECTION_STALL_SECONDS` | `180` | 10..86400 | 有待投影但无进展即停滞 |
| `READINESS_FAILED_STAGES_WINDOW_SECONDS` | `300` | 0..86400 | failed stage 统计窗口 |
| `READINESS_MAX_FAILED_STAGES` | `10` | 0..100000 | 窗口内 failed stage 上限（dead 阈值） |
| `READINESS_MAX_ACTIVE_LEGACY_JOBS` | `0` | 0..1000 | 活跃分析作业上限（默认禁止切换时仍有排队/运行作业） |

### 6.5 WP3 依赖：worker 心跳表（本契约要求的最小 DDL）

```sql
CREATE TABLE IF NOT EXISTS stage_worker_heartbeats (
  worker_id    TEXT PRIMARY KEY,       -- 随机/主机+pid+启动id，不向外部 API 回显
  mode         TEXT NOT NULL DEFAULT 'worker',
  started_at   TEXT NOT NULL,          -- RFC3339 UTC
  heartbeat_at TEXT NOT NULL,          -- 每次心跳（含空闲轮询）更新
  stopped_at   TEXT,                   -- 优雅退出写入；崩溃时保持 NULL 由过期判定
  pid          INTEGER,
  hostname     TEXT
);
```

- 归属：WP3 实现 worker 启动/停止/心跳写入与清理（可另加清理旧行策略）；WP2 只依赖其只读字段。若 WP3 采用其他表名/结构，必须在本契约 §6.2 字段语义不变的前提下同步 readiness 实现与测试，否则门禁保持 not ready。
- 心跳表写入应使用独立短事务，不带长锁；空闲轮询时也更新 `heartbeat_at`（保证“空闲但健康”被识别）。
- 测试可注入时钟/手动写心跳行验证未启动、启动失败（无行或 stopped_at）、心跳过期、健康。

## 7. 保留策略提案（outbox / crawl_runs / archive_trash，仅提案，不执行）

> 本节是待负责人批准的运维策略提案，**不是生产变更授权**；实现时也须默认关闭自动执行，先支持 `--dry-run`。

### 7.1 当前事实与问题

- `article_outbox`：无删除/归档代码；delivered 事件永久累积，dead/superseded 永久累积；生产 219 pending、0 delivered、0 dead（WP0 16:10 快照）。
- `crawl_runs` / `crawl_run_sources`：按每天 2 次调度与 58 来源估算持续增长；无清理代码；被 `/v1/runs`、`/v1/runs/{run_id}` 读取（`news_api/db.py:837-900`，`app.py:518-550`），`scheduler_state.last_run_id` 可能引用最近一次运行。
- `archive_trash`：`prune_expired_archives` 每轮把 365 天过期快照移入 `archive_trash/YYYYMMDD/` 并删 `article_archives` 索引（`article_archive.py:439-544`），但回收目录本身**从不清理**，且包含原始 HTML/正文快照（敏感数据），长期只增不减。
- 删除/归档必须考虑 SQLite WAL 单写者（分批短事务、不长时间持写锁）、崩溃可恢复（先归档校验再删除）、审计与用户数据保留责任；任何删除不可逆，需负责人批准窗口与开关。

### 7.2 各对象保留提案

| 对象/状态 | 建议保留窗口 | 归档/压缩 | 删除条件（仅当批准且 --apply） |
|---|---|---|---|
| `article_outbox` `pending`/`inflight` | **永不自动删除** | 不适用 | 不满足删除条件；仅告警（最老 pending 年龄 / inflight 超时由既有 reaper 处理） |
| `article_outbox` `delivered` | `OUTBOX_DELIVERED_RETENTION_DAYS=14`（1..365） | 删除前按自然月归档为 NDJSON.gz（仅指针/hash，无正文/标题） | `status='delivered' AND delivered_at < now - 14d`；归档文件写成功且 sha256 manifest 校验通过；按 `seq` 分批每批 500 行 |
| `article_outbox` `dead` | `OUTBOX_DEAD_RETENTION_DAYS=90`（7..3650） | 同 NDJSON.gz 归档，保留 last_error_code/kind/summary 等审计字段 | `status='dead' AND COALESCE(last_replay_at, dead_at, updated_at) < now - 90d` 且已归档校验；仍需保留可 replay 的近期 dead |
| `article_outbox` `superseded` | `OUTBOX_SUPERSEDED_RETENTION_DAYS=30`（7..3650） | 可合并进月度归档 | `status='superseded' AND COALESCE(updated_at, dead_at) < now - 30d` 且已归档 |
| `crawl_runs` + `crawl_run_sources`（正常） | `CRAWL_RUN_RETENTION_DAYS=180`（30..3650） | 按月归档 NDJSON.gz（runs + sources 行），保留汇总/错误摘要审计 | `finished_at IS NOT NULL AND COALESCE(finished_at, started_at) < now - 180d`；且不是 `scheduler_state.last_run_id`；先删 sources 再删 run 同一事务 |
| `crawl_runs`（failed/partial/aborted 等） | `CRAWL_RUN_FAILED_RETENTION_DAYS=365`（30..3650） | 同上 | 状态非 succeeded 的按 365 天窗口；运行中/未结束（`finished_at IS NULL`）永不删除；保留最近成功 run 避免 `/v1/runs` 突然全空 |
| `archive_trash/` 回收文件 | `ARCHIVE_TRASH_RETENTION_DAYS=90`（7..3650），按回收目录日期/文件 mtime | 不再压缩（已是 .gz + sidecar）；仅保留 90 天恢复窗口 | 文件位于 `archive_trash` 根下且 `mtime/目录日期 < now - 90d`；路径规范化校验（禁止越界/符号链接）；按最旧优先每批 2000 文件；删除后清理空目录 |
| `article_archives` 在线归档 | 保持现有 365 天（`article_archive.DEFAULT_RETENTION_DAYS=365`，`article_archive.py:32-33`）；建议暴露 `ARCHIVE_RETENTION_DAYS=365` | 现有 gzip+sidecar | 保持现有 `prune_expired_archives` 行为不变（移入 trash），本提案不改在线窗口 |
| 紧急磁盘策略 | 当可用磁盘 < `NEWS_STORAGE_MIN_FREE_BYTES`（1 GiB）或 trash 总量 > `NEWS_STORAGE_MAX_TRASH_BYTES`（2 GiB） | — | 仅对 `archive_trash` 中超过 `ARCHIVE_TRASH_EMERGENCY_RETENTION_DAYS=7` 的文件做最旧优先紧急清理；**绝不**删除 `article_outbox` pending/inflight/未归档 dead，也不删除在线 `article_archives` 索引指向的文件；记录告警 |

补充条件：

- 归档目录默认与 DB 同目录的 `maintenance_archive/`（可配 `NEWS_MAINTENANCE_ARCHIVE_DIR`），权限与归档目录一致；归档文件与 manifest 不进入 Web/API 静态目录，不提交 Git。
- 归档格式：`outbox_archive/YYYYMM/outbox-YYYYMM.ndjson.gz`、`run_archive/YYYYMM/runs-YYYYMM.ndjson.gz` + 对应 `.manifest.json`（行数、最小/最大 seq 或 run_id、文件大小、sha256、生成时间、工具版本）；outbox 行字段与 §5.2 可观察字段一致（无正文/标题），crawl_runs 行保留现有 ledger 列（error_summary 已脱敏）。
- 崩溃安全：先写临时文件 → flush/fsync → rename → 校验 sha256/行数 → 写入 `maintenance_runs` 审计 → 分批删除 DB 行；若删除中断，下次重跑只删除已确认归档覆盖的行（幂等）。若归档失败或磁盘不足，**跳过删除并报错**。
- 审计日志表（提案，additive）：`maintenance_runs(id INTEGER PRIMARY KEY AUTOINCREMENT, kind TEXT NOT NULL, started_at TEXT NOT NULL, finished_at TEXT, dry_run INTEGER NOT NULL DEFAULT 1, status TEXT NOT NULL, counts_json TEXT NOT NULL DEFAULT '{}', bytes_freed INTEGER NOT NULL DEFAULT 0, archive_path TEXT, archive_sha256 TEXT, error_summary TEXT)`；不存正文/密钥/URL；保留时间与 crawl_runs 相同（负责人可另定）。
- 审批前默认：`NEWS_MAINTENANCE_AUTOMATION_ENABLED=0`，不自动跑；所有命令 `--dry-run` 为默认安全姿态，必须显式 `--apply` 才改库/删文件，并先在 SQLite backup API 备份副本验证。

### 7.3 保留配置键（提案默认值，未实现前不生效）

| 配置键 | 默认值 | 范围 | 状态 |
|---|---|---|---|
| `OUTBOX_DELIVERED_RETENTION_DAYS` | `14` | 1..365 | 提案 |
| `OUTBOX_DEAD_RETENTION_DAYS` | `90` | 7..3650 | 提案 |
| `OUTBOX_SUPERSEDED_RETENTION_DAYS` | `30` | 7..3650 | 提案 |
| `CRAWL_RUN_RETENTION_DAYS` | `180` | 30..3650 | 提案 |
| `CRAWL_RUN_FAILED_RETENTION_DAYS` | `365` | 30..3650 | 提案 |
| `ARCHIVE_RETENTION_DAYS` | `365` | 30..3650 | 提案（替代硬编码默认） |
| `ARCHIVE_TRASH_RETENTION_DAYS` | `90` | 7..3650 | 提案 |
| `ARCHIVE_TRASH_EMERGENCY_RETENTION_DAYS` | `7` | 1..90 | 提案 |
| `NEWS_STORAGE_MIN_FREE_BYTES` | `1073741824`（1 GiB） | 0..1099511627776 | 提案 |
| `NEWS_STORAGE_MAX_TRASH_BYTES` | `2147483648`（2 GiB） | 0..1099511627776 | 提案 |
| `RETENTION_PRUNE_BATCH_ROWS` | `500` | 1..5000 | 提案 |
| `RETENTION_PRUNE_BATCH_FILES` | `2000` | 1..10000 | 提案 |
| `NEWS_MAINTENANCE_AUTOMATION_ENABLED` | `0` | bool | 提案（默认关闭） |
| `NEWS_MAINTENANCE_ARCHIVE_DIR` | `<db_dir>/maintenance_archive` | 路径 | 提案 |

### 7.4 CLI 提案（仅提案，不在 WP2 实现）

- `python news_crawler.py maintenance --db /app/data/news.db --outbox --runs --dry-run`：只打印将归档/删除的行数、字节估算、最老/最新时间、跳过项；不带 `--apply` 永不变更。
- `python news_crawler.py maintenance --db ... --outbox --runs --apply`：需负责人批准并先备份；结果写 `maintenance_runs`。
- `python article_archive.py --prune-trash --db ... --trash-retention-days 90 [--dry-run | --apply]`：对 trash 做最旧优先清理；现有 `--prune --dry-run` 行为保持不变。
- 调度接入仅在 `NEWS_MAINTENANCE_AUTOMATION_ENABLED=1` 且负责人批准后，由 scheduler 在独立维护窗口调用（不阻塞抓取锁长时间；每次有界批处理）；默认关闭。

## 8. 待实现文件清单（未来实现；本轮仅写本设计文档）

### 8.1 `E:/news`（crawler）

| 文件 | 变更 |
|---|---|
| `analysis_contract.py` | 增加事件 schema 常量（`EVENT_SCHEMA_VERSION=1`、`LEGACY_PAYLOAD_VERSION=1`、`ORDERED_PAYLOAD_VERSION=2`）、能力路径/大小默认常量、共享编码函数或尺寸辅助；保持 `HASH_VERSION/PAYLOAD_VERSION=1` 兼容旧代码路径（或清晰分层并同步测试）。 |
| `outbox.py` | DrainConfig 新字段/校验/env；能力探测与版本协商；v2 payload 带 `outbox_seq`；发送端不可变规则（attempts/replay_count 判断 + 新 seq 行）；真实 UTF-8 字节贪心分批；单事件 hard limit 本地 dead；413 二分重试；4xx fixable/permanent 分类与逐条映射；dead 字段写入；replay/list-dead 函数；summary 新字段。 |
| `news_crawler.py` | `SCHEMA_VERSION=14`；`SCHEMA_SQL` 的 `article_outbox` 新列；`scheduler_state` 新列（route_active/readiness）；`_migrate_schema` additive ALTER/早退列检查/dead 回填；`_PERFORMANCE_INDEX_SQL` 新索引 `idx_article_outbox_dead`；`drain-outbox` 新 CLI flags（--list-dead/--replay-dead/--requeue-only/--all-dead/--event-id）；可选 `maintenance` 子命令（保留提案，批准后才实现）。 |
| `scheduler.py` | readiness 门禁 HTTP 客户端；`check_gate`；route_active 锁存与状态机；禁止双路（ready 时抑制 legacy trigger 并记录）；周期 drain 门禁；新配置 env/args 校验；门禁结果写 `scheduler_state` 与脱敏日志。 |
| `news_api/settings.py` / `news_api/db.py` / `news_api/app.py` | settings 新开关（`NEWS_OUTBOX_REPLAY_API_ENABLED=0` 等）；只读 outbox summary/dead 查询函数；`GET /v1/outbox/summary`、`GET /v1/outbox/dead`、`POST /v1/outbox/replay`（dry-run 始终可用，实际 mutate 受开关门控）；复用鉴权。 |
| `article_archive.py` | （提案/后续）trash 清理函数与 CLI；现有 `prune_expired_archives` 行为保持。 |
| `docker-compose.yml` / `docker/entrypoint.sh` | 白名单透传新 `OUTBOX_*`、`NEWS_STORAGE_*`、保留策略键；若需要新维护命令透传。 |
| `regression/test_wp3_outbox.py` 及新增 `regression/test_wp2_*.py` | 更新既有 401/413/同 seq 刷新测试预期；新增 §10 矩阵 crawler 侧用例。 |
| `README.md` / `AGENTS.md` | 新契约、配置键、CLI、保留提案、迁移/回滚说明同步（实现 PR 时）。 |

### 8.2 `E:/news-insight`（insight）

| 文件 | 变更 |
|---|---|
| `app/ingest.py` | 支持 `payload_version` 1 与 2；v2 `outbox_seq` 必填校验；`ingest_article_seq_state` 状态机；`conflict` 状态及原因码；`source_seq` 持久化；v1 legacy 分支适配已存在 v2 水位；summary 增加 `conflict` 计数与逐条 `outbox_seq`；能力/readiness 所需元数据 helper（或独立 readiness 模块）。 |
| `app/db.py` | `SCHEMA_SQL` 加 `ingest_events.source_seq`、`ingest_article_seq_state`、`stage_worker_heartbeats`（WP3 依赖）；`_TABLE_ADDED_COLUMNS["ingest_events"]`；`_POST_MIGRATION_SQL` 索引 `idx_ingest_events_source_seq`；旧数据回填状态表（幂等）。 |
| `app/main.py` | `GET /v1/ingest/capabilities`、`GET /v1/ingest/readiness`（`_require_service`）；`INSIGHT_MAX_BODY_BYTES` 接入 body limit/capabilities；ingest 端点兼容 v1/v2 响应；错误信封保持统一。 |
| `app/settings.py` | `INSIGHT_MAX_BODY_BYTES`、`STAGE_WORKER_STALE_SECONDS`、`READINESS_*` 配置键校验与默认值。 |
| `app/stage_worker.py` / `app/stage_queue.py` / `app/ingest.py` | **WP3 依赖**：worker 启动/停止/周期心跳写 `stage_worker_heartbeats`（含空闲）；readiness 查询使用；投影进度指标（待投影/最近投影时间）可复用投影逻辑。 |
| `tests/test_wp3_ingest.py` 及新增 `tests/test_wp2_*.py` | 更新/新增 §10 矩阵 insight 用例（seq 顺序/幂等/冲突/namespace/version/v1 兼容/413 边界/readiness）。 |
| `README.md` / `AGENTS.md` / OpenAPI/fixture | 记录新端点、错误码、版本协商、readiness 字段与迁移说明。 |

## 9. 兼容、迁移与回滚

### 9.1 推荐发布顺序

1. **先升级 insight**：上线 v1+v2 接收、能力端点、readiness 端点与状态表/列（additive；v1 旧客户端行为不变）；验证旧 crawler 仍可正常 ingest（旧测试全绿）。
2. **升级 crawler 代码但保持 drain 关闭**：迁移 v14（additive 列/索引）；验证旧行为/新能力端点探测/自动 v1 回退；生产 `OUTBOX_DRAIN_ENABLED` 仍为空，scheduler 走旧 trigger。
3. **隔离环境完成 WP3 worker/心跳/阶段队列验证**（`STAGE_QUEUE_MODE=worker`、workers、投影进度、心跳）与 WP2 readiness E2E；生产仍不启用。
4. **切换前 WP1 只读对账与批准**：确认 219 pending 与已 analyzed 数据的对账、legacy job 处理、无活跃 legacy 分析作业、备份计划；负责人批准后先小范围灰度启用 `OUTBOX_DRAIN_ENABLED=1` + 门禁；观察 dead/lag/投影/费用。
5. 任何阶段失败均可通过开关回滚（§9.4）。

### 9.2 数据库迁移

- **crawler v13 → v14**（`news_crawler.py`）：仅 `ALTER TABLE ADD COLUMN`（`article_outbox` 7 列、`scheduler_state` 3 列）+ `CREATE INDEX IF NOT EXISTS idx_article_outbox_dead`；在现有 `BEGIN IMMEDIATE` 迁移事务内完成（`news_crawler.py:1118-1341`）；不改写 `article_outbox.payload_version` 旧值；历史 dead 行一次性回填 `dead_at`（若存在）；`user_version=14`。
  - 早退条件必须补 `article_outbox` / `scheduler_state` 新列检查（防止中途异常或手工库导致版本到位但列缺失）；索引由 `_PERFORMANCE_INDEX_SQL` 自动进入检查集合。
  - 新库走同一路径，保证新建/升级 schema 一致。
- **insight additive**：`SCHEMA_SQL` 新表 + `_TABLE_ADDED_COLUMNS` 新列 `source_seq` + `_POST_MIGRATION_SQL` 新索引；只读部署检查 `_missing_schema` 自动覆盖；不改 `user_version` 既有归一版本语义。回填状态表仅在发现已有非空 `source_seq` 行时执行（当前生产 `ingest_events=0`，无数据量风险）。
- **生产迁移前**：按计划需 SQLite backup API 备份、副本演练可开/完整性/行数，再在授权窗口执行；本 WP 不执行任何生产迁移。

### 9.3 兼容行为矩阵与注意

- 旧 crawler + 新 insight：旧 payload（v1 无 seq）走 legacy 排序，全部既有测试保持；`ingest_events.source_seq` 保持 NULL；不建状态表行。
- 新 crawler auto + 旧 insight：能力端点 404 → v1 回退；仍使用新的字节分批/413 二分/dead 观测（均客户端侧，不要求接收端支持 v2）。
- 新 crawler 强制 v2 + 旧 insight：不 claim、不标 dead，事件保持 pending，报错退出；部署方降级为 auto/v1 或先升级 insight。不得出现“发了 v2 被旧端 422 后整批 dead”。
- 新 insight 回滚到旧 insight 二进制（DB 仍是新 schema）：旧代码可读旧表（额外列/表不阻碍），`_missing_schema` 只查旧清单不报错；但旧代码不识别 v2 顺序，crawler auto 会因能力端点 404 自动降级 v1（排序退化，不再保证 seq）；建议回滚期间暂停 drain 或保持 v2 接收端运行；`ingest_article_seq_state` 数据保留不清。
- 旧 crawler 回滚到旧代码（DB 已是 v14）：旧代码忽略额外列/表，`article_outbox.payload_version` 仍为 1，旧发送路径照旧可用；v14 > 旧 SCHEMA_VERSION 13，旧 `init_db` 早退条件满足（旧列/表/索引是其子集）不会重做迁移；额外 `idx_article_outbox_dead` 不影响旧代码。
- 本契约不改现有 HTTP 响应外层 `{code,msg,data}` 或 200 成功形状（只新增字段/逐条状态）；`/health` 语义不变；新增端点鉴权与服务 API key 一致。

### 9.4 回滚开关与操作

| 开关 | 用法 | 效果/注意 |
|---|---|---|
| `OUTBOX_DRAIN_ENABLED=0` | 首选回滚 | 停止 drain；事件保留在 outbox（pending/dead 均不删）；恢复旧 `trigger_analysis` 路线；已 delivered 的事件不会被删除。 |
| `OUTBOX_EVENT_SCHEMA=v1` | 接收端版本不匹配/兼容应急 | 新 crawler 按旧 v1 格式发送；失去 seq 顺序保证（同秒 hash tie-break 回归），只应短期使用。 |
| `OUTBOX_DRAIN_READINESS_GATE=0` | 仅应急逃生口 | 恢复旧的无门禁 drain 行为；失去 fail-closed；需负责人批准与观察。 |
| `NEWS_OUTBOX_REPLAY_API_ENABLED=0` | 默认 | 关闭 API 实际 replay（dry-run 与读取仍可用）。 |
| `NEWS_MAINTENANCE_AUTOMATION_ENABLED=0` | 默认 | 保留策略不自动执行；未经批准不运行 `--apply`。 |
| 关闭/暂停 insight 新端点 | 回滚 insight 版本 | 与 §9.3 兼容说明一致；DB additive 结构无需回滚 DDL。 |

生产回滚任何一项需保存时间点、影响窗口、验证证据；不得直接覆盖活动 WAL DB，使用备份副本/授权流程。

### 9.5 生产 219 pending 的特殊注意事项

- 升级后 219 条旧 pending 仍有 seq 1–219，新版发送端可在协商 v2 后按 seq 顺序发送；接收端水位从 0 开始，首批按 seq 1..N accepted（或内容已分析则 duplicate_generation），不会因缺少 seq 进入冲突。
- 由于生产 `STAGE_QUEUE_MODE=off` 且存在 queued 旧分析 job，readiness 默认会返回 not ready（`stage_queue_mode_not_worker` + `legacy_jobs_active`）：scheduler 在 route_active=0 时会继续走旧触发路线、不 drain；这是预期 fail-closed，不应为了“让它跑起来”绕过门禁。
- 切到 outbox 前必须由 WP1 对账 219 pending 与 1186 ok/1029 analyzed 的内容覆盖、旧 job 处置、62 embedding 缺口，并明确 legacy 结果是否能被新 ingest 判为 duplicate_generation；否则可能对 219 条重复分析计费。未获批准前保持 drain 关闭。

## 10. 测试矩阵（实现阶段必须覆盖；本轮未执行任何代码改动）

> 下表中的测试文件为目标位置；`T-*` 编号用于验收追踪。所有 mock 服务只使用本地测试数据，不连接生产。

### 10.1 接收端排序/幂等/冲突（insight）

| ID | 场景 | 断言要点 | 目标文件 |
|---|---|---|---|
| T-SEQ-01 | v2 事件带 `outbox_seq` 正常接收 | `ingest_events.source_seq` 持久化=seq；`ingest_article_seq_state` 建行 max=seq；结果含 `outbox_seq`；200/counts accepted=1 | `tests/test_wp2_seq.py` |
| T-SEQ-02 | 先高 seq 后低 seq（乱序） | seq2 accepted 后 seq1 到达 → seq1 `superseded` reason `superseded_by_higher_outbox_seq`；max 保持 2；seq1 不建 stage/不改输入 | 同上 |
| T-SEQ-03 | 先低后高（顺序） | seq1 accepted，seq2 到达 accepted；旧事件 superseded、旧 queued stages 退役；水位=2 | 同上 |
| T-SEQ-04 | 同 seq 同内容重复（同 event_id 重放/不同 event_id） | 同 event_id → 既有状态、replayed+1、无新行；不同 event_id → `duplicate` reason `duplicate_seq_generation`、无新 stage、水位不变、analysis_run_id 指向既有代际 | 同上 |
| T-SEQ-05 | 同 seq 不同内容 → conflict 不覆盖 | 先 seq5 hashA accepted，再 seq5 hashB → `conflict` reason `outbox_seq_content_conflict`；`analysis_article_inputs`/`analyzed_articles` 内容、hash、stage 完全不变；`ingest_events` 有 status=conflict 行；counts.conflict=1；HTTP 200 | 同上 |
| T-SEQ-06 | conflict 后更高 seq 可继续 | seq5 conflict 后 seq6 到达 accepted；seq5 旧内容迟到仍 superseded 或 conflict 规则正确；水位=6 | 同上 |
| T-SEQ-07 | 同 event_id 不同 payload | 返回 `conflict/event_id_payload_conflict`，不覆盖既有事件行与代际；不建 stage | 同上 |
| T-SEQ-08 | **同秒 hash 反序**（A/B 同 updated_at 秒） | 构造 seq=1 旧内容 hash 字典序更大、seq=2 新内容 hash 更小；分别按 [1,2]、[2,1] 发送，最终 `accepted` 集合只有 seq2 的 hash，queued stages 只属于 seq2，两序结果一致；seq 覆盖 hash tie-break | 同上 + 更新 `tests/test_wp3_ingest.py:1073` |
| T-SEQ-09 | 批内乱序与重放（单请求多事件） | 一个请求内 [seq2,seq1,seq2 replay] 收敛到 seq2 accepted、seq1 superseded、replay 不重复；数据库 counts 与响应一致 | 同上 |
| T-SEQ-10 | **不同来源/namespace seq 隔离** | 不同 `source` 两篇文章同 seq=1 均 accepted 不互斥；不同 namespace 的水位行/状态互不可见（直接 `ingest_batch(namespace=...)` 或独立 DB）；`source` 不匹配 `article.source` → rejected/source_mismatch | 同上 |
| T-SEQ-11 | v2 缺/非法 outbox_seq | 缺失/负数/0/bool/字符串/浮点 → rejected `invalid_outbox_seq`；`outbox_seq` 与 `seq` 同时存在不等 → 同上；合法字段不被误拒 | 同上 |
| T-SEQ-12 | v1 旧客户端兼容 | 无 seq/payload_version=1 的旧 payload 仍按 updated_at+hash tie-break（现有全部测试）；已有 v2 水位时，同秒不同内容 v1 → superseded；更新时间戳更新 v1 可接收但不降低水位 | `tests/test_wp2_seq.py` + 既有 `test_wp3_ingest.py` |
| T-SEQ-13 | 滚动升级引导 | 库中已有 legacy accepted（source_seq NULL），v2 事件时间戳更旧 → `superseded_by_newer_legacy_event`；同时间同内容 → duplicate 并建水位；否则新代际建水位 | 同上 |

### 10.2 发送端字节分批、hard limit、413 二分（crawler）

| ID | 场景 | 断言要点 | 目标文件 |
|---|---|---|---|
| T-413-01 | **2×5 MiB**（batch_size=20） | 两个 5 MiB 事件同 claim → mock 收到 2 个请求，各为单事件、body 字节 <= 6 MiB 且 <= 接收端 8 MiB；均 200 → 2 delivered；无 dead | `regression/test_wp2_outbox_413.py` |
| T-413-02 | **超限大 + 小 batch** | 5 MiB A + 小 B + 小 C：A 单独请求，B/C 合批；若 A 单条被 mock 413，则仅 A dead `event_too_large`，B/C delivered；A 不连带 B/C | 同上 |
| T-413-03 | 本地 hard limit 单条 dead | 单事件编码后 > `OUTBOX_MAX_EVENT_BYTES` → 不发 HTTP、dead `event_too_large/permanent`、`payload_bytes` 记录、dead_at 非空；同 claim 小事件照常发送 delivered | 同上 |
| T-413-04 | 接收端 413 二分成功 | mock 限制 1 MiB，client 发 4×0.4 MiB（1.6 MiB）→ 413 → 2+2（0.8 MiB）200 → 全 delivered；请求数 3；无 dead；attempts 未因二分重复增加 | 同上 |
| T-413-05 | 深度二分 | 8 条事件，mock 仅接受单条 → 递归到单条共 15 次请求内全部 delivered；深度/请求数有界；lease 续租有效 | 同上 |
| T-413-06 | 单条仍 413 → 仅该条 dead | mock 对某条（如 1.5 MiB）始终 413，其余小事件可接受 → 只有该条 dead `event_too_large`；其他 delivered；summary 计数正确 | 同上 |
| T-413-07 | 413 子批中混合 5xx/超时 | 二分子批之一 500 → 该子批 pending 退避 `http_500`，兄弟子批 delivered；无重复发送成功项 | 同上 |
| T-413-08 | 真实 UTF-8/转义字节度量 | 中文/emoji/引号/换行/反斜杠内容；按 `_encode_batch` 字节数核对实际 mock 收到的 Content-Length/len(body) 与边界；字符数小但字节超限会正确拆批/判 dead | 同上 |
| T-413-09 | 空/全被过滤 batch | 全部 claimed 行在本地资格检查中 superseded/dead → 不发 HTTP，summary 正确 | 同上 |
| T-413-10 | 接收端 413 响应契约 | insight 测试：`MAX_BODY_BYTES`/monkeypatch 低阈值 + Content-Length 快拒 + chunked 流式超限 → HTTP 413、统一信封 code=41301；恰好等于上限不 413；非法 JSON 422（更新/复用 `tests/test_wp3_ingest.py:319-348`、`tests/test_wp10_security.py:534-575`） | `tests/test_wp2_seq.py`/安全测试 |

### 10.3 dead 可观察、replay 与 4xx 分类（crawler）

| ID | 场景 | 断言要点 | 目标文件 |
|---|---|---|---|
| T-DEAD-01 | dead 字段写入与查询 | 各类 dead（本地超限、401、rejected permanent、retryable 达 max_attempts、conflict）均写 `dead_at/last_error_kind/last_http_status/payload_bytes`；`GET /v1/outbox/dead` / `summary` 字段完整、已脱敏、不含标题/正文/URL | `regression/test_wp2_dead_replay.py` |
| T-DEAD-02 | dry-run replay 不写库不发网 | `drain-outbox --replay-dead --dry-run --event-id <id>` 返回 plan（snapshot_matches/action/reason），DB 行不变、HTTP 请求数 0 | 同上 |
| T-DEAD-03 | **按 event ID replay 最小范围** | 3 条 dead + 1 pending + 1 delivered；`--replay-dead --event-id D1` 仅 D1 被 requeue/drain；其余不变；`replay_count+1`、`last_replay_at` 记录；`attempts` 重置 0；不带 `--event-id` 且无 `--all-dead` 退出码 2 且无变更 | 同上 |
| T-DEAD-04 | replay 幂等不重复业务效果 | 用本地 mock/真实隔离 insight：事件曾被接受但客户端置 dead（模拟超时），replay 后 mock 返回 duplicate/accepted 既有结果 → delivered；断言 `analysis_article_inputs`/`analysis_stage_runs`/`analysis_runs`/`llm_attempts` 行数、计费不变；重复 replay 不重复处理 | 同上 + insight 集成 |
| T-DEAD-05 | replay 快照已变化 | dead 后文章内容更新 → dry-run 与执行均 `skipped_snapshot_changed`，行保持 dead、seq/event_id/content_hash 不变；不会原地复用 seq | 同上 |
| T-DEAD-06 | replay conflict/超限仍失败 | conflict dead replay 仍 conflict 并保持 dead（提示需新 seq）；event_too_large 未调高限制 replay 仍 dead；调高后 replay 成功 | 同上 |
| T-DEAD-07 | 并发 replay CAS | 两线程/两进程同时 replay 同一 dead 行 → 仅一个 requeue，另一个 not_dead/already_pending；无重复 drain 双发（配合 lock） | 同上 |
| T-DEAD-08 | 4xx 分类全表 | 400 permanent dead；401/403/404/405/415/423 fixable dead（立即 dead 不再重试到 max_attempts，更新 `test_retry_after_cap_and_permanent_http_statuses` 401 期望）；408/425 retry；429 带 Retry-After retry；500 retry 至 max_attempts 后 dead `retryable_exhausted`；409 逐条/不可解析 fixable；422 版本类 fixable、字段类 permanent；逐条 conflict → dead `seq_content_conflict` | 同上 |
| T-DEAD-09 | stale snapshot 发送端不可变 | 首次 claim（attempts=1）快照变化可原地刷新（现有测试适配）；尝试过（attempts>1 或 replay_count>0）后快照变化必须把旧行 superseded 并插入新 seq 行，绝不出现同 seq 不同 hash 被发送 | 同上 + 更新 `regression/test_wp3_outbox.py:492-551` |
| T-DEAD-10 | 版本协商与旧接收端兼容 | mock 无 capabilities（404）→ auto 走 v1（payload_version=1、无 outbox_seq）正常投递；capabilities 返回 [1,2] → 发 v2 带 outbox_seq；forced v2 + 旧 mock → 不 claim/dead、事件 pending、summary errors；auto 遇 capabilities 401/500 不 claim；auto 遇 422 逐条 unsupported_payload_version → 降级 v1 重试成功一次 | 同上 |
| T-DEAD-11 | replay API 安全/门控 | 未鉴权 401；`NEWS_OUTBOX_REPLAY_API_ENABLED=0` 时 POST dry_run 可用但实际 mutate 拒绝；开启后仅 dead 行 requeue；summary/dead 不泄露正文 | `regression/test_wp2_api.py` |

### 10.4 readiness 与 scheduler 门禁

| ID | 场景 | 断言要点 | 目标文件 |
|---|---|---|---|
| T-RDY-01 | capabilities/readiness 鉴权 | 无服务 key/错误 key → 401/403；服务 key → 200/503；响应不含密钥/URL/正文；envelope 正确 | `tests/test_wp2_readiness.py` |
| T-RDY-02 | **worker 未启动** | `STAGE_QUEUE_MODE=worker` 但心跳表无行 → ready=false 503，reason `worker_heartbeat_missing` | 同上 |
| T-RDY-03 | **worker 启动失败/退出/崩溃** | worker 启动即失败无心跳行 → missing；worker 优雅退出写 stopped_at → `worker_stopped`；心跳超过 `STAGE_WORKER_STALE_SECONDS` → `worker_heartbeat_stale` | 同上 |
| T-RDY-04 | **worker 健康空闲** | 心跳新鲜、queue 为空、无待投影 → ready=true 200；`STAGE_QUEUE_MODE=off/enqueue_only` → `stage_queue_mode_not_worker` 即使心跳存在 | 同上 |
| T-RDY-05 | **worker 消费成功** | 构造 queued/retryable stages，worker/受控测试完成 stage → 队列清空、投影推进；窗口内 consumed>0；readiness 200 | 同上 |
| T-RDY-06 | 队列积压/停摆 | oldest queued 年龄超过阈值 → `queue_oldest_too_old`；有积压但窗口内无完成且无活跃 running → `queue_no_consumption` | 同上 |
| T-RDY-07 | 投影停滞 | 必需 stages 已 succeeded 但 `analyzed_articles` 未更新超过阈值 → `projection_stalled`；投影更新后恢复 ready | 同上 |
| T-RDY-08 | failed stage / legacy job 阈值 | 窗口内 failed stage 数 > `READINESS_MAX_FAILED_STAGES` → `failed_stages_threshold`；存在 queued/running `analysis_jobs`（默认阈值 0）→ `legacy_jobs_active` | 同上 |
| T-RDY-09 | DB 不可用/异常 | 模拟 DB 读失败 → 503 ready=false reason `db_unavailable`（不 500 崩）；合法空库/无数据不误报 | 同上 |
| T-RDY-10 | **scheduler 仅在 readiness 真时切换** | `execute_once`：门禁 503/超时/404/401（route_active=0）→ 不 drain（无 ingest POST、无 claim）、仍调用 legacy trigger 一次（若配置允许）；readiness 200 ready → drain 执行且不调用 legacy trigger（即使 `OUTBOX_LEGACY_TRIGGER=true` 也抑制并记录 `dual_trigger_blocked`）；route_active 置 1 | `regression/test_wp2_scheduler_gate.py` |
| T-RDY-11 | 切换后门禁失败 fail-closed | route_active=1 时 readiness 变 false/超时 → 不 drain 且不调用 legacy trigger（无双路/重复分析）；事件保持 pending；门禁状态写入 scheduler_state/summary | 同上 |
| T-RDY-12 | 门禁关闭逃生口 | `OUTBOX_DRAIN_READINESS_GATE=0` → 恢复旧无门禁行为（drain 执行；legacy 仅显式开启时调用）；summary/日志标记 gate_disabled | 同上 |
| T-RDY-13 | 周期 drain 门禁 | `run_forever` 模拟周期到期：ready=false 不 drain；ready=true 才 drain；空闲循环不触发 legacy trigger | 同上 |
| T-RDY-14 | 本地阈值门禁 | pending_count 超限 / oldest pending 年龄超限 / 窗口内 recent dead 超过阈值 → 即使 insight ready=true，scheduler 仍 not ready 并保持 fail-closed | 同上 |

### 10.5 端到端与保留策略验证

| ID | 场景 | 断言要点 | 目标位置 |
|---|---|---|---|
| T-E2E-01 | 隔离全链路：save→outbox→drain→ingest→worker→projection→API/搜索 | 两篇同秒更新文章按 seq 顺序投递，最终只分析最新代际；API/search 可见；无重复 stage/LLM 调用；readiness 全链路前后变化符合预期 | 隔离集成测试（news + insight 临时 DB + mock/受控 LLM） |
| T-E2E-02 | 413→修复→replay 全链路 | 模拟接收端上限低使单条 dead；调高上限后按 event_id replay 成功；业务 side effect 仅一次 | 隔离集成 |
| T-E2E-03 | 回滚演练 | 关闭 drain 恢复旧触发，pending/dead 保留；切回 v1/auto 旧接收端行为；DB v14 被旧二进制打开不报错 | 隔离副本测试 |
| T-RET-01 | 保留策略（提案验证，不执行生产） | dry-run 不变更；归档 sha256/行数校验后才删除；崩溃在归档后删除前可续跑；pending/inflight 永不删除；latest run 不被删；trash 清理路径越界/符号链接拒绝；磁盘阈值触发行为符合提案 | 后续实现测试（不在 WP2 代码范围） |

## 11. 验收测试清单（实现完成后逐项勾选并附证据）

> 本轮 WP2 只交付设计文档，以下为后续实现/验收的 gate checklist，当前全部未执行（未改代码，未跑实现测试）。

- [ ] 文档契约冻结：本文档经 lead/负责人确认；OpenAPI/fixture 更新计划明确（§8）。
- [ ] 接收端 v1/v2 兼容：T-SEQ-01…13 全绿；既有 insight 测试全量通过；v1 旧客户端行为无变化。
- [ ] 同秒 hash 反序：T-SEQ-08 证明以 seq 为准且两种到达顺序结果一致。
- [ ] 乱序/重放/同 seq 重复：T-SEQ-02…07、09 证明 duplicate/superseded/conflict 语义与不覆盖。
- [ ] namespace/source 隔离：T-SEQ-10 通过。
- [ ] 字节分批与 hard limit：T-413-01、02、03、08、09 通过（含 2×5 MiB、大+小、本地超限单条 dead）。
- [ ] 413 二分：T-413-04、05、06、07、10 通过；单条仍 413 仅该条 dead；接收端 413 信封正确。
- [ ] 4xx 分类与 dead 字段：T-DEAD-01、08 通过；dead 可观察字段/脱敏满足。
- [ ] replay：T-DEAD-02…07 通过（dry-run 不变更、按 event ID、幂等无重复业务效果、snapshot 变化拒绝、CAS/lock）。
- [ ] 版本协商：T-DEAD-10 通过（auto/v1/v2 与旧接收端/能力异常处理）。
- [ ] readiness：T-RDY-01…09 通过（worker 未启动/启动失败/消费成功、队列/投影/failed/legacy 阈值、DB 异常）。
- [ ] scheduler 门禁：T-RDY-10…14 通过（仅 readiness 真时切换；切换前保持旧路线；切换后 fail-closed 不双路；gate=0 逃生口）。
- [ ] 隔离 E2E：T-E2E-01、02 通过（真实隔离 DB，无生产请求、无真实付费 LLM）。
- [ ] 迁移与回滚：crawler v13→v14、insight additive、旧二进制兼容、回滚开关按 §9 在隔离副本验证；T-E2E-03 通过。
- [ ] 配置/文档同步：新增配置键进入 compose/entrypoint 白名单与 README/AGENTS；敏感信息未泄露。
- [ ] 保留策略：仅提案评审；未经负责人批准不实现/不执行 `--apply`；T-RET-01 为后续实现门槛。
- [ ] 定向命令（实现者执行并保存原始日志）：news 全部 regression unittest + smoke + api_smoke + ruff + mypy；insight pytest + ruff + mypy + yaml lint；新增 WP2 测试均通过；报告真实结果而非仅摘要。

## 12. 残余风险、待决策与边界

1. **混合 v1/v2 生产者**：滚动升级期间若旧 crawler 和新 crawler 同时写同一 namespace/文章，v1 与 v2 顺序不可比；契约采用确定性保护（v1 不得在相同/更旧时间覆盖 v2 水位），但极端交错仍可能让 legacy 新时间戳代际与 seq 水位并存。决策：切换窗口尽量不让旧生产者继续写；readiness 要求新客户端 v2 且部署负责人确认单一生产者。
2. **多 outbox 库共享 namespace**：seq 是单库自增，两个独立 crawler 库同 namespace 可能 seq 碰撞误判 conflict。约束：一个 namespace 一个 outbox 库；配置文档/部署门禁需确认。若要支持多生产者，需要未来引入 producer/stream id 纳入排序键（additive schema 变更，不在本 WP）。
3. **发送端不可变规则的行为变更**：现有 `test_stale_snapshot_refresh_and_latest_event_wins`（`regression/test_wp3_outbox.py:492-551`）断言首次请求内原地刷新；新规则仅允许未发送过（attempts=1 且 replay_count=0）原地刷新，发送过则新 seq 新行，需更新测试并验证不会造成事件积压/重复投递。崩溃在 claim 与发送间的窗口会让 attempts 提前 +1，最坏多生成一个 seq 行（旧行 superseded），安全但增加行数。
4. **413 请求放大与超时/租约**：最大 2n-1 请求、每请求 timeout 与 lease 续租需要实现正确；若代理/防火墙对合法但大的请求恒返 413，会被二分到单条后标 `event_too_large`（误导排查）；summary/log 保留状态码+字节上下文；必要时人工调高双端限制并 replay。
5. **单事件 >6 MiB 的文章**：默认 hard limit 6 MiB 会使超大正文事件 dead，需观察 payload 分布并由负责人决定是否调高（同时受接收端 8 MiB 整体限制与内存/性能影响）；可先以统计/只读预检评估。
6. **readiness 依赖 WP3 心跳/投影实现**：当前代码没有 worker 心跳表与显式投影进度；WP2 契约要求这些字段，但实现需 WP3 配合。未实现前 readiness 必须 not ready，意味着生产启用 drain 前必须完成 WP3 且 `STAGE_QUEUE_MODE=worker`；否则门禁会一直保持旧路线，这是有意 fail-closed。
7. **切换期重复分析/费用**：生产已有 219 pending、1029 analyzed、queued/circuit_open job；切换时 legacy 已分析内容与 outbox 代际的 `analysis_state=legacy` 可能被新 ingest 视为待分析而重新调用 LLM。必须由 WP1 对账/恢复协议与负责人批准切换策略（含可接受的重算范围/预算），本 WP 不授权任何生产启用或 resume。
8. **conflict 事件表增长与运维**：conflict 写入 ingest_events（不推进水位），恶意/故障客户端可能反复制造 conflict 行；outbox 侧 conflict 会 dead 不再自动发；保留策略与告警需覆盖 conflict/dead 行数（dead 阈值 + readiness 检查）。
9. **保留策略的删除不可逆/敏感数据**：archive_trash 含原文快照，归档文件/日志不得外泄；任何 `--apply`、自动调度、磁盘阈值紧急清理都需负责人书面批准并备份；本 WP 仅提案。`maintenance_runs`/manifest 需避免记录敏感字段。
10. **回滚后排序退化**：新 crawler 被迫切回 v1 或旧 insight 回滚时，同秒 hash 反序问题会回归；只应作为短期应急，应监控并尽快恢复 v2 接收端。
11. **API replay 安全**：新增 POST replay 可能被滥用触发重发；默认关闭实际 mutation、复用服务鉴权/管理员权限、限制 batch 大小（如最多 100 个 event_id，与批量上限一致）与并发（outbox lock）；需在实现安全测试中覆盖。
12. **配置键/默认值需负责人确认**：`OUTBOX_MAX_*`、`READINESS_*`、保留窗口与磁盘阈值均为提案默认值，生产是否采用/调整需负责人拍板；文档中“待实现”状态不得被误读为已生效。
13. **测试基线变化**：本设计明确改变两处现有测试预期：401 从 pending 重试改为 fixable dead（`regression/test_wp3_outbox.py:356-391`）；已发送事件快照变化从同 seq 原地刷新改为新 seq（`:492-523` 首次行为可保留、需要补充已发送场景）。实现 PR 必须在 review 中说明并更新，不得静默删除断言。

## 13. 附录：配置与错误码速查

### 13.1 新增配置键汇总（实现前均未生效）

- Crawler outbox/协商/门禁：`OUTBOX_MAX_BATCH_BYTES=6291456`、`OUTBOX_MAX_EVENT_BYTES=6291456`、`OUTBOX_EVENT_SCHEMA=auto`、`OUTBOX_CAPABILITIES_PATH=/v1/ingest/capabilities`、`OUTBOX_SCHEMA_NEGOTIATION_TTL_SECONDS=300`、`OUTBOX_DRAIN_READINESS_GATE=1`、`OUTBOX_READINESS_PATH=/v1/ingest/readiness`、`OUTBOX_READINESS_TIMEOUT_SECONDS=5`、`OUTBOX_READINESS_REQUIRE_SCHEMA_V2=1`、`OUTBOX_READINESS_MAX_PENDING_AGE_SECONDS=1800`、`OUTBOX_READINESS_MAX_PENDING_COUNT=1000`、`OUTBOX_READINESS_DEAD_WINDOW_SECONDS=3600`、`OUTBOX_READINESS_MAX_RECENT_DEAD=0`、`NEWS_OUTBOX_REPLAY_API_ENABLED=0`。
- Insight readiness：`INSIGHT_MAX_BODY_BYTES=8388608`、`STAGE_WORKER_STALE_SECONDS=60`、`READINESS_QUEUE_MAX_OLDEST_SECONDS=300`、`READINESS_QUEUE_STALL_SECONDS=120`、`READINESS_PROJECTION_STALL_SECONDS=180`、`READINESS_FAILED_STAGES_WINDOW_SECONDS=300`、`READINESS_MAX_FAILED_STAGES=10`、`READINESS_MAX_ACTIVE_LEGACY_JOBS=0`。
- 保留提案（未批准不实现）：§7.3 全部键。

### 13.2 状态/原因码速查

- 逐条 status：`accepted`、`duplicate`、`superseded`、`conflict`（新）、`rejected`（既有；失败校验不落表）。
- 新增 reason：`invalid_outbox_seq`、`outbox_seq_content_conflict`、`event_id_payload_conflict`、`duplicate_seq_generation`、`superseded_by_higher_outbox_seq`、`superseded_by_newer_legacy_event`、`superseded_by_outbox_seq`。
- outbox error_code 新增：`event_too_large`、`seq_content_conflict`、`event_id_payload_conflict`、`http_401`/`http_403`/`http_404`/`http_405`/`http_415`/`http_423`（fixable dead 保留码）、`http_408`/`http_425`（retry）、`http_422`（不可解析时 fixable）、`http_409_missing_result`（既有）、`superseded_by_snapshot_change`、replay 相关 `skipped_snapshot_changed`/`skipped_article_not_ok`/`not_found`/`not_dead`/`already_pending`。
- 错误信封：HTTP 200 逐条结果见 §3.3；422 版本不支持见 §3.3；413 见 §3.3（`code=41301`）；readiness 503 见 §6.2（`code=50301`，data 保留）；其他 4xx/5xx 保持现有统一 `{code,msg,data}` / `{"error":{...}}` 兼容。

（本文档为 WP2 设计交付；未修改任何业务代码/测试/生产/Git，未执行生产动作。待负责人批准契约后才进入实现与测试。）