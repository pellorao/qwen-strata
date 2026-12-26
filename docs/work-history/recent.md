# 本机工作记录

2026-10-30 起的新完成项写在这里。此前共用的历史保存在[旧工作记录](../work-history.md)。

## 2026-12-26

- 完成本机低精度权重盘点、`IQ3_S` 150K 高压交错评估（Strata `v0.2.28` / 引擎 `0.1.73`，`n=3`）与否决清理：核实磁盘无未用 `Q2_0`/`IQ2_XS` 主模型权重（仅装 `IQ3_XXS`；`data/mtp/mtp-q2_0.gguf` 为 MTP 草稿头中间文件）；`IQ3_S` 在 150K 下 `KV 20480` 不降格、请求精确通过率 `7/9`（行精确 `250/252`）高于 `IQ3_XXS` 的 `2/9`（`243/252`），但引擎解码总量比降 15.1%（`133.78` 对 `157.65 tok/s`）且物理空闲内存最低降至 `0.18–1.24 GiB`（WSL 页缓存扩张时触底 `0.00 GiB`、触发严重换页抖动）；按共存稳定性裁决正式否决 `IQ3_S` 候选，锁定 `IQ3_XXS` 为本机 64 GB RAM 稳态共存最高可用精度上限，并安全删除安装目录 `.tmp/iq3_s-eval/` 释放约 56.37 GB 磁盘空间（禁止在 64 GB RAM 配置下重复拉取 `IQ3_S`），同步修正文档中旧 12 GB 机残留的 `Q2_0`/`IQ2_XS` 在盘表述；见[评估报告](../../reports/v0.2.28/iq3_s-maxprec-eval/summary.md)。

## 2026-11-28

- 升级到 Strata `v0.2.23`（引擎 `0.1.70`，commit `4560d037`），保留 `v0.2.22` 备份（`.tmp/maintenance-backups/release-backup-20261128-093409-912513`），核对 `MODEL_CARD_SAMPLING["qwen4exp"]` 与 `requirements.txt` 未变、`STRATA_ROUTE_PRIOR=1.5`/`STRATA_ROUTE_TAIL_SKIP=7`、MTP 草稿器（`Q2_0 S2`）、启动提示 SHA 与 `config/frontend.json` 一致，通过 Codex `X1` 隔离冒烟（读写沙盒两次均正常归还租约；本机未装 `claude` CLI）；见[升级报告](../../reports/v0.2.23/upgrade.md)。
- 完成方案 A 150K 复验（`n=3`）：`KV streaming: 20480` 未降格（pinned RAM `2.44 GiB`）、`expert_slots=5098`（实占 `5012` 槽 / `8.14 GiB`）、引擎解码总量比 `156.61 tok/s`（均值 `156.14 ± 4.83 tok/s`，较 `v0.2.22` `151.43 tok/s` 提升 `+3.42%`，无回归免测 `STRATA_DOT_X4=0`）、加载 `30.29 ± 1.60 s`；完成 ARW Spec Readiness 门控（`n=3` 全部 `succeeded/valid`，ARW 耗时 `450.0 ± 13.7 s`），事后清理遗留租约确认 `/health` `lease == "free"` 且显存回落至 `662 MiB`；见[复验报告](../../reports/v0.2.23/verify-150k-sr.md)。

## 2026-11-26

- 升级到 Strata `v0.2.22`（引擎 `0.1.69`，commit `b28ca95e`），保留 `v0.2.19` 备份（`.tmp/maintenance-backups/release-backup-20261126-071251-272419`），核对 `MODEL_CARD_SAMPLING` 未变、`STRATA_ROUTE_PRIOR=1.5`/`STRATA_ROUTE_TAIL_SKIP=7` 与启动提示 SHA 一致，通过 Codex `X1` 隔离冒烟（本机未装 `claude` CLI）；见[升级报告](../../reports/v0.2.22/upgrade.md)。
- 完成方案 A 150K 轻量复验（`n=3`）：`KV streaming: 20480` 未降格、`expert_slots=5098`、引擎解码 `151.43 tok/s`（快于 `v0.2.19` `resident-experts` +8.2% / `tuned-150k` +2.6%）、加载 `28.84 s`（-47.3%）、零 NaN；完成 ARW Spec Readiness 门控（`n=3` 全部 `succeeded/valid`，ARW 均时 `359.1 s` 缩减 16.7%，暂定区间 `[-0.248, 0.550]`，事后 `lease == "free"`）；见[复验报告](../../reports/v0.2.22/verify-150k-sr.md)。
- 迁移至 RTX 4070 Ti SUPER 16 GB 并完成逐维调参（`tune-4070tis`），采纳方案 A（`resident-experts=true`、`pool-affinity="auto"`、`pool-workers=0`、`adapt-async=1`，移除 `STRATA_ADAPT_LAG`）；见[调参报告](../../reports/v0.2.19/tune-4070tis/summary.md)。

## 2026-11-23 及更早升级归档

- 2026-11-23 升级到 Strata v0.2.19 源码加引擎 0.1.65（上游在同架构显卡上测得解码快 13% 到 20%），短检查通过，见[升级报告](../../reports/v0.2.19/upgrade.md)；同次把已部署安装换成单安装的新代码。
- 2026-11-20 升级到 Strata v0.2.16 源码加引擎 0.1.62（自研引擎），短检查通过，见[升级报告](../../reports/v0.2.16/upgrade.md)；前一版 v0.2.15（引擎 0.1.60）用于回退。
- 2026-11-18 升级到 Strata v0.2.15 源码加引擎 0.1.60，短检查通过，见[升级报告](../../reports/v0.2.15/upgrade.md)；前一版 v0.2.12（引擎 0.1.58）已于 11-20 删除本地文件。
- 2026-11-08 升级到 Strata v0.2.12（Control 与 Qwen 引擎 0.1.58），短调用链检查通过，见[升级报告](../../reports/v0.2.12/upgrade.md)；前一版 v0.2.11（引擎 0.1.57）用于回退（`strata components rollback`，或 `upgrade_release --rollback`）。11-06 升级到 v0.2.11 的记录见[该报告](../../reports/v0.2.11/upgrade.md)。

## 2026-11-03

- 量化模板加 `"drafting": "mtp"`，把草稿器钉死为 MTP（用户决定）；`tools.ops.deploy` 部署到本机，21 个文件回读 SHA 通过，加载 IQ3_XXS 核对启动日志无 Auto 换草稿器提示且引擎日志为 MTP，`/model/stop` 后租约空闲；新增 `tests/test_deploy.py` 模板检查。

## 2026-10-30

- Git 收敛为单一 `master` 分支；
- 额度预检只保留在 本机的 Claude Code 路径。
