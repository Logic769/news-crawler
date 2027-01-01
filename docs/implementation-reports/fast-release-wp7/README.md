# WP7 隔离端到端 harness（合入后最终版本）

- 入口：run_e2e.py（依赖同目录 common.py / fake_llm.py / news_helper.py / seed_insight_users.py；仅写 E:\\news\\.local\\fast-release-2027-01-01\\wp7\\，回环端口，全合成数据，无生产/真实 LLM）。
- 最终运行：python -X utf8 run_e2e.py --run-id post-merge-final2-20270101 → **27 total / 23 passed / 0 failed / 4 blocked / 0 not_run，exit 0**；结果见 results.json。4 blocked：E13b（真实/fake embedding 后端未用）、E17b（Android 真机/AVD/TalkBack/Macrobenchmark）、E19（Web 真实后端 Playwright P0 未执行；E18 真实隔离 API 契约 57 检查）、E21（20 并发×2h soak 未跑）。
- **与初始基线运行的差异（透明记录）**：E02b 支持检测扫描 outbox.py + analysis_contract.py，wire.event_schema_version_present 校验源码字段+v2 实际投递；E08 主 insight 保持 live（供 E03/E05 LLM 引擎断言），E08 使用独立 demo 模式 job 服务（服务密钥鉴权）验证 stage ledger/幂等/终态；E14a/E14b CLI 对齐服务 env（LLM_MODEL=fake-wp7/LLM_API_KEY/LLM_KILL_SWITCH/LLM_CIRCUIT_BREAKER_ENABLED/LLM_TIMEOUT/EMBEDDING_BACKEND=none）使 stage_versions 一致；每次运行使用全新 --run-id（旧目录已 seed 用户的随机密码会导致 401）。
- 未覆盖/需独立环境：真实模型/embedding、Android 设备、真实后端 Web UI E2E、2h 长时间负载。