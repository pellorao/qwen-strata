# Strata v0.2.23（0.1.70）升级报告

- 日期：2026-11-28
- 目标版本：Strata `v0.2.23`（tag commit `4560d03793482ef367294cfbd86a4df8d5679e72`，源码随附 `engine/CMakeLists.txt` 与引擎均标注 `0.1.70`，`build_id`: `ebda56cbaa19+cuda13.0`）
- 升级前版本：Strata `v0.2.22`（引擎 `0.1.69`，commit `b28ca95e3e6847f2d5e317994f253b66716deeaa`）
- 结论范围：**已装并经短检查与 150K / ARW Spec Readiness 门控留任（仅代表上述已实测路径通过；MCP、搜索、短压缩、同线程恢复与 Claude Code 路径未在本轮验证）**，见[150K 与 SR 复验报告](verify-150k-sr.md)

## 1. 上游 `v0.2.23` 发布说明审阅

依据随包下载的官方 `GitHub Releases` 说明全文逐项核对与本机相关条目：

- **组件与引擎范围**：App 与 Terminal 为 `0.2.23`，Control、Inkling 全后端及 Windows/macOS Qwen 引擎为 `0.1.70`（Linux/aarch64 Qwen 保持 `0.1.69`，HY-4 保持 `0.1.67`）。本机部署 Windows CUDA 13 Qwen 引擎 `0.1.70` 与 Control/Terminal `0.2.23`。
- **与本机直接相关的修复与行为变更**：
  - `#7075`：当至少 2 个 token 共享同一 expert 时，默认开启 4-row CPU expert kernels（设置 `STRATA_DOT_X4=0` 可退回 `0.2.22` 路径）。本机 150K 方案 A 实测引擎解码从 `151.43 tok/s` 升至 `156.61 tok/s`（`+3.42%`），无回归。
  - `#7131` / `#7155` / `#7206`：修复 Windows 下加载 GGUF 模型的启动崩溃，重建全部 5 个 Windows Qwen 引擎为 `0.1.70`；`#7245` 将引擎崩溃正确报为引擎故障而非内存不足。
  - 其他修复与新增：Inkling 引擎退出不再挂起；`#7183` 修复 Windows `strata launch` 按键卡顿；`#7184` 新增 `Hide failed steps` 设定；`#7244` 端口 47831 被 WSL/Hyper-V/Docker 占用时记住回退端口；`#7241` 可选 `--tail-role-token ID`；可选 `--turbo` / `--turbo-max`；新增自定义本地模型路径支持。
- **不启用 / 非本机路径声明**：Inkling 2 Mini 新文件（SQ-20 v2 等）、DFlash 2（本机量化模板钉死 `drafting="mtp"`）、RTX 50/SM120/Intel Arc/Apple M5 Max/Radeon 快路径、Linux AVX2 实验包均未在本机启用。
- **上游自述验证限制**：官方注明 Windows GGUF 修复发版前仅在 RTX 5070 通过 sanitizer 单测与启动测试、未跑完整真实 GGUF 生成，且 Windows 安装器未在全新无 Strata 机器实测。

## 2. 上游制品获取与签名校验

本次经 `~/projects/.hub/bin/direct-dl.py` 优先直连下载 `v0.2.23` 全部 5 项制品至 `artifacts/strata/0.2.23/`（总下载 `544,860,248` 字节 / 约 `544.9 MB`；引擎包与 `strata-feed.json` 分别走物理网卡 `Ethernet` Class A / Class B 直连，VPN 当日流量 `0 B`），核对 `SHA256SUMS.txt`（`4,435` 字节，SHA-256 `e2b68563adf5e074b6dabc05e955427edc46b002ede7b133e2c5e35fb5d81feb`）及 Ed25519 签名密钥 `5d1bc23abbeffd0d` 全部一致：

| 制品 | 字节数 | SHA-256 | 校验 / 说明 |
|---|---:|---|---|
| `strata-engine-0.1.70-windows-x86_64-cuda-cuda13.tar.gz` | 494,708,298 | `b8a45d1c495af4ff37fe7a1db530646214ffee80a99145aefd856f2d9cfd6757` | direct-dl Class A（4.0 min / 241.1 s，均速 16.41 Mbps）；清单 SHA `2354706e2df7fffc7a24293971d54da9fd8dac8871bd13e527db4de5d30e22a4`，Ed25519 通过 |
| `Strata-0.2.23.zip` | 50,108,783 | `d994541a04bd407143fa3f01f10f76aa9c6ad973594b66dc3ff769bfd84770d0` | GitHub tag ZIP（commit `4560d03793482ef367294cfbd86a4df8d5679e72`） |
| `strata-feed.json` | 38,581 | `5c375745afb0e04c21fa7d7365880a074ea75038e42b3fe0a35fddaacc141a51` | direct-dl Class B；sequence `138` |
| `strata-feed.json.sig` | 151 | `a476394980d71ab38b5d678ed5c0d373fcafc3fe9006eda32956c1ab7f30503c` | Ed25519 密钥 `5d1bc23abbeffd0d` 校验通过 |
| `SHA256SUMS.txt` | 4,435 | `e2b68563adf5e074b6dabc05e955427edc46b002ede7b133e2c5e35fb5d81feb` | 发布清单原文留存 |

`artifacts/strata/` 仅保留当前生产 `0.2.23/` 与前一版 `0.2.22/`。

## 3. 升级前差异审计与当前配置

对比已装 `v0.2.22` 与 `Strata-0.2.23.zip` 源码关键路径，并经 `python3 -m tools.ops.upgrade_release` 升级与源码回读校验（退出码 `0`）：

- **依赖与文档绑定**：`terminal/requirements.txt` SHA-256 保持 `8036a1c8db31b4c22a137e7100ed3b6dba9bb7e0e3886fb25cc2cefd8b54ecfb`（`dependencies_modified: false`）；`AGENTS.md` 仅更新版本与安装器编号（新 SHA-256 `5622ab9a8c8a99c4c5738b5527bb9c1a5589f8e43231178051b95dd570086d89`）；`terminal/` 无文件删除（`removed_upstream_files: []`）。
- **采样模板与前端配置**：`MODEL_CARD_SAMPLING["qwen4exp"]` 未变（`thinking`: `temperature=1.0, top_p=0.95, top_k=20`；`instruct`: `temperature=0.7, top_p=0.8, top_k=20, presence_penalty=1.5`），`MODEL_CARD_KEYS` 无需修改；`source_sha_verified: True`；`expected_startup_sha()` 为 `1cae169a1b1ebcafbd6b0562992d377c84a550f4cd8bea7184340cf033cd17f6`；`config/frontend.json` 保持 `{"listen_interface": "vEthernet (WSL", "port": 8000, "model_port": 8100}`（SHA-256 `1d2e1d8a1bc266a3389715867890d942d1cbd8dd613454b1b738102165a5a632`）。
- **生产参数生效核对**（`config/installation.json` / `host.deployment` 与引擎启动日志）：方案 A（`resident RAM mode: 35.58 GiB`、`expert cache 5009 slots, 8.13 GiB VRAM`、`7 expert-pool workers + the host thread`、`--adapt-async 1`）、`KV streaming: 20480 of 206584 cells`（`2.44 GiB` pinned RAM）、`STRATA_ROUTE_PRIOR=1.5`、`STRATA_ROUTE_TAIL_SKIP=7 is ON`、`MTP draft layer loaded (Q2_0 S2), 837 MiB VRAM`（`--lookup-max-t 12`）。`host.engine_environment` 因引擎提权进程边界返回 `access denied`，属预期。
- **回退备份**：`v0.2.22` 完整目录备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513`。

## 4. 通过项、失败项与未验证项

| 类别 | 项目 | 结果 / 详情 |
|---|---|---|
| **通过项** | 制品与配置核对 | 5 项制品、签名、`requirements.txt`、`MODEL_CARD_SAMPLING`、`config/frontend.json`、`startup_instructions` SHA 与启动日志全部一致 |
| **通过项** | Codex `X1` 隔离冒烟 | 临时目录 `/tmp/strata-smoke-v0223`（已删）完成 `--sandbox read-only`（读取 `notes.txt` `seed=v0223-smoke-check`，`10,071` tok）与 `--sandbox workspace-write`（读写并生成 `out.txt` `17+25=42`，`9,685` tok），均正常归还租约 |
| **通过项** | 150K 与 ARW Spec Readiness | 150K 方案 A `n=3` 解码总量比 `156.61 tok/s`（`KV streaming: 20480` 未降格）；ARW SR `3/3 succeeded/valid`（均值 `7.5 ± 0.2 min`）；事后 `/health` `lease == "free"`、显存 `662 MiB` |
| **失败项** | 150K 负载语义小题 | 3 轮内 `cached-calculation` `3/3 pass=True`，`initial-extraction` 与 `cached-update` `0/3 pass=False`（每轮 28 行均 27 `ok` + 1 `same-label`，属长上下文抽样语义准确性边界，引擎与 KV 状态正常） |
| **未验证项** | 工具/会话/CLI 路径 | `X1` 仅覆读写文件，**MCP 工具调用、网络或代码搜索工具调用、短上下文压缩、同线程恢复、Claude Code（`C1`–`C3`，本机未装 `claude` CLI）与 `claude_compact_probe` 本轮均未运行与验证** |
