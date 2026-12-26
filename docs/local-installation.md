# 本机安装说明

RTX 4070 Ti SUPER 16 GB（sm_89，240 W）、i9-14900K（24C/32T）、64 GB RAM，负责现有 benchmark 和测量。

## 当前服务

- 2026-12-26 完成本机磁盘低精度权重盘点与 `IQ3_S` 150K 高压交错评估（`v0.2.28` / `0.1.73`，`n=3`）：确认磁盘零 `Q2_0`/`IQ2_XS` 主模型权重（仅装 `IQ3_XXS`；`data/mtp/mtp-q2_0.gguf` 为 MTP 草稿头中间文件）。`IQ3_S` 150K 下 KV 维持 `20480` 不降格、请求精确通过率 `7/9`（行精确 `250/252`）显著高于 `IQ3_XXS` 的 `2/9`（`243/252`），但引擎解码总量比慢 15.1%（`133.78` 对 `157.65 tok/s`）且物理空闲内存最低跌至 `0.18–1.24 GiB`（WSL 页缓存扩张时触底 `0.00 GiB`、触发严重换页抖动）；按共存稳定性裁决正式否决 `IQ3_S` 候选、锁定 `IQ3_XXS` 为本机 64 GB RAM 稳态共存最高可用精度上限并已清理 `.tmp/iq3_s-eval/` 暂存权重（禁止在 64 GB RAM 配置下重复拉取 `IQ3_S`），见[评估报告](../reports/v0.2.28/iq3_s-maxprec-eval/summary.md)。
- 2026-12-06 随 `strata/qwen4-35b-install`（提交 `a17ece0`）升级到 Strata v0.2.28 源码加通用引擎 0.1.73（`config/artifacts/strata-release.json`）；同期评估的 Qwen4-35B-A3B 与 `q4_lite` 0.1.74 已按 2026-12-07 用户决定 D9 淘汰并清理（[t=0 复测与止损报告](../reports/qwen4-35b-eval/t0-retest.md)），`IQ3_XXS` 仍为唯一对外生产模型。
- 2026-11-28 升级到 Strata v0.2.23 源码加引擎 0.1.70（含 `#7075` `nt >= 2` 默认开启 4-row dot kernels），短调用链（Codex `X1` 读写沙盒两次均完成并归还租约）、150K 方案 A 复验（`n=3`，`KV streaming: 20480` 未降格、引擎解码总量比 `156.61 tok/s` / 均值 `156.14 ± 4.83 tok/s`，较 v0.2.22 `151.43 tok/s` 提升 `+5.18 tok/s` / `+3.42%`）与 ARW Spec Readiness 门控（`n=3` 全部 `valid`，`7.5 ± 0.2 min`）通过，见[升级报告](../reports/v0.2.23/upgrade.md)与[复验报告](../reports/v0.2.23/verify-150k-sr.md)；前一版 v0.2.22（引擎 0.1.69）备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513` 用于回退（`upgrade_release --rollback`）。注：本轮 `X1` 仅验证读写文件，MCP/搜索/短压缩/同线程恢复与 `claude` CLI（本机未安装）路径未验。
- `v0.2.19` 及更早版本升级记录已归档至[近期工作记录](work-history/recent.md#2026-11-23-及更早升级归档)。
- 草稿器钉死为 MTP：三个量化模板（`config/templates/` 下 `iq2_xs`、`iq3_xxs`、`q2_0` 的 `-prebuilt.json`）顶层都带 `"drafting": "mtp"`，引擎参数 `--spec 4 --mtp`，没有 `--parallel`，部署的 `installation_defaults` 也没有 drafter 或 parallel 键。v0.2.10 的服务端对未设 `drafting` 的配置按 Auto 处理，Auto 只在所有专家都在显存内等条件满足且已有 DFlash2 草稿器包时才选用 DFlash2；2026-11-07 曾在原 12 GB 机上评估 DFlash2 并结论为无提升、长输入更慢，继续钉死 MTP（见[下载清单](downloads.md#dflash2-草稿器旧-12-gb-机曾评估不采用现-rtx-4070-ti-super-机未下载)）。2026-11-26 迁移至 RTX 4070 Ti SUPER 16 GB 后复核：新机 `data\dflash2` 未下载（HF `model.safetensors` 约 1.2 GB，按下载规则须经审批且未采用），且 IQ3_XXS 仍有约 34.5 GiB 专家驻留内存，不满足 DFlash2 Auto 启用条件，继续保持 MTP 钉死；后续调参详情见[调参报告](../reports/v0.2.19/tune-4070tis/summary.md)。
- 对外模型与方案 A 生产参数权威定义见 [config/installation.json](../config/installation.json) 与 [README 现行决定](../README.md#现行决定)（2026-11-26 在 v0.2.19 调参后采纳方案 A，最近一次正式 150K 复验基线为 `v0.2.23` / `0.1.70`，当前服务已于 2026-12-06 升级至 `v0.2.28` / `0.1.73`，见[调参报告](../reports/v0.2.19/tune-4070tis/summary.md)与[v0.2.23 复验报告](../reports/v0.2.23/verify-150k-sr.md)；非对外量化权重的保留与禁用规则见 [README 现行决定](../README.md#现行决定)）。
- 路由先验 `STRATA_ROUTE_PRIOR=1.5` 位于部署 `model_environment`，出现质量问题删该键即可回退。
- 路由尾部跳过 `STRATA_ROUTE_TAIL_SKIP=7` 显式钉在部署 `model_environment`（Strata 0.2.17 起上游默认关，不钉会变成 0；2026-11-22 arwtune 盲裁保留 7，[报告](../reports/arwtune/summary.md)）。
- 安装路径、`frontend_url` 与 WSL 路由回退约定见 [AGENTS.md](../AGENTS.md#git-and-installation)。

具体参数与证据入口：

- 部署配置：[config/installation.json](../config/installation.json)
- 调用手册本机段落：[docs/installation-local-sections.md](installation-local-sections.md)（中文：[installation-local-sections.zh-CN.md](installation-local-sections.zh-CN.md)）
- 本机调参：[docs/calibration/installation.md](calibration/installation.md)
- 本机后续进度：[docs/work-history/recent.md](work-history/recent.md)

新报告写入 `reports/<版本或主题>/`。已有报告保留原路径，不回写历史。
