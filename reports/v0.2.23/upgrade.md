# Strata v0.2.23（0.1.70）升级报告

- 日期：2026-11-28
- 目标版本：Strata `v0.2.23`（tag commit `4560d03793482ef367294cfbd86a4df8d5679e72`，源码随附 `engine/CMakeLists.txt` 与引擎均标注 `0.1.70`，`build_id`: `ebda56cbaa19+cuda13.0`）
- 升级前版本：Strata `v0.2.22`（引擎 `0.1.69`，commit `b28ca95e3e6847f2d5e317994f253b66716deeaa`）
- 升级结果：**通过验收并留任**（`upgrade_release` 零故障完成；`X1` Codex 读写沙盒冒烟通过；150K 与 ARW Spec Readiness `n=3` 均通过，见[150K 与 SR 复验报告](verify-150k-sr.md)）

## 1. 上游制品获取与签名校验

本次经 `~/projects/.hub/bin/direct-dl.py` 优先直连下载 `v0.2.23` 全部 5 项制品至 `artifacts/strata/0.2.23/`（总下载 `544,860,248` 字节 / 约 `544.9 MB`；引擎包与 `strata-feed.json` 分别走物理网卡 `Ethernet` Class A / Class B 直连，VPN 当日流量 `0 B`），核对 `SHA256SUMS.txt`（`4,435` 字节，SHA-256 `e2b68563adf5e074b6dabc05e955427edc46b002ede7b133e2c5e35fb5d81feb`）及 Ed25519 签名密钥 `5d1bc23abbeffd0d` 全部一致：

| 制品 | 字节数 | SHA-256 | 校验 / 说明 |
|---|---:|---|---|
| `strata-engine-0.1.70-windows-x86_64-cuda-cuda13.tar.gz` | 494,708,298 | `b8a45d1c495af4ff37fe7a1db530646214ffee80a99145aefd856f2d9cfd6757` | direct-dl Class A（241.129 s，均速 16.41 Mbps）；清单 SHA `2354706e2df7fffc7a24293971d54da9fd8dac8871bd13e527db4de5d30e22a4`，Ed25519 通过 |
| `Strata-0.2.23.zip` | 50,108,783 | `d994541a04bd407143fa3f01f10f76aa9c6ad973594b66dc3ff769bfd84770d0` | GitHub tag ZIP（commit `4560d03793482ef367294cfbd86a4df8d5679e72`） |
| `strata-feed.json` | 38,581 | `5c375745afb0e04c21fa7d7365880a074ea75038e42b3fe0a35fddaacc141a51` | direct-dl Class B；sequence `138` |
| `strata-feed.json.sig` | 151 | `a476394980d71ab38b5d678ed5c0d373fcafc3fe9006eda32956c1ab7f30503c` | Ed25519 密钥 `5d1bc23abbeffd0d` 校验通过 |
| `SHA256SUMS.txt` | 4,435 | `e2b68563adf5e074b6dabc05e955427edc46b002ede7b133e2c5e35fb5d81feb` | 发布清单原文留存 |

`artifacts/strata/` 仅保留当前生产 `0.2.23/` 与前一版 `0.2.22/`。

## 2. 升级前差异审计

对比已装 `v0.2.22` 与 `Strata-0.2.23.zip` 源码关键路径：

- `terminal/requirements.txt`：SHA-256 保持 `8036a1c8db31b4c22a137e7100ed3b6dba9bb7e0e3886fb25cc2cefd8b54ecfb`，无新增或变更依赖（`dependencies_modified: false`）。
- `AGENTS.md`：仅更新版本与安装器编号（`0.2.22 -> 0.2.23`、`0.1.69 -> 0.1.70`），新 SHA-256 `5622ab9a8c8a99c4c5738b5527bb9c1a5589f8e43231178051b95dd570086d89`。
- `MODEL_CARD_SAMPLING["qwen4exp"]`：参数保持不变（`thinking`: `temperature=1.0, top_p=0.95, top_k=20`；`instruct`: `temperature=0.7, top_p=0.8, top_k=20, presence_penalty=1.5`），`tests/test_deployment_source.py` 的 `MODEL_CARD_KEYS` 无需修改。
- 引擎关键变更（`#7075` / `dot_x4_policy.hpp`）：`v0.2.23` 默认在 `nt >= 2` 时启用 4-row dot kernels，仅单 token 路径关闭（设 `STRATA_DOT_X4=0` 可退回 `v0.2.22` 行为）。
- `terminal/` 目录相对已装 `0.2.22` 无文件被删除（`removed_upstream_files: []`）。

## 3. 安装执行、配置核对与 X1 冒烟

调用 `python3 -m tools.ops.upgrade_release` 完成升级与源码回读校验（退出码 `0`）：

- **升级前完整目录备份**：保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513`（含 `before.json` 与 `upgrade.json`，用于必要时 `upgrade_release --rollback`）。
- **源码与前端核对**：`source_sha_verified: True`；`expected_startup_sha()` 为 `1cae169a1b1ebcafbd6b0562992d377c84a550f4cd8bea7184340cf033cd17f6`；`config/frontend.json` 保持 `{"listen_interface": "vEthernet (WSL", "port": 8000, "model_port": 8100}`（SHA-256 `1d2e1d8a1bc266a3389715867890d942d1cbd8dd613454b1b738102165a5a632`）。
- **部署与运行参数核对**（`config/installation.json` / `host.deployment` 与首轮引擎日志）：
  - 方案 A 引擎参数生效：`resident RAM mode: 35.58 GiB`、`expert cache 5009 slots, 8.13 GiB VRAM`、`7 expert-pool workers + the host thread`、`adaptive tier asynchronous (--adapt-async 1)`。
  - KV 与路由环境生效：`KV streaming: 20480 of 206584 cells per QSA layer in VRAM, the K/V in 2.44 GiB of pinned RAM`、`STRATA_ROUTE_PRIOR=1.5`、`STRATA_ROUTE_TAIL_SKIP=7 is ON`（`host.engine_environment` 因引擎提权进程权限边界返回 `access denied`，属预期）。
  - 草稿器钉死有效：`MTP draft layer loaded (Q2_0 S2), 837 MiB VRAM`、`--lookup-max-t 12: MTP windows up to 4 tokens`。
- **隔离短调用链冒烟（Codex `X1`）**：在临时目录 `/tmp/strata-smoke-v0223`（测完已删）先后完成 `--sandbox read-only`（读取 `notes.txt` `seed=v0223-smoke-check`，`10,071` tokens）与 `--sandbox workspace-write`（读取并写出 `out.txt` `17+25=42`，`9,685` tokens），两次均正常归还租约；事后 `/health` 返回 `lease == "free"`，`startup_instructions.sha256 == "1cae169a1b1ebcafbd6b0562992d377c84a550f4cd8bea7184340cf033cd17f6"`、`source_sha256 == "5f9efc028c9e6a73ba23c52521312cb9c73ac4f848b0d1b2d82e6a526162449e"`。本机未安装 `claude` CLI，Claude Code 段与 `claude_compact_probe` 未在本机运行。
