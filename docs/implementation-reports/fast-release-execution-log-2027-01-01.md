# 全系统提速与 LLM 降本版本执行记录（2027-01-01）

- **Run ID**：`fr-20270101-1200`
- **执行 lead**：root agent `lead`
- **计划**：[2027-01-01-system-wide-fast-release-optimization.md](../superpowers/plans/2027-01-01-system-wide-fast-release-optimization.md)
- **隔离 worktree 根**：`E:\news\.agents\worktrees\fast-release-2027-01-01\`（四仓分支均为 `fast-release/2027-01-01`）
- **原工作区保护**：`E:\news`、`E:\news-insight`、`E:\insight-web`、`E:\androidapp` 的既有 dirty/untracked 未清理/未 reset；原始快照见 `fast-release-baseline-evidence/repo-snapshot.md`。
- **生产边界**：未执行生产写入、迁移、重启、resume、drain、真实付费 LLM、部署或发布；仅做只读容器/DB 快照（见 evidence/production-readonly-snapshot.md）。
- **人工边界**：规范 PDF 原文本机不可得；无人工双人盲标/仲裁 gold、无真实 LLM 账单授权、无物理 Android 设备；相关指标保持 BLOCKED/NOT_MEASURED，不伪造。

## 提交记录

| 仓库 | 提交 | 内容 |
| --- | --- | --- |
| news | `cc65d94` | WP0 基线/合同冻结文档与快照 |
| news | `6a8406d` | WP8 基线证据与 news SBOM constraints LF 哈希修复 |
| news | `ee7fedb` | WP1 outbox 顺序/reconciliation/总预算/busy 重试/基准（PASS after 2 reviews） |
| news | `901ab0e` | WP8 加固：归档 nosniff、配置备份 0600 与测试 |
| news | pending docs | WP0/WP8/WP9 收尾文档（本提交） |
| news-insight | `735002b` | WP0 .gitattributes/SBOM model manifest LF 哈希/文档修正 |
| news-insight | `981f22b` | WP2–WP4 durable jobs/cancel/reconcile、legacy stage cache/成本治理/严格 Retry-After/kill switch、搜索 candidate/rerank 解耦/超时回退/基准 |
| insight-web | `4910957` | WP0 合同 fixture 与权威同步 + LF 固化 |
| insight-web | `39b89fc` | WP5 Web 状态/取消/幂等/脱敏/trace/Retry-After/性能测试 hardening |
| androidapp | `efc2350` | WP0 合同 fixture LF 固化 |
| androidapp | `827ce6c` | WP6 Android UiState/错误安全文案/stale 防护/generation/SavedState/触控与焦点 |

## 工作包与独立审查状态

| 工作包 | 实现 | 独立审查 | 备注 |
| --- | --- | --- | --- |
| WP0 基线/合同 | 完成 | n/a | 基线报告/合同快照/四仓证据；PDF 原文不可得 = BLOCKED |
| WP1 news | DONE | **PASS**（两轮；H1/H2/M1–M4 修复验证） | 全量 731 tests OK；bench 3 runs；compose 默认 legacy |
| WP2 insight | DONE | **PASS**（三轮；4 P1+2 残余+锁/原子归属修复验证） | 全量 1180 passed；cancel/resume/reconcile/时间格式 |
| WP3 insight | DONE | **PASS**（两轮；下游缓存键绑定/降级守卫/P2/P3 验证） | 全量 1176 passed（随后含 WP2 新测试 1180） |
| WP4 insight | DONE | **PASS**（两轮；candidate_k 护栏/50k 3 轮/RSS 分离验证） | 50k mock 未达 300ms 如实记录；5k mock 达标限定口径 |
| WP5 web | DONE | **PASS（代码）**，发布验收 BLOCKED（真实后端 E2E 未执行） | Vitest 651、Playwright 115 全过；Vitals 实测但 CLS 偏高/缺 zoom |
| WP6 android | DONE | **PASS（代码/JVM）**，设备/性能/无障碍 BLOCKED | 44 suites/246 tests，lint 0 error/384 warning；Jobs 提交仅 VM 未接 UI |
| WP7 E2E | DONE（合入后复跑） | H 基线 + lead 复跑 | 最终 post-merge-final2-20270101：27 total / 23 passed / 0 failed / 4 blocked / exit 0；blocked E13b/E17b/E19/E21；见 fast-release-wp7/results.json |
| WP8 安全/依赖/迁移 | 基线 + 可闭环加固完成 | H 只读复扫 + lead 修复 | SBOM LF 哈希、nosniff、备份 0600、隔离备份恢复演练 ok；CVE/许可证/资源/retention/账号导出删除残余 |
| WP9 RC/回滚/交付 | 完成源码级交付 | lead | 最终门禁全绿、manifest、rollback dry-run、备份演练、最终报告；RC_READY 未授予（条件未全满足），SPEC_ACCEPTED 未授予，PRODUCTION_DEPLOYED 否 |

## 独立审查修复摘要

- WP1: H1 总预算截断不再消耗 attempt/误判 dead；H2 compose 默认 OUTBOX_EVENT_SCHEMA 空、OUTBOX_SEQ_V2=0、readiness v2 默认关；M1 truncated 统计、M2 entrypoint --db、M3 bench 可移植、M4 mode=ro+query_only（警告 shm 可能更新）。
- WP2: 空 stage job 终态；删除 id>before 兜底、ingest 直接写目标 run 原子归属；cancelled 投影/progress/prune/时间格式；`_run` 统一释放 ANALYZE_LOCK；sync_linked_job 仅匹配 analysis_run_id；stage off 恢复守卫。
- WP3: 下游缓存键绑定真实上游依赖并升 cache v3；上游降级跳过下游 store；严格 Retry-After、单 stage kill switch、llm_attempts provider/operation、成本口径/别名修复。
- WP4: resolve_top_k 护栏（candidate_k 不放大 rerank）；50k 3 轮/5k 3 轮；RSS 分进程/流式；并发 _RerankFlight、start 失败恢复、empty_query reason。
- WP5: Admin 幂等重放不再成功假象、刷新失败不误报未生效、初始密码创建不误报临时密码缺失；脱敏正则/Login 安全文案、traceId 可复制展示、AppNav Retry-After 不提前、409 弹窗内提示。
- WP6: Admin stale 刷新入口 + 写拦截；AdminActivity 错误走 UiCopy；Category 401/403 文案动作一致；弱断言加强。

## 已知残余/阻塞

- PDF 原文不可得；人工 gold、真实付费 LLM 账单/成本对账、真实本地模型权重许可与目标硬件验证均未完成；不得宣称质量达标或真实降本 ≥50%。
- Web 真实隔离后端 P0 E2E NOT_EXECUTED；Web Vitals CLS 0.24/0.52 偏高、缺 125–150% zoom/基线。
- Android 真机/AVD/TalkBack/对比度/键盘/Macrobenchmark/Perfetto 未测；Jobs 提交 UI 未接。
- WP4 50k mock 端到端未达 300ms；真实模型/HTTP 未测；2.0s rerank 超时需在目标硬件验证 p95；超时 worker 不可强杀。
- WP8 残余 CVE（Web echarts MEDIUM、insight pillow MEDIUM）、web/android 缺 LICENSE/SBOM、compose 无资源上限、insight 自动硬删除与计划审批门冲突、账号导出/删除缺失、news 管理 CRUD 无幂等键/审计。
- 生产 v3 仍 1.2.0 / news schema v13 / insight user_version 2 / outbox pending 493 / job circuit_open；本次未获发布授权，结论至多 RC_READY，不是 PRODUCTION_DEPLOYED/SPEC_ACCEPTED。

## 证据索引

- `E:\news\.local\fast-release-2027-01-01\wp0\`：四仓基线日志与报告、合同生成脚本/日志/快照。
- `wp1\`–`wp6\`：实现报告、审查报告/复审 addenda、测试日志、基准原始 JSON。
- `wp7\`：`run_e2e.py`、`e2e-report.md`、`results.json`、`runs\baseline-20270101` 与 `runs\post-merge-20270101`。
- `wp8\security-baseline.md`；`wp9\`：最终 gates 日志、`backup-restore-drill.json`、`rollback-dry-run.json`、版本 manifest。
- 纳入 git 的文档：`docs/implementation-reports/fast-release-baseline-2027-01-01.md`、`fast-release-contract-freeze-2027-01-01.md`、`fast-release-baseline-evidence/`、`fast-release-contracts/`、`fast-release-wp8-security-addendum-2027-01-01.md`、本记录与 WP9 最终报告。