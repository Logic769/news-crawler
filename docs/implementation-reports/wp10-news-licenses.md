# news-crawler 运行依赖许可证清单（linux/amd64 镜像）

- 生成时间（UTC）：2026-12-31T20:41:29Z
- 依赖来源：docker/constraints.txt（SHA-256 f26b3d8ab244b82862523ba9f710335eeac79723fbfd40be8ef4d29801f1db1a，19 个包，版本与 uv.lock 对齐）。
- SBOM：docs/implementation-reports/wp10-news-sbom.cdx.json。
- 许可证来源：PyPI JSON info.license_expression → info.license → Trove classifier；仅元数据证据，不是法律意见。
- 未覆盖：Playwright Chromium 浏览器二进制（构建期由 playwright install 下载，未固定哈希）；系统层 Debian 包；dev/test 依赖。

## 许可证分布

| 许可证表达式 | 包数 |
| --- | ---: |
| Apache-2.0 | 2 |
| BSD-3-Clause | 5 |
| MIT | 10 |
| MIT AND PSF-2.0 | 1 |
| PSF-2.0 | 1 |

## 逐包清单

| 包 | 版本 | 许可证 | 来源 | 制品 SHA-256（前 16 位） |
| --- | --- | --- | --- | --- |
| annotated-doc | 0.0.5 | MIT | pypi:license_expression | 117bac03a25ede5d |
| annotated-types | 0.8.0 | MIT | pypi:license_expression | f072f4d804ea359e |
| anyio | 4.15.1 | MIT | pypi:license_expression | 6152fdbbf9a77fde |
| click | 8.5.0 | BSD-3-Clause | pypi:license_expression | 255bc9599cf7748b |
| fastapi | 0.162.0 | MIT | pypi:license_expression | 3785963de305dd09 |
| greenlet | 3.5.5 | MIT AND PSF-2.0 | pypi:license_expression | 12e2ee66c2aba861 |
| h11 | 0.16.0 | MIT | pypi:license | 63cf8bbe7522de3b |
| idna | 3.20 | BSD-3-Clause | pypi:license_expression | ab7ae71229745533 |
| lxml | 6.1.0 | BSD-3-Clause | pypi:license | 264c605ab9c0e4aa |
| opentelemetry-api | 1.45.2 | Apache-2.0 | pypi:license_expression | 2cbd737377e710ee |
| playwright | 1.62.0 | Apache-2.0 | pypi:license_expression | e5614fa89355d708 |
| pydantic | 2.14.2 | MIT | pypi:license_expression | 7efbf7507b937931 |
| pydantic-core | 2.50.2 | MIT | pypi:license_expression | 91238117cd296352 |
| pyee | 13.0.1 | MIT | pypi:license | af2f8fede4171ef6 |
| pyyaml | 6.0.3 | MIT | pypi:license | 41715c910c881bc0 |
| starlette | 1.10.0 | BSD-3-Clause | pypi:license_expression | 478c0ab3b4ced6e8 |
| typing-extensions | 4.16.0 | PSF-2.0 | pypi:license_expression | 481caa481374e813 |
| typing-inspection | 0.4.4 | MIT | pypi:license_expression | 65b8397ba37ccbce |
| uvicorn | 0.54.0 | BSD-3-Clause | pypi:license_expression | 505bdb0f318731d4 |

## 已知漏洞（OSV，2026-12-31T20:41:29Z 复扫）

- lxml 6.1.0：原 6.0.2 的 CVE-2026-41066 / GHSA-vfmq-68hx-4jfw / PYSEC-2026-87（HIGH，iterparse()/ETCompatXMLParser() 默认配置 XXE 读本地文件）已在 6.1.0 修复；news 约束 19 包 OSV 复扫无命中。
- 其余约束包未在 OSV 命中。
