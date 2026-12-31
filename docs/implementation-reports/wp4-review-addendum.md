# WP4 修复复核与故障再验证（Addendum）

- 复核时间：2026-12-31（Asia/Shanghai）
- Timeline：tree=`tree-beec32e3d5753222`，任务=`wp4`，共享任务=`task-37`
- 被审仓库：`E:/news-insight`（只读复核；未修改代码/配置/生产/提交；仅写本报告）
- 依据：原审查 `E:/news/docs/implementation-reports/wp4-review.md`；修复报告 `E:/news-insight/docs/implementation-reports/wp4-fix-report.md`；实现报告与测试 `tests/test_wp4_stage_queue.py`
- 隔离：临时脚本/临时 SQLite 均在 `%TEMP%`（`wp4_rereview_check.py`、`run_pytest_clean.py`）；未调用真实 LLM/真实站点/生产，未回显密钥/正文/prompt
- 本文件为唯一写入文件：`E:/news/docs/implementation-reports/wp4-review-addendum.md`

## 1. 结论

**PASS。** 原审查的 2 个 Must-fix（M1 批量 claim 等待行租约/心跳/停机；M2 superseded/孤儿/stale legacy job 的 run 账本收敛）与 4 项 Should（`db_busy` 不耗额度 + `STAGE_CLAIM_MAX_BUSY_RETRIES`、7 阶段 stage telemetry、jobs 批量查询）均经独立脚本 + 代码核对 + 全量门禁确认修复，无剩余 Must-fix。

全量门禁（真正清空 Python 进程内所有大小写 proxy 变量）：**689 passed**；WP4 独立测试 **42 passed**；ruff/mypy/yaml lint 全部 exit 0。报告门禁计数与实测一致。

## 2. 门禁命令与真实结果

使用 `E:/news-insight/.venv/Scripts/python.exe`；pytest 通过 `%TEMP%/run_pytest_clean.py` 在 Python 进程内移除所有含 `proxy` 的环境键并断言清空后运行。

| 命令 | 真实结果 |
| --- | --- |
| `python -X utf8 %TEMP%/run_pytest_clean.py -q` | **689 passed in 132.63s (0:02:12)**，exit 0 |
| `python -X utf8 %TEMP%/run_pytest_clean.py tests/test_wp4_stage_queue.py -q` | **42 passed in 19.55s**，exit 0 |
| `python -m ruff check app tests tools` | **All checks passed!**，exit 0 |
| `python -m mypy` | **Success: no issues found in 49 source files**，exit 0 |
| `python tools/yaml_lint.py` | **all 2 YAML files parsed**，exit 0 |
| 配置同步核对 `STAGE_CLAIM_MAX_BUSY_RETRIES` | `docker-compose.yml:68`、`.env.example:89` 均存在（默认 10） |

修复报告诉称 42 passed / 689 passed（647 + 42）与实测数量一致；耗时差异（19.55s vs 18.87s、132.63s vs 118.55s）属环境波动。

## 3. M1 独立复现（批量 claim / 心跳 / 停机 / 无重复执行）

### M1-a 整批等待行纳入 active 并心跳续租
- 独立脚本 `%TEMP%/wp4_rereview_check.py`：`stage_claim_batch=4, lease=10s, heartbeat=3s, jitter=0`，阻塞首行，固定时钟。
- 实测输出：`active=0`（已全部完成并注销），运行中 3 行 `['classify','embedding','normalize']`；`hb_renewed=3` 且 3 行 `lease_until` 均大于初始值；`reaper: (0, 0)`；其他 worker 再 claim `0` 行；7 阶段执行次数各 **1**（`classify=1, embedding=1, normalize=1, relevance=1, tags=1, extract=1, value=1`）；`runtime_calls=1`；7 阶段全 succeeded。
- 结论：等待行被心跳覆盖、lease 不再被错误回收、无重复 provider/embedding 调用。

### M1-b 失租等待行旧 worker 不执行
- 阻塞首行（本次首行为 `embedding`），同批等待行 `['classify','normalize']`；时钟 +11s 不续租后 reaper `requeued=3`；worker-b 完成后续执行；释放旧 worker。
- 实测输出：`calls_a=['embedding']`、`waiting_calls_a=[]`；worker-b 对等待阶段各执行 1 次（`waiting_calls_b={'classify':1,'normalize':1}`），7 阶段均 succeeded 且文章 `analysis_state=complete`。
- 说明：首行已在旧 worker 阻塞执行中，lease 过期后被新 worker 重跑属租约过期在途请求的不可中断重放；**等待行在旧 worker 侧 0 次执行**，满足修复目标，未产生等待阶段重复调用。

### M1-c stop(grace 小) 释放全部已 claim 未完成行
- `pool.start()` 阻塞首行，等 `_active` 为 3 后 `stop(grace_seconds=0.05)`。
- 实测输出：`active=3, released=3`；3 行全部 `('retryable','shutdown_released')`；`retry_count/budget_deferrals/provider_attempts` 全为 0；`lease_owner/lease_until` 全清空；`next_attempt_at` 全写入；`result_rows=0`。释放后旧 worker 解除阻塞仅执行首行（`calls=['embedding']`），其余等待行未执行；未 claim 的依赖阶段保持 queued；无结果行。
- 结论：等待行全部纳入停机释放，不计 retry 额度，晚到结果被 fencing 丢弃。

## 4. M2 独立复现（run 账本收敛 / reaper / JobManager 同步 / 投影守卫）

- **M2-a superseded 旧 run 收敛**：ingest e1（旧标题）→ run1；ingest e2（新标题）→ run2。实测 `run1` 立即 `('cancelled','superseded', finished_at=True)`，7 个旧阶段全部 `('skipped','superseded')`，`run2=queued`。手动把 run1 改回 `queued`/清 finished 后调用 `reap_expired`：run1 恢复 `cancelled/superseded` 且写 `finished_at='2026-12-31T00:00:00.000Z'`。worker 跑完 run2：run2=`succeeded`、`run1_final=cancelled`、文章投影 `complete` 且标题为新标题、`worker_status.active_runs=0`。
- **M2-b 零阶段孤儿 run / live job 保护**：无 job 的零阶段 queued run 经 reaper 收敛为 `('aborted','abandoned', finished_at=True)`；关联 **queued 活 legacy job** 的零阶段 run 被保留为 `queued`（不误杀）。
- **M2-c stale legacy job 同步**：创建 legacy job + 零阶段 run，调用真实 `JobManager.start()`：job=`failed`，关联 run=`('failed','legacy_job_failed', finished_at=True)`。
- **M2-d 投影守卫**：将当前 generation 全部阶段置 `skipped/superseded` 后调用 `project_generation`：返回 `{projected: False, reason: 'stage_incomplete', incomplete: {normalize/classify/relevance/tags/extract/value: 'skipped'}}`，`analyzed_articles` 行数为 0。

## 5. Should 项独立复核

| 项 | 独立实测（`wp4_rereview_check.py`） | 结论 |
| --- | --- | --- |
| `db_busy` 不耗额度 | `max_attempts=1`、传入 `provider_attempts=2` 调用 `fail_stage(error_category='db_busy')`：`status=retryable, retry_count=0, provider_attempts=0, budget_deferrals=0, next_attempt_at` 已设置；`_classify_unexpected(OperationalError('database is locked'))` 映射 `db_busy` | 通过 |
| `STAGE_CLAIM_MAX_BUSY_RETRIES` | 环境默认 `10`；`999` 越界告警回退 `10`；`5` 生效 `5`；monkeypatch 捕获 `_claim_batch` 传入 `busy_retries=5` 且 `sleep_fn` 非空；compose/.env.example 已含 | 通过 |
| 7 阶段 stage telemetry | classify 返回 other 运行完整流程：`llm_stage_events` 阶段集合 `['classify','embedding','extract','normalize','relevance','tags','value']`；`normalize=('deterministic','success')`、`embedding=('local','success')`、`tags=('none','other_rule_fallback')`；`runtime_calls=1` | 通过 |
| jobs 批量查询无 N+1 | 6 个关联 run 的 job 调 `db.list_analysis_jobs`：trace 中 SELECT 共 **3** 条（jobs 1 + `analysis_runs` 1 + `analysis_stage_runs` 1）；6 个 job `progress.total` 均为 7、`run_uid` 均存在 | 通过 |

代码核对：`app/stage_worker.py:313-356` `_register_claimed`/`_lease_still_owned`、`:532-597` `run_once` 整批注册与临时心跳、`:634-658` stop 全量释放；`app/stage_queue.py:202-297` 批量聚合、`:300-385` superseded 分流、`:815-820` db_busy 分支、`:1002-1066` 孤儿 run 收敛；`app/ingest.py:800-857,1426-1435,1565-1572` retired run 刷新；`app/db.py:1255-1355` `_enrich_jobs` 批量 IN 查询、`:1445-1455` stale job 同步 run；`app/stage_executors.py:324-341,457-479,632-676` stage_scope 覆盖；`app/settings.py:269-271` 新配置。

## 6. 报告与测试真实性核对

- 修复报告 §5 门禁数字（42 / 689 / ruff / mypy 49 files / yaml 2）与实测一致；新增 10 项测试函数均含实质断言（非空壳），独立脚本用不同构造方式重现了同样结论。
- 实现报告已增加修复指针并更新最终门禁说明；README/AGENTS 已同步新配置与租约/run 收敛语义。
- 修复报告 §6 如实披露的未完成项仍存在且未伪装完成：旧 `/v1/jobs` 批次仍走 legacy（progress=null、不阶段续跑）、新表/`analysis_article_inputs` 未纳入 prune、真实 provider/fastembed/生产规模故障未实测、多机时钟假设、embedding 独立失败语义、旧 job degraded 语义。

## 7. 残余风险 / 非阻断观察

1. **旧 `/v1/jobs` 未阶段化、新表与输入快照未 prune**：与任务边界/修复报告 §6 一致，仍为发布前需负责人确认的范围边界；`analysis_article_inputs` 含正文快照，需业务批准保留策略并处理复用引用后再纳入清理。
2. **`_lease_still_owned` 将 DB busy 也视为 lost（低概率残余）**：`app/stage_worker.py:339-356` 对心跳 SQL 的任意 `OperationalError`/异常直接返回 False，`run_once` 将该等待行标记 lost 并注销；若 SQLite 写锁持续超过 `STAGE_HEARTBEAT_BUSY_TIMEOUT_MS`（默认 1s）但未失租，该行会保持 `running` 到 lease 过期，随后 reaper 以 `lease_expired` 回收并 `retry_count+1`，与“SQLite busy 不耗重试额度”在 pre-exec 校验路径上仍有细微偏差。建议区分 busy（短退避重试校验）与真正 lost；不影响本次 M1 验收（本次复现中无 busy 干扰），列为非阻断 Should。
3. **未验证范围**：未调用真实付费 LLM/真实断网/真实 provider 429；未在生产规模库或真实 fastembed 模型加载环境压测；未做 Docker 容器运行验证。以上与修复报告 §6 一致，属残余风险而非本次修复回归。
