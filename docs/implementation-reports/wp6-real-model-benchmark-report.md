# WP6 真实语义模型 / ONNX 并发与检索基准报告（2027-01-01）

- **任务**：`task-37`（tree `tree-3415291689184691`；关联 `wp6-model-runtime` / `wp6-bench` / `wp10-bench`）。
- **状态**：真实离线权重已从本机镜像只读提取并完成加载、哈希、线程/并发/压力与 5k 真实语义检索基准；**未发现竞态或崩溃，无 Must**。
- **是否触碰生产：否**。未修改生产容器/配置/DB、未重启容器、未写 `E:\newsdocker`、未下载模型、未联网推理、未 commit/push；仅新增 `.local/wp6/real_models`、`.local/wp6/real_model` 下证据与本报告。**未改业务源码**（见 §1 哈希快照）。
- **证据目录**：权重 `E:\news\.local\wp6\real_models\models`；脚本/原始 JSON `E:\news\.local\wp6\real_model\`。

## 0. 结论摘要（先看）

1. **离线真实模型可用**：用当前 `E:\news-insight` 工作区代码 + `.venv`（Python 3.14.7 / fastembed 0.10.0 / onnxruntime 1.32.0 CPU / numpy 2.6.0），设置 `HF_HUB_OFFLINE=1`、`LOCAL_MODEL_CACHE` 指向离线目录、`local_files_only=True`，`LocalModelRuntime.load()` 返回 `available=True / rerank_available=True`；embed 512 维、L2 范数 1.0、重复调用逐位一致；rerank 将相关政策文档打 0.999、无关体育文档打 0.000037。
2. **权重来源与哈希可核**：来自本地镜像 `news-v3-insight:1.2.0`（ID `sha256:1c3d1ac3…1b6e4834`）的 `/app/models`，只读提取到 `E:\news\.local\wp6\real_models\models`；embed ONNX SHA-256 `1294ea4b…230aad38`（94,781,076 B）、rerank ONNX SHA-256 `15b9a8c3…fcaf06d2b`（1,112,459,588 B），与镜像内直接计算及 HF 缓存 `trees/*.json` 的 `lfs_sha256` 三方一致。
3. **并发锁行为符合设计**：1/2/4/8/16 线程矩阵中，同一模型 ONNX 调用最大并发严格为 1，embed 与 rerank 跨模型最大并发为 2 且实际观测到重叠；所有并发调用结果与串行基线一致（0 mismatch / 0 error），60 秒 8 线程混合压力 476 次真实调用 0 错误、0 mismatch、内存稳定。**未去锁、未改代码，未发现竞态/崩溃。**
4. **真实 rerank 成本是最大性能风险（需决策，非 Must 代码缺陷）**：5k 合成数据上真实 `semantic_no_rerank` P50 47.1ms；开启真实 rerank 后 `semantic_with_rerank` P50 **1953.6ms**、`semantic_hybrid` P50 **4552.3ms**（threads=4；同机 16 逻辑 CPU）。搜索全链路开启 bge-reranker-base 时已明显超过 300ms 目标；这不是 LLM/fake 测试可代表的成本，建议 lead 决策部署默认 rerank 开关/候选 K/线程数或扩容。
5. **LOCAL_MODEL_THREADS**：本机 threads=8 最快（embed_batch8 P50 117ms、rerank_2docs P50 163ms、rerank_8docs P50 613ms）；默认 threads=4 约慢 1.5×；threads=16 因争用回退（embed_batch8 210ms、rerank_2docs 402ms）。未改配置。
6. **查询缓存真实收益**：5k 上冷缓存每次调用真实 embed 1 次、热缓存 0 次；热缓存命中延迟 P50 0.174ms。清除进程本地缓存后，共享 SQLite 缓存命中（0 次模型调用，P50 41.74ms）。但因短查询真实 embed 仅约 4ms，5k no-rerank 场景缓存带来的端到端墙钟节省有限（49.5→45.1ms）；对跨 worker/大模型场景仍避免重复模型调用。
7. **供应链缺口仍在**：镜像 `/app/models` 内**没有 `MODEL_MANIFEST.json`**，镜像 ENV 也没有 `LOCAL_EMBED_REVISION/SHA256`、`LOCAL_RERANK_REVISION/SHA256`；`model_runtime.load()` 仍不校验权重哈希。本次哈希由外部脚本独立核验，未改业务代码。离线缓存也无模型卡/LICENSE 文件，上游许可未能在离线条件下独立验证。

## 1. 环境、隔离与快照

| 项 | 值 |
| --- | --- |
| 主机 | Windows 11 (10.0.26300)，16 逻辑 CPU |
| Python / 环境 | `E:\news-insight\.venv\Scripts\python.exe`，Python 3.14.7 |
| 关键包 | fastembed 0.10.0；onnxruntime 1.32.0（providers: AzureExecutionProvider, CPUExecutionProvider）；numpy 2.6.0 |
| 离线开关 | 所有脚本 Python 进程内清除名字含 `proxy` 的环境变量；`HF_HUB_OFFLINE=1`、`TRANSFORMERS_OFFLINE=1`、`local_files_only=True`、`LOCAL_MODEL_CACHE=E:\news\.local\wp6\real_models\models` |
| 模型 | embed `BAAI/bge-small-zh-v1.5`（实际缓存 `Qdrant/bge-small-zh-v1.5` fastembed 映射）；rerank `BAAI/bge-reranker-base` |
| 网络 / 生产 | 推理零联网；仅本地 Docker 镜像只读 `docker create/run --rm --network none`；未挂载/写入生产卷 |
| 源码快照（本轮未改） | `model_runtime.py` SHA-256 前缀 `dc6308d35676d8a0`；`search_semantic.py` `45fa7a8bcee4d324`；`query_cache.py` `519e9e1c10b80002`；`settings.py` `dcd0f3804f6c5b45`；`backfill_embeddings.py` `9a2451be22776cc4`；`tools/wp6_scale_bench.py` `c6d6d295373700b8`（与 WP6 审查快照一致；完整哈希见 `env_facts.json`） |

## 2. 权重提取、完整性与清单核对

- 提取方法：`docker create --name wp6-model-extract-001 news-v3-insight:1.2.0` 后 `docker cp` 因 Windows 侧创建符号链接权限失败；改为 `docker create` 临时容器执行 `tar -chzf /tmp/models.tgz -C /app models`（解引用符号链接，不启动应用），`docker cp` 单文件 tar 后本地解压；临时容器均 `docker rm`，`docker ps -a --filter name=wp6-model` 为空。
- 镜像内直接计算哈希（`docker run --rm --network none --entrypoint sha256sum news-v3-insight:1.2.0 ...`）与解压后本地计算哈希、HF `trees/*.json` 的 `lfs_sha256` 对比如下：

| 模型 | revision（`refs/main`） | 权重文件 | 大小 (bytes) | SHA-256 | 与镜像/HF 清单 |
| --- | --- | --- | ---: | --- | --- |
| BAAI/bge-small-zh-v1.5 | `46fbe35fd4374a00fee7de77dfddaeb6dd6a2c59` | `model_optimized.onnx` | 94,781,076 | `1294ea4b6331115a353d81f96b85e8c8d7fdcc284453d5b2fab5b016230aad38` | 一致 |
| BAAI/bge-reranker-base | `2cfc18c9415c912f9d8155881c133215df768a70` | `onnx/model.onnx` | 1,112,459,588 | `15b9a8c3da82eddf263df571281166e00e9308fe19d077084b642ebfcaf06d2b` | 一致 |
| BAAI/bge-reranker-base | 同上 | `tokenizer.json` | 17,098,107 | `9eb652ac4e40cc093272bbbe0f55d521cf67570060227109b5cdc20945a4489e` | 一致 |

- 提取 tar 的 SHA-256：`3fe787f608f40bd034d90b437888cd13029ae88bed58a5e7001ab6f1c8cfb07d`；解压副本合计 3,673,905,314 B（因解引用把共享 blob 与 snapshot 各留一份；模型实际权重约 1.2GB）。
- 配置核对：embed `config.json` hidden_size=512 / 4 层 / vocab 21128；rerank hidden_size=768 / 12 层 XLM-RoBERTa；文件名与缓存 `refs/main` 一致。
- **清单缺失**：镜像内 `find / -name 'MODEL_MANIFEST*'` 无结果；`docker image inspect` 的 Env 仅 `LOCAL_MODEL_CACHE=/app/models`，无 revision/sha256 值；`Dockerfile` 的 `python -m app download-models` 本应写 `MODEL_MANIFEST.json`，但本镜像未留存（可能构建阶段/清理差异）。原 WP10 SC-3 缺口仍成立。
- **许可**：离线缓存只有权重/config/tokenizer，无 LICENSE/README/模型卡，未联网拉取，故不对许可做独立确认；仅记录上游模型名为 BAAI/bge-*，不能以本报告替代许可证审查。

## 3. 真实加载核验与加载并发

实际命令（脚本内清 proxy、设置离线变量）：
```powershell
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 'E:\news\.local\wp6\real_model\load_check.py'
& 'E:\news-insight\.venv\Scripts\python.exe' -X utf8 'E:\news\.local\wp6\real_model\load_concurrency_probe.py'
```
- `load_check.json`：`Settings()` + `build_model_runtime()` + `runtime.load()` 成功；模型加载 **4438.1ms**；进程工作集 46.83MB → **1513.23MB**，峰值 1996.02MB；embed 3 条 19.58ms（首调）、512 维、范数均为 1.0、重复调用最大绝对差 0.0；rerank 3 文档 119.87ms，sigmoid 分数 `[0.030529, 0.000037, 0.999063]`（相关政策文档 0.999，无关体育文档 0.000037），全部在 [0,1]。
- 加载独占后工作集约 1515MB（仅 embed 不含 rerank 的独立进程为 337MB；完整双模型见各表）。
- `load_concurrency.json`：4 线程用 Barrier 同时调用同一 `LocalModelRuntime.load()`，全部返回 True（耗时 4741.77–4741.88ms，总 4745.97ms），`id(_embedder)` 唯一、`id(_reranker)` 唯一，随后 embed/rerank 均成功。

## 4. 真实模型微基准（threads=4）

命令：`...\python.exe -X utf8 E:\news\.local\wp6\real_model\bench_micro.py --mode threads --threads 4 --out ...\bench_threads_4.json`；结果 `bench_threads_4.json`（及核心 `bench_micro_core.json` 的 `latency`）。文本为基准内置合成中文；warmup 后计时；同机共享资源，绝对值可能波动。

| 场景 | 单位/调用 | n | 均值 ms | P50 ms | P95 ms | 吞吐（P50 推算） | errors |
| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |
| embed_single（短查询） | 1 | 20 | 4.16 | 4.27 | 4.53 | — | 0 |
| embed_batch2 | 2 | 12 | 40.95 | 40.78 | 46.19 | ~49 文本/s | 0 |
| embed_batch8 | 8 | 8 | 184.26 | 183.64 | 194.27 | ~43.6 文本/s | 0 |
| embed_batch32 | 32 | 5 | 710.17 | 697.81 | 762.01 | ~45.9 文本/s | 0 |
| rerank_1doc | 1 | 5 | 130.57 | 129.60 | 139.08 | ~7.7 文档/s | 0 |
| rerank_2docs | 2 | 4 | 277.33 | 277.53 | 298.11 | ~7.2 文档/s | 0 |
| rerank_4docs | 4 | 3 | 460.03 | 461.04 | 474.88 | ~8.7 文档/s | 0 |
| rerank_8docs | 8 | 2 | 912.82 | 912.82 | 914.83 | ~8.8 文档/s | 0 |

说明：rerank 文档为约 200–300 字中文；P50 推算吞吐 = 单位数 / P50。批量 embed32 与 batch8 的文档吞吐接近（约 45 文本/s），短查询单条 4ms 受启动开销主导。

### 4.1 LOCAL_MODEL_THREADS 扫描（每档独立进程，无并发请求）

命令：对 1/2/4/8/16 各执行 `bench_micro.py --mode threads --threads N --out bench_threads_N.json`；下表为 P50 ms（单位同 §4；完整 p95/均值见 JSON）。

| threads | embed_single | embed_batch8 | embed_batch32 | rerank_2docs | rerank_8docs | 加载后工作集 MB |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 8.04 | 504.60 | 2325.70 | 833.45 | 2866.20 | 1512.97 |
| 2 | 4.57 | 291.51 | 1248.08 | 413.75 | 2015.03 | 1513.57 |
| 4（默认） | 4.11 | 177.38 | 724.23 | 267.16 | 1028.37 | 1514.71 |
| **8** | **3.22** | **117.08** | **653.16** | **163.31** | **612.81** | 1516.40 |
| 16 | 5.90 | 210.23 | 1040.26 | 402.31 | 1195.85 | 1519.55 |

- 16 线程反而比 8 慢（约 1.8–2.4×）：逻辑 CPU 16 下 ONNX 线程与共享机器争用/超线程效应；默认 4 较 8 约慢 1.5–1.7×。内存各档稳定在约 1.51–1.52GB。未改默认配置。

## 5. 并发矩阵（1/2/4/8/16）与正确性

方法：`bench_micro_core.json`；使用当前 `LocalModelRuntime` 原代码（未去锁），仅在运行时实例的 `_embed_lock`/`_rerank_lock` 外包一层只读计数 TrackingLock 观测临界区并发（不改变锁行为）。每档：embed_only 32 次调用（每次 2 条文本）、rerank_only 12 次调用（每次 2 文档）、mixed_overlap 8 次 embed_batch8 + 8 次 rerank_2docs 交错提交。每次结果与串行基线比较（embed 容差 1e-5，rerank 容差 1e-5）；同时校验 embed 输出长度/范数。

| 线程数 | 模式 | 总调用 | 墙钟 s | 吞吐 calls/s | 调用延迟 P50 / P95 ms | 最大并发 embed/rerank/combined | 跨模型重叠观测 | mismatch / error |
| ---: | --- | ---: | ---: | ---: | --- | --- | ---: | --- |
| 1 | embed_only | 32 | 1.283 | 24.95 | 39.95 / 47.20 | 1 / 0 / 1 | 0 | 0 / 0 |
| 2 | embed_only | 32 | 1.217 | 26.29 | 75.91 / 86.10 | 1 / 0 / 1 | 0 | 0 / 0 |
| 4 | embed_only | 32 | 1.280 | 25.01 | 159.49 / 169.33 | 1 / 0 / 1 | 0 | 0 / 0 |
| 8 | embed_only | 32 | 1.273 | 25.14 | 312.68 / 320.77 | 1 / 0 / 1 | 0 | 0 / 0 |
| 16 | embed_only | 32 | 1.222 | 26.19 | 589.39 / 608.59 | 1 / 0 / 1 | 0 | 0 / 0 |
| 1 | rerank_only | 12 | 2.867 | 4.19 | 238.60 / 250.42 | 0 / 1 / 1 | 0 | 0 / 0 |
| 2 | rerank_only | 12 | 2.938 | 4.09 | 490.99 / 514.90 | 0 / 1 / 1 | 0 | 0 / 0 |
| 4 | rerank_only | 12 | 2.839 | 4.23 | 916.49 / 970.41 | 0 / 1 / 1 | 0 | 0 / 0 |
| 8 | rerank_only | 12 | 2.890 | 4.15 | 1541.18 / 1932.62 | 0 / 1 / 1 | 0 | 0 / 0 |
| 16 | rerank_only | 12 | 2.914 | 4.12 | 1589.87 / 2763.18 | 0 / 1 / 1 | 0 | 0 / 0 |
| 1 | mixed_overlap | 16 | 3.493 | 4.58 | 211.22 / 272.33 | 1 / 1 / 1 | 0 | 0 / 0 |
| 2 | mixed_overlap | 16 | 2.222 | 7.20 | 252.10 / 335.48 | 1 / 1 / **2** | 10 | 0 / 0 |
| 4 | mixed_overlap | 16 | 2.312 | 6.92 | 511.94 / 680.52 | 1 / 1 / **2** | 13 | 0 / 0 |
| 8 | mixed_overlap | 16 | 2.185 | 7.32 | 860.75 / 1129.99 | 1 / 1 / **2** | 14 | 0 / 0 |
| 16 | mixed_overlap | 16 | 2.204 | 7.26 | 1107.11 / 1999.15 | 1 / 1 / **2** | 14 | 0 / 0 |

要点：
- **同模型严格串行**：所有档位 `max_concurrency_embed=1`、`max_concurrency_rerank=1`；并发增加只使调用延迟/锁等待上升（如 embed_only P50 39.95→589.39ms），吞吐基本持平（24.95→26.19 calls/s；rerank 4.09–4.23 calls/s），证明锁按预期序列化，没有无界并行冲击 ONNX。
- **跨模型可重叠**：mixed 模式 levels≥2 时 combined=2、跨模型重叠观测 10–14 次；总墙钟从单线程 3.493s 降到约 2.18–2.31s，吞吐 4.58→约 7.2 calls/s（约 1.6×）。
- **正确性**：所有 5 档 × 3 模式 `mismatches=0`、`errors=0`；embed 相对基线 `diff=0`，batch8 范数最大误差 7.47e-8；rerank 相对基线 `diff=0`。

### 5.1 60 秒并发压力（`bench_micro_core.json.stress`）

| 指标 | 值 |
| --- | --- |
| 时长 / workers | 61.65s（目标 60s）/ 8 线程 |
| 调用 | embed 236 次 + rerank 240 次 = 476 次（全部真实推理） |
| 错误 / mismatch | **0 / 0** |
| 最大并发 embed/rerank/combined | 1 / 1 / 2；跨模型重叠观测 236 次 |
| 内存（工作集） | 加载后 1514.52MB；并发后 1642.12MB；压力后 1642.29MB（峰值 1997.18MB，稳定） |

### 5.2 直接 fastembed/ONNX 无锁并发探针（仅供信息，不用于去锁）

`raw_onnx_probe.py` 在独立进程直接并发调用 `TextEmbedding.embed` / `TextCrossEncoder.rerank`（绕过 runtime 锁，短调用少量样本；生产锁与代码未改）：

| 模型 | 线程 | 调用数 | 成功/错误 | mismatch | 最大绝对差 | 墙钟 s |
| --- | ---: | ---: | --- | ---: | ---: | ---: |
| embed | 2 | 2 | 2 / 0 | 0 | 0.0 | 0.036 |
| embed | 4 | 4 | 4 / 0 | 0 | 0.0 | 0.056 |
| embed | 8 | 8 | 8 / 0 | 0 | 0.0 | 0.087 |
| rerank | 2 | 4 | 4 / 0 | 0 | 0.0 | 0.265 |
| rerank | 4 | 8 | 8 / 0 | 0 | 0.0 | 0.379 |

本小样本探针未观察到 ONNX/fastembed 直接并发错误或数值差异，但调用量小且不含长序列/长时间持续并发；**不足以作为移除业务锁的依据**。生产默认保留同模型串行锁；如未来要去锁需独立长时压力与逐位正确性评估。

## 6. 真实 5k 语义检索 sanity

### 6.1 隔离数据与真实文档向量

- 数据：通过 SQLite backup API 将既有 WP6 5k 合成数据集（seed 20261231）复制到 `E:\news\.local\wp6\real_model\dataset_5000\insight.db`（源数据集未改）；5000 篇 analyzed_articles。
- 真实向量：使用 `db.article_embed_text(title, body, max_chars=500)` 与真实 `BAAI/bge-small-zh-v1.5`，`prepare_real_embeddings.py --threads 4 --batch 32`，写入 `article_embeddings`（model=`BAAI/bge-small-zh-v1.5`、dim=512、含 text_hash/content_hash/hash_version/preprocess_version）。覆盖原 fake model 行（仅隔离副本）。
- 结果（`dataset_5000/embeddings_meta.json`）：5000/5000 成功，失败 0，范数异常 0，耗时 **315.7s**，吞吐 **15.84 docs/s**；覆盖率 1.0、孤儿向量 0、`missing_embedding_ids=0`；embed-only 进程内存 337MB。

### 6.2 检索延迟与结果稳定性（`search_sanity.json`）

统一条件：真实 runtime（embed+rerank，threads=4，离线缓存），固定查询 `专精特新企业培育入库`，5k 数据，per_category=20、rerank_max_per_category=3、rerank_doc_chars=300、rerank_min_score=0.2、query_cache 按场景。全部 errors=0；同一场景多次运行结果 JSON SHA-256 完全一致（digest_stable=true）。

| 场景 | n | P50 ms | P95 ms | 每次 embed 调用 | 结果摘要 digest 前缀 / 稳定性 |
| --- | ---: | ---: | ---: | --- | --- |
| keyword_baseline（仅对照 sanity，不同查询） | 5 | 95.86 | 98.28 | — | `6ee92651…`; total 672; stable |
| semantic_no_rerank（cache off） | 5 | 47.10 | 50.37 | 1 | `72206a28…`; total 21; stable |
| semantic_filtered（category+source+date，rerank off） | 5 | 7.88 | 8.25 | 1 | `8e48d2c5…`; total 3; stable |
| semantic_with_rerank（cache off） | 2 | 1953.62 | 1960.90 | 1 | `1b40dd30…`; total 21; stable |
| semantic_hybrid（rerank on，keyword ∪ semantic） | 2 | 4552.32 | 4779.31 | 1 | `b76bbc5b…`; total 31; stable |
| semantic_query_cache_cold（每次清缓存） | 5 | 49.53 | 59.22 | [1,1,1,1,1] | `72206a28…`; stable |
| semantic_query_cache_warm（同查询热缓存） | 10 | 45.09 | 64.69 | [0,0,0,0,0,0,0,0,0,0] | `72206a28…`; stable |

说明：
- `semantic_no_rerank` 与 `semantic_query_cache_cold/warm` 的 digest 相同（`72206a28…`），证明缓存开关不改变结果；与 `semantic_with_rerank`/hybrid 的 digest 不同是重排排序/候选集变化的预期行为。
- **rerank 成本**：`semantic_with_rerank` 约 1.95s，主要是对每类 top-3（共 21 篇）做 bge-reranker-base CPU 推理（~100–250ms/篇量级）；`semantic_hybrid` 约 4.55s（更慢来自关键词侧候选合并后重排文档更多/更长及关键词扫描，n=2 共享机器波动）。`semantic_no_rerank` 47ms 与 WP6 fake no_rerank 50.5ms 接近（真实短查询 embed 仅约 4ms，DB 扫描占主导）。
- 关键词 `keyword_baseline` 的 total=672，而带 `_CANDIDATE_LIMIT` 的较长查询在 stderr 提示候选集打满 2000；语义结果 21 篇（每类 top-3）`truncated=true` 为语义按类 top-K 截断的既有语义。

### 6.3 真实查询缓存收益

- 冷（每次 `clear_all_query_caches`）：5/5 次都实际调用 `embed_texts` 1 次；P50 49.53ms。
- 热（同 runtime 同查询）：10/10 次模型调用为 0；P50 45.09ms；本地缓存统计（warm 阶段）hits=10、misses=1、hit_rate=0.9091；缓存命中本身延迟 P50 0.174ms / P95 0.223ms（max 0.253ms）。
- 共享 SQLite 缓存（settings 指向隔离 DB、`query_embed_cache_shared_enabled=True`）：首次调用 embed 1 次、耗时 79.42ms，`query_embedding_cache` 写入 1 行；随后仅清空进程本地缓存再查 5 次：**embed 调用 0 次**、结果 digest 与首次相同、P50 41.74ms / P95 71.93ms；`shared_hit_confirmed=true`。
- 结论：缓存机制真实有效并避免模型调用；但 5k + 短查询场景真实 embed 仅约 4ms（占 47ms 总耗时 ~8%），端到端墙钟改善约 4–5ms；缓存主要保护跨请求/跨 worker 重复 embedding 成本。真实生产若开启 rerank，rerank 成本才是主导。

### 6.4 多查询 sanity（仅合理性/稳定性，不宣称质量达标）

每查询运行 2 次 `semantic+rerank`（cache on）；5 个查询全部 `semantic_status=ok`、`reranked=true`、两次 digest 一致。

| 查询 | keyword_total | semantic_total/count | semantic 两次耗时 ms | 稳定 | Top-1 标题（合成数据） |
| --- | ---: | --- | --- | --- | --- |
| 专精特新企业培育入库 | 672 | 21 / 21 | 2053.33, 1992.87 | 是 | 关于开展2026年度示例专精特新企业培育入库工作的公告 |
| 高层次人才计划申报 | 2000（候选上限） | 21 / 21 | 2174.55, 2230.11 | 是 | 关于2026年度示例高层次人才计划申报工作的补充通知 |
| 绿色低碳技术应用案例 | 2000（候选上限） | 21 / 21 | 2311.14, 2207.39 | 是 | 关于征集2026年度示例绿色低碳技术应用案例的通知 |
| 企业技术中心认定 | 2000（候选上限） | 21 / 21 | 2529.64, 2263.32 | 是 | 关于做好2026年示例企业技术中心认定工作的通知 |
| 研发费用补贴政策 | 2000（候选上限） | 20 / 20 | 4392.42, 4528.52 | 是 | 2026年度示例重点研发计划项目申报指南 |

说明：5 个合成查询的 Top-1 均为语义相关标题，且重复 digest 稳定，可作为“真实模型接入路径、候选/重排/缓存/稳定性”的 sanity；合成数据标题/正文高度模板化且重复，**不能代表真实新闻语义质量（precision/recall/nDCG 未评估）**。

### 6.5 与 WP6 fake 向量基准对照（标注差异，不作质量/同口径验收）

WP6 既有产物 `E:\news\.local\wp6\insight\insight_scale_5000_final.json`（同 5k 数据集、同查询 `补贴`、deterministic 512d fake vectors、fake runtime embed≈0ms/rerank 常数）；本轮为真实 bge 模型 + 真实向量。两者数据相同但向量分布/模型耗时/运行时段/负载不同，**仅作说明，不能当作同条件 A/B**。

| 场景（5k） | WP6 fake P50 / P95 ms | 真实模型 P50 / P95 ms | 差异说明 |
| --- | --- | --- | --- |
| semantic_no_rerank | 50.52 / 54.25 | 47.10 / 50.37 | DB 扫描路径相同，真实短查询 embed 仅约 4ms；结果向量不同所以 digest/ID 不可比 |
| semantic_filtered | 4.95 / 5.39 | 7.88 / 8.25 | 真实 embed 成本加入；绝对仍 <8ms（n=5，共享机器） |
| semantic_with_rerank | 55.70 / 61.08 | 1953.62 / 1960.90 | fake rerank 为常数；真实 bge-reranker-base 对 ~21 篇 CPU 推理占主导（约 35×） |
| semantic_hybrid | 122.32 / 134.33 | 4552.32 / 4779.31 | 真实 rerank + 更多重排文档成本（n=2） |
| semantic_query_cache_cold | 51.95 / 54.24 | 49.53 / 59.22 | 语义相近；真实冷缓存每次确实调用 1 次真实 embed |
| semantic_query_cache_warm | 53.99 / 55.67 | 45.09 / 64.69 | 真实 embed 仅 4ms，热缓存墙钟收益有限；命中子延时 0.17ms |
| keyword_2char（fake） vs keyword_baseline（真实运行查询） | 66.74 / 68.99 | 95.86 / 98.28 | 查询不同（`补贴` vs `专精特新企业培育入库`）且机器时段不同，不构成严格对照 |

- WP6 fake 报告的“semantic_with_rerank 与 no_rerank 接近”在真实模型下**不成立**：开真实 rerank 后延迟从 ~47ms 升到 ~1954ms。后续性能/验收报告不得再引用 fake 的 with_rerank 数字代表真实部署。

### 6.6 检索进程内存

`search_sanity.json.memory_mb`：加载前 47.74MB → 加载后工作集 1514.72MB（峰值 1997.29MB）→ 基准后工作集 1703.35MB（峰值仍 1997.29MB）。共享 SQLite 查询缓存与 5k 搜索未引起持续增长。每个 uvicorn worker 若各自加载两模型约需 1.5GB+ 内存；生产默认单 worker，扩容需按进程计内存。

## 7. 实际命令与产物

```powershell
# 权重提取（临时容器，不启动应用）
docker create --name wp6-model-tar-001 news-v3-insight:1.2.0 sh -c 'tar -chzf /tmp/models.tgz -C /app models && sha256sum /tmp/models.tgz'
docker start -a wp6-model-tar-001
docker cp wp6-model-tar-001:/tmp/models.tgz E:\news\.local\wp6\real_models\models.tgz
docker rm wp6-model-tar-001
tar -xzf E:\news\.local\wp6\real_models\models.tgz -C E:\news\.local\wp6\real_models

# 校验与加载
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\weights_verify.py
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\load_check.py
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\load_concurrency_probe.py

# 线程扫描（1/2/4/8/16 分别运行，--threads N）
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\bench_micro.py --mode threads --threads N --out E:\news\.local\wp6\real_model\bench_threads_N.json

# 并发矩阵 + 60s 压力
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\bench_micro.py --mode core --threads 4 --stress-seconds 60 --out E:\news\.local\wp6\real_model\bench_micro_core.json

# 5k 真实文档向量 + 真实语义检索
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\prepare_real_embeddings.py --threads 4 --batch 32 --rebuild-copy
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\search_sanity.py

# 信息性无锁 ONNX 探针（不用于去锁）
& E:\news-insight\.venv\Scripts\python.exe -X utf8 E:\news\.local\wp6\real_model\raw_onnx_probe.py
```

产物清单（均在 `E:\news\.local\wp6\real_model\`，另有 `real_models\models` 权重）：
- `model_weights_hash.json`、`image_hashes.txt`、`env_facts.json`
- `load_check.json`、`load_concurrency.json`
- `bench_threads_1/2/4/8/16.json`、`bench_micro_core.json`
- `dataset_5000/insight.db`（隔离副本，含 5000 条真实向量）、`dataset_5000/embeddings_meta.json`
- `search_sanity.json`
- `raw_onnx_probe.json`
- 脚本：`weights_verify.py`、`load_check.py`、`load_concurrency_probe.py`、`bench_micro.py`、`prepare_real_embeddings.py`、`search_sanity.py`、`raw_onnx_probe.py`（及辅助 `calibrate.py`、`inspect_dataset.py`）

## 8. 未验证项、边界与移交决策

1. **未验证/未做**：未做分钟以上多模型长时 soak（仅 60s 8 线程 + 476 次调用与短 raw 探针）；未做 HTTP 多 worker/20 并发 2h；未在 Linux 容器内实测推理性能/内存（本机 Windows venv）；未测 GPU、OS 冷磁盘缓存、真实生产新闻语料的语义质量（精确率/召回/nDCG）；未测真正多进程共享 query cache 并发；未改/未验证 Docker 运行期模型加载与镜像重建；未联网下载或审核上游 LICENSE（离线缓存无 license 文件）。
2. **供应链待办（WP10 SC-3 仍有效）**：模型 manifest 未留在镜像；镜像构建参数 revision/sha256 为空；`LocalModelRuntime.load()` 不校验权重哈希。本次已完成外部哈希核验（与 HF LFS 清单/镜像内一致），但运行期仍不会 fail closed；建议后续在受控构建/加载链路补齐 manifest + hash 强校验（需另立任务，不属本基准改动范围）。
3. **性能决策项（需 lead/WP6/WP11 确认）**：真实 rerank 在 5k 上 ~1.95s/次、hybrid ~4.55s/次（16 逻辑 CPU、threads=4），超过 300ms 目标；可选方向包括默认关闭/按需 rerank、降低 `rerank_max_per_category`/文档数、提高 `LOCAL_MODEL_THREADS` 到 8（本机实测约 35–45% 改善）、或独立推理资源/缓存重排结果。另一个决策项是每 worker 约 1.5GB 模型常驻内存。本报告只给实测，不改配置/业务代码。
4. **并发结论边界**：真实并发验证覆盖 1/2/4/8/16 线程下同模型串行、跨模型重叠、正确性、60s 压力与 4 线程并发 load；未发现错误/竞态/崩溃，因此无 Must。未去锁，也不建议仅凭小样本 raw 探针去锁。
5. **是否触生产**：**否**。本子代理未执行任何生产容器重启、exec、写库、改配置或镜像构建；仅只读使用本地镜像内容并清理临时容器；生产目录/容器/数据未由本任务修改（其他并行任务的变更不在本报告范围内）。

## 9. 证据索引

- 权重与清单：`E:\news\.local\wp6\real_model\model_weights_hash.json`、`image_hashes.txt`、`env_facts.json`；权重目录 `E:\news\.local\wp6\real_models\models`。
- 加载/线程/并发/压力：`load_check.json`、`load_concurrency.json`、`bench_threads_*.json`、`bench_micro_core.json`、`raw_onnx_probe.json`。
- 5k 真实向量与检索：`E:\news\.local\wp6\real_model\dataset_5000\embeddings_meta.json`、`search_sanity.json`；对照 `E:\news\.local\wp6\insight\insight_scale_5000_final.json`。
- 相关前序报告：`docs/implementation-reports/wp6-implementation-report.md`、`wp6-review.md`、`wp10-audit-plan.md`、`wp1-production-recovery-2027-01-01.md`。
