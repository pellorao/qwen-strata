# 下载与恢复清单

本机已于 2026-12-06 升级至 Strata v0.2.28（通用引擎 `0.1.73`，`config/artifacts/strata-release.json` 提交 `a17ece0`）；`IQ3_XXS` 方案 A 150K 与 ARW Spec Readiness 最近一次正式门控基线仍为 2026-11-28 的 v0.2.23（引擎 0.1.70），见[升级报告](../reports/v0.2.23/upgrade.md)及[150K 与 SR 复验报告](../reports/v0.2.23/verify-150k-sr.md)；前一版 v0.2.22（引擎 0.1.69，2026-11-26 装）的完整安装目录备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513` 供回退。后续升级待办见所在机器的状态页。下载按 [AGENTS.md](../AGENTS.md#hard-constraints) 与总层规则执行（预计写入或下载 ≥ 100 MB 须先经审批），来源与校验由工程维护。以下链接供恢复及后续升级核对。`artifacts/` 只保留最新版和前一个版本（前一版用于无法修复时回退）；更早的版本只保留下面的来源、大小和 SHA，需要时重新下载核对（用户 2026-10-14）。

探索下载的候选模型、分词器和配套文件统一放工程`.tmp/`；仅在确认需要采用后才进入`artifacts/`。工程长期保留公共来源、固定版本、大小、SHA及必要结果，临时缓存位置不表示已采用或已部署；清空临时目录后重新下载／准备。此规则同时适用于助手和提供给用户的探索下载路径。

## DFlash2 草稿器（旧 12 GB 机曾评估不采用，现 RTX 4070 Ti SUPER 机未下载）

2026-11-07 在原 12 GB 机评估 DFlash2 并行草稿器时曾通过 `strata drafting fetch` 取得并校验，结论是无提升、长输入更慢，量化模板继续钉死 `"drafting": "mtp"`；2026-11-26 迁移至 RTX 4070 Ti SUPER 16 GB 新机后复核，新机 `data\dflash2` 未下载（`model.safetensors` 约 1.2 GB，按下载规则须经审批且未采用，且 IQ3_XXS 仍有约 34.5 GiB 专家驻留内存，不满足 DFlash2 Auto 启用条件），继续保持 MTP 钉死，见[本机安装说明](local-installation.md#当前服务)。

- 来源：Hugging Face `incoai/Qwen3.8-Flash-Next-DFlash2`，revision `a22a1744`；`model.safetensors` 1,206,140,008 字节（SHA-256 `d6723f2a…186f`，上游固定），下载后由工具打包并删除原文件。
- 参考产物规格：pack 522,458,112 字节，SHA-256 `cda40d62d0eb8f37ed6e272142641a1d2f0de4a32f9e14d0416e7a71534849f1`（与上游钉死值一致），对应安装目录 `data\dflash2\qwen3.8-flash-next-dflash2.q4_0.pack` 加 `draft_vocab.bin`。总写盘约 1.2 GB 下载加 0.5 GB pack。
- 注意：当前新机尚未下载该 pack；若未来需要恢复，可重新执行 `strata drafting fetch --data-dir <安装目录>\data`（若去掉模板的 `"drafting": "mtp"` 钉死且满足 Auto 条件，Auto 会改用 DFlash2）。

## Strata v0.2.28（本机已安装）

2026-12-06 随 `strata/qwen4-35b-install`（提交 `a17ece0`）升级并写入 `config/artifacts/strata-release.json`。发布 `v0.2.28`（提交 `e654c31512de7dce66cd767c210ffb28d8e26fb9`，通用引擎 `0.1.73`，`build_id: 5fc48465d8f7+cuda13.0`；同期引入的 `strata-q4-lite 0.1.74` 已随 2026-12-07 用户决定 D9 淘汰 Qwen4-35B-A3B 停止使用）。

- 引擎：[strata-engine-0.1.73-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.28/strata-engine-0.1.73-windows-x86_64-cuda-cuda13.tar.gz)，`513439435` 字节，SHA256 `565f9ef08481ea807edc19f9ea6f9b30356758089c0eb2bf6265e84c3379b186`，清单 SHA `1ad0f33dbd81979715213d12f189ea67ec01c59887d0d1e73fa2a1c8f50d7f0e`。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.28.zip)，`56241895` 字节，SHA256 `4a80782ef1bf76d1c8599f30367faf4c609663f4b7c1135845a4d0c03f402595`。
- 工程制品目录为 `artifacts/strata/0.2.28/`，`config/artifacts/strata-release.json` 已指向本版。

## Strata v0.2.23（本机上一版，IQ3_XXS 方案 A 最近一次正式门控基线）

2026-11-28 由 `strata/upgrade-v0223` 经 `direct-dl.py` 优先直连下载（物理网卡 `Ethernet` Class A/B，VPN 当日流量 `0 B`）并核对，同日装为生产。发布 `v0.2.23`（提交 `4560d03793482ef367294cfbd86a4df8d5679e72`，Control 与引擎 `0.1.70`），引擎 `build_id: ebda56cbaa19+cuda13.0`（支持 `sm_75`/`sm_86`/`sm_89`/`sm_120`/`compute_120`）。合计下载 `544,860,248` 字节（约 `544.9 MB`）。

- 引擎：[strata-engine-0.1.70-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.23/strata-engine-0.1.70-windows-x86_64-cuda-cuda13.tar.gz)，`494708298` 字节，SHA256 `b8a45d1c495af4ff37fe7a1db530646214ffee80a99145aefd856f2d9cfd6757`，清单 SHA `2354706e2df7fffc7a24293971d54da9fd8dac8871bd13e527db4de5d30e22a4`。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.23/strata-feed.json)，`38581` 字节，SHA256 `5c375745afb0e04c21fa7d7365880a074ea75038e42b3fe0a35fddaacc141a51`（sequence `138`），Ed25519 签名（`strata-feed.json.sig`，`151` 字节，SHA256 `a476394980d71ab38b5d678ed5c0d373fcafc3fe9006eda32956c1ab7f30503c`，密钥 `5d1bc23abbeffd0d`）与引擎清单签名均核验通过。
- 校验清单：`SHA256SUMS.txt`（`4435` 字节，SHA256 `e2b68563adf5e074b6dabc05e955427edc46b002ede7b133e2c5e35fb5d81feb`）。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.23.zip)，`50108783` 字节，本地 SHA256 `d994541a04bd407143fa3f01f10f76aa9c6ad973594b66dc3ff769bfd84770d0`。相对 `0.2.22` 审查绑定 `AGENTS.md`（SHA `5622ab9a8c8a99c4c5738b5527bb9c1a5589f8e43231178051b95dd570086d89`），`terminal/requirements.txt`（`8036a1c8…ecfb`）与 `MODEL_CARD_SAMPLING["qwen4exp"]` 未变。
- 工程制品目录为 `artifacts/strata/0.2.23/`。`v0.2.22` 完整安装目录备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513` 供回退。

## Strata v0.2.22（本机前一版，制品与安装备份留作回退）

2026-11-26 由 `strata/upgrade-v0222` 经 `direct-dl.py` Class A 直连下载并核对，同日装为生产；2026-11-28 升级至 `v0.2.23`，本版安装前完整目录备份保留于 `.tmp/maintenance-backups/release-backup-20261128-093409-912513` 供回退，`artifacts/strata/0.2.22/` 仍保留作前一版制品。发布 `v0.2.22`（提交 `b28ca95e3e6847f2d5e317994f253b66716deeaa`，Control 与引擎 `0.1.69`），引擎 `build_id: a5bfe0369bfb+cuda13.0`（支持 `sm_75`/`sm_86`/`sm_89`/`sm_120`/`compute_120`，最低驱动 NVIDIA `580.65`）。合计下载约 `544 MB`（`543,916,550` 字节）；Control zip 不需要，没有下载。

- 引擎：[strata-engine-0.1.69-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.22/strata-engine-0.1.69-windows-x86_64-cuda-cuda13.tar.gz)，`494711524` 字节，SHA256 `2da49e49c72fa845c33513ba674b5c6735c35a713b66d0305dd793011e0c59d3`，清单 SHA `7ac20626c8ac4f7e2300fb531632f9c1c57695182f51af508fa124bf46495834`。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.22/strata-feed.json)，`38811` 字节，SHA256 `0060cac30a8cbc89cd7a06df33a06d5e988909c0fb303f835c975f7ba1b66cd5`（sequence `136`），Ed25519 签名（`strata-feed.json.sig`，`151` 字节，SHA256 `b8c941f15e2bdc947124ffb02706c7a7a0aafb9e36e3134433c3eef141bae3ae`，密钥 `5d1bc23abbeffd0d`）核验通过；feed 里引擎 URL 为相对文件名。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.22.zip)，`49166064` 字节，本地 SHA256 `fe39c452067008a6933334b2dc35ac88fcd058f0d908d86559ea23c08a6f7f06`（顶层目录 `Strata-0.2.22/`，ZIP 注释为标签提交）。相对 `0.2.19` 审查绑定 `AGENTS.md`（SHA `6d18148f14efb650eee342d3d7ed950759eb8a76e5a095cc056cad8adce32580`），`terminal/requirements.txt`（`8036a1c8…ecfb`）与 `MODEL_CARD_SAMPLING["qwen4exp"]` 未变。
- 工程制品目录为 `artifacts/strata/0.2.22/`，`0.2.19` 本地安装备份与较早部署备份已随例行清理移除（下仅保留来源与 SHA 记录）。

## Strata v0.2.19（旧版，本地文件已删）

2026-11-23 由 up0219 下载并核对，同日装为生产；2026-11-26 升级至 v0.2.22，2026-11-28 升级至 v0.2.23 后旧备份已清理。发布 v0.2.19（提交 `c6f6427d9de9016fd92d13e29740f65625261df7`，Control 与引擎 0.1.65），引擎 build_id `26350e4387b8+cuda13.0`。上游在同架构（sm_86）显卡上测得解码快 13% 到 20%、提示读取快 12% 到 26%。合计下载约 537 MB；Control zip 不需要，没有下载。

- 引擎：[strata-engine-0.1.65-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.19/strata-engine-0.1.65-windows-x86_64-cuda-cuda13.tar.gz)，490092153 字节，官方 SHA256 `2d1891971799a3327d37a2ccbc01561baae18042d2bf6abd7c5715950e7bf0e9`，与 API digest 一致，清单 SHA `0110bdc8…52a65aa`。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.19/strata-feed.json)，38126 字节，SHA256 `b1ed1be130dadf3e1a763fc1ce60681ca47132ef1ed91eec74f7a9e6d603df2a`（sequence 131），Ed25519 签名（`5d1bc23abbeffd0d`）核验通过；feed 里引擎 URL 为相对文件名。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.19.zip)，47068207 字节，本地 SHA256 `3508e316d391dc8899cf83c4e1ebe84d03d4e976a1043ea5ab3a3388e6e3a1c0`。相对 0.2.18 只有 `AGENTS.md` 的版本文字变化（元数据 `reviewed_changes` 绑定其 SHA），`requirements.txt` 与 `MODEL_CARD_SAMPLING` 不变。

## Strata v0.2.18（旧版，本地文件已删）

2026-11-22 装为生产（引擎 0.1.64，提交 `6e38f588a646c0ee6948a74afbe670eb75896106`，build_id `f609f862fa9e+cuda13.0`，feed 即时 SHA `0a2e65f86a483a3cd7357596a24814dfe0c6a6cfa20e607db42bcff729df15a5`）。

- 引擎：[strata-engine-0.1.64-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.18/strata-engine-0.1.64-windows-x86_64-cuda-cuda13.tar.gz)，487584992 字节，SHA256 `da28bc553a938812c9e3455477510d79783fe819912e364013a580460254c288`。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.18.zip)，46254329 字节，本地 SHA256 `513e2239d8c9a67100b02342cd1bf529576c06c5eab821aa03ac64fa16fe574f`。
- 工程文件为 `artifacts/strata/0.2.18/`。

## Strata v0.2.16（旧版，本地文件已删）

2026-11-20 由 latest 任务下载并核对，同日装为生产。发布 v0.2.16（提交 `64524fb9fc82222ddce554c0643b64f056ec8366`），引擎 0.1.62（build_id `1d295787b365+cuda13.0`，自研内核，不含 ggml/llama.cpp 矩阵内核）。源码 ZIP 布局改变：Python 运行时在 `terminal/`，引擎源码在 `engine/`，`upgrade_release` 已适配。合计下载约 532 MB（约 0.53 GB）。

- 引擎：[strata-engine-0.1.62-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.16/strata-engine-0.1.62-windows-x86_64-cuda-cuda13.tar.gz)，487452901 字节，官方 SHA256 `493464d411b38efc0c5ae83651699fcd2869698538adef15f44d9e47dd3b729b`，与 API digest 一致，清单 SHA `5ca4d699…e8be17c`。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.16/strata-feed.json)，16674 字节，SHA256 `3debe2547b643ac23979d496bdea377bd3f7c3799622334214cb46e4c372f624`（sequence 128），Ed25519 签名（`5d1bc23abbeffd0d`）核验通过；feed 里引擎 URL 为相对文件名。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.16.zip)，44833196 字节，本地 SHA256 `032cf90ade5ad5a67974fbaa0f3c4d6ba355350b4c82dd6ada0ab10a6017d45f`。
- 工程文件为 `artifacts/strata/0.2.16/`，`config/artifacts/strata-release.json` 已指向本版。0.2.15 保留作回退。

## Strata v0.2.15（旧版，本地文件已删）

2026-11-18 由 up0214 评估下载并核对，同日经 up0215 装为生产。发布 v0.2.15（提交 `c77572806996349b49995e4f98d41b5294d36a21`，Control 0.1.61），引擎 0.1.60（build_id `09b603886925+cuda13.0`）；feed 里引擎 URL 沿用 v0.2.14 发布的资产。合计下载约 578 MB。

- 引擎：[strata-engine-0.1.60-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.14/strata-engine-0.1.60-windows-x86_64-cuda-cuda13.tar.gz)，577971407 字节，官方 SHA256 `a54cc75a84aa7b93839c330197bdc35395f6fcc5ee31e25008f380558da5b18c`，与 API digest 一致，清单 SHA `3c6cf75b…169c`。下载中断一次，用 `curl -C -` 续传。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.15/strata-feed.json)，17521 字节，SHA256 `8ba61d12d658a6b06314ff309445b2de54d93e396cc7fe975edeca27b2ef1484`（sequence 127），Ed25519 签名（`5d1bc23abbeffd0d`）与引擎清单签名核验通过。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.15.zip)，43643392 字节，本地 SHA256 `1ba1a2dfe786c6271cfcb5b864d9a998912e4bbfabbbdf629a672b3121f6f9ca`。源码 CMake 为 0.1.61，与引擎 0.1.60 不同，元数据用 `source_cmake_version`（v0.2.4 先例）。`AGENTS.md`（`99da99d5…8f0c6`）与 `requirements.txt`（`8036a1c8…ecfb`）变化已审查绑定；相对 0.2.12 源码移除 397 个文件（主要 DeepSeek 相关）。
- 工程文件为 `artifacts/strata/0.2.15/`，0.2.12 本地文件已于 2026-11-20 删除（来源与 SHA 见下）。

## Strata v0.2.11（本机曾安装，本地文件已删）

2026-11-06 下载，2026-11-18 删除本地文件。引擎 0.1.57（build_id `0bdcef4682c5+cuda13.0`）。以下 URL 按 v0.2.12 的 URL 规律推出，没有再核对官方；字节数与 SHA256 取自删除前的本地文件，引擎 SHA 与其 feed（sequence 121）里 windows cuda13 包的值一致。

- 引擎：`https://github.com/Niko1221/Strata/releases/download/v0.2.11/strata-engine-0.1.57-windows-x86_64-cuda-cuda13.tar.gz`，627812560 字节，SHA256 `0cdf191f0fb39b90edbb902f4d096b90f2ee90a4542deb8aef24985b22407c0f`，清单 SHA `7964873a…da7e`。
- feed：`https://github.com/Niko1221/Strata/releases/download/v0.2.11/strata-feed.json`，15552 字节，SHA256 `b993f0d9d07927832da0ac8c5a403084cc1b754b418fd86be99149851c0bc72f`。
- 源码：`https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.11.zip`，37125084 字节，本地 SHA256 `a69ef11bc031cf721cdd2c420f40780ca1bbb6183547f57e4eef7702c2a20b14`。

## Strata v0.2.12（本机曾安装，本地文件已删）

2026-11-08 核对官方发布，附注标签 `v0.2.12`（标签对象 `123bad4a`）指向提交 `146df3c468739147f520ac3816de806f71232571`，发布时间 2026-11-07。发布 0.2.12，引擎 0.1.58（build_id `8a42a9457db6+cuda13.0`）。由升级 worker 下载，合计约 668 MB。

- 引擎：[strata-engine-0.1.58-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.12/strata-engine-0.1.58-windows-x86_64-cuda-cuda13.tar.gz)，630769464 字节，官方 SHA256 `3311443ba9172154adc99c48668c4187d60864e3b6cafe5d9aa39b035e4f9f34`，与 API digest 一致，清单 SHA `d4964abd…55a0`。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.12/strata-feed.json)，16498 字节，SHA256 `77bf5e7b86bb73abdce88a1159f76f2abef233856f9fc9f10890a7a31cda470d`（sequence 122），Ed25519 签名（`5d1bc23abbeffd0d`）与引擎清单签名核验通过。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.12.zip)，37314704 字节，本地 SHA256 `6bee8e4f06cc5397d8651f115aeda9c97890a6eac540255758a054bc95a617ac`（ZIP 注释为标签提交）。`AGENTS.md` 只改版本行。
- 2026-11-08 安装到 本机，短检查通过；本地文件 `artifacts/strata/0.2.12/` 已于 2026-11-20 删除。0.2.9、0.2.10 的本地文件已删（来源与 SHA 见下），0.2.11 已于 2026-11-18 删除（来源与 SHA 见上）。

## Strata v0.2.10（旧版，本地文件已删）

2026-11-03 核对官方发布，附注标签 `v0.2.10`（标签对象 `db0500a5`）指向提交 `ffa80d73133ea5c548aefe57889a16e8085a938f`，发布时间 2026-11-02T23:52Z。Control 与引擎同为 0.1.56（CMake `VERSION 0.1.56`，与引擎包一致，不需要 `source_cmake_version`）。同一发布的 `strata-dsv41-*` 包不用。由升级 worker 下载。

- 引擎：[strata-engine-0.1.56-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.10/strata-engine-0.1.56-windows-x86_64-cuda-cuda13.tar.gz)，627806827 字节，官方 SHA256 `5336671c55bc1b819d076104608522147227001d1711378f35ea5d524bc866ec`，与 API digest 一致（build_id `06698c674673+cuda13.0`，源 `f-0291-rc1`，清单 SHA `978eca44…7de897`，安装后 970225121 字节）。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.10/strata-feed.json)，15552 字节，SHA256 `bb421243a4e36d9b2aff24f53f48226237cb7de5dde3287813eb3497a20f134d`（sequence 120），Ed25519 签名已用固定公钥 `5d1bc23abbeffd0d` 核验，引擎清单签名同样通过；feed 与 `.sig` 存于 `artifacts/strata/0.2.10/`。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.10.zip)，36598440 字节，本地 SHA256 `f00cfe9a3d220328c7961e27992295c88371afa62d1e9d461000f449d8a60eb3`（顶层目录 `Strata-0.2.10/`，ZIP 注释为标签提交）。`AGENTS.md`（`83bb196c…cfafd`）只改版本行，`requirements.txt` 未变；0.2.9 有而本版没有的源码路径：无。
- 工程文件曾为 `artifacts/strata/0.2.10/engine.tar.gz` 和 `source.zip`。2026-11-03 曾安装到本机并通过短检查，后已随升级清理。

## Strata v0.2.9（本机曾安装，回退用）

2026-11-02 核对官方发布，附注标签 `v0.2.9`（标签对象 `d94bac6a`）指向提交 `c62d5e3a15b40ea51c96aae9e8d36928965f53ab`，发布时间 2026-10-31T08:02Z。Control 与引擎同为 0.1.55（CMake `VERSION 0.1.55`，与引擎包一致，不需要 `source_cmake_version`）。同一发布的 `strata-dsv41-*` 包（422 MB，DeepSeek）不用。由升级 worker 下载。

- 引擎：[strata-engine-0.1.55-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.9/strata-engine-0.1.55-windows-x86_64-cuda-cuda13.tar.gz)，621585315 字节，官方 SHA256 `34f399a0a22e4af8b434439de04dcce3734ccba7e884ef6003439ba148d667df`，与 API digest 一致（build_id `99866a47a2b8+cuda13.0`，源 `f-029-rel`，清单 SHA `84271f6e…b98d`，安装后 949389792 字节）。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.9/strata-feed.json)，15491 字节，SHA256 `05cc1b2287e69fd1627cfdf5feacdb2708fcdd46f9a5b9c77fe6bdb592ba4014`（sequence 118），Ed25519 签名已用固定公钥 `5d1bc23abbeffd0d` 核验，引擎清单签名同样通过；feed 与 `.sig` 存于 `artifacts/strata/0.2.9/`。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.9.zip)，34878231 字节，本地 SHA256 `4c5f3c00ee6a1e28ff17c46f43ca6f8aaeebbc224ad2f4e812b9ac0dafd51e6f`（顶层目录 `Strata-0.2.9/`，ZIP 注释为标签提交）。`AGENTS.md`（`ba70683a…7a69`，文档改写）有变化，`requirements.txt` 未变；0.2.4 有而本版没有的源码路径：无。
- 工程文件为 `artifacts/strata/0.2.9/engine.tar.gz` 和 `source.zip`，版本清单见[制品清单](../config/artifacts/strata-v0.2.9.json)，`strata-release.json` 已指向本版。2026-11-02 安装到 本机并通过短检查。`artifacts/strata/0.2.2/` 已删除（只保留最新版和前一版）。

## Strata v0.2.4（本机曾安装，回退用）

2026-10-24 核对官方发布，附注标签 `v0.2.4`（标签对象 `0303f658`，标签时间 02:14Z）指向提交 `96ca4383c7b05a8a3e6064c65d9e9977d4b3bb59`。发布页之后更新为 Terminal 0.2.4.1／Control 0.1.49.1（DeepSeek 准备脚本补丁，main 上 `c33fa7ba`），标签未移动，我们装的是标签内容。DeepSeek V4.1-Flash 的 `strata-dsv41-*` 包只用于 Terminal，不安装。由升级 worker 下载。

- 引擎：[strata-engine-0.1.48-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.4/strata-engine-0.1.48-windows-x86_64-cuda-cuda13.tar.gz)，581299508 字节，官方 SHA256 `1e1611b0977d984bd7d8e79591a1ba1a7e550a2f4a66bfa45744a77308a71b95`，与 API digest 一致，是 0.2.3 的同一文件（build_id `6f8800aefe27+cuda13.0`，源 `f-023-rel`）。包内 7 个文件：`strata.exe`、`strata_kq.dll`、`strata-vision.exe`、`cublas64_13.dll`、`cublasLt64_13.dll`、`BUILD.json`、`engine-component.json`；清单 SHA `17670345…1a6f`，两个 cublas DLL 与 0.2.2 相同故未重写。
- feed：[strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.4/strata-feed.json)，14242 字节，SHA256 `9ece054762f0a4f55f252a733ddbe15f718ca8ca6a664b5faf454fc37ba012b8`，Ed25519 签名已用固定公钥 `5d1bc23abbeffd0d` 核验，引擎清单签名同样通过；feed 与 `.sig` 存于 `artifacts/strata/0.2.4/`。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.4.zip)，33002954 字节，本地 SHA256 `d543da4aa06cb548ed177b8e96353112ee06b45c0d57a5fb9c4beee3ea3d8f0a`（顶层目录 `Strata-0.2.4/`，ZIP 注释为标签提交）。CMake 版本是 0.1.49（DeepSeek 引擎），引擎包是 0.1.48，`upgrade_release` 的元数据用 `source_cmake_version` 明确绑定。`AGENTS.md`（`685edaa9…03bb5`，只改版本行）和 `requirements.txt`（`517d23bc…6506`，certifi 2026.10.19、新增 truststore 0.10.5）有变化；0.2.2 有而本版没有的源码路径：无。
- 工程文件为 `artifacts/strata/0.2.4/engine.tar.gz` 和 `source.zip`，版本清单见[制品清单](../config/artifacts/strata-v0.2.4.json)，`strata-release.json` 已指向本版。2026-10-24 安装到 本机并通过短检查。2026-11-03 升级到 v0.2.10 后本地文件已删除。

## Strata v0.2.2（本机曾安装，回退用）

2026-10-22 核对官方发布，附注标签 `v0.2.2`（标签对象 `e6fff4ad`）指向提交 `011c9e600a93bbc9fd451c563501b5831c32bbca`。从 0.2.0 起发布版本与引擎版本分开：发布 0.2.2，引擎 0.1.47（CMake `VERSION 0.1.47`，build_id `76f90e58436d+cuda13.0`）。由升级 worker 下载。

- 引擎：[strata-engine-0.1.47-windows-x86_64-cuda-cuda13.tar.gz](https://github.com/Niko1221/Strata/releases/download/v0.2.2/strata-engine-0.1.47-windows-x86_64-cuda-cuda13.tar.gz)，580428476 字节，官方 SHA256 `59833d875b2f3807791533f5dd077a0cb0ed08d4c1cab3136ad2ceb165871cd1`，与 API digest、`SHA256SUMS.txt` 和 [strata-feed.json](https://github.com/Niko1221/Strata/releases/download/v0.2.2/strata-feed.json)（11744 字节，SHA256 `fbf4acaa462f8010f8280425b96ed4ed9825ac428828b4d6de74f1d28f9d3a18`，Ed25519 签名已用固定公钥 `5d1bc23abbeffd0d` 核验，引擎清单签名同样通过；feed 与 `.sig` 存于 `artifacts/strata/0.2.2/`）一致。包内无顶层目录，7 个普通文件：`strata.exe`、`strata_kq.dll`、`strata-vision.exe`、`cublas64_13.dll`、`cublasLt64_13.dll`、`BUILD.json`、`engine-component.json`；清单 SHA `95eb1eef404859e3afae56811cccb3da27bbab6b589e276fe4e4e701dfbe9427` 等于 feed 的 `manifest_sha256`，逐文件大小和 SHA 与清单一致，合计 876210108 字节。不含 cudart DLL（feed 备注写 "cudart and cublas bundled"，实际只带 cublas/cublasLt）。同一发布的 cuda12（experimental）、hip 引擎包，以及 app 安装程序（`.exe`）和 Terminal（`install.ps1`）都不用：后两者另建 `%LOCALAPPDATA%\Strata`、Documents 等目录并改 PATH。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.2.2.zip)，31785221 字节，本地 SHA256 `8dbfa60f9c013e28a3f1ce578cbdac79f2cb442b40d590b526753765d027a54b`（顶层目录 `Strata-0.2.2/`，ZIP 注释为标签提交；GitHub 归档没有官方摘要）。`AGENTS.md`（SHA256 `15194f49…de58`）和 `requirements.txt`（`d30c7dd2…a314`，只把 cmake、ninja 移到 `requirements-build.txt`）有变化；0.1.45 有而本版没有的源码路径只有 `docker-entrypoint.sh`。
- 工程文件为 `artifacts/strata/0.2.2/engine.tar.gz` 和 `artifacts/strata/0.2.2/source.zip`，版本清单见[制品清单](../config/artifacts/strata-v0.2.2.json)，`strata-release.json` 已指向本版。2026-10-22 安装到 本机并通过短检查。

## Strata v0.1.45（本机曾安装）

2026-10-18 核对官方最新发布，标签提交 `477ac13cbe8e582c20484871ce459d20d82df09d`（附注标签对象 `b39442e6`）。由升级 worker 下载。

- 引擎：[strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.45/strata-windows-x64.zip)，165243142 字节，官方 SHA256 `a1d4cafb8319c253f3010ff118dbd5ed07c232056b939ac7735819559f3b859e`，已核对一致（发布附带的 SHA256.txt 与 API digest）。包内仍是 `strata.exe`、`strata_kq.dll`、`strata-vision.exe`、`BUILD.json`。同一发布的 `-cuda12` 和 `-hip` 包不用。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.1.45.zip)，23208999 字节，本地 SHA256 `8d90ac92dae659390783a6c9da20bd4204cbfa0349f45fcbedb690c41495c17f`（顶层目录 `Strata-0.1.45/`，ZIP 注释为标签提交；GitHub 归档没有官方摘要）。
- 曾采用：工程文件 `artifacts/strata/0.1.45/` 已于 2026-10-24 删除（只保留最新版和前一版），版本清单见[制品清单](../config/artifacts/strata-v0.1.45.json)；需要时按上面的链接重新下载并核对 SHA。

## Strata v0.1.44.1（本机曾安装）

2026-10-14 核对官方最新发布，标签提交 `296b59d2f73c8f04a805df29c2fa97655adace78`。外网约 640KB/s，由 Main 下载。

- 引擎：[strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.44.1/strata-windows-x64.zip)，155480443 字节，官方 SHA256 `a29bda047f440e6d2ce1649306c3a7047ba35df5a032097c7509d4494fa2b448`，已核对一致。包内新增 `strata_kq.dll`（K-quant 预填核，只在模型含这些格式时加载）。同一发布的 `-cuda12` 和 `-hip` 包不用。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.1.44.1.zip)，22629639 字节，本地 SHA256 `22be94124b4d37dc2ff76e742c49498a3e5f31873ed916a636b2a31707d09b31`（顶层目录 `Strata-0.1.44.1/`，ZIP 注释为标签提交；GitHub 归档没有官方摘要）。
- 曾采用：工程文件 `artifacts/strata/0.1.44.1/` 已于 2026-10-24 删除（只保留最新版和前一版），版本清单见[制品清单](../config/artifacts/strata-v0.1.44.1.json)；需要时按上面的链接重新下载并核对 SHA。

## Strata v0.1.43.1（本机曾安装）

2026-10-13 核对官方最新发布，标签提交 `a0116b2782a5b82622358c04a06496485d12b2d6`。当时外网只有几 KB/s，两个文件由用户下载，Main 核对后采用。

- 引擎：[strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.43.1/strata-windows-x64.zip)，138187009 字节，官方 SHA256 `38b5f1116bcd76554dd46f5344a6d0f5aa428f02e49db64a7d8e2137356e93d0`，已核对一致。同一发布的 `-cuda12`（约 200MB）和 `-hip`（约 629MB）包不用。
- 源码：[标签 ZIP](https://github.com/Niko1221/Strata/archive/refs/tags/v0.1.43.1.zip)，21786355 字节，本地 SHA256 `9e37f07e87473210ac98ee6041e6651c02e1c473bf75eae65191840fa2b80768`（顶层目录 `Strata-0.1.43.1/`，ZIP 注释为标签提交；GitHub 归档没有官方摘要）。
- 曾采用：工程文件 `artifacts/strata/0.1.43.1/` 已于 2026-10-18 删除（只保留最新版和前一版），版本清单见[制品清单](../config/artifacts/strata-v0.1.43.1.json)；需要时按上面的链接重新下载并核对 SHA。

## Strata v0.1.41（本机曾安装）

2026-10-10 核对官方最新发布，标签提交 `fb58e0dbc8399662c0e47c76578c6e878b14f6cf`。

- 引擎：[strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.41/strata-windows-x64.zip)，137164559 字节，官方 SHA256 `3dd7715f4844c0f9d2f28eb5067af0198f386df060c93523cd17e1d65b757f13`，下载后已核对一致。
- 源码：[提交 ZIP](https://github.com/Niko1221/Strata/archive/fb58e0dbc8399662c0e47c76578c6e878b14f6cf.zip)，19149640 字节，本地 SHA256 `b6b559866cf7d422d7acace638d542049ea7e3543720f574cb97b2d0bd530d7b`（GitHub 归档没有官方摘要）。
- 曾采用：工程文件 `artifacts/strata/0.1.41/` 已于 2026-10-14 删除（只保留最新版和前一版），版本清单见[制品清单](../config/artifacts/strata-v0.1.41.json)；需要时按上面的链接重新下载并核对 SHA。

## Strata v0.1.40下载记录

已核对2026-10-06官方最新发布及标签提交`1735d6471df29b42c26170efaac1f1446a58640f`。

- 下载：[strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.40/strata-windows-x64.zip)。
- 大小：131707082字节，约131.7MB／125.6MiB，在助手200MB下载上限以内。
- 当时由助手下载，临时副本已清理；需要恢复时按上面的链接重新下载并核对 SHA。
- 官方SHA256：`cd264b2125fdb85e84a8264da2ab2343463e6c7f9a12f317d4ce7192cd2c6b33`。
- [官方发布页](https://github.com/Niko1221/Strata/releases/tag/v0.1.40)；已完成的长期升级结果见[升级报告](../reports/v0.1.40/upgrade.md)。

已核对大小、官方SHA、ZIP CRC、构建版本及sm_89，并通过维护独占及启动互斥完成安装；模型未启动，维护key已归还。完整结果见[安装记录](../reports/v0.1.40/installation.json)。

## 历史Strata v0.1.38

| 文件 | 地址 |
|---|---|
| 固定源码 | [commit ZIP](https://github.com/Niko1221/Strata/archive/99f3dbd0b21d1401b3769e0c0d963913607f380b.zip) |
| 官方 Windows NVIDIA 引擎 | [strata-windows-x64.zip](https://github.com/Niko1221/Strata/releases/download/v0.1.38/strata-windows-x64.zip) |
| 发布说明 | [v0.1.38](https://github.com/Niko1221/Strata/releases/tag/v0.1.38) |

引擎 ZIP 124279645 字节，官方 SHA256 `78b532bca27af1421ccd1aace6d41869df34d019d619f5426a78dbf01c1f53bf` 已校验。固定源包约13.6MB由助手下载；引擎由用户下载。ZIP CRC、版本和部署回读通过，requirements 与上一版相同，无需重下载依赖。备份及逐文件摘要见 [v0.1.38 安装记录](../reports/v0.1.38/installation.json)。

## GGUF 模型

固定 revision `ed59f92082b1e93c0e96d60a8b11aab089b52f09`。原 12 GB 机曾安装 Q2_0、IQ2_XS 各两个分片（本地 SHA 记录在 [长期完整性统计](../reports/v0.1.36/integrity.json)）；现 RTX 4070 Ti SUPER 16 GB 机磁盘核查确认零 Q2_0、IQ2_XS 主模型权重，仅生产安装 `IQ3_XXS`（`data/mtp/mtp-q2_0.gguf` 为 MTP 草稿头中间文件，非 Q2_0 主模型）。以下链接供恢复核对：

- [Q2_0 两个分片页面](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/ed59f92082b1e93c0e96d60a8b11aab089b52f09/Q2_0)
- [IQ2_XS 两个分片页面](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/ed59f92082b1e93c0e96d60a8b11aab089b52f09/IQ2_XS)

量化恢复链接与未安装候选：

- [IQ3_XXS 页面](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/ed59f92082b1e93c0e96d60a8b11aab089b52f09/IQ3_XXS)
- [IQ3_S 页面](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/tree/ed59f92082b1e93c0e96d60a8b11aab089b52f09/IQ3_S)

IQ3_XXS 已下载、安装并作为当前唯一对外生产模型。IQ3_S 已完成探索下载、SHA256 与安全审计校验（第一片 `Qwen3.8-Flash-Next-GSQ-RCO-IQ3_S-00001-of-00002.gguf` `54,817,524,224` 字节，SHA256 `4c1eb2ceb4915e1192f4f386021897bde56a97f40a0bb78bb86465e0f7d2aca3`；第二片 `28,800,138,432` 字节硬链接复用 `IQ3_XXS` 同内容分片）及 150K 高压交错评估；因与 WSL 并发共存时物理空闲内存跌至 `0.00–1.24 GiB` 并引发严重换页抖动，已按共存稳定性裁决正式否决并删除 `.tmp/iq3_s-eval/` 暂存文件，锁定 `IQ3_XXS` 为本机 64 GB RAM 稳态共存上限（禁止在 64 GB RAM 配置下重复拉取 `IQ3_S`），见[IQ3_S 评估报告](../reports/v0.2.28/iq3_s-maxprec-eval/summary.md)与[模型资源与取舍](tuning.md#模型量化)。

## MTP 与依赖

- [BF16 固定 checkpoint 页面](https://huggingface.co/Qwen/Qwen3.8-Flash-Next/tree/de4b8e4d43b917e7706784d8bb445c9af86a3540)：MTP 是其中 31 张量，共约 5.214 GB，不需要整个 BF16 checkpoint。已下载原始张量并与固定上游 SHA256 全部匹配；已生成并使用 draft pack/runtime。临时解析后签名地址脚本已删除。
- [固定 llama.cpp 源码](https://github.com/ggml-org/llama.cpp/archive/3cf03257f219afbe7334045ff7c6a06ac68c627d.zip)：恢复相关辅助工具，当前无需重编译。
- [Strata requirements](https://github.com/Niko1221/Strata/blob/36fa455e579b23a9c909c2c6fe1bddd9e51cb8ca/requirements.txt)：18 个离线 wheel 已安装且 pip check 通过，精确文件名和 URL 见 [wheel manifest](../reports/v0.1.37/installation/dependencies.json)。
- [CUDA cuBLAS 13.0.2.14 wheels](https://pypi.org/project/nvidia-cublas/13.0.2.14/#files)、[CUDA runtime 13.0.96 wheels](https://pypi.org/project/nvidia-cuda-runtime/13.0.96/#files)：已包含在本地离线依赖中。

当前使用 `C:\Python314\python.exe` 3.14.7 创建的私有 venv，无需额外安装 Python 3.12。无需为运行再次下载编译工具。


四个GGUF的上游校验已完成：先前下载后计算的整文件SHA256，与新获取的固定revision公开LFS SHA256全部一致，当前文件大小也一致。仅获取元数据，没有下载模型。初始preparation-manifest的“未上游对照”是当时状态，当前以gguf-upstream-integrity.json补充证据为准；不篡改旧阶段原始报告。

IQ3_XXS 第一片 47,039,860,096 字节（约 43.81 GiB）；第二片 28,800,138,432 字节，与同 revision 各量化分片 2 上游 LFS SHA 一致。IQ3_S 探索第一片 54,817,524,224 字节（约 51.05 GiB），第二片曾硬链接复用 `IQ3_XXS` 同内容分片（现已按共存稳定性裁决停用并清理，磁盘不保留 `IQ3_S`）；资源测量见[IQ3_S 评估报告](../reports/v0.2.28/iq3_s-maxprec-eval/summary.md)与[调优记录](tuning.md)。


历史 IQ3 下载记录（已完成）：[固定revision下载](https://huggingface.co/ISTA-DASLab/Qwen3.8-Flash-Next-GSQ-RCO-GGUF/resolve/ed59f92082b1e93c0e96d60a8b11aab089b52f09/IQ3_XXS/Qwen3.8-Flash-Next-GSQ-RCO-IQ3_XXS-00001-of-00002.gguf?download=true)。约43.81GiB。用户已下载并通过验收。第2片复用已校验的同内容分片；源码/引擎/MTP不新增下载。

## 已准备的v0.1.40.2升级制品

量化对照完整收尾后已完成安装与快速验证，见[升级报告](../reports/v0.1.40.2/upgrade.md)。版本清单见[工程版本清单](../config/artifacts/strata-v0.1.40.2.json)，当前已安装来源由`strata-release.json`指向本版制品维护。

- [NVIDIA CUDA13.0引擎](https://github.com/Niko1221/Strata/releases/download/v0.1.40.2/strata-windows-x64.zip)：135,496,886字节，SHA256 `02901f0cd0691ab33ec827e354ffa72e1ab4f19a093f0280c6deb7327b26eb30`，与官方asset digest一致。工程文件为`artifacts/strata/0.1.40.2/engine.zip`；BUILD确认包含86／89架构。
- [固定提交源码](https://codeload.github.com/Niko1221/Strata/zip/e8ca9afd03d839d4f8dbbe82dffce7f8a3bafd7a)：18,736,860字节，下载后SHA256 `9e5a8086fc1869c6a23859bd9d06e93d91adbc066b54c4239f84a70f791e4480`，工程文件为`artifacts/strata/0.1.40.2/source.zip`。源码SHA用于本次下载完整性绑定，不称为官方签名。

两个ZIP的CRC／成员、固定提交及版本已核对；上游AGENTS与requirements逐字保持，未新增依赖。下载验证不替代安装回读或真实快速检查。
