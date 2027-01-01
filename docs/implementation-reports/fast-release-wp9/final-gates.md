# 最终门禁明细（2027-01-01，提交后集成树）

| 仓/门禁 | 命令（摘要） | exit | 结果 | 原始日志（E:\\news\\.local\\fast-release-2027-01-01\\wp9\\） |
| --- | --- | ---: | --- | --- |
| news compileall | python -m compileall -q <AGENTS 清单> | 0 | 成功 | final-news-compileall.log |
| news smoke | python smoke_test.py | 0 | SMOKE TEST PASSED | final-news-smoke.log |
| news api_smoke | python api_smoke.py | 0 | API SMOKE TEST PASSED | final-news-api-smoke.log |
| news ruff | ruff check . | 0 | All checks passed | final-news-ruff.log |
| news mypy | mypy | 0 | 91 source files no issues | final-news-mypy.log |
| news unittest | python -m unittest discover -s regression -t . -p test_*.py | 0 | Ran 733 tests in 52.035s / OK (skipped=1) | final-news-unittest.log |
| insight pytest | 进程内清代理 + sys.path 优先 worktree, pytest -q | 0 | 1180 passed, 1 warning in 275.08s | final-insight-pytest.log |
| insight compileall/ruff/mypy/yaml | 对应命令 | 0 | 4 项全过（mypy 85 files, 2 YAML） | final-insight-*.log / static-gates.txt |
| web Vitest | npm run test | 0 | 42 files / 651 tests passed | final-web-vitest.log |
| web typecheck/eslint/stylelint/build/diff | 只读命令序列 | 0 | 全过（build 既有 echarts >500kB warning） | final-web-*.log / static-gates.txt |
| web Playwright | npx playwright test | 0 | 115 passed (2.6m) | final-web-playwright.log |
| android test+lint | gradlew :app:testDebugUnitTest :app:lintRelease --no-daemon --offline | 0 | 44 suites / 246 tests / 0 failed / 0 skipped；lint 0 error / 384 warning | final-android-test-lint.log |
| android androidTest 编译 | gradlew :app:compileDebugAndroidTestKotlin ... | 0 | 编译通过，未运行设备测试 | final-android-androidtest-compile.log |
| WP7 E2E | run_e2e.py --run-id post-merge-final2-20270101 | 0 | 27 total / 23 passed / 0 failed / 4 blocked | wp7-post-merge-final.log；fast-release-wp7/results.json |
| 备份恢复 | backup_restore_drill.py（合成库） | 0 | ok=true | backup-restore-drill.json |
| rollback dry-run | compose config + contract delta + drill | n/a | 无破坏性变更；默认 legacy/off | rollback-dry-run.json |

## 说明
- DSH pwsh 会向子进程重新注入本机代理变量（NO_PROXY 含 [::1] 使 httpx InvalidURL）；insight 最终 pytest 使用 wp9/run_insight_pytest.py 在 Python 进程内清空代理并优先 worktree sys.path 后通过。这是环境噪声，不是产品回归。
- WP7 harness 最终运行修正了检查/环境偏差（见最终报告 §3.1）；最终 harness 源码与最终 results.json 已纳入 fast-release-wp7/。