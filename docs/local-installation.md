# 本机安装说明

RTX 4070 Ti SUPER 16 GB（sm_89，240 W）、i9-14900K（24C/32T）、64 GB RAM。由 Antigravity（总层状态页 `http://localhost:8787/`、任务目录 `~/projects/.tasks/strata/`）管理，负责现有 benchmark 和测量。

## 当前服务

- 2026-11-28 升级到 Strata v0.2.23 源码加引擎 0.1.70（含 `#7075` `nt >= 2` 默认开启 4-row dot kernels），短调用链（Codex `X1` 读写沙盒两次均完成并归还租约）、150K 方案 A 复验（`n=3`，`KV streaming: 20480` 未降格、引擎解码总量比 `156.61 tok/s` / 均值 `156.14 ± 4.83 tok/s`，较 v0.2.22 `151.43 tok/s` 提升 `+5.18 tok/s` / `+3.42%`）与 ARW Spec Readiness 门控（`n=3` 全部 `valid`，`7.5 ± 0.2 min`）通过，见[升级报告](../reports/v0.2.23/upgrade.md)与[复验报告](../reports/v0.2.23/verify-150k-sr.md)；前一版 v0.2.22（引擎 0.1.69）备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513` 用于回退（`upgrade_release --rollback`）。注：本轮 `X1` 仅验证读写文件，MCP/搜索/短压缩/同线程恢复与 `claude` CLI（本机未安装）路径未验。
- 2026-11-23 升级到 Strata v0.2.19 源码加引擎 0.1.65（上游在同架构显卡上测得解码快 13% 到 20%），短检查通过，见[升级报告](../reports/v0.2.19/upgrade.md)；同次把已部署安装换成单安装的新代码。
- 2026-11-20 升级到 Strata v0.2.16 源码加引擎 0.1.62（自研引擎），短检查通过，见[升级报告](../reports/v0.2.16/upgrade.md)；前一版 v0.2.15（引擎 0.1.60）用于回退。
- 2026-11-18 升级到 Strata v0.2.15 源码加引擎 0.1.60，短检查通过，见[升级报告](../reports/v0.2.15/upgrade.md)；前一版 v0.2.12（引擎 0.1.58）已于 11-20 删除本地文件。
- 2026-11-08 升级到 Strata v0.2.12（Control 与 Qwen 引擎 0.1.58），短调用链检查通过，见[升级报告](../reports/v0.2.12/upgrade.md)；前一版 v0.2.11（引擎 0.1.57）用于回退（`strata components rollback`，或 `upgrade_release --rollback`）。11-06 升级到 v0.2.11 的记录见[该报告](../reports/v0.2.11/upgrade.md)。
- 草稿器钉死为 MTP（用户 2026-11-03 决定）：三个量化模板（`config/templates/` 下 `iq2_xs`、`iq3_xxs`、`q2_0` 的 `-prebuilt.json`）顶层都带 `"drafting": "mtp"`，引擎参数 `--spec 4 --mtp`，没有 `--parallel`，部署的 `installation_defaults` 也没有 drafter 或 parallel 键。v0.2.10 的服务端对未设 `drafting` 的配置按 Auto 处理，Auto 只在所有专家都在显存内等条件满足且已有 DFlash2 草稿器包时才选用 DFlash2；2026-11-07 曾在原 12 GB 机上评估 DFlash2 并结论为无提升、长输入更慢，继续钉死 MTP（见[下载清单](downloads.md#dflash2-草稿器本机已下载评估后不采用)）。2026-11-26 迁移至 RTX 4070 Ti SUPER 16 GB 后复核：新机 `data\dflash2` 未下载（HF `model.safetensors` 约 1.2 GB 超过 1 GB 自下载上限），且 IQ3_XXS 仍有约 34.5 GiB 专家驻留内存，不满足 DFlash2 Auto 启用条件，继续保持 MTP 钉死；后续调参详情见[调参报告](../reports/v0.2.19/tune-4070tis/summary.md)。
- 对外模型为 IQ3_XXS；2026-11-26 在 v0.2.19 调参后按独立审查采纳方案 A 部署（`resident-experts: true`、`pool-affinity: "auto"`、`pool-workers: 0`、`adapt-async: 1`，移除 `STRATA_ADAPT_LAG`；维持 `prefill: 8192`、`kv-resident: 20480`、`vram-reserve-mib: 512`、`ple-io: direct`、`spec: 4`、`spec-min-p: 0.9`、`STRATA_ROUTE_PRIOR=1.5`、`STRATA_ROUTE_TAIL_SKIP=7`），同日升级至 `v0.2.22`（`0.1.69`）完成 150K 方案 A 复验（`KV streaming: 20480`、`expert_slots=5098`、引擎输出 `151.43 tok/s`、加载 `28.84 s`）；详见[调参报告](../reports/v0.2.19/tune-4070tis/summary.md)与[v0.2.22 复验报告](../reports/v0.2.22/verify-150k-sr.md)。
- 路由先验 `STRATA_ROUTE_PRIOR=1.5` 为生产默认（用户 2026-11-08 选 B；routeprior3 n=15 判定 open，开组质量点估计低 3%，每实例约快 35%，[报告](../reports/routeprior3/summary.md)）；部署配置 `model_environment`，出现质量问题删该键即可回退。
- 路由尾部跳过 `STRATA_ROUTE_TAIL_SKIP=7` 显式钉在部署配置 `model_environment`（Strata 0.2.17 起上游默认关，不钉会变成 0；2026-11-22 arwtune 在固定 ARW 的 Spec Readiness 上盲裁：tail-7 均值 0.365-0.371，tail-0 0.132，解码 +6%，保留 7，[报告](../reports/arwtune/summary.md)）。
- Q2_0、IQ2_XS 权重保留，但不对外，默认不运行或测试。
- 安装路径和 `frontend_url` 只从 `project.private.toml` 的 `[installation]` 表读取。

具体参数与证据入口：

- 部署配置：[config/installation.json](../config/installation.json)
- 调用手册本机段落：[docs/installation-local-sections.md](installation-local-sections.md)（中文：[installation-local-sections.zh-CN.md](installation-local-sections.zh-CN.md)）
- 本机调参：[docs/calibration/installation.md](calibration/installation.md)
- 本机后续进度：[docs/work-history/recent.md](work-history/recent.md)

## Agent 与额度

- 使用 Antigravity（总层状态页 `http://localhost:8787/`、任务目录 `~/projects/.tasks/strata/`）。额度由总层计划决定（`~/.gemini/docs/agents.md` Quota check），本工程不做额度判断。
- Strata 的 key、租约和模型状态检查仍按统一流程执行。

新报告写入 `reports/<版本或主题>/`。已有报告保留原路径，不回写历史。
