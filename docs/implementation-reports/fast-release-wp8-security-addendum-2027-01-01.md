# WP8 安全、依赖、迁移与资源：基线与加固收尾（2027-01-01）

- **Run ID**：fr-20270101-1200
- **基线报告**：[wp8-security-baseline.md](fast-release-baseline-evidence/wp8-security-baseline.md)（只读复扫；时间 2027-01-01 12:11–12:31 +08）
- **边界**：未触碰生产 E:\newsdocker\v3、未执行真实删除/迁移/部署/重扫付费服务、未调用真实 LLM；未将历史报告冒充当前实测。
- **证据目录**：E:\news\.local\fast-release-2027-01-01\wp8\ 与 wp9\。

## 1. 已修复项（本轮提交）

1. **供应链门禁换行符敏感（P0 可复现性）**
   - news：`docker/constraints.txt` 规范 LF blob sha256 = `a59d06d2aeac502af1e6d0c707e4b6b2198e1e37f5aeab789b5c09716a23b391`，同步 `docs/implementation-reports/wp10-news-sbom.cdx.json` 的 `wp10:constraints_sha256`（原记录 CRLF 哈希 `f26b3d…`）；`scripts/check_supply_chain.py` exit 0。
   - news-insight：`MODEL_MANIFEST.json` 规范 LF blob sha256 = `79d7a1f9ead9fc63dbd725b52eeae82f6153928eb7cf271297ae27d4d03fcf27`，同步 `docs/supply-chain/insight-sbom.cdx.json` 的 `wp10:model_manifest_sha256`（原 CRLF 哈希 `8dccd0…`）；`tools/check_supply_chain.py` 与 `tests/tools/test_check_supply_chain.py` 10 passed。
   - 固化：四仓新增/补充 `.gitattributes` 对合同 fixture、`requirements.lock`、`MODEL_MANIFEST.json`、`docs/supply-chain/**`、`docker/constraints.txt` 使用 `-text`，保证 Windows/Linux 检出字节一致。
2. **归档下载安全头**：`news_api/app.py` 的 `GET /v1/archives/{archive_id}` 增加 `X-Content-Type-Options: nosniff`；新增 `regression/test_fr_wp8_hardening.py` 验证 200 + 头 + 载荷一致。
3. **配置备份权限**：`news_api/config_store.py` 写前备份 `shutil.copy2` 后显式 `os.chmod(backup_path, 0o600)`（失败仅 warning，不阻断保存）；测试通过 mock 断言 0600 调用。
4. **Web 合同镜像一致性**：Web 镜像 10 个 v2 与 4 个 v1 文件从权威同步并固化 LF 后，`node verify.mjs` ALL CHECKS PASSED；原始/Android 未改内容。
5. **隔离备份/恢复演练**：`wp9/backup_restore_drill.py` 对合成 news/insight 临时库执行 SQLite Online Backup → 校验 integrity/counts/hash → 删除原库 → 恢复 → 校验 → 重复 init 幂等；`wp9/backup-restore-drill.json` 结果 `ok=true`（news user_version=14；insight 39 业务表+sqlite_sequence 计数 40 / 索引 82；无生产触碰）。

## 2. 依赖/CVE/许可证状态（基线复扫 + 当前核对）

| 项 | 状态 | 说明/剩余处置 |
| --- | --- | --- |
| news lxml HIGH | 已修复（历史） | pyproject/constraints/uv.lock 均为 lxml 6.1.0；本轮未联网重跑 OSV |
| Web 17 项 npm | 16 修复，1 残余 MEDIUM | 剩 echarts 5.6.0 GHSA-fgmj-fm8m-jvvx（Lines series XSS；当前代码仅用 Gauge/Line/Pie，未引用受影响 LinesChart，需 owner 可达性确认/风险接受或升级 6.1.0 回归） |
| insight pillow MEDIUM | 残余（无修复版本） | pillow 13.0.0 传递依赖进入镜像，app 无直接 PIL 导入；需 owner 风险接受/升级跟踪 |
| Android Maven | 历史 0 命中，当前未重扫 | 本轮未联网 OSV；RC 前需只读重扫并记录时间窗 |
| SBOM/许可证 | 部分 | web/android 仓内无 LICENSE/NOTICE（web README 明示未声明许可证）；android 无 dependency verification/locking；SBOM 仅存 news 文档且无可复现生成入口；需法务/owner 决策 |
| 残余风险 | 已记录 | 浏览器回退/代理路径 DNS rebinding 残余（无自动化测试）、Web Token localStorage、Android SharedPreferences 明文、归档以外无新头；不伪称全部安全验收通过 |

## 3. 安全控制回归（保持通过 / 剩余缺口）

- **通过（现有测试/核对）**：SSRF/重定向逐跳校验/连接层 IP 钉扎/跨源剥凭据；news API key/insight 登录会话（PBKDF2 600k、Token 仅存哈希、5 次锁定、限速、可信代理白名单）；日志与错误信封脱敏；admin 用户创建/重置幂等与临时密码脱敏；归档路径防穿越；Web nginx 安全头/CSP 模板测试；Android 仅朝 API 主机发 Bearer、禁明文/禁备份。
- **缺失/阻塞（未在本轮越权实现）**：
  1. **备份恢复/回滚**：仅完成上述合成库演练；无生产等价备份恢复演练/恢复命令，生产备份保留/权限策略未批准。
  2. **资源上限**：三份 compose 仍无 `mem_limit/cpus/pids_limit/ulimits`，news 容器仍默认 root；crawler worker 上限、WAL checkpoint 慢读者策略未加；需运维/负责人定阈值后配置，不在本轮擅改。
  3. **Retention**：news retention 默认 dry-run+显式 --yes+删前备份（8 测试通过）；insight 启动/分析/job 后自动硬删除（默认 90 天）无删前备份/审批门，与计划“retention 仅 policy+dry-run 待审批”冲突——本轮未改默认行为，列为待负责人审批策略项；news outbox/crawl_runs/archive_trash/配置备份清理仍为 policy-only。
  4. **用户数据导出/删除**：insight 无自助账号导出/删除接口；未新增破坏性接口，需产品/合规定义最小实现与审批。
  5. **管理 CRUD**：news 站点 CRUD 仍无 Idempotency-Key/If-Match/审计日志，配置备份无保留期/访问审计；单 worker 部署缓解并发写但未多进程验证。
  6. **未测**：真实外网渗透、真实 nginx -t、生产故障注入、Docker 完整构建/镜像扫描、Android 真机、TalkBack/对比度。

## 4. 结论

WP8 自动化可闭环的供应链可复现性、归档 nosniff、配置备份权限与隔离备份恢复演练已完成并留证；**不构成完整安全验收通过**。剩余 CVE 风险接受、许可证、资源上限、retention 审批门、账号导出/删除与设备/外网测试为明确残余/阻塞，需负责人决策或独立授权。
