# 本机升级到 Strata v0.2.22 源码加引擎 0.1.69 (2026-11-26)

结论：`v0.2.19`（引擎 `0.1.65`）升到 `v0.2.22`（引擎 `0.1.69`），**通过启动核查与 Codex 短调用链检查**（单次启动加 1 组 Codex 读写/搜索，非评分；本机未安装 `claude` CLI，Claude Code 段与 `claude_compact_probe` 未在本机运行）。

- **官方发布说明要点（`v0.2.20`–`v0.2.22` 对本机相关部分）**：
  - `v0.2.20`（引擎 `0.1.66`）：统一 4-tier GPU+RAM+CPU+SSD MoE 调度器、NVIDIA CUDA `EXP_MODE=8` 与 INT8 Tensor Core dense 加速、修复 Windows WDDM `RTX 4070 Ti SUPER (IQ3_XXS)` 长文 regression 及 `24K–45K` 长提示 `#879` `NaN` 溢出。
  - `v0.2.21`（引擎 `0.1.67`）：Qwen 提示读取求和顺序精度修复（`#6776`）、`#6713` 与长对话崩溃修复；`v0.2.21.1`（Control `0.1.68`）仅改 AMD 卡规划，NVIDIA 与 `0.2.21` 一致。
  - `v0.2.22`（引擎 `0.1.69` / Control `0.1.69`）：Codex `/v1/responses` 长工具调用 10 秒流式保活（`#7132`）；Flash-Next 与 Gyro 开启 `--mtp` 时恢复读取模型卡默认采样，不再强走 greedy（`#7070`——本机 `config/installation.json` 已显式钉住 `temperature: 0.0, top_p: 1.0, top_k: 20, presence_penalty: 0.0`，实测不受影响）；会话缓存支持随内存自适应扩大（`#7044`——本机显式 `--conversation-cache-mib 8192` 保持不变）；120,960 个规划组合相对 `0.2.21.1` 无变化。Inkling 2 Mini、Hy4、macOS/AMD/Intel 项与本机无关。
- **下载与签名验证**：经 `direct-dl.py` Class A 直连下载至 `artifacts/strata/0.2.22/`（约 `544 MB`，详见 `docs/downloads.md`）：
  - `strata-feed.json`（38,811 B，`ed25519` 密钥 `5d1bc23abbeffd0d` 验签通过）及 `.sig`（151 B）
  - `Strata-0.2.22.zip`（49,166,064 B，commit `b28ca95e3e6847f2d5e317994f253b66716deeaa`）
  - `strata-engine-0.1.69-windows-x86_64-cuda-cuda13.tar.gz`（494,711,524 B，manifest 与 feed 一致，含 `sm_75/86/89/120`）
- **升级与回退备份**：
  - `python3 -m tools.ops.upgrade_release ...` 升级成功，`unchanged_files: 1308`，`dependencies_modified: false`（`terminal/requirements.txt` SHA 与现网完全一致），`reviewed_changes` 仅绑定 `AGENTS.md` 版本号文字改动（`6d18148f...`）。
  - `v0.2.19` 完整回退备份保留于 `.tmp/maintenance-backups/release-backup-20261126-071251-272419`；回退命令：`python3 -m tools.ops.upgrade_release --rollback <备份> --output <receipt.json>`。
- **配置与源码核对**：
  - `MeasurementHost().verify_sources()` 全部 24 个已部署文件 SHA 校验通过（`source_sha_verified: true`），沿用现行 Scheme A 生产配置（`resident-experts: true`、`pool-affinity: auto`、`pool-workers: 0`、`adapt-async: 1`、`kv-resident: 20480`、`prefill: 8192`、`vram-reserve-mib: 512`、`ple-io: direct`、`spec: 4`、`spec-min-p: 0.9`、`STRATA_ROUTE_PRIOR=1.5`、`STRATA_ROUTE_TAIL_SKIP=7`）。
  - `terminal/serve/server_parts/http_api.py` 的 `MODEL_CARD_SAMPLING["qwen4exp"]` 与 `0.2.19` 完全一致，`tests/test_deployment_source.py` 的 `MODEL_CARD_KEYS` 无需修改。
  - `config/frontend.json` 正常（`listen_interface: "vEthernet (WSL"`, `port: 8000`, `model_port: 8100`）；`GET /health` 正常；加载模型后 `startup_instructions.sha256` 为 `1cae169a1b1ebcafbd6b0562992d377c84a550f4cd8bea7184340cf033cd17f6`（与 `expected_startup_sha()` 一致）。
- **引擎启动日志核查（`iq3_xxs-prebuilt-engine.log` + `model-server.log`）**：
  - `sampling defaults from the config: temperature=0.0, top_p=1.0, top_k=20, presence_penalty=0.0`
  - `hybrid CPU detected (8 P-cores / 16 threads, 16 E-cores), pool workers: 7, affinity: auto`
  - `resident RAM mode: 35.23 GiB of experts in RAM (page-locked), 4969 in the GPU cache`（GPU 专家槽位自 `0.1.65` 的 `3794` 增至 `4969`）
  - `KV streaming: 20480 of 206584 cells per QSA layer in VRAM, the K/V in 2.44 GiB of pinned RAM`（`20480` 未降格）
  - `--lookup-max-t 12: MTP windows up to 4 tokens`、`STRATA_ROUTE_TAIL_SKIP=7 is ON`、`adaptive tier asynchronous (--adapt-async 1): up to 192 swaps per round, a round every 2 windows`
  - 注意：`FileExpertSource: WARNING: 262 of 2337 lendable slots (11%) will read their experts from the pack during a long prompt`（冷读可借槽位约 11% 未被常驻 RAM 覆盖）。

## 短调用链检查（隔离环境，1 实例，非计分）

经安装目录 `bin/qwen-agent codex`（默认档 `206584/150000`），`env -i` 最小环境、`CODEX_HOME=/tmp/strata-smoke-v0.2.22/codex_home`、工作目录 `/tmp/strata-smoke-v0.2.22/work`（完成后已删除）：

| 阶段 | 内容 | 退出码 | 结果 |
|---|---|---|---|
| `X1` | Codex `0.171.0`：`cat note.txt`、写 `out.txt`（`smoke-note-v0.2.22-verified`）与 `web_search` / Release 查询 | 0 | 读写与校验通过；`web_search` 受代理 198.18.0.0/16 假 IP 限制返回 `blocked_destination`，模型改用 `curl` GitHub Releases API 准确给出 `https://github.com/Niko1221/Strata/releases/tag/v0.2.22`；事后租约归还（`lease == "free"`） |
| `C1`–`C3` | Claude Code 短调用链检查 | 跳过 | 本机未安装 `claude` CLI（见 `which claude`）；`claude_compact_probe` 未跑 |

引擎日志里样本请求输出速率达 `122.3–176.0 tok/s`（首轮 9K 提示 129.1 tok/s，复用后短工具轮 147.5–176.0 tok/s），事后 `GET /health` 返回 `lease == "free"`。
