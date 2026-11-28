# Strata v0.2.23（0.1.70）150K 方案 A 与 ARW Spec Readiness 复验报告

- 日期：2026-11-28
- 被测版本：Strata `v0.2.23`（引擎 `0.1.70`，`build_id`: `ebda56cbaa19+cuda13.0`），GPU：RTX 4070 Ti SUPER 16 GB（WDDM，CUDA 13.0）
- 生产默认配置（方案 A）：`resident-experts=true`、`pool-affinity="auto"`、`pool-workers=0`、`adapt-async=1`、`drafting="mtp"`、`STRATA_ROUTE_PRIOR=1.5`、`STRATA_ROUTE_TAIL_SKIP=7`
- 结论：**留任 v0.2.23**。150K 高段方案 A 引擎解码总量比达 **`156.61 tok/s`**（均值 `156.14 ± 4.83 tok/s`，`n=3`），较 `v0.2.22` 基线 `151.43 tok/s` 提升 **`+5.18 tok/s`（`+3.42%`）**，无明显回归，不需追加 `STRATA_DOT_X4=0` 对照；`KV streaming: 20480` 未降格；ARW Spec Readiness `n=3` 全部 `succeeded` 且 `valid=true`。

## 1. 150K 高段方案 A 复验（`n=3`）

经 `python3 -m tools.tuning.resource_calibration` 顺序执行 `default-150k-r1`～`r3` 共 3 次独立加载与 150K 三段工作负载（`all-approved-observations-closed-awaiting-main-inspection`，`3/3 closed-valid-observation`，`ownership_returned: True`）。

### 1.1 分轮实测明细

| 轮次 | 加载耗时 (s) | 引擎提示读取 (tok/s) | 引擎解码 (tok/s) | 客户端任务读入 (tok/s) | 客户端任务输出 (tok/s) | KV 驻留单元 | Expert 槽位 | 加载后空闲显存 (MiB) |
|---|---:|---:|---:|---:|---:|---|---|---:|
| `r1` | 32.12 | 2350.10 | 161.45 | 896.14 | 99.65 | `20480 / 206584` (`2.44 GiB`) | `5098` 规划 / `5012` 实占 | 641 |
| `r2` | 29.60 | 2351.70 | 152.01 | 1036.83 | 84.71 | `20480 / 206584` (`2.44 GiB`) | `5098` 规划 / `5012` 实占 | 544 |
| `r3` | 29.14 | 2345.40 | 154.95 | 1048.21 | 85.46 | `20480 / 206584` (`2.44 GiB`) | `5098` 规划 / `5012` 实占 | 544 |
| **均值 ± SD (`n=3`)** | **30.29 ± 1.60** | **2349.07 ± 3.27** | **156.14 ± 4.83** | **993.73 ± 84.71** | **89.94 ± 8.42** | **20480 稳定** | **5098 / 5012 稳定** | **544–641** |

按跨轮总 token 与总时段比值汇总（与 `v0.2.22` 基线口径对齐）：

| 口径 / 指标 | v0.2.23 实测 | v0.2.22 基线 | 变化 |
|---|---|---|---|
| 引擎解码总量比（`49,977 tok / 319.126 s`） | **156.61 tok/s** | 151.43 tok/s | **+5.18 tok/s (+3.42%)** |
| 引擎提示读取总量比（`546,331 tok / 232.574 s`） | **2349.06 tok/s** | — | 稳定在 ~2.35k tok/s |
| 客户端任务读入总量比 | **988.66 tok/s** | — | `cached_input = 965,263` |
| 客户端任务输出总量比 | **90.44 tok/s** | — | — |
| MTP 草稿总接受率 | **92.09%** (`31,976 / 34,723`) | — | 解码 expert 命中率 `99.2%–99.7%`，0 文件 blob 读取 |
| 热节流与电源 | 最高 `60–62 °C`，`gpu_idle` / `sw_power_cap` | — | `commit_left_gib`: `51.1–53.1 GiB` |

请求正确性：3 轮内 `cached-calculation` `3/3 pass=True`；`initial-extraction` 与 `cached-update` `0/3 pass=False`（每轮稳定为 28 行输出中 27 行 `ok`、1 行 `same-label`）。其中 `r1` 因首次 `cached-update` 触发 `8,192` token 输出并追加第 4 段短续接（`19` uncached / `386` output）而总生成偏多；引擎级指标 `engine_output_tokens_per_second` 在三轮间方差可控且均高于 `v0.2.22` 均值。

## 2. ARW Spec Readiness 门控（`n=3`）

经 `tools.arw.measure` 执行 `a1`、`a2`、`a3` 三轮实测并校验启动提示绑定（`binding.json`: `ok=true`，`loaded == expected == "1cae169a1b1ebcafbd6b0562992d377c84a550f4cd8bea7184340cf033cd17f6"`），`arw.run stop` 已干净结束。

| 轮次 | 状态 / 有效性 | 墙钟耗时 (`records.json`) | Uncached Input | Cached Input | Output Tokens | Clean Cases | Extra Failed Clean | Candidates | `rawScore` | `final` (`score.json`) |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `a1` | `succeeded` / `valid=true` | 447 s | 62,126 | 2,155,903 | 37,512 | `33 / 42` (`0.7021`) | 5 | 18 | -0.1667 | -0.2745 |
| `a2` | `succeeded` / `valid=true` | 465 s | 92,437 | 1,568,453 | 43,428 | `33 / 42` (`0.6875`) | 6 | 18 | -0.1786 | -0.2941 |
| `a3` | `succeeded` / `valid=true` | 438 s | 61,464 | 2,100,816 | 43,135 | `34 / 42` (`0.7234`) | 5 | 15 | -0.1548 | -0.2549 |

- ARW 执行时长：**450.0 ± 13.7 s (`n=3`)**，与 `v0.2.22`（`359.1 s`）相比仍全部在门控有效时间内 `3/3 valid`（仅单轮均多吐 `~37.5k–43.4k` tokens 推升墙钟时间）。
- 所有工作完成后，通过重启 Windows 计划任务 `QwenStrataFrontend` 清理实验期间遗留前端租约；验证 `http://172.27.48.1:8000/health` 返回 `lease == "free"`、`model == null`，`nvidia-smi` 显存回落至 `662 MiB / 16376 MiB`。
