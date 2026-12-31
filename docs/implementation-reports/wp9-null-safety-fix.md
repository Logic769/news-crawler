# WP9 Android 空安全修复报告（task-33 / Must S-4）

- 实施时间：2026-12-31 00:52–01:08（Asia/Shanghai）
- Timeline：`tree=tree-beec32e3d5753222`；共享任务：`task-33`（`wp9-client`）；审查依据：`E:\news\docs\implementation-reports\wp9-review-addendum.md`
- 写域：`E:\androidapp\app\src`、`E:\news\docs\implementation-reports`（报告）；未改 `E:\insight-web\e2e`/package.json（E2E 由另一子代理负责）、未改后端/生产、未发布 APK、未提交/push、未安装依赖、未启动模拟器/真机。

## 1. 问题与修复方案

**评审 Must（S-4 空值泄漏）**：`apiCall`/`apiCallRetry` 对 `{code:0,data:null}` 返回 `Result.success(null as T)`，签名却是非空 `Result<T>`；`MeRepository.clearHistory()` 的 `it.cleared`、`AuthRepository.login/resumeSession` 的 `resp.token/user`、`ProfileViewModel.loadPreferences` 的 `p.industries` 等真实调用方会 NPE（E2E 已将 `DELETE /v1/me/history` mock 为 204）。

**采用方案 A（类型诚实）**：
- `apiCall<T>` / `apiCallRetry<T>` 返回 **`Result<T?>`**；`apiCallFull` 继续承接可空 block/null 信封（HTTP 204/空 body 视为 `ApiEnvelope(code=0,data=null)` 成功）；
- 新增 `fun <T> Result<T?>.requireData(message: String): Result<T>`：`code=0` 但 data=null 且端点必须有业务对象时转明确 `ApiException(SERVER_ERROR, message)`（保留原异常），绝不向调用方泄漏 null；
- 每个真实调用方显式定义 null/204 语义，不再使用不安全强转。

### 各接口最终语义

| 真实调用方 | data:null / 204 语义 |
|---|---|
| `MeRepository.clearHistory()` | `Result<Int>` 成功并返回 `0`（清空成功，不 NPE） |
| `MeRepository.removeFavorite/recordHistory()` | `Result<Unit>` 成功（写操作 204 视为成功） |
| `MeRepository.savePreferences()` | `Result<Preferences>` 成功并回退为本次提交的 industries/pushEnabled/digestTime（ProfileViewModel 可安全展示已保存） |
| `MeRepository.markRead()` / `markAllRead()` | 写操作成功回退：`NotificationItem(id=notificationId, read=true)` / `ReadAllResponse()` |
| `MeRepository.preferences()` | null → **明确失败** `ApiException(SERVER_ERROR,"服务端未返回个性化设置")`；ProfileViewModel 走 onFailure 显示“读取设置失败”，不 NPE；NotificationPollWorker 保持本地镜像 |
| `MeRepository.industries()` / `ArticleRepository.categories/categoryStats/sources/industries/tags()` | null → 成功返回空列表（列表端点语义） |
| `MeRepository.favorites/history/notifications()`（envelope 路径） | 已 `env.data ?: emptyList()` 安全 |
| `AuthRepository.login()` | `data:null`（204 空 body 或 JSON null）→ 失败“登录响应缺少会话信息”，不写会话；`token` 空白或 `user.username` 空白（缺 token/用户）→ 失败 `UNAUTHORIZED`“登录响应缺少会话信息”，不写半截会话；LoginViewModel 走 onFailure 显示错误、`success=false`、不进入已登录 |
| `AuthRepository.resumeSession()` | `code=0,data:null` → 按未登录/会话失效失败（`UNAUTHORIZED`“登录状态已失效，请重新登录”），清当前会话（token/user/搜索历史）；LoginViewModel.resume 走 onFailure `checkingSession=false, success=false`，不 NPE；401 仍清会话，网络错误不清 |
| `AuthRepository.changePassword/logout()` | 写操作 null/204 视为成功（logout 本地立即成功+后台撤销忽略响应） |
| `ArticleRepository.search/articleDetail/generateChecklist()` | null → 明确失败（“服务端未返回检索结果/文章详情/申报清单”） |
| `ArticleRepository.addFavorite/removeFavorite()` | 写操作 null → 成功回退 `FavoriteResponse(articleId, favorite=true/false)` |
| `JobRepository.submit/get/resume()` | null → 明确失败（“服务端未返回作业信息”）；`list()`（`apiCallFull` 路径）→ 空列表成功 |
| `LoginViewModel` / `ProfileViewModel` | 构造增加可选 `scopeProvider`（默认 `viewModelScope`，注入仅用于 JVM 测试），不改变生产行为；LoginViewModel 的 resume/login 空 data 均安全落到失败态；ProfileViewModel 的 loadPreferences 空 data 显示读取失败、savePreferences 空 data 回退提交值、clearHistory 空 data 显示已清空、loadIndustries 空 data 空列表，全部不 NPE |

### 改动文件

- 源码（Android）：
  - `app/src/main/java/com/xmsb/app/data/remote/ApiCall.kt`：`apiCall/apiCallRetry -> Result<T?>`；新增 `requireData()`；
  - `data/repo/MeRepository.kt`、`ArticleRepository.kt`、`AuthRepository.kt`、`JobRepository.kt`：按上表处理 null/204/缺 token/用户；
  - `ui/login/LoginViewModel.kt`、`ui/profile/ProfileViewModel.kt`：新增可选 `scopeProvider` 用于 JVM 测试注入，所有 `viewModelScope.launch` 改经 `scope()`（默认仍 viewModelScope）。
- 测试（Android，新增/扩展）：
  - 新增 `data/repo/NullSafetyRepositoryTest.kt`（7 用例）：MeRepository clearHistory data:null 与 null envelope(模拟 204) 成功 0；preferences null 明确失败；preferences/industries 正常与 null 空列表；写操作 null 回退；ArticleRepository 列表 null 空列表、必需对象明确失败、收藏 null 回退；JobRepository submit/get/resume null 失败、list null 空列表。
  - 新增 `ui/login/LoginViewModelNullSafetyTest.kt`（3 用例）：resume 时 /me data:null 清会话失败不乱码/不 NPE；login data:null 失败且有错误文案；login 空 token/缺 user 失败且不落会话。
  - 新增 `ui/profile/ProfileViewModelNullSafetyTest.kt`（3 用例）：clearHistory data:null 成功清列表并提示；preferences data:null 显示读取失败不 NPE（industries null 空列表）；savePreferences data:null 回退提交值并提示已保存。
  - 扩展 `data/local/PrefsSessionTest.kt`（+2 用例，测试用 `FakeSharedPreferences` 改 internal 供跨包测试）：AuthRepository login data:null/空 token/缺 user 均失败无会话；resumeSession data:null 失败并清会话与搜索历史。
  - 修正 `data/remote/ApiCallContractTest.kt` 类型断言并新增 `requireData` 单测。
- 文档/注释：
  - `E:\insight-web\src\api\http.ts` 仅同步解析器注释（A-S4）：消息优先级 `msg > error.message > detail`、details 优先级与 FastAPI detail 数组说明；无 Web 逻辑改动；
  - `E:\news\docs\implementation-reports\wp9-implementation-report.md` 增加勘误表并同步最终计数/旧结论（A-S3：fixture 27 文件、E2E 97 条、Android 作业 UI 已交付、S-4 最终语义、JobRepository.list 单次、Android 22 类/142 测试、lint 383 warning 等）；
  - `wp9-fix-report.md` 更新 S-4（标注被 task-33 取代）与 S-8 措辞（A-S5：sharedRequest.spec.ts 属新增文件而非既有文件），补最终计数。

## 2. 最终验证结果（清全部大小写代理）

```powershell
cd E:\androidapp
$env:ANDROID_HOME='D:\androidstudio\android-sdk'
$env:JAVA_HOME='D:\zulu21.34.19-ca-jdk21.0.3-win_x64'
$env:Path = "$env:JAVA_HOME\bin;" + (($env:Path -split ';' | Where-Object { $_ -and $_ -notmatch 'zulu.*jdk21' }) -join ';')
Remove-Item Env:HTTP_PROXY,Env:HTTPS_PROXY,Env:ALL_PROXY,Env:NO_PROXY,Env:http_proxy,Env:https_proxy,Env:all_proxy,Env:no_proxy -ErrorAction SilentlyContinue
.\gradlew.bat :app:testDebugUnitTest --offline --no-daemon
.\gradlew.bat :app:lintRelease --rerun-tasks --offline --no-daemon
```

| 命令 | 真实结果 |
|---|---|
| `:app:testDebugUnitTest` | **BUILD SUCCESSFUL in 32s**；JUnit XML 汇总：**22 个测试类 / 142 tests / 0 failures / 0 errors / 0 skipped**（较 task-27 19 类/127 增加 3 类/15 用例） |
| `:app:lintRelease --rerun-tasks` | **BUILD SUCCESSFUL in 1m48s**（28 tasks executed）；`lint-results-release.xml`：**0 Error / 383 Warning**（与 task-27 持平，无新增 error；新测试为纯 JVM 不改主代码 warning） |
| `:app:assembleDebug` | 本 task 未要求执行；未发布 APK、未改签名配置 |
| 新依赖 | 无（未改 build.gradle.kts / libs.versions.toml） |
| Web | 本 task 仅改 `http.ts` 注释与报告；未改 Web 行为、未改 E2E/package.json；全仓门禁以 E2E 负责人/独立复核记录为准 |

## 3. 残余事项（如实记录，不宣称通过）

1. **Android 真机/模拟器/仪器测试**仍未执行（待授权）；本 task 的 204/空 data 通过 JVM 的真实 Repository/ViewModel 调用链（JSON data:null 与模拟 suspend 返回 null 的空信封）验证，**未在真实 Retrofit/OkHttp 网络栈上发送 HTTP 204**（无 instrumentation/设备）；当前后端也未提供 204 端点。
2. E2E 侧 Should（G08 墙钟阈值、mock 路由扩大到 `**/api/**`、全局 externalRequests 断言）由 E2E 子代理负责，本代理未修改 `E:\insight-web\e2e`。
3. 未改后端；服务端 `DELETE /v1/me/history` 等实际返回 204 时，客户端按上述语义成功/回退处理；后续联调仍需真实后端验证。
