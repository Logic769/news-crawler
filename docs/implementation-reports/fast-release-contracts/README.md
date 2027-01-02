# fast-release 合同冻结快照

本目录为 Run `fr-20270101-1200` 在 WP0 冻结、WP1–WP6 集成后刷新（additive）的只读合同基线，权威文件与说明见上级报告 [fast-release-contract-freeze-2027-01-01.md](../fast-release-contract-freeze-2027-01-01.md) 与 [fast-release-baseline-2027-01-01.md](../fast-release-baseline-2027-01-01.md)。

| 文件 | SHA-256 | 说明 |
| --- | --- | --- |
| `news-openapi.json` | `bcc45d4064ada8d1e1760cf90b0d3f7b2ee561dc5ca303f6cbc620e7cff4314b` | news-crawler API v1.1.2，17 paths / 20 schemas（WP1 后未变） |
| `news-insight-openapi.json` | `722b5050544f81b1c3cf4108942e87239b1bb02dc86a5f3dbf4208fd8e8e32db` | news-insight v0.1.0，51 paths / 18 schemas（additive 新增 POST /v1/jobs/{job_id}/cancel） |
| `news-schema.json` | `217e924ce4242588db6b1195b26fce28f216e6d1043db732498f6f0f6f688ce3` | news 新库 user_version=14，8 表 / 39 索引 |
| `news-insight-schema.json` | `2b5fb4a34e3eb9dc872770d82a923e780a067bb89ed9e8cfe4b9c3c1ca103326` | news-insight 新库 39 表 / 113 索引；llm_attempts additive 增 provider/operation |
| `shared-fixtures-sha256.json` | `7457e595372a5e0b29646a47a51662a5281a7eefced4c3e153d60b1509c7a424` | **同步前基线**（WP0 12:09 生成）：逐文件记录权威/Web/Android 快照，Web 当时有 v1 4 个、v2 10 个字节差异；同步后仅 **contract-v2** 经 WP7 E15 复验：权威/Web/Android 三处 `node verify.mjs` exit 0、contract-v2 镜像逐字节一致且无多余文件（`fast-release-wp7/results.json` E15，13 checks passed），E16 仅运行 Web `tests/contractV2.spec.ts` 且 passed；**contract（v1）镜像同步后未独立复验**，不据此宣称 v1 逐字节一致 |
| `manifest.sha256` | `41887965fb04bc3ac1f94826ec4053ff77ec71b55c4fa4b0b65a3c8cd9a17339` | 上列 5 个快照的 SHA-256 清单 |

生成方式：WP0 脚本（隔离临时目录/合成配置，不触碰生产）并对提交后的 worktree 重新运行；旧快照保留于 `E:\news\.local\fast-release-2027-01-01\contracts\` 供差异审计。所有变更为 additive；新旧默认开关默认 legacy/off。

## 校验 `manifest.sha256`（兼容 CRLF 检出）

`manifest.sha256` 在 Windows 检出为 CRLF；GNU `sha256sum -c` 会把行尾 `\r` 当成文件名的一部分而报找不到文件，并非快照字节不匹配。校验时只规范化传给校验工具的清单输入，不改动被校验的快照字节，也不要改写 `manifest.sha256` 本身（其自身 SHA-256 见上表）：

```bash
# Linux / Git Bash / WSL（GNU coreutils）
tr -d '\r' < manifest.sha256 | sha256sum -c -
# macOS（系统自带 Perl shasum，无需安装 GNU coreutils）
tr -d '\r' < manifest.sha256 | shasum -a 256 -c -
```

说明：`tr -d '\r'` 仅作用于清单管道输入；macOS 默认没有 `sha256sum`，请使用系统自带的 `shasum -a 256 -c -`（或先 `brew install coreutils` 安装 `sha256sum`）。校验工具仍按清单中的文件名读取并校验原始快照字节。
