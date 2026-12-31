# WP10 Web 离线 SBOM 与许可证清单

- 生成时间（UTC）：2026-12-31T11:44:10.921Z
- 数据源：`E:/insight-web/package-lock.json`（lockfileVersion 3，与 `package.json`/`node_modules` 同一锁定状态）；未联网、未修改 `node_modules`。
- 机器可读清单：`wp10-web-sbom.cdx.json`（CycloneDX 1.5）。
- 范围：492 个第三方 npm 安装条目（不含根项目），对应 479 个唯一 `name@version`（9 个包因嵌套解析在多路径重复出现，共 13 个重复条目；SBOM 中 `bom-ref` 以路径后缀区分）；生产依赖 97 个、仅开发依赖 395 个；根直接依赖 36 个（生产 8 / 开发 28）。
- 完整性：组件哈希取自 lock 的 `integrity`（sha512/sha256 转为十六进制）；未执行联网漏洞库扫描，CVE/SCA 结果不在本清单结论内。

## 许可证汇总（来自 lock 元数据）

| 许可证（SPDX） | 包数量 |
| --- | ---: |
| MIT | 399 |
| ISC | 22 |
| Apache-2.0 | 20 |
| BSD-2-Clause | 16 |
| MPL-2.0 | 14 |
| BSD-3-Clause | 7 |
| BlueOak-1.0.0 | 5 |
| 0BSD | 3 |
| MIT-0 | 3 |
| CC0-1.0 | 1 |
| PSF-2.0 | 1 |
| Python-2.0 | 1 |

结论：全部为宽松许可证或弱 copyleft（MPL-2.0 为文件级 copyleft，需保留许可证与修改声明）；未发现 GPL/AGPL/SSPL 或未知许可证。最终分发合规仍需法务核对许可证原文与 NOTICE。

MPL-2.0 包（14 个）：`@axe-core/playwright@4.14.1`、`axe-core@4.14.1`、`lightningcss@1.33.0`、`lightningcss-android-arm64@1.33.0`、`lightningcss-darwin-arm64@1.33.0`、`lightningcss-darwin-x64@1.33.0`、`lightningcss-freebsd-x64@1.33.0`、`lightningcss-linux-arm-gnueabihf@1.33.0`、`lightningcss-linux-arm64-gnu@1.33.0`、`lightningcss-linux-arm64-musl@1.33.0`、`lightningcss-linux-x64-gnu@1.33.0`、`lightningcss-linux-x64-musl@1.33.0`、`lightningcss-win32-arm64-msvc@1.33.0`、`lightningcss-win32-x64-msvc@1.33.0`

## 直接依赖

| 包 | 锁定版本 | 许可证 | 范围 |
| --- | --- | --- | --- |
| @element-plus/icons-vue | 2.3.2 | MIT | production |
| axios | 1.21.1 | MIT | production |
| echarts | 5.6.0 | Apache-2.0 | production |
| element-plus | 2.14.8 | MIT | production |
| markdown-it | 14.3.3 | MIT | production |
| pinia | 3.0.4 | MIT | production |
| vue | 3.5.45 | MIT | production |
| vue-router | 4.6.4 | MIT | production |
| @axe-core/playwright | 4.14.1 | MPL-2.0 | development |
| @commitlint/cli | 20.5.3 | MIT | development |
| @commitlint/config-conventional | 20.5.3 | MIT | development |
| @eslint/js | 10.0.1 | MIT | development |
| @playwright/test | 1.66.1 | Apache-2.0 | development |
| @types/markdown-it | 14.2.0 | MIT | development |
| @types/node | 26.6.6 | MIT | development |
| @vitejs/plugin-vue | 6.0.11 | MIT | development |
| @vitest/coverage-v8 | 5.1.0 | MIT | development |
| @vue/test-utils | 2.5.1 | MIT | development |
| eslint | 10.14.0 | MIT | development |
| eslint-plugin-vue | 10.12.1 | MIT | development |
| husky | 9.1.7 | MIT | development |
| jsdom | 31.0.1 | MIT | development |
| lint-staged | 16.4.0 | MIT | development |
| postcss-html | 2.0.0 | MIT | development |
| prettier | 3.10.1 | MIT | development |
| stylelint | 18.0.0 | MIT | development |
| stylelint-config-recommended-vue | 2.0.0 | MIT | development |
| stylelint-config-standard | 41.0.0 | MIT | development |
| typescript | 6.0.3 | Apache-2.0 | development |
| typescript-eslint | 8.72.2 | MIT | development |
| unplugin-auto-import | 21.1.0 | MIT | development |
| unplugin-vue-components | 32.1.0 | MIT | development |
| vite | 8.3.8 | MIT | development |
| vitest | 5.1.0 | MIT | development |
| vue-eslint-parser | 10.4.2 | MIT | development |
| vue-tsc | 3.3.14 | MIT | development |

## 生成与复现

- 生成脚本：`E:/news/.local/wp10/client/generate_web_sbom.mjs`（本轮离线生成，临时脚本未纳入仓库）。
- 复现：读取 `package-lock.json` 生成全部组件、依赖边（root + 每个包）与许可证统计；不调用 npm 网络接口。
- 依赖边解析：根直接依赖 36 条，未解析的可选/peer 引用 35 条（未计入依赖边）。
