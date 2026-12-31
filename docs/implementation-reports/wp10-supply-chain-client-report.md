# WP10 客户端供应链加固实施报告（Web / Android）

- 任务：`tree=tree-3415291689184691` / tasks `wp10`、`wp10-supply`、`wp10-report` / 共享任务 `task-25`（owner `wp10-supply-clients`）。
- 实施时点：2026-12-31 19:37–20:00（Asia/Shanghai）。
- 结论：离线可完成的低风险供应链加固已实施——Web 只读 CI、Web Docker 基础镜像 digest 固定、Android Gradle Wrapper 官方 SHA-256、Web/Android 离线 CycloneDX SBOM 与许可证清单；Web 全部门禁通过，Android 指定命令全量重跑通过（首轮出现 1 次测试超时 flake，已记录）。未 commit/push/reset/clean，未改业务逻辑/后端/生产配置，**未触碰生产**。

## 1. 开工基线与边界

| 仓库 | 分支 | HEAD | 开工 dirty 条目数 | 本轮涉及路径 | 说明 |
| --- | --- | --- | ---: | --- | --- |
| `E:/insight-web` | `fix/nginx-api-key-passthrough` | `397533e81b5e81cf504fbafe41635130d4744753` | 83 | `Dockerfile`（改）、`.github/workflows/ci.yml`（新增） | `package.json`/`package-lock.json`/`README.md`/`docker-compose.yml`/`Dockerfile.value-v2` 原有未提交变更均未触碰 |
| `E:/androidapp` | `main` | `97fbf756066fb19da4cd017b01081ae74fbef403` | 78 | `gradle/wrapper/gradle-wrapper.properties`（改） | `app/build.gradle.kts` 原有未提交变更未触碰；`base.apk.1` 未触碰 |

- 全程未运行 `npm run lint`（其带 `--fix`）；ESLint 使用只读命令 `npx --no-install eslint . --ext .ts,.vue`。
- 每次 Web/Android 测试命令均以 PowerShell 大小写不敏感方式移除全部代理变量（包括 `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY`/`NODE_USE_ENV_PROXY` 及小写变体），未配置任何真实 LLM/生产密钥。
- 未打开、打印或提交 `.env`、`sources.local.json`、数据库正文、用户信息、token/Cookie；`.env.production` 仅检查了键名（见 §2.2）。
- 未连接设备、未调用 adb、未运行 instrumented/AVD 测试；未下载模型、未上传制品、未启动/重启容器。

## 2. 变更明细

### 2.1 Web：新增只读 CI

- 新增 `E:/insight-web/.github/workflows/ci.yml`（此前仓库无 `.github` 工作流）。
- 触发：`push` 到 `main`/`master`、`pull_request`、`workflow_dispatch`；`permissions: contents: read`；`concurrency` 取消同 ref 旧任务；`timeout-minutes: 20`。
- 步骤（Node.js 22，npm 缓存）：
  1. `npm ci`
  2. `npm run test`（Vitest）
  3. `npm run typecheck`
  4. `npx --no-install eslint . --ext .ts,.vue`（只读，无 `--fix`）
  5. `npm run lint:style`（stylelint 只读）
  6. `npm run build`
- 未配置 `secrets`、写权限、`pull_request_target`、`upload-artifact` 或任何部署/生产步骤。YAML 已用 PyYAML 解析校验，`jobs.verify` 与 6 条 run 命令正确解析。
- 该 CI 不运行 E2E/Playwright（需要浏览器与假服务）与 Docker 构建，避免在门禁中引入网络/制品上传；如后续需要，可另开 job。

### 2.2 Web：Dockerfile 基础镜像 digest 固定

- 通过本机 Docker（server `29.9.3`）只读执行 `docker image inspect <image> --format '{{json .RepoDigests}}...'`，得到：

| 镜像 | 本机 RepoDigest（linux/amd64） | 应用位置 |
| --- | --- | --- |
| `node:22-alpine` | `sha256:1314fb30ec37592d5845e5a160d522c0e680972aa534549940b8d73bde88481a` | `Dockerfile:2`（build 阶段） |
| `nginx:1.27-alpine` | `sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10` | `Dockerfile:18`（certs 阶段）与 `Dockerfile:27`（运行阶段） |

- 已把三处 `FROM` 改为 `镜像名@sha256:<本机 RepoDigest>`；未运行 `docker build`/`docker compose build`（本任务测试范围为 npm 门禁，避免联网拉取依赖与生成镜像制品）。**多架构与真实构建尚未验证**。
- `Dockerfile.value-v2` 为既有无 digest 基础镜像（旧静态产物镜像，引用私有/占位 registry 基镜像），本机无法 inspect；未改动，列为待 owner 决定“固定 digest 或退役”。
- `.dockerignore` 复核：排除 `node_modules`、`dist`、`coverage`、`deploy/certs`、`backups`、`.local`、`.git`、`.env*`，仅保留 `.env.production`。仅检查 `.env.production` 键名：`VITE_APP_TITLE`、`VITE_API_BASE_URL`（均 `VITE_*`，无其它键；未读取/记录值）。注意：`E:/insight-web/.env` 本身在工作区存在且位于 git index 中（本轮未打开），`.dockerignore` 已排除它不会进入镜像；建议 owner 复核该 tracked 文件是否仅含非敏感前端变量。

### 2.3 Android：Gradle Wrapper 校验和

- 在 `E:/androidapp/gradle/wrapper/gradle-wrapper.properties` 的 `distributionUrl` 下新增：
  `distributionSha256Sum=7a00d51fb93147819aab76024feece20b6b84e420694101f276be952e08bef03`
- 来源：Gradle 官方分发校验文件 `https://services.gradle.org/distributions/gradle-8.12-bin.zip.sha256`，2026-12-31 19:46（Asia/Shanghai）经 `curl.exe` 两次获取（默认环境代理与 `--noproxy '*'` 直连）结果一致；响应原文保存于 `E:/news/.local/wp10/client/gradle-8.12-bin.zip.sha256.txt`。本机仅有已解压的 `~/.gradle/wrapper/dists/gradle-8.12-bin/.../gradle-8.12`（及 `.ok` 标记），未保留原始 zip，故未做本地 zip 复算；未臆造哈希。
- 后续在新机器/CI 首次下载 `gradle-8.12-bin.zip` 时 Wrapper 将按该值校验；本轮本机缓存已就绪，未触发重新下载校验。使用新配置的 `gradlew.bat` 已成功执行依赖解析、单测与 lint 多次。

### 2.4 Android：dependency verification / locking 评估（未启用）

- 现状：仓库无 `gradle/verification-metadata.xml`、无 `gradle.lockfile`/`*.lockfile`；版本目录 `gradle/libs.versions.toml` 已固定所有直接依赖版本（无 `+`/SNAPSHOT/动态版本）。
- 结论：**不新增严格 dependency verification 或 locking**，原因：
  1. 本机 Gradle 缓存仅含 Windows 侧解析产物；离线生成的 `verification-metadata.xml` 会缺少 Android CI（ubuntu-latest）所需的平台分类器/工具产物（如不同 OS 的 lint/AGP/原生依赖），严格校验会导致 CI 因“缺少校验条目”失败。
  2. 生成完整 metadata 需要联网/在 Linux CI 跑 `--write-verification-metadata`，并需要后续依赖升级流程维护；当前任务要求不破坏现有构建且不联网下载制品。
  3. Dependency locking 会改变解析约束并要求持续生成 lockfile；当前版本目录已显式固定直接版本，离线 SBOM 已固化解析结果，未达到必须改构建脚本的风险阈值。
- 建议后续（需网络/CI 写入权限）：在 Linux CI 单独任务运行 `./gradlew :app:dependencies --write-verification-metadata sha256` 生成并人工审查 `gradle/verification-metadata.xml`，再将 `dependency-verification=strict` 与 lock 更新流程纳入 PR；本轮只读解析与 SBOM 可作为基线。

### 2.5 离线 SBOM 与许可证清单

生成文件（均在 `E:/news/docs/implementation-reports/`，未写入 `node_modules`）：

| 文件 | 内容 | 大小/摘要 |
| --- | --- | --- |
| `wp10-web-sbom.cdx.json` | Web CycloneDX 1.5，492 个组件、完整依赖边（root + 各包）、lock `integrity` 哈希 | 540,807 bytes；SHA-256 `58E45070FB538929D27A9728B654B55C27DA18131F3F15516002B61600059537` |
| `wp10-web-sbom.md` | Web 许可证/直接依赖汇总与局限 | 4,096 bytes；SHA-256 `ADBF4A410D0C90943FC8AE51FBFD87D1B87E871DBED61157F71DF5CCCA18DFA6` |
| `wp10-android-sbom.cdx.json` | Android CycloneDX 1.5，118 个组件、直接依赖边、107 个缓存 artifact SHA-256 | 146,984 bytes；SHA-256 `97598F0BCBD3114169233827C8B35924B1E5690EDDC32289206B2F47276652E3` |
| `wp10-android-sbom.md` | Android 许可证/直接依赖汇总与局限 | 5,196 bytes；SHA-256 `3DCD6BC94F0D1FE20F1551256C2F804F91B44D62488132DB73AFA523317712E1` |

#### Web SBOM 要点

- 来源：`E:/insight-web/package-lock.json`（lockfileVersion 3）与 `package.json`，纯离线解析，未联网。
- 492 个第三方安装条目（97 生产 / 395 仅开发），对应 479 个唯一 `name@version`（9 个包嵌套多路径重复共 13 条，SBOM 以路径后缀区分 `bom-ref`）；根直接依赖 36 个（生产 8 / 开发 28）。根直接依赖 36 条全部解析到依赖边，35 条可选/peer 引用未解析（不计边）。
- 许可证分布：MIT 399、ISC 22、Apache-2.0 20、BSD-2-Clause 16、MPL-2.0 14、BSD-3-Clause 7、BlueOak-1.0.0 5、0BSD 3、MIT-0 3、CC0-1.0 1、PSF-2.0 1、Python-2.0 1；无未知、无 GPL/AGPL/SSPL。MPL-2.0 14 个均为构建/测试工具（axe-core/@axe-core/playwright、lightningcss 多平台包），需按文件级 copyleft 保留许可证与修改声明。
- 局限：许可证来自 lock 元数据，不是许可证原文法律意见；未做 CVE/SCA（需漏洞库/网络）。

#### Android SBOM 要点

- 来源：离线 Gradle 解析（`-I print-resolved.gradle :app:printResolvedDeps --offline --no-daemon`，覆盖 release/debug 的 runtime/compile 与 debug unitTest/androidTest 的 runtime/compile 配置）+ 本机 Gradle 缓存 POM（缺失 license 时递归 parent POM）。
- 118 个已解析组件（运行期/编译 103、测试 15），30 条直接声明依赖；107 个组件带本机缓存 jar/aar 的 SHA-256，其余 11 个为无 jar/aar 的 BOM/POM-only 模块（未伪造哈希）。
- 许可证分布：Apache-2.0 115、BSD-3-Clause 2（`org.hamcrest:hamcrest-core:1.3`、`org.hamcrest:hamcrest-library:1.3`，测试）、EPL-1.0 1（`junit:junit:4.13.2`，测试）；**应用运行期组件全部为 Apache-2.0**，非 Apache 许可仅测试依赖、不随 Release APK 分发。
- 构建工具链：Gradle Wrapper 8.12（本轮补校验和）、AGP 8.7.3、Kotlin 2.1.0、JDK 21、compileSdk 36 / targetSdk 35 / minSdk 21；工具链插件本身未计入应用组件清单。
- 局限：许可证取自 POM 元数据，未逐包审计 LICENSE/NOTICE 文本；未做 CVE/SCA 扫描。

### 2.6 根目录 `base.apk.1` 记录（未删除）

- 路径：`E:/androidapp/base.apk.1`；大小 51,487,180 bytes；SHA-256 `44B47B93A8257910F99C8EF3365C5096B1D03BA333F684839363196DB94A6D90`；修改时间 `2026-12-26T22:58:15+08:00`。
- 被 `.gitignore:20` 忽略，未入 git；本轮只读检查（ZIP 清单 + 只读解压 AndroidManifest.xml 到 `.local` 后用仓库 `tools/axml_dump.py` 解析），未修改或删除。
- 元数据：`package=com.ruanmei.ithome`、`versionName=9.56`、`versionCode=20009561`、`minSdkVersion=21`、`targetSdkVersion=35`、`compileSdkVersion=36`。判断为 **IT之家参考 APK**（与 README/版本目录中的 IT之家同代兼容性取证一致），不是本应用 `com.xmsb.app` 的构建产物；其具体下载来源/留存/是否移出仓库需 owner 确认，本轮保留原样。

## 3. 测试与门禁结果

### 3.1 Web（代理已清理）

| 命令 | 结果 | 证据 |
| --- | --- | --- |
| `npm run test` | **通过**：41 个测试文件、591 个测试全部通过，17.68s，exit 0 | `.local/wp10/client/web-test.log` |
| `npm run typecheck` | **通过**：exit 0 | `.local/wp10/client/web-typecheck.log` |
| `npx --no-install eslint . --ext .ts,.vue` | **通过**：exit 0（无输出；写入配置前后各执行一次均通过） | `.local/wp10/client/web-eslint-final.log` |
| `npm run lint:style` | **通过**：exit 0（同上前后执行） | `.local/wp10/client/web-stylelint-final.log` |
| `npm run build` | **通过**：`vue-tsc --noEmit && vite build`，exit 0，1.43s；仅有既有 `echarts` chunk >500 kB 警告（507.71 kB minified / 169.39 kB gzip） | `.local/wp10/client/web-build.log` |
| `dist/` 基线比对 | **无变化**：构建前后均为 81 文件 / 1,775,722 bytes；完整文件清单 SHA-256 前后均为 `EE29133E4FB72F61DB505F0061C8FBB1F6CCD5774E18DDDD2F65D9D23D5AE9CF`；`Compare-Object` diff 0 | `.local/wp10/client/dist-before.sha256`、`dist-after.sha256` |

### 3.2 Android（代理已清理；`JAVA_HOME=D:/zulu21.34.19-ca-jdk21.0.3-win_x64`、`ANDROID_HOME=D:/androidstudio/android-sdk`；不连接设备）

指定命令（附加 `--console=plain` 仅控制输出格式）：
`gradlew.bat :app:testDebugUnitTest :app:lintRelease --no-daemon --rerun-tasks`

| 运行 | 命令 | 结果 |
| --- | --- | --- |
| 第 1 次全量 | 上述指定命令 | **失败（1 个测试超时）**：`BUILD FAILED in 3m 32s`，exit 1；203 tests，1 failed（`ProfileViewModelNullSafetyTest > clearHistory_dataNull_isSuccess_clearsLocalList_andNoNpe`，`TimeoutCancellationException: Timed out waiting for 2000 ms`，测试 `awaitUntil` 2s 轮询）；日志 `.local/wp10/client/android-tests-lint.log` |
| 定向复测 | `gradlew.bat :app:testDebugUnitTest --tests "com.xmsb.app.ui.profile.ProfileViewModelNullSafetyTest" --no-daemon --console=plain` | **通过**：`BUILD SUCCESSFUL in 28s`，exit 0；证据 `.local/wp10/client/android-targeted-test.log` |
| 单独 lint | `gradlew.bat :app:lintRelease --no-daemon --console=plain` | **通过**：`BUILD SUCCESSFUL in 26s`，exit 0；证据 `.local/wp10/client/android-lint.log` |
| 第 2 次全量（最终门禁） | 指定命令（`--rerun-tasks`） | **通过**：`BUILD SUCCESSFUL in 3m 22s`，54 tasks executed，exit 0；测试 33 个 XML / **203 tests, 0 failures, 0 errors, 0 skipped**；lint 报告重新生成（2026-12-31T19:57:39+08:00）**0 errors, 382 warnings**；证据 `.local/wp10/client/android-tests-lint-rerun.log` |

- 第 1 次失败发生在 `:app:lintAnalyzeRelease` 并行执行期间（仓库既有 `org.gradle.parallel=true`），该测试用 2 秒轮询等待协程事件；同一测试类单独运行与全量重跑均通过，判定为资源竞争下的时序型 flake，而非本次 wrapper 校验和配置或业务代码变更导致。按任务边界未修改测试/业务代码；建议后续由 owner 评估该测试固定 2s 超时或并行调度（本轮仅记录）。
- lint 结果：**0 errors / 382 warnings**。主要 warning：`HardcodedText` 284、`SetTextI18n` 42、`GradleDependency` 30、`Overdraw` 12、`RtlSymmetry` 4、`UnusedAttribute` 3、`AndroidGradlePluginVersion` 2，其余 `AppBundleLocaleChanges`/`OldTargetApi`/`TooManyViews`/`UselessParent`/`VectorPath` 各 1；均为既有代码/依赖版本提示，本轮未改业务代码。
- Kotlin 编译告警（既有）：`announceForAccessibility` 弃用（多处）与 `ArticleActivity.kt:339` Condition is always true；无编译错误。
- 未运行 `assembleRelease`、未连接真机/AVD、未运行 instrumented 测试；`lintRelease` / `testDebugUnitTest` 均已在离线缓存条件下完成。

## 4. 未完成 / 需联网或授权 / 后续建议

1. **Web Docker 镜像构建未执行**：已基于本机 `docker image inspect` 的 RepoDigests 固定三处基础镜像（linux/amd64），但未运行 `docker build` 验证多阶段构建与新镜像运行；跨架构/远端 registry 可复现性需在构建窗口验证。`Dockerfile.value-v2` 仍为无 digest 的旧基镜像，建议 owner 决定固定或退役。
2. **Android dependency verification/locking 未启用**：理由见 §2.4；需在 Linux CI 联网生成跨平台 metadata 后再启用严格校验。
3. **SCA/CVE 与许可证法务结论未做**：本轮 SBOM 仅离线版本/许可证元数据与缓存文件哈希；OSV/Trivy 等需漏洞库/网络，Apache NOTICE/MPL 文件级合规需法务复核。
4. **Android flake 待 owner 跟进**：`ProfileViewModelNullSafetyTest` 的 2s 超时在全量并行首轮失败一次、复测通过；建议 CI 关注重试/超时设置（不在本轮修改测试）。
5. **Gradle 首次下载校验未实际触发**：本机已有解压缓存；新环境/CI 下载 zip 时才会验证 `distributionSha256Sum`。校验值来自 Gradle 官方 `.sha256` 端点（未下载大 zip 复算）。
6. **tracked `.env` 待复核**：`E:/insight-web/.env` 在 git index 中，本轮未打开；`.dockerignore` 已排除 `.env*`，`.env.production` 仅含 `VITE_*` 键名，但建议 owner 确认 `.env` 不含敏感值/是否需要清理出索引。
7. **`base.apk.1` 来源/留存待确认**：已记录哈希与包元数据，按任务要求未删除；若确认仅为参考 APK，可由 owner 移出仓库/归档（保持 `.gitignore` 忽略）。
8. 未 commit/push/reset/clean；所有改动保留在工作区，供 lead 审核后统一处理。

## 5. 证据路径与产物摘要

- 实施文档：`E:/news/docs/implementation-reports/wp10-supply-chain-client-report.md`（本文件）。
- SBOM：`wp10-web-sbom.cdx.json`、`wp10-web-sbom.md`、`wp10-android-sbom.cdx.json`、`wp10-android-sbom.md`。
- 临时证据（未纳入仓库，位于 `E:/news/.local/wp10/client/`）：`web-test.log`、`web-typecheck.log`、`web-eslint-final.log`、`web-stylelint-final.log`、`web-build.log`、`dist-before.sha256`、`dist-after.sha256`、`android-tests-lint.log`、`android-targeted-test.log`、`android-lint.log`、`android-tests-lint-rerun.log`、`android-deps-*.txt`、`android-resolved-raw.txt`、`gradle-8.12-bin.zip.sha256.txt` 及离线生成脚本。
- 本轮改动文件（工作区）：
  - Modified：`E:/insight-web/Dockerfile`、`E:/androidapp/gradle/wrapper/gradle-wrapper.properties`
  - Added：`E:/insight-web/.github/workflows/ci.yml`、上述 4 个 SBOM 文档、本报告
- 行为影响：CI 仅做只读验证；Docker 基础镜像从 tag 改为 tag+digest；Android wrapper 仅在下载发行包时增加 SHA-256 校验；SBOM 为离线证据文件。无业务逻辑、API、数据库、生产配置变化。
- 回滚：撤销 `.github/workflows/ci.yml` 新增、`Dockerfile` digest 后缀、`gradle-wrapper.properties` 的 `distributionSha256Sum` 行即可；SBOM/报告为文档，无运行时依赖。
- **是否触碰生产：否。**

## 6. 交接摘要（按计划 §4 模板）

- WP 编号 / owner：WP10 客户端供应链加固 / `wp10-supply-clients`（`tree=tree-3415291689184691`，`task-25`）。
- 开始 HEAD + 工作区状态：`insight-web@397533e`（dirty 83）、`androidapp@97fbf75`（dirty 78），均保留原有未提交变更。
- 修改文件与 API/视觉行为变化：见 §2；无 API/视觉/业务行为变化。
- 复现步骤 / 测试新增：CI 与 SBOM 为新增交付；未新增/修改单元测试或业务代码。
- 定向与全量命令、实际结果：见 §3（Web 591 tests/build 通过；Android 203 tests + lintRelease 重跑通过，首轮 1 次 flake）。
- 性能/质量/操作次数对比：本任务无性能基准对比；记录 Web dist 字节/文件数零变化、Android lint 0 errors/382 warnings。
- 隐私/迁移/部署影响：无迁移、无部署、无生产请求；`.env` 未打开；仅输出键名；SBOM 路径为本地文档；未上传制品。
- feature flag / 回滚：无 feature flag；回滚方式见 §5。
- 未达标、待决策和证据路径：见 §4 与 §5。
- 是否触碰生产：**否**。

## 补充更新（2027-01-01）：Web 依赖 CVE 修复状态

- Web 依赖 CVE 已通过升级/最小 `overrides`（`htmlparser2 → domutils 4.1.2`）从 OSV **17 项降至 1 项 MEDIUM**（`npm audit` 21 → 1；16/17 项已修复：`axios` 1.23.0、`cross-spawn` 7.1.2、`js-yaml` 4.3.3、`glob` 15.0.20、`minimatch` 11.0.31 等）。
- 剩余 `echarts 5.6.0`（`GHSA-fgmj-fm8m-jvvx` / CVE-2026-45249）修复需 6.1.0 大版本，无法安全大版本升级，未升级；当前代码仅使用 `LineChart/PieChart/GaugeChart`，不可达受影响的 `Lines` 系列，风险保留并建议后续单独立项评估。
- 全量门禁通过：Vitest 41 files / 612 passed、E2E 115 passed、typecheck/只读 ESLint/Stylelint/build/契约校验 exit 0。详见 `E:/news/docs/implementation-reports/wp10-web-cve-fix-report.md`、`wp10-web-sbom-after.cdx.json`/`wp10-web-sbom-after.md` 与 `wp10-sca-results.json` 的 `web_after`。本补充仅更新 Web CVE 状态，不改写本报告其它结论。
