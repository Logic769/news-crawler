# WP11 客户端矩阵复核 Should 收尾附录（task-69）

- 时间：2026-12-31（Asia/Shanghai）；对应复核报告：`wp11-client-matrix-review.md`（task-68，PASS，无 Must，W-S1～W-S5 五项 Should）。
- 约束：未改后端/生产 `.env`，未发布 APK，未 commit/push；未使用 MuMu，未触碰 MuMu 进程/端口/数据；未连接生产/真实 LLM。本次未操作任何 Android 设备（仅修改 mock 绑定并本机回环实测）。

## 逐项收尾结果

| 项 | 处理 | 验证 |
|---|---|---|
| **W-S1 A13 竞态** | `E:\insight-web\e2e\p0-auth.spec.ts` A13 改为 mock 端 promise gate 挂起旧 `/auth/me`：先 `expect.poll(meCalls).toBe(1)` 确认请求已到 mock，再退出 A→登录 B，之后 `releaseOldMe()` 释放旧 401；移除固定 2500ms 延迟竞态。产品逻辑未改。 | 清代理运行 `npx playwright test -c playwright.matrix.config.ts e2e/p0-auth.spec.ts --project=chrome-desktop-1440x900 --project=edge-desktop-1440x900 --grep '\[A13\]' --repeat-each=2 --retries=0 --workers=2` → **4 passed (12.0s)**：Chrome 4.3s/4.8s，Edge 4.1s/3.4s；日志 `evidence/wp11/web/matrix-rerun-a13-deterministic.log`。 |
| **W-S1 披露** | 报告已如实补记：`matrix-rerun-timing.log` 实际为 **2 passed / 2 failed**（G11b 2 passed；A13 chrome/edge 均 2.0m timeout）；`matrix-rerun-axe-a13.log` 实际为 **4 passed / 1 failed**（axe 4 目标 project 通过；A13 edge 2.0m timeout）；`matrix-rerun-a13-edge.log` edge 通过 7.1s；复核 task-68 独立复跑 A13 chrome/edge 均通过（6.3s/5.4s）；修复后连续 4 passed。 | `wp11-client-matrix-report.md` §1.4；原始日志保留在 `evidence/wp11/web/`。 |
| **W-S2 全量原始结果丢失** | 报告 §1.4 首条醒目标注：54.6 分钟全量原始控制台日志与 Playwright JSON 已被后续定向重跑清空；`matrix-full-run-summary.json` 为重建摘要（note 标注 RECONSTRUCTED），无法独立重证整场全量；未改写结果。 | `evidence/wp11/web/matrix-full-run-summary.json` note 已加强为 IMPORTANT/RECONSTRUCTED。 |
| **W-S3 矛盾旧摘要** | `matrix-summary.json`（expected=1 却列 edge failed 的矛盾摘要）与 `matrix-first-run-results.json`（早期 4 测试快照）移入 `evidence/wp11/web/_superseded/` 并新增 README 标注作废；`matrix-final-results.json` 重命名为 `a13-edge-rerun-results.json` 避免误读为全量最终结果。 | `evidence/wp11/web/_superseded/README.md`；证据目录列表核对。 |
| **W-S4 mock 绑定** | `evidence/wp11/android/mock_server.py` 由 `0.0.0.0` 改为仅绑定 `127.0.0.1:18080`（docstring 同步）；device-info 同步更新为 loopback。 | 本机启动 mock 后 `Get-NetTCPConnection -LocalPort 18080 -State Listen` 实测 `LocalAddress=127.0.0.1`；`http://127.0.0.1:18080/__state` 正常返回，随后停止进程。 |
| **W-S5 注释/计数/缓存** | `Wp11AcceptanceTest.kt` 收藏用例注释改为与实际断言一致（UI 收藏→取消收藏断言覆盖 round-trip；末尾仅校验 editor session token）；报告明确截图口径：28 张验收 PNG（01–30 缺 06/12，27 竖屏+1 横屏）+1 张 `_debug-failures/failure.png`=29 张 PNG；清理 evidence 下全部 `__pycache__`（含 invalid 目录）。 | `Wp11AcceptanceTest.kt` 注释；报告 §2.2/§2.3；`__pycache__` 剩余 0。 |

## 收尾后 Web 门禁（清全部大小写代理）

| 命令 | 结果 | 日志 |
|---|---|---|
| `npm run test` | **31 files / 458 tests passed**，exit 0 | `evidence/wp11/web/unit-final.log` |
| `npm run typecheck` | exit 0 | `evidence/wp11/web/typecheck-final.log` |
| `npm run lint` | exit 0 | `evidence/wp11/web/eslint-final.log` |
| `npm run build` | exit 0（仅既有 chunk >500kB 提示） | `evidence/wp11/web/build-final.log` |
| A13 定向 ×2 每浏览器 | **4 passed (12.0s)**，exit 0 | `evidence/wp11/web/matrix-rerun-a13-deterministic.log` |

## 残余限制

- 54.6 分钟全量矩阵的原始 JSON/日志已丢失，仅保留重建摘要；本次未重跑整场 12-project 全量（复核已记录 W-S2）。
- 本次未重跑 Android 设备流程（仅修改 mock 监听地址/测试注释；Espresso 日志与 43 步 adb 结果沿用 task-64 的 xmsb 证据）；mock 绑定已在本机回环实测，但未在 xmsb 上复跑（xmsb 仅使用 `emulator-5556`，未触碰 MuMu）。
- 真实后端/真实 LLM/物理真机/真实 Socket 超时与飞行模式仍未执行，与报告 §1.4/§2.4 一致。
