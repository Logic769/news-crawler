# WP10 Android 离线 SBOM 与许可证清单

- 生成时间（UTC）：2026-12-31T11:44:40.204Z
- 数据源：本机 Gradle 8.12 缓存与离线解析结果（`gradlew :app:printResolvedDeps --offline --no-daemon`，覆盖 release/debug 的 runtime/compile 与 debug unitTest/androidTest 的 runtime/compile 配置）；许可证取自缓存 POM（含 parent 追溯），未联网。
- 机器可读清单：`wp10-android-sbom.cdx.json`（CycloneDX 1.5）。
- 范围：118 个已解析第三方组件（含传递依赖与测试依赖；runtime 103 / compile 0 / test 15）；30 条直接声明依赖；107 个组件附带本机缓存 jar/aar 的 SHA-256。
- 构建工具链：Gradle Wrapper 8.12（已新增官方 `distributionSha256Sum`）、Android Gradle Plugin 8.7.3、Kotlin 2.1.0、JDK 21、compileSdk 36 / targetSdk 35 / minSdk 21。工具链插件本身未计入应用组件清单。

## 许可证汇总（POM 元数据归一化）

| 许可证 | 组件数 |
| --- | ---: |
| Apache-2.0 | 115 |
| BSD-3-Clause | 2 |
| EPL-1.0 | 1 |

结论：应用运行期依赖全部为 Apache-2.0；仅测试依赖出现 EPL-1.0（JUnit 4.13.2）与 BSD-3-Clause（Hamcrest 1.3），不随 Release APK 分发。未发现 GPL/AGPL/SSPL 或未知许可证。分发时仍需保留 Apache-2.0 NOTICE/许可证文本并做法务复核。

非 Apache-2.0 组件：
- BSD-3-Clause（2）：`org.hamcrest:hamcrest-core:1.3`、`org.hamcrest:hamcrest-library:1.3`
- EPL-1.0（1）：`junit:junit:4.13.2`

## 直接声明依赖（解析后版本）

| 目录别名 | 解析坐标 | 配置 | 许可证 |
| --- | --- | --- | --- |
| `androidx-core-ktx` | `androidx.core:core-ktx:1.16.0` | implementation | Apache-2.0 |
| `androidx-appcompat` | `androidx.appcompat:appcompat:1.7.1` | implementation | Apache-2.0 |
| `material` | `com.google.android.material:material:1.9.0` | implementation | Apache-2.0 |
| `androidx-activity-ktx` | `androidx.activity:activity-ktx:1.10.0` | implementation | Apache-2.0 |
| `androidx-fragment` | `androidx.fragment:fragment:1.6.1` | implementation | Apache-2.0 |
| `androidx-lifecycle-viewmodel-ktx` | `androidx.lifecycle:lifecycle-viewmodel-ktx:2.8.3` | implementation | Apache-2.0 |
| `androidx-lifecycle-runtime-ktx` | `androidx.lifecycle:lifecycle-runtime-ktx:2.8.3` | implementation | Apache-2.0 |
| `androidx-lifecycle-livedata-ktx` | `androidx.lifecycle:lifecycle-livedata-core-ktx:2.8.3` | implementation | Apache-2.0 |
| `androidx-lifecycle-process` | `androidx.lifecycle:lifecycle-process:2.8.3` | implementation | Apache-2.0 |
| `androidx-savedstate-ktx` | `androidx.savedstate:savedstate-ktx:1.2.1` | implementation | Apache-2.0 |
| `androidx-recyclerview` | `androidx.recyclerview:recyclerview:1.4.0` | implementation | Apache-2.0 |
| `androidx-swiperefreshlayout` | `androidx.swiperefreshlayout:swiperefreshlayout:1.2.0` | implementation | Apache-2.0 |
| `androidx-work-runtime-ktx` | `androidx.work:work-runtime-ktx:2.7.1` | implementation | Apache-2.0 |
| `androidx-startup-runtime` | `androidx.startup:startup-runtime:1.2.0` | implementation | Apache-2.0 |
| `androidx-profileinstaller` | `androidx.profileinstaller:profileinstaller:1.4.0` | implementation | Apache-2.0 |
| `kotlinx-coroutines-android` | `org.jetbrains.kotlinx:kotlinx-coroutines-android:1.8.1` | implementation | Apache-2.0 |
| `okhttp` | `com.squareup.okhttp3:okhttp:4.12.0` | implementation | Apache-2.0 |
| `retrofit` | `com.squareup.retrofit2:retrofit:2.11.0` | implementation | Apache-2.0 |
| `retrofit-kotlinx-serialization` | `com.squareup.retrofit2:converter-kotlinx-serialization:2.11.0` | implementation | Apache-2.0 |
| `kotlinx-serialization-json` | `org.jetbrains.kotlinx:kotlinx-serialization-json:1.8.0` | implementation | Apache-2.0 |
| `joda-time` | `joda-time:joda-time:2.12.7` | implementation | Apache-2.0 |
| `coil` | `io.coil-kt:coil:2.7.0` | implementation | Apache-2.0 |
| `flexbox` | `com.google.android.flexbox:flexbox:3.0.0` | implementation | Apache-2.0 |
| `lottie` | `com.airbnb.android:lottie:6.4.0` | implementation | Apache-2.0 |
| `androidx-interpolator` | `androidx.interpolator:interpolator:1.0.0` | implementation | Apache-2.0 |
| `flyco-tablayout` | `io.github.h07000223:flycoTabLayout:3.0.0` | implementation | Apache-2.0 |
| `androidx-viewpager` | `androidx.viewpager:viewpager:1.0.0` | implementation | Apache-2.0 |
| `junit` | `junit:junit:4.13.2` | testImplementation | EPL-1.0 |
| `androidx-junit` | `androidx.test.ext:junit:1.2.1` | androidTestImplementation | Apache-2.0 |
| `androidx-espresso-core` | `androidx.test.espresso:espresso-core:3.6.1` | androidTestImplementation | Apache-2.0 |

## 生成与复现

- 解析脚本：`E:/news/.local/wp10/client/print-resolved.gradle`；许可证/哈希汇总脚本：`E:/news/.local/wp10/client/android_licenses.mjs` 与 `generate_android_sbom.mjs`（临时脚本未纳入仓库）。
- 复现需本机已有完整 Gradle 缓存并可离线解析；若缓存缺 POM/产物，应视为未验证，不得用手工版本号替代。
- 本次未生成/启用 Gradle dependency verification 或 dependency locking（原因见主报告）；本 SBOM 的哈希仅作本地证据，不构成构建期校验。
