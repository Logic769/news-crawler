# WP10 insight 供应链与系统 SCA/CI 加固实施报告

- 任务：`tree=tree-3415291689184691` / tasks `wp10`、`wp10-supply`、`wp10-report` / 共享任务 `task-38`（owner `wp10-supply-insight`）。
- 时间：2027-01-01 02:18–02:50（Asia/Shanghai）。
- 边界：未改生产容器/数据/配置/镜像标签，未 commit/push/reset/clean，保留两仓库既有 dirty 工作区；未打印密钥/正文/用户信息；模型不联网下载（仅对本地已提取的 WP6 离线缓存做只读哈希校验）；联网仅用于已授权依赖锁解析、PyPI/HF/OSV 元数据查询与 Python 3.12 容器内依赖安装验证。**是否触碰生产：否。**
- 结论：insight 基础镜像 fixed digest、运行依赖全量哈希锁、模型文件级清单与运行期/构建期 fail-closed 校验、CycloneDX SBOM/许可证清单、OSV SCA（insight/news/web/android）、insight 与 news CI 只读门禁均已实现并通过本地验证；insight 全量 pytest 1102 passed、ruff/mypy/YAML 通过。唯一未执行项为完整 `docker build`（1.2 GB 模型下载，按时限跳过，已用隔离步骤验证等价层），以及非 insight 组件的漏洞修复本身（仅报告建议）。

## 1. 开工基线与修改文件

| 仓库 | HEAD | 原有 dirty | 本轮涉及路径 |
| --- | --- | --- | --- |
| `E:/news-insight` | `2a4c55c`（`feat/semantic-search`） | 116 项 | 改：`Dockerfile`、`app/model_runtime.py`、`app/backfill_embeddings.py`、`app/__main__.py`、`app/settings.py`、`app/backfill_value.py`、`README.md`、`AGENTS.md`、`.github/workflows/ci.yml`；增：`requirements.lock`、`MODEL_MANIFEST.json`、`tools/check_supply_chain.py`、`tests/test_model_integrity.py`、`tests/tools/test_check_supply_chain.py`、`docs/supply-chain/insight-sbom.cdx.json`、`docs/supply-chain/insight-licenses.md` |
| `E:/news` | `ab3f4fd`（`feat/site-adapters`） | 56 项 | 改：`.github/workflows/deploy-test.yml`；增：`scripts/check_supply_chain.py`、`regression/test_supply_chain.py`、`docs/implementation-reports/wp10-news-sbom.cdx.json`、`wp10-news-licenses.md`、`wp10-sca-results.json`、本报告 |

- 既有未提交变更（如 `app/backfill_value.py`、`tests/test_backfill_value.py` 等基线未跟踪文件）未回退；本轮只对 `app/backfill_value.py` 的运行期构造补充校验参数透传。
- 本地证据目录（未纳入仓库）：`E:/news/.local/wp10/supply/`（锁解析/安装日志、PyPI/HF 元数据缓存、模型哈希、OSV 详情、SBOM 生成脚本、测试日志等）。另为离线校验把 `MODEL_MANIFEST.json` 复制进 `E:/news/.local/wp6/real_models/models/`（仅本地 WP6 缓存目录，非生产）。

## 2. 基础镜像 digest 与依赖哈希锁

### 2.1 基础镜像（insight `Dockerfile`）

- 本机 Docker `29.9.3` 中 `python:3.12-slim` 的 `RepoDigests`：`python@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159`（本地 image created 2026-10-28，amd64/linux）。
- 经 `docker buildx imagetools inspect python:3.12-slim@sha256:aa943…` 确认该 digest 是 OCI **多架构索引** digest（`application/vnd.oci.image.index.v1+json`），其中 **linux/amd64** manifest 为 `sha256:1148dbb014615300fa7e713b2f94f550c0d1c69780c0805f84f093ceee34dd0b`。当前 registry 上 `python:3.12-slim` 浮动 tag 已指向 `sha256:df5f432e…`（未使用；本任务要求以本机 RepoDigest 固定并记录差异）。
- `Dockerfile:5` 改为 `FROM python:3.12-slim@sha256:aa943ce411423c7582288f18707ff66eddcbaeb510502d747a72aeb34f30d159`。其它 arm64/其它架构未逐一拉取验证（多架构索引理论上按平台解析，CI 为 linux/amd64）。

### 2.2 依赖锁（`requirements.lock`）

- 生成命令（uv 0.13.6，清代理）：`uv pip compile pyproject.toml --extra models --python-version 3.12 --generate-hashes --universal -o requirements.lock`；覆盖 `[project].dependencies` + `[project.optional-dependencies].models`（`fastembed==0.10.0`）及全部传递依赖。
- 锁文件：48 个包全部 `==` 精确版本 + `--hash=sha256`（每个包多平台 wheel/sdist 哈希），SHA-256 `DB2595899915655FE9F834A6DB20986B6210610A39CDD48718F40C5BA2487B31`（1,399 行）。
- 可复现性：同一命令连续两次生成，正文逐行一致（仅 header 中 `-o` 路径不同）；关键版本示例：`fastapi==0.170.9`、`starlette==1.11.2`、`uvicorn==0.58.0`、`pydantic==2.14.4`、`numpy==2.6.0`、`fastembed==0.10.0`、`onnxruntime==1.32.0`、`tokenizers==0.23.3`、`huggingface-hub==2.9.0`。
- 镜像平台集合：`--universal` 锁含 win32/emscripten 专属包（`colorama`、`win32-setctime`、`httpx2-jsfetch`），Linux/amd64 CPython 3.12 实际安装 45 个包。
- `Dockerfile` 安装段改为：
  - `COPY requirements.lock ./` → `pip install --no-cache-dir --require-hashes -r requirements.lock`；
  - 不再 `pip install ".[models]"`（该方式会让 pip 重新解析版本并引入未锁定的 hatchling 构建后端）；改为直接 `COPY app ./app` 后从 `WORKDIR /app` 导入（与原先 `uvicorn app.main:app` / `python -m app` 行为一致；`app.version` 来自 `app/__init__.py`，不依赖包元数据）。
- 容器内实测（linux/amd64 锁定基础镜像，`--network bridge` 仅拉公网依赖）：`pip install --no-cache-dir --require-hashes -r /tmp/requirements.lock` **exit 0**，45 个包全部按哈希校验安装；`pip freeze` 与锁文件版本集合一致。日志：`E:/news/.local/wp10/supply/docker-pip-install.log`。
- 未执行完整 `docker build`：构建阶段需从 hf-mirror 下载约 1.2 GB 模型权重，按时间上限跳过；等价地拆开验证了基础镜像、依赖哈希安装层与模型清单校验（见 §3.4）。**待办：在 CI 的 `docker-build` job 首次运行或本地网络窗口执行一次完整构建 + 容器内 pytest/health 冒烟。**

## 3. 模型供应链（清单 + 强制校验，fail-closed）

### 3.1 `MODEL_MANIFEST.json`（`E:/news-insight/MODEL_MANIFEST.json`）

- schema `insight-model-manifest-1`，SHA-256 `8DCCD0E8BF78D9FD7DB9D50648034314C80092B02518071AB98DB02327D0F4B5`（6,075 bytes），policy：`offline_runtime=true`、`fail_closed=true`、`unlisted_models=reject`。
- 逐文件 size + sha256 来自 `E:/news/.local/wp6/real_models/models` 离线缓存（本地重新计算，与 `E:/news/.local/wp6/real_model/model_weights_hash.json` 的 LFS/计算哈希全部一致）：

| 模型 | 类别 | revision | 主权重（相对缓存根） | 大小 (bytes) | SHA-256 |
| --- | --- | --- | --- | ---: | --- |
| `BAAI/bge-small-zh-v1.5`（实际来源 `Qdrant/bge-small-zh-v1.5`，fastembed 映射） | embed | `46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59` | `models--Qdrant--bge-small-zh-v1.5/snapshots/46fbe…/model_optimized.onnx` | 94,781,076 | `1294ea4b6331115a353d81f96b85e8c8d7fdcc284453d5b2fab5b016230aad38` |
| `BAAI/bge-reranker-base` | rerank | `2cfc18c9415c912f9d8155881c133215df768a70` | `models--BAAI--bge-reranker-base/snapshots/2cfc…/onnx/model.onnx` | 1,112,459,588 | `15b9a8c3da82eddf263df571281166e00e9308fe19d077084b642ebfcaf06d2b` |

- 两个模型各列出 5 个文件（config/tokenizer/tokenizer_config/special_tokens_map/ONNX，共 10 文件、1,224,780,648 bytes），所有路径均限定在各自 `cache_folder/snapshots/<revision>/` 下；`primary_weight` 指向主 ONNX。
- 许可（证据写入清单）：fastembed 0.10.0 模型元数据对两个模型均声明 `license="mit"`（`fastembed/text/onnx_embedding.py`、`fastembed/rerank/cross_encoder/onnx_text_cross_encoder.py`）；Hugging Face API（2027-01-01 查询，记录在 `.local/wp10/supply/hf_license_evidence.json`）对 `Qdrant/bge-small-zh-v1.5`（sha=46fbe…）、`BAAI/bge-small-zh-v1.5`、`BAAI/bge-reranker-base`（sha=2cfc…）均返回 `cardData.license=mit`。镜像内不包含上游 LICENSE/README 原文（`license_text_in_image=false`），属元数据证据而非法律意见。

### 3.2 运行期校验（`app/model_runtime.py`）

- `LocalModelRuntime.load()` 在构造 fastembed 前执行 `verify_model_cache()`：
  - 若 `<cache_dir>/MODEL_MANIFEST.json` 或显式 `MODEL_MANIFEST_PATH` 存在：校验 schema、model_name 与配置一致、revision 合法且与 `LOCAL_*_REVISION` 一致、每个文件存在且 size/sha256 匹配、`primary_weight` 在清单内且哈希与 `LOCAL_*_SHA256` 一致、路径不得逃逸缓存目录；任何失败（含 JSON 损坏、文件缺失、符号链接逃逸）→ 记录 `integrity_error` / `load_error`，**不构造 fastembed、`available=False`**，API 按既有设计回退关键词检索（不使用被篡改权重）。
  - 无清单但配置了 `LOCAL_*_SHA256` / `LOCAL_*_REVISION`：在缓存内匹配 ONNX 权重哈希 / revision snapshot 目录，不匹配即 fail-closed。
  - 无清单且无哈希/revision 配置（单测 mock、legacy 本地缓存）：保持旧行为 `verified=False`，不破坏 `tests/test_model_runtime.py` 与 `backfill_value` 等调用。
  - 显式 `MODEL_MANIFEST_PATH` 指向不存在的文件同样 fail-closed。
- `build_model_runtime()` 与 `backfill_value._build_embed_runtime()` 透传 `MODEL_MANIFEST_PATH`、`LOCAL_*_SHA256`、`LOCAL_*_REVISION`；`Settings` 新增 `model_manifest_path`（env `MODEL_MANIFEST_PATH`，默认空 = 缓存目录下清单）。
- `download_models()`（`app/backfill_embeddings.py`）：Dockerfile 在下载前把仓库 `MODEL_MANIFEST.json` 复制到 `/app/models/MODEL_MANIFEST.json`；`download-models` 发现完整清单则不覆盖，下载后按清单校验，失败抛 `RuntimeError`（构建失败）。无完整清单的本地流程只写 `MODEL_DOWNLOAD_META.json`（不再写旧格式 `MODEL_MANIFEST.json`，避免旧格式清单被误当受信清单或绕过校验），配置哈希时同样校验。
- 新增 CLI `python -m app verify-models [--manifest PATH]`：要求清单存在，逐文件校验，成功输出 JSON 且退出 0，失败输出 `{"ok": false, "error": ...}` 且退出 1。
- `Dockerfile` 构建段：`COPY MODEL_MANIFEST.json /app/models/MODEL_MANIFEST.json` → `RUN HF_ENDPOINT=... python -m app download-models && python -m app verify-models`，构建期强制校验。
- 局限：fastembed 0.10.0 的下载 API 未传 revision 参数（不联网重下载验证），revision 漂移通过“清单中固定 snapshot 路径 + 逐文件哈希”在下载后校验时 fail-closed 拦截。

### 3.3 测试（新增 `tests/test_model_integrity.py`，21 项）

覆盖（21 项）：manifest 正常加载、embed/rerank 权重篡改 fail-closed（不实例化 fastembed）、缺文件、路径逃逸、model_name 不匹配、revision 不匹配、`LOCAL_*_SHA256` 不匹配、非法 JSON、schema 不支持、显式清单缺失、legacy 无清单兼容、仅哈希/revision 配置、`verify_model_cache` require_manifest、`build_model_runtime` 透传、`download_models` 保留并校验清单/篡改失败/无清单只写 meta、仓库清单与 WP6 审计哈希对账。结果：`tests/test_model_runtime.py + tests/test_model_integrity.py` = **30 passed in 1.27s**。

### 3.4 离线真实缓存与 CLI 验证

- 函数级：对 `E:/news/.local/wp6/real_models/models` 校验（清单存在）→ `verified=true, mode=manifest, files=10, bytes=1224780648`，两个模型 revision/主权重哈希一致（`.local/wp10/supply/real_cache_verify.json`）。
- CLI 正例：`LOCAL_MODEL_CACHE=<离线缓存> python -m app verify-models` → exit 0，输出 10 文件/1,224,780,648 bytes 全部校验（`cli-verify-real.log`）。
- CLI 反例：清单存在但缓存为空 → exit 1，`{"ok": false, "error": "embed model file missing: …config.json"}`（`cli-verify-empty.log`）。

## 4. SBOM、许可证清单与 SCA（OSV）

### 4.1 SBOM / 许可证

| 文件 | 内容 | SHA-256 |
| --- | --- | --- |
| `E:/news-insight/docs/supply-chain/insight-sbom.cdx.json`（副本 `E:/news/docs/implementation-reports/wp10-insight-sbom.cdx.json`） | CycloneDX 1.5，insight linux/amd64 CPython 3.12 运行依赖 **45 个组件**、完整 `dependsOn` 图（根 6 个直接依赖）、45 个实际下载 wheel 的精确 SHA-256（pip 日志文件名 ↔ PyPI JSON digest，均落在 requirements.lock 哈希集合内）；metadata 记录 `wp10:requirements_lock_sha256` 与 `wp10:model_manifest_sha256` | `A6DF63DC1EC372892BC5244DB233EA6F3CACBA8619374342235F25E2735E9C80` |
| `E:/news-insight/docs/supply-chain/insight-licenses.md` | 45 包许可证分布与逐包来源表 | `6D840348515A417E53705E1585AA7C7940F7A3EFF7BC9369CEBEC7498448AE9B` |
| `E:/news/docs/implementation-reports/wp10-news-sbom.cdx.json` | news-crawler CycloneDX 1.5，`docker/constraints.txt` **19 个包**（选择 cp312 linux x86_64 wheel / py3-none-any / sdist 哈希），`wp10:constraints_sha256` 绑定约束文件 | `3E5FFAE0DAD040B4B9E889D6CACB49DF86DE07EF5E7F8AF69091C86B578DFAAD` |
| `E:/news/docs/implementation-reports/wp10-news-licenses.md` | news 19 包许可证分布与逐包表 | 见文件 |
| Web / Android 现有 SBOM | 引用客户端报告 `wp10-web-sbom.cdx.json`（492 组件，MIT/Apache/BSD/ISC/MPL 等，无 GPL/AGPL/SSPL）、`wp10-android-sbom.cdx.json`（118 组件，运行期全 Apache-2.0）；本轮只读用于 SCA | 客户端报告已记录 |

- insight 许可证分布（45 包）：MIT 20、BSD-3-Clause 11、Apache-2.0 7、ASL/BSD 复合 4（`BSD-3-Clause AND MIT`、`BSD-3-Clause AND 0BSD AND MIT AND CC0-1.0`、`Apache-2.0 OR BSD-2-Clause`、`MPL-2.0 AND MIT`）、MPL-2.0 1（certifi）、MIT-CMU 1（pillow）、PSF-2.0 1（typing-extensions）；无未知许可。`py-rust-stemmers 0.1.8` 在 PyPI 无许可证字段，改查其 cp312 wheel 内 `dist-info/licenses/LICENSE` 确认 MIT（wheel SHA-256 `515884…` 在锁内；许可证文本存 `.local/wp10/supply/py_rust_stemmers-LICENSE.txt`）。MPL-2.0（certifi/tqdm）为文件级 copyleft，仅分发未修改 wheel 时需保留声明，建议法务复核。
- news 许可证分布（19 包）：MIT 10、BSD-3-Clause 5、Apache-2.0 2、PSF-2.0 1、MIT AND PSF-2.0 1（typing-extensions 等）；无未知。
- 生成方式：PyPI JSON 元数据（`info.license_expression` → `info.license` → Trove classifier）+ PyPI 制品 digest；SBOM 生成脚本保存在 `.local/wp10/supply/generate_sbom.py`、`generate_news_sbom.py`。局限：许可证为元数据证据；未盘点系统层 Debian 包、Playwright Chromium 二进制（news 构建期 `playwright install` 未固定下载哈希）、dev/test 依赖。

### 4.2 漏洞扫描（真实结果，未编造）

- 工具：OSV.dev API（`querybatch` + `/v1/vulns/{id}` 详情，2027-01-01）；原始结果 `E:/news/docs/implementation-reports/wp10-sca-results.json`（SHA-256 `1EA3D43D58E71291C45B8FFBD79F7E02F600F0FFBB2C5A8143BE5242410B63FC`）与 `.local/wp10/supply/sca-osv.json`。交叉验证：`uvx pip-audit -r requirements.lock --vulnerability-service osv` 对 insight 同样只报 `pillow 13.0.0 CVE-2026-137940`。
- 扫描范围：insight 运行锁 45 个 PyPI 包；news constraints 19 个 PyPI 包；Web SBOM 479 个唯一 npm 组件；Android SBOM 118 个 Maven 组件。

| 目标 | 查询组件 | OSV 匹配记录 | 去重后 CVE/公告 | 严重级别分布（OSV 记录） |
| --- | ---: | ---: | ---: | --- |
| insight（requirements.lock linux） | 45 | 1 | 1 | MEDIUM 1 |
| news（constraints.txt） | 19 | 2（同一 CVE 的 GHSA+PYSEC 记录） | 1 | HIGH 1 + UNKNOWN 1（同源） |
| Web（现有 SBOM） | 479 | 17 | 17 | CRITICAL 1、HIGH 5、MEDIUM 10、LOW 1 |
| Android（现有 SBOM） | 118 | 0 | 0 | — |
| **合计** | 661 | **20** | **19** | CRITICAL 1、HIGH 6、MEDIUM 11、LOW 1、UNKNOWN 1（重复记录） |

- **insight 实际发现（1 项，MEDIUM）**：`pillow==13.0.0` — `CVE-2026-137940` / `GHSA-rr9w-vmjp-9cg9`（ImageMath 整除/取模可触发硬件异常；CVSS v4 AV:L/AC:H，OSV `database_specific.severity=MODERATE`；影响范围 `last_affected=13.0.0`，**OSV 无 fixed 版本，PyPI 最新版本即为 13.0.0**）。处置建议：目前无可用升级；insight 仅用 fastembed 文本嵌入、不把用户图片送入 Pillow，实际暴露面低，记录为风险接受/监控项，待 Pillow 发布修复版本后刷新锁与 SBOM（`uv pip compile …` + 重新生成 SBOM/许可证）。其余 44 个运行包未命中 OSV。
- **news 实际发现（1 个问题，2 条 OSV 记录）**：`lxml==6.0.2` — `CVE-2026-41066`（`GHSA-vfmq-68hx-4jfw` HIGH + `PYSEC-2026-87` 同 CVE 的别名记录；`iterparse()`/`ETCompatXMLParser()` 默认配置 XXE 读本地文件），修复版本 **6.1.0**。建议：在 `pyproject.toml`/`uv.lock`/`docker/constraints.txt` 升级 `lxml>=6.1.0` 后跑离线 GNE 回归与浏览器/API 冒烟（本轮未改 news 依赖与 Dockerfile，仅报告建议）。
- **Web 实际发现（17 项）**：`cross-spawn==7.0.6`（CRITICAL CVE-2026-137199 + HIGH CVE-2026-137198/137197，修复 7.1.1/6.0.7 等）、`domutils==3.2.2`（HIGH CVE-2026-145165/145164 + MEDIUM CVE-2026-145166/145167/145158/145168，修复 4.1.0）、`js-yaml==4.3.2`（HIGH CVE-2026-162278，修复 4.3.3）、`axios==1.21.1`（MEDIUM CVE-2026-144616，修复 1.22.0）、`echarts==5.6.0`（MEDIUM CVE-2026-45249 XSS，修复 6.1.0）、`glob==13.0.7`（MEDIUM CVE-2026-162270/137196 + LOW CVE-2026-162268，修复 15.0.5/14.0.6/15.0.14）、`minimatch==10.2.6`（MEDIUM CVE-2026-140006/118764，修复 11.0.8/11.0.1）。多数应为构建/开发工具链依赖（生产依赖清单位于 SBOM properties），但 `echarts` 属前端运行依赖，XSS 需优先评估。建议 Web owner 用 `npm audit`/分批升级并重生成 lock/SBOM/许可证清单（本轮未修改 Web 依赖）。
- **Android**：118 个组件（含 release/runtime 与测试）OSV 命中 0；已引用的 Android SBOM 未重生成。

## 5. CI 加固（只读、无 fix）

- insight `.github/workflows/ci.yml` 新增 `supply-chain` job（Python 3.12，`python tools/check_supply_chain.py`）。检查内容：
  - Dockerfile 所有 `FROM` 必须 `@sha256:<64hex>` 且基础镜像为 `python:3.12-slim`；必须存在 `pip install ... --require-hashes ... requirements.lock`、`COPY MODEL_MANIFEST.json`、`download-models`、`python -m app verify-models`；
  - `requirements.lock` 每包精确 `==` + 至少一个 sha256、无重复包；`pyproject.toml` 直接依赖（含 models extra）都在锁内且版本满足声明；`fastembed==0.10.0`；
  - `MODEL_MANIFEST.json` schema/policy/model_name/revision/文件级哈希/许可证字段/路径限定/主权重哈希与 WP6 审计值一致；支持 `--weights-root` 离线逐文件复核；
  - SBOM：`bomFormat=CycloneDX` 1.5/1.6、metadata 组件 `news-insight`、`wp10:requirements_lock_sha256` 与 `wp10:model_manifest_sha256` 与磁盘一致、45 个组件与 linux 锁集合逐一对应（版本/purl/哈希来自锁/许可证非空）、`insight-licenses.md` 存在。
  - 新增测试 `tests/tools/test_check_supply_chain.py` 10 项（正例 + 浮动 tag、缺 --require-hashes/verify-models、缺哈希、pyproject 漂移、清单篡改/缺权重、SBOM 版本/组件/哈希/锁哈希失配、marker 求值、锁解析）。
- news `.github/workflows/deploy-test.yml` 新增 `supply-chain` job（Python 3.12，`python scripts/check_supply_chain.py`）：校验 Dockerfile FROM digest 固定、`pip install --constraint docker/constraints.txt` 与 COPY、constraints 全量 `==` 且 pyproject 直接依赖（linux 平台）满足版本、SBOM `wp10:constraints_sha256` 绑定与 19 组件逐一对应、许可证清单存在。新增 `regression/test_supply_chain.py` 5 项 unittest。
- 未修改既有 job 的步骤/依赖；YAML 已解析校验。

## 6. 测试与门禁结果（全部清代理变量；insight 用 `E:/news-insight/.venv`）

| 命令 | 结果 | 证据 |
| --- | --- | --- |
| `python -m pytest -q -p no:cacheprovider`（insight 全量） | **通过：1102 passed in 336.17s**，exit 0（含新增 31 项：21 模型校验 + 10 供应链门禁） | `.local/wp10/supply/pytest-full.log` |
| `python -m pytest tests/test_model_runtime.py tests/test_model_integrity.py -q` | **30 passed in 1.27s** | 同上 |
| `python -m pytest tests/tools/test_check_supply_chain.py -q` | **10 passed in 2.28s** | 同上 |
| `python -m ruff check .` | **通过（All checks passed!）**，exit 0 | `.local/wp10/supply/ruff.log` |
| `python -m mypy` | **通过（Success: no issues found in 83 source files）**，exit 0 | `.local/wp10/supply/mypy.log` |
| `python tools/yaml_lint.py` | **通过（all 2 YAML files parsed）**，exit 0 | `.local/wp10/supply/yaml_lint.log` |
| `python tools/check_supply_chain.py`（带/不带 `--weights-root E:/news/.local/wp6/real_models/models`） | 均 **OK**，exit 0 | 终端输出；weights-root 已逐文件校验 10 个离线权重 |
| `python scripts/check_supply_chain.py`（news） | **OK**（constraints sha256 `66FDC641…`），exit 0 | 终端输出 |
| `python -m unittest regression.test_supply_chain -v`（news） | **5 tests OK** | 终端输出 |
| news YAML（`deploy-test.yml`、`docker-compose.yml`）PyYAML 解析 | **NEWS YAML OK** | 终端输出 |
| `python -m app verify-models`（真实离线缓存 / 空缓存） | exit 0（10 文件，1,224,780,648 bytes）/ exit 1（fail-closed） | `cli-verify-real.log`、`cli-verify-empty.log` |
| 容器内 `pip install --require-hashes -r requirements.lock`（python:3.12-slim@aa943…） | exit 0，45 包按哈希安装 | `docker-pip-install.log` |

## 7. 未完成 / 需授权 / 后续建议

1. **完整 `docker build` 未执行**：需下载约 1.2 GB 模型权重（hf-mirror）与构建镜像层，按本轮时限跳过；已验证 digest 固定、锁文件在 Linux Python 3.12 容器按哈希安装、离线清单校验与 CLI。**建议**：在 CI `docker-build` 首次运行（或本地网络窗口）执行完整构建 + 容器内 pytest/health 冒烟；若构建因 HF 源漂移/哈希不符失败即证明 fail-closed 生效。
2. **锁定版本容器内未跑 pytest**：本地全量 1102 passed 用的是 `E:/news-insight/.venv`（Python 3.14 + 既有 dev 依赖），不是容器内锁定 3.12 依赖；锁定依赖仅验证了安装成功与 CLI 校验。**建议**：用 `docker run` 在安装好锁定依赖的容器内跑 `pytest`（CI `docker-build` 已有容器测试步骤）。
3. **fastembed 不支持传 revision**：已用清单 snapshot 路径 + 文件哈希在构建/加载时 fail-closed 拦截漂移；未修改 fastembed 下载实现。
4. **Pillow CVE-2026-137940**：无已发布修复版本（受影响至 13.0.0，最新即 13.0.0），暂记录风险接受/监控，待上游修复后刷新锁与 SBOM。
5. **news lxml CVE-2026-41066**：修复版本 6.1.0，本轮仅在 `wp10-sca-results.json`/`wp10-news-sbom` 记录建议，未改 news 依赖；由 news owner 决定升级窗口并跑 GNE 回归。
6. **Web 的 17 条漏洞**：需 Web owner 评估升级（尤其 echarts XSS 与 cross-spawn command injection），本轮不改 Web 依赖/SBOM。
7. **许可证法务复核**：元数据证据（fastembed/HF API/PyPI/wheel LICENSE）已固化；上游 LICENSE/NOTICE 原文未入镜像，MPL-2.0 文件级义务与模型权重许可需法务确认。
8. **其它已知覆盖边界**：未扫描 insight dev/test 依赖（pytest/ruff/mypy 等不进入镜像）、系统层 Debian 包、Playwright Chromium 二进制；news constraints 本身仍只锁版本未 `--require-hashes`（新增 CI 已校验 digest/constraints/SBOM；如需强制哈希可另开任务为 news 生成 hash lock）。
9. **未 commit/push/reset/clean**：全部改动保留在工作区，供 lead 审核后统一处理。

## 8. 证据路径清单

- 本报告：`E:/news/docs/implementation-reports/wp10-supply-chain-insight-report.md`。
- insight：`MODEL_MANIFEST.json`、`requirements.lock`、`tools/check_supply_chain.py`、`tests/test_model_integrity.py`、`tests/tools/test_check_supply_chain.py`、`docs/supply-chain/insight-sbom.cdx.json`、`docs/supply-chain/insight-licenses.md`、`.github/workflows/ci.yml`。
- news：`scripts/check_supply_chain.py`、`regression/test_supply_chain.py`、`.github/workflows/deploy-test.yml`、`docs/implementation-reports/wp10-news-sbom.cdx.json`、`wp10-news-licenses.md`、`wp10-sca-results.json`、`wp10-insight-sbom.cdx.json`。
- 本地证据（未提交）：`E:/news/.local/wp10/supply/`（`pytest-full.log`、`ruff.log`、`mypy.log`、`yaml_lint.log`、`docker-pip-install.log`、`cli-verify-real.log`、`cli-verify-empty.log`、`model_files_computed.json`、`hf_license_evidence.json`、`pypi_meta.json`、`news_pypi_meta.json`、`osv_vuln_detail_cache.json`、`sca-osv.json`、`real_cache_verify.json`、`generate_sbom.py`、`generate_news_sbom.py`、`run_osv.py`、`build_manifest.py`、`py_rust_stemmers-LICENSE.txt`）。
- 回滚：撤销本轮修改/新增文件即可；无生产配置、无运行时数据、无生产镜像标签变更。

## 补充更新（2027-01-01）：news lxml CVE 修复状态

- news `lxml` HIGH `CVE-2026-41066`（`GHSA-vfmq-68hx-4jfw` / `PYSEC-2026-87`）已通过升级至 **6.1.0** 修复：`pyproject.toml`、`docker/constraints.txt`、`uv.lock`、news SBOM/许可证清单与 `wp10-sca-results.json` 已同步更新。
- news 运行约束 19 个包 OSV 复扫 **0 命中**；`wp10-sca-results.json` 中 `news_runtime` 命中数为 0，并保留原其它 target 结果与 `rescans` 记录。
- 详见：`E:/news/docs/implementation-reports/wp10-lxml-cve-fix-report.md`。本更新仅说明该 CVE 修复状态，不改写本报告其它结论与历史扫描口径。
