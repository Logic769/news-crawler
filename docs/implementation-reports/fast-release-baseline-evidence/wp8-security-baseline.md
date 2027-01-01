# WP8 安全、依赖、迁移与资源基线复扫报告（只读）

- 任务：`task-7`（owner `wp8-scan`，tree `tree-45aaf0b38c9a8141`）
- 审计时点：2027-01-01 12:11–12:31（Asia/Shanghai）；最终门禁快照 `2027-01-01T12:30:10+08:00`
- 对象：隔离 worktree 根 `E:/news/.agents/worktrees/fast-release-2027-01-01/{news,news-insight,insight-web,androidapp}`
- HEAD（全程未变，均与 WP0 记录一致）：news `0e9bbdcefadce4c94db05785216706cfd99a0cbf`（branch `fast-release/2027-01-01`）；news-insight `6b0be4a9b7835d399d4f78db8bd9996ddbe00fa3`；insight-web `f751c6d1993da1a023a97a0a0d82842425238aa1`；androidapp `9a22ba92c5468e2d0ada8c46409f5ca26122c0d6`
- 只读边界：未修改任何 tracked 文件、未 commit/push/reset/clean；未触碰 `E:/newsdocker` 生产容器/DB；未部署/重启/删除；未调用真实付费模型；未读取/回显 `.env`、密钥、token、Cookie、真实正文或用户数据。唯一写入为本报告 `E:/news/.local/fast-release-2027-01-01/wp8/security-baseline.md`。
- **并发变更提示（重要）**：审计期间（12:16–12:30）观察到其他并行 agent 在同一批 worktree 做未提交改动：约 12:16 将 news-insight 全部 tracked 文件按 LF 重写（git blob 未变，仅工作区 EOL/stat 变化）；约 12:25–12:30 四仓新增未跟踪 `.gitattributes`，并把 `news-insight/docs/supply-chain/insight-sbom.cdx.json` 的 `model_manifest_sha256` 改为 79d7…；news 新增未跟踪 `regression/test_fr_wp1_characterization.py` 与 `docs/implementation-reports/fast-release-*`；insight-web 修改/恢复 14 个 contract fixture。本报告为**审计时点快照**；最终门禁必须以提交后的干净 worktree 由 lead 复跑为准。历史 WP10/WP11 报告仅作历史证据。

## 0. 结论摘要

| 领域 | 状态 | 结论 |
| --- | --- | --- |
| 依赖/SCA/SBOM/许可证（跨仓） | **阻止（可复现性）** | 两个仓库离线供应链门禁对换行符敏感：最终快照 news 门禁 exit 1（constraints sha256 不匹配）；insight 门禁因并行 agent 未提交 SBOM 修改才 exit 0；干净 LF 检出无法复现历史 SBOM 哈希。 |
| 历史 CVE 修复状态 | **部分** | news lxml CVE 已修复（当前文件证据）；Web 17→1（剩 echarts MEDIUM，当前代码未引用受影响 LinesChart，有不可达证据但需 owner 接受）；insight pillow MEDIUM 无上游修复版本（镜像仍安装，未重扫）；Android 历史 0 命中但本轮未联网重扫。 |
| SBOM/许可证归属 | **缺失/部分** | web/android 仓内无 SBOM/LICENSE；SBOM 仅存于 news 文档，无哈希绑定、无 CI 门禁、生成脚本未入库；web README 明确“暂未声明开源许可证”，android 无 LICENSE/NOTICE。 |
| SSRF/重定向/私网/DNS rebinding | **通过（附残余）** | HTTP 路径连接层 IP 钉扎、逐跳校验、跨源剥离凭据、admin list_url 校验与测试齐全；浏览器回退与代理路径 DNS rebinding 为已披露残余，缺自动化测试。 |
| 认证/会话 | **通过（附残余）** | news API Key 用 compare_digest + REQUIRE_AUTH；insight PBKDF2 600k、不透明 Token 仅存哈希、会话过期/撤销、5 次失败锁定、IP 限速、可信代理白名单；测试覆盖。残余：Web Token 存 localStorage、Android 明文 SharedPreferences。 |
| 管理 CRUD/幂等/审计 | **部分** | insight 管理员创建/重置有 Idempotency-Key、临时密码重放脱敏、操作日志；news 站点 CRUD 无幂等键/乐观锁/审计日志，备份无权限收紧/保留策略；news API 单 uvicorn worker 缓解并发写风险。 |
| 日志/错误脱敏 | **通过** | news 28 项 + insight 17 项脱敏/413/422/500 信封测试当前通过；归档下载缺 nosniff（历史 S8 未修）。 |
| 用户数据导出/删除 | **缺失** | insight 有收藏/历史/搜索历史删除与管理员禁用（撤销会话），但**无自助账号删除、无个人数据导出接口**，也无测试；news 无用户账号。 |
| 备份访问边界 | **部分** | news `./backups` 仅挂 API 容器、git/docker 忽略、无下载接口；但配置备份用 shutil.copy2 保留原权限、未显式 0600、无保留期。retention 备份有 0600 + 路径防护 + 校验。 |
| SQLite 迁移 | **通过（附缺口）** | news v13→v14 additive、事务内迁移、早退校验、v13→v14 测试齐全（本轮 57 项迁移/归档/清理测试 exit 0）；insight 幂等补列/只读 fail-fast 测试通过。缺口：迁移前无自动备份、无降级/旧二进制读取自动化测试、无迁移失败注入回滚测试。 |
| 备份恢复/回滚演练 | **缺失/阻止发布门** | 仓内仅有 retention.py 的删前备份+校验，无恢复命令、无演练脚本/退出码、无当前周期隔离恢复演练；旧 WP11 演练仅历史报告（指向 E:/newsdocker，本轮未触碰/未核验）。 |
| 资源上限/FD/WAL checkpoint | **缺失** | 三份 compose 均无 mem_limit/cpus/pids_limit/ulimits；news Dockerfile 无 USER（root）；无显式 wal_autocheckpoint/定期 checkpoint 配置；部分 worker 默认值无上限。 |
| Retention/dry-run | **部分** | news retention.py 默认 dry-run、apply 需 --yes、删前备份；insight prune 有 --dry-run，但运行时启动/分析/job 后自动硬删除（默认 90 天）且无删前备份/审批门；outbox/crawl_runs/archive_trash/config 备份默认不自动清理。 |

## 1. 命令与退出码（本轮实际执行）

| # | 命令（cwd） | 退出码 | 结果摘要 |
| --- | --- | ---: | --- |
| 1 | `E:/news/.venv/Scripts/python.exe -B -X utf8 scripts/check_supply_chain.py`（news worktree） | 12:13 → **0**；12:30 → **1** | 12:13：`SUPPLY CHAIN CHECK OK: constraints sha256=f26b3d8a…`；12:30（并行进程按 LF 重写后）：`SBOM wp10:constraints_sha256 does not match docker/constraints.txt`。git blob LF sha256=a59d06d2…，SBOM 期望 CRLF 哈希 f26b3d8a…。 |
| 2 | `.../python.exe -B -X utf8 tools/check_supply_chain.py`（news-insight worktree） | 12:13 → **1**；12:22 → **1**；12:30 → **0** | 12:13：requirements_lock_sha256（CRLF A634… vs SBOM db259…）；12:22（LF 重写后）：model_manifest_sha256（LF 79d7… vs SBOM 8dcc…）；12:30：并行 agent 将 SBOM model_manifest_sha256 改为 79d7… 后通过（改动**未提交**，且 `.gitattributes` 未跟踪）。 |
| 3 | `.../python.exe -X utf8 tools/check_supply_chain.py`（原工作区 E:/news-insight，只读对照） | **0** | 仅因原工作区 MODEL_MANIFEST 为 CRLF（8dcc…）、requirements.lock 为 LF（db259…）的混合 EOL 才通过；不是干净检出的可复现状态。 |
| 4 | `python -B -X utf8 -m unittest regression.test_security_hardening regression.test_wp10_security regression.test_wp10_retention regression.test_wp3_migration regression.test_config_store regression.test_wp2_api regression.test_supply_chain`（news） | **0** | `Ran 93 tests in 5.361s / OK`。 |
| 5 | `python -B -X utf8 -m unittest regression.test_wp2_outbox_413 regression.test_v12_hardening regression.test_job_cleanup regression.test_article_archive`（news） | **0** | `Ran 57 tests in 15.164s / OK`。 |
| 6 | 7 个安全/保留/迁移测试文件（insight，pytest -q -p no:cacheprovider，Python 内清除全部 proxy 环境变量） | **0** | `87 passed in 66.57s`。直接调用因机器 NO_PROXY 含 [::1]/代理导致 3 项 httpx InvalidURL，清代理后通过（环境噪声，非产品缺陷）。 |
| 7 | `node node_modules/vitest/vitest.mjs run tests/{nginxTemplate,auth,routerGuard,storage,http}.spec.ts --reporter=dot`（insight-web） | **0** | `Test Files 5 passed (5) / Tests 82 passed (82)`。 |
| 8 | Python 只读校验：web SBOM vs package-lock；insight SBOM 属性；git blob vs 工作区字节 | **0** | web：lock 495 条目 vs SBOM 495 组件，除 npm alias（@popperjs/core@2.11.8 在 lock 内 name 为 @sxzz/popperjs-es）外 0 不一致；SBOM 无源锁哈希绑定。各仓最终工作区字节与 git blob 相等。 |
| 9 | WP0 基线产物（E:/news/.local/fast-release-2027-01-01/wp0/*，12:05–12:08，当前基线，非本 agent 重跑） | news **0**；insight pytest **1** | news compileall/unittest/smoke/api_smoke/ruff/mypy 全 exit 0；insight pytest `1 failed, 1101 passed`（唯一失败 `tests/tools/test_check_supply_chain.py::test_repo_passes_supply_chain_check`，即 EOL 哈希问题）；Android WP0 XML：AuthInterceptorTest 7、PrefsSessionTest 3、AdminWriteRulesTest 14、AdminAccessStateTest 4、ContractV2Test 10，均 failures=0/errors=0。 |
| 10 | `git -C <repo> rev-parse HEAD / status --porcelain / diff --stat` | 0 | 四仓 HEAD 未变；最终状态：news 1 个 tracked 修改（.gitattributes）+ 未跟踪文件；news-insight 1 个 tracked 修改（SBOM）+ 未跟踪 .gitattributes；insight-web 14 个 fixture 修改 + 未跟踪文件；androidapp 未跟踪 .gitattributes。均为并行 agent 改动，本 agent 未写 tracked 文件。 |

## 2. 依赖 / SCA / SBOM / 许可证

### 2.1 当前锁定与离线门禁

| 仓 | 锁定文件与当前值 | 离线门禁/证据 | 状态 |
| --- | --- | --- | --- |
| news | `pyproject.toml:18` lxml>=6.1.0；`docker/constraints.txt:5` lxml==6.1.0（19 包）；`uv.lock:422` lxml 6.1.0；`Dockerfile:12` python:3.12-slim@sha256:5e2bdb1b… | `scripts/check_supply_chain.py` 校验 digest/constraints/pyproject/SBOM(19 组件+constraints sha)/许可证文档。12:13 exit 0；12:30 因 constraints 哈希 EOL 漂移 exit 1。 | **阻止（哈希可复现性）**；内容一致（19 包） |
| news-insight | `requirements.lock`（48 包，==+sha256，LF sha256 db259589…）；`MODEL_MANIFEST.json`（LF 79d7a1f9…）；`Dockerfile:5,31-32,41-42` digest 固定 + pip --require-hashes + verify-models | `tools/check_supply_chain.py:475-480` 对锁文件/清单/SBOM 原始字节做 sha256；干净 LF 下 12:22 exit 1；12:30 因并行未提交 SBOM 更新 exit 0。 | **阻止（依赖未提交并发修复）** |
| insight-web | `package.json:26-27,76-78`（axios ^1.21.1、echarts ^5.6.0、overrides domutils 4.1.2）；`package-lock.json` lockfileVersion 3：axios 1.23.0(:2327)、cross-spawn 7.1.2(:2789)、domutils 4.1.2(:2988)、echarts 5.6.0(:3067)、glob 15.0.20(:3720)、htmlparser2 9.1.0(:3856)、js-yaml 4.3.3(:4152)、minimatch 11.0.31(:4838) | 无仓内供应链门禁/CI 步骤；SBOM 在 `news/docs/implementation-reports/wp10-web-sbom-after.cdx.json`（495 组件，无 lock sha 属性）；本轮只读比对与 lock 一致。 | **部分** |
| androidapp | `gradle/libs.versions.toml`（AGP 8.7.3/Kotlin 2.1.0/okhttp 4.12.0/retrofit 2.11.0 等 30 条直接依赖）；`gradle/wrapper/gradle-wrapper.properties:4` 固定 distributionSha256Sum | 无 dependency locking / verification（历史 wp10-android-sbom.md 已披露）；无仓内 SBOM/许可证/CI SCA；SBOM 仅存 news 文档（118 组件，无输入哈希）；libs.versions.toml 最后改动为本轮 HEAD（04:04），早于 SBOM 生成（2026-12-31T11:44Z） | **部分/未重扫** |

### 2.2 历史 CVE 状态对照（历史证据 → 当前文件/当前复扫）

> 历史来源：`E:/news/docs/implementation-reports/wp10-sca-results.json`（扫描 2026-12-31T18:32:30Z，复扫至 21:25Z）、`wp10-lxml-cve-fix-report.md`、`wp10-web-cve-fix-report.md`。当前**未联网重扫** OSV/npm audit（未测），只核对锁定版本与代码可达性。

| 目标 | 历史发现 | 历史修复后 | 当前文件核对（当前） | 当前判定 |
| --- | --- | --- | --- | --- |
| news PyPI | lxml 6.0.2：CVE-2026-41066 / GHSA-vfmq-68hx-4jfw / PYSEC-2026-87（HIGH, XXE） | lxml 6.1.0 后 0 命中 | pyproject.toml:18、constraints.txt:5、uv.lock:422 均 6.1.0；wp10-news-licenses.md 注明已修复 | **已修复（文件证据）**；当前未重跑 OSV |
| insight PyPI | pillow 13.0.0：GHSA-rr9w-vmjp-9cg9 / CVE-2026-137940（MEDIUM，ImageMath 整数除/模硬件异常，**无修复版本**） | 仍 1 项 MEDIUM | requirements.lock:694 pillow==13.0.0；app/tests/tools 无直接 PIL/pillow 导入（grep）；作为 fastembed（models extra）传递依赖进入镜像 | **残余 MEDIUM**：需 owner 风险接受/可达性说明；不能声称已修复。 |
| web npm | 17 项（cross-spawn 3、domutils 6、glob 3、minimatch 2、js-yaml 1、axios 1、echarts 1）；npm audit 21 项 | 16 项修复，剩 echarts 5.6.0 GHSA-fgmj-fm8m-jvvx（MEDIUM，Lines series tooltip XSS，fixed 6.1.0 major） | lock 中其余均已升到修复版本；echarts 仍 5.6.0；src/views/AdminView.vue:12-14 仅导入 GaugeChart, LineChart, PieChart + CanvasRenderer，未导入 LinesChart，tooltip 在 :129/:154 为默认/自定义 formatter，不含用户可控 series.data[i].name 的 Lines 系列（需 owner 复核全部用法） | **部分**：1 项残余 MEDIUM，具“当前代码未使用受影响 Lines 系列”的不可达证据，但未升级（6.1.0）且无风险接受签字。 |
| android Maven | 118 查询 0 命中（2026-12-31T18:32Z） | 0 | 依赖版本未变；无当前重扫 | **历史 0 命中；当前未测**（RC 前需只读重扫并记录时间） |
| 许可证 | news 19 包（MIT 10/BSD-3 5/Apache-2.0 2/PSF-2.0 1/MIT AND PSF 2.0 1）；insight 45 包（MIT 20 等，含 MPL-2.0 1、MIT-CMU 1）；web 495 包（MIT 399，MPL-2.0 14 等，无 GPL/未知；prod 96/仅开发 399）；android 115 Apache-2.0 + 2 BSD-3 + 1 EPL-1.0（仅测试 JUnit/Hamcrest） | — | 文档在 news/docs/implementation-reports/wp10-{news-licenses,web-sbom-after,android-sbom}.md 与 news-insight/docs/supply-chain/insight-licenses.md；news 有 LICENSE(GPL-3.0)，insight 有 LICENSE(MIT)；**insight-web 与 androidapp 仓内无 LICENSE/NOTICE**（web README.md:194 “本仓库暂未声明开源许可证”，package.json license 为空）。fastembed/onnxruntime 模型权重许可与 Chromium/Debian 系统包未入 SBOM（历史已披露）。 | **部分**：web/android 缺仓内许可证文件与 NOTICE，需法务/owner 处理。 |

### 2.3 SBOM/可复现性差距（最小修复）

1. **EOL 敏感哈希（P0，阻止）**：两仓门禁直接对工作区原始字节做 sha256；历史 SBOM 记录 Windows CRLF 哈希（news constraints f26b3d… 对应 CRLF，git blob/LF 为 a59d06…；insight MODEL_MANIFEST 8dcc… 对应 CRLF，LF 为 79d7…）。修复：哈希改为对 **LF 归一化字节（或 git blob）** 计算，或提交 `.gitattributes` 把参与哈希的文件标为 `-text`/eol=lf 并重生成 SBOM。news 新增 `.gitattributes` 仅覆盖契约目录，**未覆盖 `docker/constraints.txt`**，也未重生成 news SBOM；insight 未跟踪 `.gitattributes` 已含 requirements.lock/MODEL_MANIFEST.json，但需提交并同步 SBOM。
2. **web/android 无仓内门禁（P1）**：web SBOM 无 lock 哈希绑定、生成脚本在 .local 未入库；android SBOM 仅存 news 文档、无输入哈希、无 dependency locking/verification；两仓 CI（insight-web/.github/workflows/ci.yml、androidapp/.github/workflows/android-ci.yml）均无 SCA/SBOM/许可证步骤。建议 SBOM/许可证/校验脚本入仓并接 CI 只读门禁（离线哈希绑定 + 定时只读 OSV/npm audit，不提交外部 token）。
3. **重扫缺失（P1）**：本轮未联网重扫；Android 0 命中为历史值。RC 前需只读网络扫描并更新结果文件（新增字段/新文件，不改历史字段）并记录时间窗、工具版本。
4. **Pillow/echarts 风险记录（P1/P2）**：为两项残余 MEDIUM 指定 owner、可达性与到期复核；可行时升级 echarts 6.1.0（需回归）或发布说明明确接受。

## 3. 安全控制回归盘点

### 3.1 控制点与测试证据

| 控制 | 实现证据（当前文件） | 现有测试（文件:用例） | 状态/差距 |
| --- | --- | --- | --- |
| SSRF/私网/协议/用户信息/控制字符 | `news/gne/netguard.py:14-75`（ensure_url_allowed：仅 http(s)、拒绝 userinfo/控制字符、is_global 全部解析地址、allow_private）；`news/news_api/app.py:142-149` admin list_url 校验 | `regression/test_security_hardening.py:39` file URL、`:56` 端口、`:64` api validator、`:157` fetch_html 拒 file+initial validator、`:297` fetch_json 拒 file、`:301` 禁用 file/ftp/data handler、`:482` admin 拒私网 | **通过** |
| 重定向逐跳校验与凭据剥离 | `url_extract.py:148` 敏感跳转头、`:258` `_ValidatingRedirectHandler`、`:281-425` IP 字面量连接钉扎（`_PinnedHTTPSHandler` :408）；`fetch_json` :1100；跨源剥 Cookie/Authorization/Proxy-Authorization；`api` 源以 api.url 为锚点 | test_security_hardening.py:315 剥凭据、:329 连接层拒 DNS rebinding、:344 admin host 不得 rebind、:357 admin list_url 严格；test_api_source.py:754 redirect 目标被拒、:763 拒 127.0.0.1 | **通过（附残余）**：缺“公网 URL→302→私网/mixed DNS”端到端失败测试（现有为 handler/单元级）；Playwright 浏览器回退无法钉扎 DNS（netguard.py:49-51 文档化残余），无自动化测试验证浏览器每个请求/WebSocket 重新校验；代理路径 rebinding 残余由出口策略兜底，无单测。 |
| 认证/会话（news） | `news_api/app.py:88-111` require_api_key：未配 key 且 require_auth 则 401；secrets.compare_digest；401 带 WWW-Authenticate: Bearer | test_wp2_api.py:121 outbox summary/dead/replay 鉴权；api_smoke.py:345-357 require_auth=True 无 key 401（articles/jobs）；test_wp10_security.py:322-329 admin 路由鉴权 | **通过**；无登录速率限制（非交互 API key） |
| 认证/会话（insight） | app/auth.py:21-36 PBKDF2-HMAC-SHA256 600k + 随机 salt + hmac.compare_digest；:127-164 32B 随机 Token、仅存 sha256、TTL 7d；app/accounts.py:207-245 5 次失败锁定（BEGIN IMMEDIATE 原子）、:261-301 会话创建/校验/撤销；main.py:68-69 IP 15 分钟内 30 次/总 120 次限速、:1015-1100 未知用户同耗时 PBKDF2；main.py:77,961 可信代理白名单（默认不信任转发头）；main.py:758-764 UTF-8 字节比较防非 ASCII 500 | test_accounts_api.py:65 5 次锁定、:87 登录/me/logout、:102 改密策略；test_wp10_security.py:222 jobs 需 operator、:233 无效 Bearer 不得升级 service key、:243 admin 需凭据、:407 错 key/无效 bearer、:438 普通用户禁入 admin/service/jobs、:580 非 ASCII key；test_wp9_error_envelope.py:245 登录限速、:375 所有 401 带 WWW-Authenticate | **通过**；残余：Web Token 存 localStorage（src/stores/auth.ts:100,200，XSS 可窃取，CSP 缓解）；Android Token 明文 SharedPreferences（Prefs.kt:11-21，注释承认未叠 Keystore；已 allowBackup=false/NSC 禁明文）；无 MFA/账号自助删除。 |
| 管理 CRUD/幂等 | news：app.py:634-709 站点 CRUD；config_store.py:62-98 原子写+时间戳备份+copy2，:101-116 公开视图仅 has_api 不泄露 api.headers；写前 _WRITE_LOCK 仅线程锁，API 固定 --workers 1（docker/entrypoint.sh:39-43）。insight：main.py:1561-1842 管理员用户/站点/统计/操作日志；创建/重置支持 Idempotency-Key（app/idempotency.py；test_wp9_idempotency.py:73,116,150,211,253,294,329,389,450,509,552），临时密码仅首次返回；管理员不能禁用/降级自己（test_accounts_api.py:222）；admin/sites 代理 news 并透传 422（test_accounts_api.py:415） | news：test_config_store.py:60 不泄漏 headers、:67 增改删保留未知键+备份、:97/:130 管理标记、:168 bind mount 回退、:184 重复/未知更新；test_wp10_security.py:229-329 422/异常脱敏+admin 路由鉴权。insight：test_accounts_api.py:180 用户管理/角色守卫、:242 站点/统计/操作日志、:409/:415 代理错误；test_wp9_batch_delete.py:89-440 | **部分**：news 站点 CRUD **无 Idempotency-Key/If-Match/审计日志**，多进程下线程锁失效（当前单 worker 缓解）；配置备份无权限收紧/保留期；无并发写/丢失更新测试。insight 管理用户**无 DELETE /users**（只能禁用），无自助注销/导出；无并发 site 写测试。 |
| 日志/错误脱敏 | news analysis_contract.sanitize_error_summary/sanitize_log_text；app.py:261-308 统一错误信封、422 只回 loc/type/msg 且脱敏 input/ctx/url；insight app/telemetry.py:107 redact_text；app/wire.py:376,382 /v1/* no-store + 统一 error envelope | news test_wp10_security.py:24-656（28 项：header/引号/JSON/Proxy-Authorization/URL query/422 canary/日志脱敏）；insight test_wp10_security.py:74,82,88,96,107,494,522,537,556；test_wp9_error_envelope.py:93,143,291,315,343 | **通过**；残余：news 管理端异常文本可能含本地路径（历史 S8 未改；HTTP 返回固定文案）；归档下载未加 X-Content-Type-Options: nosniff（历史 S8 未改，app.py:526-535 仅 Content-Disposition/X-Archive-SHA256）。 |
| 用户数据导出/删除 | insight 收藏删除（含批量幂等）、浏览历史清空/单删、搜索历史单删/清空、个人资料 PATCH、偏好 PUT（main.py:1221-1559）；管理员 status=disabled 并撤销会话（:1660-1691）；retention 删除旧文章派生数据/会话/操作日志/幂等键。**无自助账号删除、无数据导出接口**（grep delete_user/export 于 main/accounts 无匹配） | test_wp9_batch_delete.py:89,153,197,235,291,317,361,409,440；test_accounts_api.py:134 个人数据隔离、:180 管理；test_search_history_api.py；test_wp10_security.py:188 prune 清理审计/会话 | **缺失**：WP8 要求用户数据导出/删除回归；当前仅部分删除，无账号级删除/导出策略与测试。需产品/合规定义最小实现并补 API 级测试。 |
| 备份访问边界 | news docker-compose.yml:124-126 仅 API 挂 .gitignore:120 /backups/ 与 .dockerignore:47 backups；无 backuple 下载路由；config_store._write 用 shutil.copy2（继承源权限，未显式 0600），无清理；retention.py:106-149 备份 chmod 0600、拒绝主库/侧车/archive_trash 目标（test_wp10_retention.py:330）。insight 无备份目录/接口；web/app 无 backup 路由 | news test_config_store.py:67,182 备份存在；test_wp10_retention.py:330 路径拒绝、:449 删前删后校验、:131 备份含删除前行 | **部分**：配置备份含 api.headers 凭据且无 0600/保留期/访问审计；无权限测试。 |
| 归档下载/静态产物 | news app.py:511-536 需鉴权；article_archive.py:385-401 get_archive 用 resolve()+is_relative_to(root) 防穿越；Content-Disposition attachment + RFC5987；缺 nosniff。Web deploy/nginx.conf.template:52-56 安全头+CSP；:18-24 条件注入 service key | test_article_archive.py（57 项组合运行含归档）；web tests/nginxTemplate.spec.ts:75-116 花括号/map/compose/body size | **通过（附残余）**；无真实 nginx -t（历史也缺）；无归档 nosniff 测试。 |

### 3.2 Android 客户端安全（静态与既有测试）

- 网络：AndroidManifest.xml:10,16,19 allowBackup=false、networkSecurityConfig、usesCleartextTraffic=false；res/xml/network_security_config.xml 只信任 system 锚点、禁明文；HttpsOnlyInterceptor.kt 每次请求（含重定向目标）强制 HTTPS（兼容 API 21-23）。
- 凭据隔离：AuthInterceptor.kt 仅向 API 主机注入 Bearer；外部主机/重定向外部/登录改密登出路径不注入、外部 401 不触发登出（AuthInterceptorTest.kt:31,45,53,68,79,91 共 7 项，WP0 XML failures=0）。
- 本地存储：Token/用户存 MODE_PRIVATE SharedPreferences（Prefs.kt:11-21），退出/401/切换账号清理 token、user、搜索历史、通知基线（PrefsSessionTest.kt:128,251,280,300）；**未用 Keystore 加密**（注释明示后续可加），allowBackup=false 降低风险。
- 管理写规则：AdminWriteRules.kt:164-171 list_url 校验（仅 http/https/长度）；AdminWriteRulesTest.kt 14 项、AdminAccessStateTest.kt 4 项（403/401 保留权限拒绝并阻止后续写），WP0 XML failures=0。

### 3.3 缺失失败路径测试清单（最小补充）

1. SSRF 端到端：fetch_html/extract_article/fetch_json 公网 URL → 302 → 私网/link-local（169.254.169.254、::1）被拒；mixed A 记录（1 公网+1 私网）被拒；代理/NO_PROXY 分支下未代理跳的钉扎失败。
2. 浏览器回退：Playwright 每个请求/WebSocket 重新校验单测（mock request），并把无法钉扎 DNS 的已知残余写入风险测试/文档。
3. 管理：news config_store 多进程并发写/丢失更新、备份文件权限（0600）与保留策略、重复 POST 幂等；insight admin/sites 并发写与上游 5xx。
4. 数据删除/导出：账号删除/导出（若实现）；retention 对每个用户数据表的覆盖断言须包含“生效后用户 API 不可再读到已删数据”。
5. 迁移/备份：迁移中途异常回滚、迁移前备份、v14 库由旧二进制读取、备份恢复到新目录后启动 API/冒烟、retention 删除前后校验失败路径（已有部分 test_wp10_retention.py:400,449）。
6. 资源：慢读者导致 WAL checkpoint 饥饿、FD/worker 上限饱和下的 503/回退；compose 资源限制断言。
7. 认证：news REQUIRE_AUTH=1 的 /v1/admin/sites 与错误 key 组合（api_smoke 仅覆盖 articles/jobs 无 key 401）；insight 锁定并发竞争、限速边界（部分已有 test_accounts_api.py:65、test_wp9_error_envelope.py:245）。
8. Web/Android：真实 nginx -t/CSP 响应头 E2E；Android release 构建 networkSecurityConfig 实际生效与 Keystore/SharedPreferences 风险确认（当前仅 JVM 单测）。

## 4. 迁移 / 备份恢复 / 回滚

| 项 | 证据 | 状态 |
| --- | --- | --- |
| news v13→v14 迁移 | news_crawler.py:72 SCHEMA_VERSION=14；_migrate_schema :1138-1404（user_version+列/索引/触发器早退校验、v14 增 outbox 7 列 + scheduler_state 3 列 + dead 索引 + dead_at 回填）；init_db :1440-1459 在 BEGIN IMMEDIATE 内迁移、异常 rollback；_ensure_wal :1407-1437 并发首启重试 | **通过** |
| news 迁移测试 | test_wp2_outbox_413.py:492 fresh v14 列/索引/默认值、:529 v13 标记库重建索引/回填 dead_at、:574 真 v13 旧表 ALTER；test_wp3_migration.py:69 v12→当前幂等+可只读；test_v12_hardening.py:63 v11→当前；test_content_dedupe.py:334,587 v10→当前；本轮 57 项相关测试 exit 0 | **通过** |
| news 迁移缺口 | 迁移前无自动 SQLite 备份（init_db 直接改库）；无 downgrade/旧二进制读取 v14 自动化测试（仅 AGENTS 声明）；无迁移中失败注入回滚测试；大库迁移时间/锁持有未测 | **缺口** |
| insight 迁移 | app/db.py:1111 init_db 顺序 SCHEMA_SQL→:1288 _migrate_columns（_ADDED_COLUMNS 显式补列）→_POST_MIGRATION_SQL；无 user_version（除 _NORM_VERSION 清 norm）；只读缺表/列/索引 fail-fast（_missing_schema）；更老、无 content_length 的库不支持 | **通过（附边界）** |
| insight 迁移测试 | tests/test_wp3_migration.py:41 幂等 additive 保留 norm version、:109/:127 只读缺表/列明确失败、:146 完整 schema 只读 no-op；test_search_history_api.py:540,558,597,623；test_wp8_insight.py 只读缺索引；本轮 87 项测试含这些文件 exit 0 | **通过** |
| insight 迁移缺口 | 无版本号，结构漂移靠每次启动检查修复；无迁移前备份/降级测试；旧镜像读新库未自动验证；_NORM_VERSION 升级清空归一列的大表成本未测 | **缺口** |
| 删除前备份（news retention） | retention.py:106-149 SQLite Online Backup API + quick_check + 0600；:152-168 删后校验；:346-418 run_maintenance 删除前必先备份、删后复核、失败携带 backup 路径；:430-517 CLI 默认 dry-run、--apply 必须 --yes、缺库返回 2；test_wp10_retention.py:104,131,194,254,320,330,400,449 覆盖 | **通过（仅针对 retention 工具）**；本轮未执行 apply/删除 |
| 恢复与演练 | 仓内**无恢复脚本/命令**；test_wp10_retention 只验证备份可 sqlite 打开并计数，未恢复成新库后启动/查询/冒烟；无 exit code 约定的演练脚本；无当前周期隔离备份恢复演练记录。历史 wp11-production-rollout-report.md:111 等提到 2026-12-31 回滚/备份证据位于 E:/newsdocker/backups（历史，本轮未读取/核验） | **缺失（阻止发布门）**；需新增隔离恢复脚本（SQLite backup → 新目录 → API 冒烟/计数比对，输出退出码与 JSON 证据）并在 RC 前演练 |
| 回滚/旧镜像兼容 | 迁移均 additive；不自动 downgrade；news 声明旧二进制可读 v14 但无测试；compose 镜像标签为可变本地标签（news-crawler:local、news-insight:0.1.0、insight-web:local），无 digest；WP9 尚未产出当前版本 manifest/digest | **部分**：需 WP9 在隔离 RC 执行旧镜像读新库、备份恢复、rollback 演练并记录 |
| 镜像构建可复现 | news Dockerfile:12 python:3.12-slim@sha256:5e2bdb1b… + constraints；insight Dockerfile:5 python:3.12-slim@sha256:aa943ce4… + --require-hashes + verify-models；web Dockerfile:2,18,27 node/nginx digest；android wrapper sha256 固定；**本轮未执行 docker build/容器冒烟** | **未测**（静态通过） |

## 5. 资源与保留（策略/默认值/dry-run/测试）

### 5.1 资源上限与 SQLite

| 项 | 当前证据 | 状态/差距 |
| --- | --- | --- |
| 容器 CPU/RAM/PID/FD 限制 | 三份 docker-compose.yml 全文（news 138 行、insight 180 行、web 29 行）均无 mem_limit、cpus、pids_limit、ulimits、deploy.resources；news Dockerfile 无 USER（默认 root）；insight USER insight(uid 10001)；web 官方 nginx 默认 | **缺失（P0）**：无法在容器层防 OOM/FD 耗尽；建议为 crawler/scheduler/api/insight/web 设置内存/CPU/PID/nofile 上限与健康检查（news API 已有 healthcheck :131-136）。 |
| Worker 上限 | news：NEWS_JOB_WORKERS 默认 1（settings.py:63 max(1,…)，无上限），uvicorn 固定 --workers 1（docker/entrypoint.sh:43）；crawler --workers 默认 0→配置默认 16（news_crawler.py:5633,5939，无上限；每线程 Chromium 200–300MB）；NEWS_MAX_PENDING_JOBS 默认 50。insight：ANALYZE_CONCURRENCY 100（clamp 1–200，settings.py:408）、LLM_MAX_CONCURRENCY 100（1–200，:256）、STAGE_WORKER_CONCURRENCY 1（1–64，:602-603）、STAGE_CLAIM_BATCH 4、INSIGHT_API_WORKERS compose 8（:170）、ANALYZE_MAX_PENDING_JOBS 50（:426）、NEWS_DETAIL_CONCURRENCY 16（1–64，:412）、NEWS_SOURCE_MAX_CONCURRENCY 2（:414） | **部分**：crawler workers 与 NEWS_JOB_WORKERS 无上限；资源隔离参数未实测；无 FD 上限与观测基线。 |
| 请求/响应体积 | insight INSIGHT_MAX_BODY_BYTES 8MiB（settings.py:564-566）、nginx client_max_body_size 9m（nginx.conf.template:28）、STAGE_RESULT_MAX_BYTES 65536（:605-606）、STAGE_CACHE_MAX_BYTES 64MiB/10000 条（:615-622）、query cache 256 条（:643-647）；news 解压/响应有上限（url_extract.py:957-1032 _check_size/_bounded_decompress），OUTBOX_MAX_BATCH_BYTES/EVENT_BYTES 6MiB（compose :68-69） | **部分**（HTTP 有界；磁盘无总量上限） |
| SQLite busy/WAL/checkpoint | news DB_BUSY_TIMEOUT_MS=30000（news_crawler.py:71,1443）、WAL 切换幂等重试（:1407-1437）、读查询 mode=ro；insight db.connect busy_timeout 30000 + mmap_size=268435456 + WAL 失败降级只读（app/db.py:1074-1109）；insight 仅 vacuum() 调 PRAGMA wal_checkpoint(TRUNCATE)（db.py:3528-3532）；全仓无显式 wal_autocheckpoint/定期 checkpoint 配置（grep 仅基准脚本与 vacuum 出现 checkpoint） | **部分/缺口**：依赖 SQLite 默认 auto-checkpoint（1000 页），无慢读者/checkpoint starvation 策略与测试；计划明确要求 WAL checkpoint/备份/busy 一起测试。 |
| 测试 | test_fr_wp1_characterization.py:510,549 busy_timeout claim/ack；test_wp10_retention.py:104 dry-run 只读；test_jobs_prune.py:208 短 busy_timeout、:233 只读跳过 prune；test_search_history_api.py:211,238,265,289 只读/忙 503 | **部分**（缺 checkpoint/资源饱和/慢读者测试） |

### 5.2 Retention 策略与默认值（本轮未执行任何删除）

| 数据/表 | 策略与默认值（当前文件） | 自动/手动、dry-run | 测试覆盖 | 状态 |
| --- | --- | --- | --- | --- |
| news article_archives/归档文件 | article_archive.py:33 保留 365 天；:439 prune_expired_archives 移入 archive_trash/{YYYYMMDD}/（非硬删）；由 news_crawler.py:5701（每轮 run 末尾）与 news_api/jobs.py:100（JobManager cleanup）自动调用 | 自动移入回收目录 | test_article_archive.py（本轮 57 项含） | **通过（策略）**；孤儿文件不在 prune 视野（历史已披露） |
| news archive_trash | retention.py:48 默认 90 天；:287-343 按日期目录硬删，跳过 symlink，检查 is_relative_to(root) | **仅手动** python retention.py --apply --yes；默认 dry-run | test_wp10_retention.py:104,194,254,320,330,400,449 | **部分**：需审批；当前无自动清理→磁盘增长风险 |
| news crawl_runs/crawl_run_sources | retention.py:47 默认 180 天；删终态 run + 子表 | 仅手动（dry-run 默认） | 同上 | **部分** |
| news article_outbox | retention.py:49-50 delivered/dead 默认 0（禁用），显式给天数才删；保留 pending/inflight | 仅手动、默认关闭 | test_wp10_retention.py:104,194；test_wp2_dead_replay.py:186 | **通过（保守默认）**；默认无界增长，需对账水位确认后启用 |
| news crawl_jobs | jobs.py:26-30,83-95 完成作业保留 30 天自动清理（启动及每小时最多一次） | 自动 | test_job_cleanup.py（本轮 57 项含） | **通过** |
| news 配置备份 | config_store.py:64-68 每次 admin 写生成 sources_local_<ts>.json，无清理/保留期；权限继承源文件 | 无策略 | test_config_store.py:67,182 仅备份存在 | **缺失**：需保留期/权限/清理策略（先 policy+dry-run，删除需审批） |
| insight 分析结果与派生表 | settings.py:416 RETENTION_DAYS=90（0=永久）；db.py:3284-3520 单事务内按子表→主表删 article_tags/extractions/article_checklists/favorites/browse_history/notifications/notification_reads/article_embeddings/article_value_scores/embedding_backfill_state/stage_cache/near_duplicate_hints/analyzed_articles/runs/analysis_jobs/llm_attempts/llm_stage_events 及 analysis_article_inputs/analysis_stage_runs/analysis_stage_results/ingest_events/analysis_runs/operation_logs/sessions，保护活跃 stage 与保留期内投影 | **自动**：main.py:650（启动）、main.py:2031（分析后）、jobs.py:355（job 成功后）、__main__.py:260,303；prune.py:16,37-44 提供只读 dry-run（不 init_db）；prune --vacuum 可选 | test_jobs_prune.py:142,184,233,257,262,460；test_wp10_security.py:115,154,171,188,346；test_wp9_batch_delete.py:409,440；test_wp9_idempotency.py | **部分（与计划约束冲突）**：运行时自动硬删除，**删前无备份、无人工审批**；建议默认只 dry-run/需显式 opt-in 或至少自动备份+审计记录（需 lead/业务决策；本轮不执行删除） |
| insight 其他保留 | settings.py:419-423 ingest seq 180d、用户搜索历史 180d；:560-561 worker heartbeat 7d；ANALYSIS_SHADOW_RETENTION_DAYS 7d、EXTRACTION_SHADOW_RETENTION_DAYS 7d；idempotency TTL 24h；stage_cache TTL 7d/10000 条/64MiB；query embed cache TTL 300s/256 条 | 自动清理（prune/stage_cache prune/过期查询） | test_wp10_security.py:115-220；test_wp7_cache.py；test_jobs_prune.py | **通过（参数有界）**；仍需生产基线实测磁盘 |

**Plan 约束核对**：计划全局约束“任何删除/retention 只生成 policy 和 dry-run，需独立审批后才可实施”。本轮只读核查未执行任何 retention/删除/备份；发现 insight 运行时自动硬删除与 news 自动归档移入 trash/自动清 job 属现有默认行为，需在发布前由 lead/owner 明确批准或在 RC 配置中关闭/改 dry-run（不偷改现有生产行为）。

## 6. 最小修复建议与优先级（可执行差距清单）

| 优先级 | 差距 | 最小修复（仅建议，不代改） | 验收证据 |
| --- | --- | --- | --- |
| **P0/阻止** | 供应链离线门禁 EOL 不可复现（news exit 1；insight 依赖未提交改动） | 1) 两仓哈希校验统一对 LF 字节/git blob 计算；2) news/.gitattributes 增 docker/constraints.txt -text（及所有被哈希文件）；3) 以 LF 重生成 wp10-news-sbom.cdx.json（constraints_sha256=a59d06…），确认 insight SBOM/.gitattributes 提交；4) CI 在 Linux 干净 checkout 复跑 | 干净 Linux clone/Windows LF worktree 下两脚本 exit 0；test_supply_chain/insight test_repo_passes_supply_chain_check 通过；git status 不含未提交并发修改 |
| **P0/阻止** | 备份恢复/回滚无当前演练脚本与退出码 | 新增只读/隔离恢复脚本（news/insight）：对 retention.py/正式备份产物做 SQLite backup 恢复至新目录→integrity_check→表/行计数比对→启动 API/只读查询冒烟，输出 JSON+退出码；在隔离目录演练一次并保存证据；发布前对 RC 做旧镜像读新库/回滚 dry-run | 脚本 exit 0/非零契约、原始日志、恢复后 smoke 输出；当前无此证据 |
| **P0/阻止** | 资源上限缺失、news 容器 root | 三份 compose 增加 mem_limit/cpus/pids_limit/ulimits.nofile 及健康检查；news Dockerfile 增非 root USER 并确保 /app/data、/app/backups 权限；为 news --workers/NEWS_JOB_WORKERS 加显式上限；添加 compose 静态断言测试 | compose 渲染验证 + 资源基线/健康检查证据 |
| **P1** | 自动硬删除与审批门冲突 | 保留 --dry-run 为默认；为 insight 启动/分析后自动 prune 加显式开关（是否维持默认需 lead 批准）与删前备份/审计；news archive_trash/config 备份/outbox 制定保留策略（先 policy+dry-run，执行需审批） | policy 文档 + dry-run 报告 + 测试 |
| **P1** | 残余 CVE/许可证 | pillow 记录 owner 风险接受与可达性（或升级）；echarts 评估升级 6.1.0 或写明不可达依据与接受人；web/android 增加仓内 LICENSE/NOTICE 与 SBOM/SCA CI 门禁；RC 前只读网络重扫并记录时间 | 新 SCA JSON、风险登记、CI job 日志、LICENSE/NOTICE |
| **P1** | 用户数据导出/删除缺口 | 定义并实现最小自助账号删除（撤销会话、清理/匿名化个人表）与数据导出（或书面说明不支持并给 retention 覆盖）；补 API 级测试 | 端点测试、审计日志、文档 |
| **P1** | 管理 CRUD 并发/审计/备份边界 | news admin sites 增 If-Match 或 Idempotency-Key（可选）、操作审计日志、备份文件 chmod 0600 + 保留策略 + 多进程写测试；insight 管理站点并发测试 | 单测（并发/权限/重放）+ 代码行 |
| **P1** | 缺失失败路径测试 | 按 §3.3 优先补：SSRF 端到端 redirect→private/mixed DNS、news REQUIRE_AUTH admin、迁移失败回滚/迁移前备份、旧二进制读 v14、checkpoint starvation、真实 nginx -t/安全头 | 每个缺口一个失败路径测试 + 命令/exit code |
| **P2** | 归档响应 nosniff / 错误边界 | /v1/archives/{id} 增 X-Content-Type-Options: nosniff（并评估强制 text/plain），测试断言；统一 news 管理异常固定文案 | 测试断言 + 响应头证据 |
| **P2** | 客户端 Token 本地保护 | Web 评估 HttpOnly Cookie/短 TTL（需契约变更）或明确 localStorage 风险接受；Android 评估 EncryptedSharedPreferences/Keystore（依赖/兼容评估）；补威胁模型与测试 | ADR/风险接受 + 测试 |
| **P2** | 明确 WAL checkpoint 策略 | 在 news/insight 连接或维护任务配置 wal_autocheckpoint/定期 wal_checkpoint(PASSIVE/TRUNCATE) 并用慢读者/长事务测试验证 | WAL size、checkpoint 时长与测试 |

## 7. 残余风险与不可验证边界

1. **未联网重扫**：未调用 OSV/npm audit/任何外部漏洞库（只做离线核对）；wp10-sca-results.json 的 Web 16 修复/1 残余、insight pillow 1、Android 0 均为 2026-12-31 历史扫描，当前仅按锁定版本与代码可达性核对；“当前无新增 CVE”**未测**。
2. **未构建镜像/未起容器**：未执行 docker build、docker compose config/up、nginx -t、容器冒烟；Dockerfile digest/依赖锁定仅静态核验；镜像可复现性与真实资源峰值**未测**。
3. **未运行 Android Gradle/设备**：仅引用 WP0 当前 XML（JVM 单测 failures=0）与静态代码；未重跑 ./gradlew、未做 lint/assemble/真机/模拟器；无 dependency locking/verification 验证。
4. **未执行备份恢复/回滚/迁移/删除**：所有迁移/retention 仅读源码与测试；无生产/隔离库实际迁移、恢复、回滚演练证据（旧 WP11 演练在历史报告且指向 E:/newsdocker，本轮未触碰）。
5. **浏览器回退 DNS rebinding、代理路径 rebinding**：文档化残余风险，受 Playwright/环境代理机制限制无法离线验证，需出口网络策略/真实网络测试兜底。
6. **未读取敏感材料**：未打开 .env、sources.local.json、生产 DB、真实正文/用户数据；无法验证生产密钥权限/轮换与实际保留策略执行。
7. **并行编辑导致漂移**：审计期间其他 agent 在 worktree 写入未提交改动（见文首），最终快照 news 门禁失败、insight 通过依赖未提交 SBOM 修改；这些改动未经独立 review/提交，不能作为 RC 结论。
8. **insight 自动 prune 与计划审批门冲突**：属策略/产品决策，需 lead/owner 明确；本报告只标记不修改。

## 8. 关键证据索引

- 历史：E:/news/docs/implementation-reports/wp10-sca-results.json、wp10-lxml-cve-fix-report.md、wp10-web-cve-fix-report.md、wp10-review-final.md、wp10-{news-licenses,web-sbom-after,android-sbom}.md、wp10-{news,insight,web,android} SBOM cdx.json、wp11-production-rollout-report.md:111、wp0-open-issues-2026-12-31.md:40（OPEN-10 未做恢复演练）。
- 当前 WP0 基线：E:/news/.local/fast-release-2027-01-01/wp0/*（gate-summary.txt、insight-pytest.log、insight-supply-chain-retest.log、TEST-*.xml、recheckout_lf.py）。
- news（worktree 相对路径）：pyproject.toml:18、docker/constraints.txt:5、uv.lock:422、scripts/check_supply_chain.py、regression/{test_security_hardening,test_wp10_security,test_wp10_retention,test_wp3_migration,test_wp2_outbox_413,test_config_store,test_supply_chain,test_job_cleanup,test_article_archive}.py、gne/netguard.py:14-75、url_extract.py:148,161,171,258,292,408,1100、news_api/{app.py:88-111,142-149,261-308,511-536,634-709; config_store.py:45-49,62-98,101-116}、news_crawler.py:72,1138-1459,5633,5701、retention.py:47-52,106-168,171-343,346-418,430-517、article_archive.py:33,385-401,439、docker/entrypoint.sh:39-43、docker/Dockerfile、docker-compose.yml、docs/implementation-reports/wp10-news-sbom.cdx.json。
- insight：requirements.lock:694、docs/supply-chain/{insight-sbom.cdx.json,insight-licenses.md}、tools/check_supply_chain.py:71,360,475-480、app/{auth.py:21-36,127-164; accounts.py:207-301; main.py:68-69,77,758,1015-1100,1221-1842; db.py:1074-1109,1111,1288,3284-3532; prune.py:16,37-44; telemetry.py:107; settings.py:256,408,416-429,560-647}、tests/{test_wp10_security,test_accounts_api,test_wp9_idempotency,test_wp9_batch_delete,test_wp9_error_envelope,test_jobs_prune,test_wp3_migration}.py、docker-compose.yml、Dockerfile。
- Web：package.json:26-27,76-78、package-lock.json:2327,2789,2988,3067,3720,3856,4152,4838、deploy/nginx.conf.template:7,18,28,52-56、src/views/AdminView.vue:12-14,129,154、src/stores/auth.ts:100,200、src/api/http.ts:198-205、tests/nginxTemplate.spec.ts:75-116、README.md:194、Dockerfile、.github/workflows/ci.yml。
- Android：AndroidManifest.xml:10,16,19、res/xml/network_security_config.xml、app/src/main/java/com/xmsb/app/data/local/Prefs.kt:11-21、.../data/remote/{AuthInterceptor.kt,HttpsOnlyInterceptor.kt}、.../ui/admin/AdminWriteRules.kt:164-171、gradle/wrapper/gradle-wrapper.properties:4、gradle/libs.versions.toml、app/src/test/**/{AuthInterceptorTest,PrefsSessionTest,AdminWriteRulesTest,AdminAccessStateTest}.kt、docs/implementation-reports/wp10-android-sbom.md。
