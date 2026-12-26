# Qwen3.8-Flash-Next / Strata 维护工程

维护本地 Qwen3.8-Flash-Next / Strata 推理服务，并测量它作为 Codex、Claude Code 等 agent 后端的表现。推理在 Windows 原生进程（Python + Strata + CUDA）中运行；调用方（本机的 WSL 与 Windows 进程）访问常驻前端，领取独占 key 后调用，用完归还。

agent 规则见 [AGENTS.md](AGENTS.md)。

## 硬件

| 硬件 | 入口 |
|---|---|
| RTX 4070 Ti SUPER 16 GB（sm_89，240 W），i9-14900K（24C/32T），64 GB RAM | [本机安装说明](docs/local-installation.md) |

版本和参数在[本机安装说明](docs/local-installation.md)维护；当前待办在所在机器的状态页维护。

## 文档

| 内容 | 入口 |
|---|---|
| 当前待办、周期流程与工作状态 | 所在机器的状态页或任务清单（不在本仓库） |
| Codex CLI 定时唤醒 | [实现方法](docs/codex-cli-scheduling.md) |
| 安装目录调用手册（源文件，各有英文和 `.zh-CN.md`） | [简介](docs/installation-directory-readme.zh-CN.md) · [详细手册](docs/installation-directory-manual.zh-CN.md) |
| 安装、升级与下载 | [安装说明](docs/installation.md) · [下载清单](docs/downloads.md) |
| 启停、网络与部署 | [前端运行与维护](docs/frontend.md) |
| 调用方接入 | [docs/codex.md](docs/codex.md) |
| 参数与调优 | [调优记录](docs/tuning.md) · [调参目录](docs/calibration/README.md)  · [提速](docs/tuning-speed.md) · [智力](docs/tuning-quality.md) |
| 上下文压缩 | [docs/compaction-options.md](docs/compaction-options.md) |
| 已验证行为与证据 | [验证汇总](docs/validation.md) · [测量工具](tools/README.md) · [报告约定](reports/README.md) |
| 已完成工作 | [历史归档](docs/work-history.md) · [近期记录](docs/work-history/recent.md) |

## 现行决定

只收对整个工程有影响的决定，每条一行：结论、日期、依据（用户决定的出处，或含 Main 与独立 agent 双方意见的报告）。单个场景或单项测量内部的决定留在各自报告里；被取代的决定移到 [work-history](docs/work-history.md)。agent 的工作规则在 [AGENTS.md](AGENTS.md)。
v1 Reviewer benchmark（冻结 ARW 760007c、套件材料、评分 r8.x、多模型 benchmark 的运行器与统计代码）已从工程删除，完整保存在 tag `reviewer-bench-v1`（2026-11-22，任务 qwen-strata/suitedrop）；原标“v1 已归档”的历史条目已迁至 [docs/work-history.md#v1-已归档决定](docs/work-history.md#v1-已归档决定)，其中指向 `benchmarks/multi-model-v*`、`tools/reviewer/` 和套件材料的链接按该 tag 解析（`git show reviewer-bench-v1:<路径>`）。现行：按 `config/arw-pin.json` 引用 ARW，ARW 是场景、答案键和计分的唯一来源，见[ARW Reviewer 规则](.claude/rules/reviewer-suite.md)。


- Strata 0.2.x 不用官方安装程序和 `install.ps1`，继续“标签源码 ZIP + 预编译引擎（cuda13 tar.gz）”，由 `upgrade_release` 核验 feed 与引擎清单的 Ed25519 签名；0.2.2 起工具调用解析与 sm_86 解码开关表行为有变，此后的测量不与 0.1.45 结果直接比较（2026-10-22，Main 与独立审查一致）：[升级报告](reports/v0.2.2/upgrade.md)。
- 淘汰 Qwen4-35B-A3B（已彻底清理 `UD-Q4_K_XL`、`UD-IQ4_XS` 与循环适配器等全部权重与专属包，累计释放 54.65 GiB），继续维持 Qwen3.8-Flash-Next (IQ3_XXS) 为唯一对外生产模型，永不开启 `--loop-passes`；`UD-IQ4_XS` 在 `temperature=0.0` 下盲裁 ARW Spec Readiness 均分为 0.197 ± 0.059（n=3，对比 `IQ3_XXS` 的 0.529 ± 0.022 与 `temperature=1.0` 的 0.399 ± 0.071），4 道跨文档冲突题仍为 0/12，触发用户 D9 刚性止损（2026-12-07，用户决定 D9）：[t=0 复测与止损报告](reports/qwen4-35b-eval/t0-retest.md) · [Stage 3 报告](reports/qwen4-35b-eval/summary.md)。
- Git 分支与本机安装使用约定见 [AGENTS.md](AGENTS.md#git-and-installation)（2026-11-17，用户决定）。
- 新报告路径约定见[本机安装说明](docs/local-installation.md#agent-与额度)（2026-10-30，用户决定）。
- 只对外提供一个模型：IQ3_XXS（8 维调参结果为默认值，2026-10-11），原 12 GB 机曾保留 Q2_0、IQ2_XS 权重（现 16 GB 机磁盘仅安装 IQ3_XXS 主权重，未存 Q2_0、IQ2_XS），默认不再运行或测试，除非用户提出专门针对它们的任务（走部署 `--condition`，结束后普通部署恢复）；维护基线 = 本机唯一对外模型 + 部署默认值，不再单独成文件（B1）（2026-10-19，用户决定 + 独立审查，本机已部署，安全门按新源重跑通过；2026-12-26 完成本机磁盘核查与 IQ3_S 150K 高压探索评估，并按本机 64 GB RAM 共存稳定性用户裁决正式否决 `IQ3_S` 候选、锁定 `IQ3_XXS` 为本机 64 GB RAM 稳态共存上限，禁止在 64 GB RAM 配置下重复拉取 `IQ3_S`）：[报告](reports/v0.1.45/single-model/summary.md)、[历史工作](docs/work-history.md#只对外一个模型维护基线退役2026-10-19)、[本机调参](docs/calibration/installation.md)、[IQ3_S 评估](reports/v0.2.28/iq3_s-maxprec-eval/summary.md)。
- IQ3_XXS 在 Strata v0.2.23（引擎 0.1.70）生产默认配置（方案 A）：`resident-experts=true`、`pool-affinity="auto"`、`pool-workers=0`、`adapt-async=1`，移除 `STRATA_ADAPT_LAG`，保留 `STRATA_ROUTE_PRIOR=1.5`（依据见下条 `routeprior3` 决定）与 `STRATA_ROUTE_TAIL_SKIP=7`（2026-11-26 调参裁决，2026-11-28 升级 v0.2.23 通过 150K `n=3` 与 ARW Spec Readiness 门控）：[调参报告](reports/v0.2.19/tune-4070tis/summary.md)、[v0.2.23 复验报告](reports/v0.2.23/verify-150k-sr.md)。
- 本机生产默认开启 `STRATA_ROUTE_PRIOR=1.5`（2026-11-08，用户选 B；依据 routeprior3 n=15 判定 open，开组质量点估计低 3%、每实例快约 35%；用户决定，无需另行复议）：[报告](reports/routeprior3/summary.md)。
- Strata 的智能测量改用固定的 ARW 提交（`config/arw-pin.json`，`tools/arw/`）自带的 `reviewer-capability run`，不再用冻结的 760007c 和 arw_native；启动提示由 Strata 服务端追加，开跑前核对 /health 的加载 SHA；新基线 Spec Readiness 3 实例已跑并已盲裁，最终分 0.459 ± 0.057（n=3，95% 区间 0.317 到 0.602），旧 v1 分数不可直接比（2026-11-22，任务 qwen-strata/arwpin、arwpin-judge）：[报告](reports/arw-pin-sr-baseline/summary.md)。
- IQ3_XXS 默认档改为 206584／150000（2026-10-14）：经过见[历史工作](docs/work-history.md)「自主模式（2026-10-14 01:58 起，已结束）」。
- 思考上限三档 low 2048／8192、medium 4096／16384、high 8192／24576，guardian 512／1024（2026-10-12，回滚方案 A）：[历史工作](docs/work-history.md)「Spec Readiness 思考上限诊断」。
- 托管页面读取在连接时检查域名解析出的每个地址，只放行公网地址；fake-IP 网络（路由器或本机代理把所有域名解析到一段保留网段）需要在安装目录写 `config.local.json` 的 `fetch_allow_networks`（CIDR 列表；不进 Git，部署不覆盖也不删除）；放行后经路由器到达的目标只受路由器规则保护，Strata 的检查管不到（2026-11-04，独立审核 Opus high 与 Main 综合，用户决定网段只放安装目录本机文件、不进 Git；审核记录在本机总层 `.tasks/strata/deploy1104-review.md`，不在本仓库）。
- 显存预留 512（2026-10-11）：[调参报告](reports/v0.1.42/iq3_xxs-tuning/vram-reserve/summary.md)。
- 防循环提醒与检测弃用，只留离线复查（2026-10-11）：[历史工作](docs/work-history.md#2026-10-1011-防循环提醒试跑基线与弃用)。
- Claude Code 用自写审批 `qwen-approve`，不用内置 auto mode（2026-10-10）：[验收报告](reports/v0.1.40.2/agent-integration-2b/summary.md)。
- 模型跨租约驻留，相同参数复用不再加载（2026-10-10）：设计见[前端运行与维护](docs/frontend.md)，决定经过见[历史工作](docs/work-history.md)「2026-10-09 迁移决定」。
- 调参默认用可机械判定的专用负载；ARW 场景须 10 次组内 SD ≤ 0.068 才考虑用于调参（v1 r8.x 规则已归档在 tag `reviewer-bench-v1`）；影响输出的参数按分阶段判定（2026-10-12／13，用户决定；规则见[测量规则](.claude/rules/measurement.md)）。
- Spec Readiness 停用合并实例，改用独立根线程（2026-10-13）：[审查报告](reports/v0.1.42/spec-rule-audit/summary.md)。
- `qwen-agent` 改按所选量化的默认档启动，Codex 与 Claude Code 同值（取本机 IQ3_XXS 默认档，见上）；Claude Code 的压缩点依赖未公开的 `CLAUDE_CODE_BLOCKING_LIMIT_OVERRIDE`，版本变化后用 `tools.ops.claude_compact_probe` 重新核对（2026-10-19，Main 与独立审查一致，本机已部署）：[报告](reports/v0.1.45/context-tier-unify/summary.md)。
- 多跑的有效实例只要不是按分数加跑，全部进最终实例集合，不截取前 n 个（2026-10-23 用户定，第三阶段起）：[测量规则](.claude/rules/measurement.md)。
- Codex、Claude Code 等 harness 不长期钉旧版：每项工作开始时用当时的最新版，工作期间固定，换版先重跑 mock 门（2026-10-23，用户定）：[测量规则](.claude/rules/measurement.md)。
- 本机 / IQ3_XXS 采样维持 greedy（0/1/20）：ARW code-spec-v5 第 1 轮 greedy、模型卡推荐值、t06 三档分不出，实测 SD 0.072 远大于假设，用户决定不再继续（2026-10-24，用户）：[报告](reports/v0.2.2/sampling-dim/summary.md)。
- 本机 / IQ3_XXS 对外窗口维持上述默认档不变：窗口维负载对模型侧不敏感、工作时间更短且压缩丢失更少；长上下文记忆重测在 100K–190K 未见断崖，latest 题的弱点在 100K 同样存在、与窗口档无关（2026-10-24，Main 与独立审查一致，用户已复核）：[窗口维](reports/v0.2.2/window-dim/summary.md)、[重测](reports/v0.2.2/longctx-retest/summary.md)。
- `qwen-agent` 关闭 Claude Code 工具搜索（`ENABLE_TOOL_SEARCH=false`）：Strata 不实现延迟加载，工具搜索在 Strata 上不可用（2026-10-24，Main 与独立审查一致，本机已部署）：[报告](reports/v0.2.2/toolsearch-off/summary.md)。
- 本机一直用平衡电源计划：高性能的 Strata 速度差不到 1%（2026-10-23）：[报告](reports/v0.2.2/power-plan/summary.md)。
- 跨 harness 比较以设置一致为目标，不以“各用原生设置”为目标；保留差异须有充分理由并写进计划（2026-10-22，用户决定）：[测量规则](.claude/rules/measurement.md)。
- （v1 已归档，tag `reviewer-bench-v1`）v1 Reviewer benchmark 与多模型 benchmark 相关 9 条历史决定已完整迁入 [历史归档](docs/work-history.md#v1-已归档决定)。

## 进展

- 2026-10 主线与早期进展（19 条）已完整迁入 [历史归档](docs/work-history.md#2026-10-主线与进展归档)；近期完成项见 [近期记录](docs/work-history/recent.md)。
