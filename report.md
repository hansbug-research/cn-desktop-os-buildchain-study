# 国产桌面操作系统的 ABI 分档与构建链路选型

> 基准日 **2026-08-28** ｜ 全部结论来自本机实测，无一条转述

## 1. 问题

一个交付国产化环境的工程团队每天要回答的其实是一个很窄的问题：**这份编译好的产物，能不能在客户那台机器上跑起来。** 客户那台机器可能是银河麒麟桌面 V10 SP1，也可能是统信 UOS 桌面 V25，可能装在飞腾上也可能装在龙芯上。团队手上没有那么多真机，于是自然的做法是拿容器做预检——在容器里跑通就发货。

这个做法的合法性从来没有被系统地验证过。本报告要回答三个具体问题：

1. **厂商官方的 server 容器镜像，能不能作为对应桌面版的兼容性预检代理？** 这些镜像与桌面版往往不是同一条产品线（麒麟服务器是 rpm，桌面是 deb），凭什么互相担保？
2. **用哪个基座构建，产物能落到最多的国产桌面上？** 主流答案是「用尽可能老的 Ubuntu」，但老 Ubuntu 的编译器也老，编不动现代 C++ 与 Rust。有没有既压低 ABI 地板又保留现代工具链的办法？
3. **Python 交付物的 ABI 地板由什么决定？** 尤其是当项目自带需编译的 C/C++/Cython 扩展，或依赖第三方 binary wheel 时。

三个问题的共同底层是同一个量：**符号版本上限**。产物在 `.dynstr` 里声明它需要的最高 `GLIBC_*` / `GLIBCXX_*` / `CXXABI_*`，目标系统的 `libc.so.6` 与 `libstdc++.so.6` 提供各自的上限，前者不超过后者即可运行。本报告的全部实验都是围绕这一个不等式展开的。

## 2. 方法

### 2.1 三组被试，六组数据

被试分两侧。**目标侧**是 20 个容器镜像，覆盖麒麟、统信、openKylin、deepin、openEuler、Anolis、OpenCloudOS 七个来源；**基座侧**是 7 个构建镜像，从 glibc 2.17 到 2.39。两侧共 27 个镜像（`n_images_probed` = 27，`n_bases` = 7，`n_targets` = 20），逐个进容器测定 ABI 事实，落盘于 `raw/d1_images.json`。

在基座上编出 7 类产物，覆盖四条构建链：

| 被试 | 构建链 | 设计意图 |
|---|---|---|
| `c` | C | 只用 C89 库函数 + libm + libdl，代表最保守的 C 交付物 |
| `cxx_cons` | C++ | 只用 C++11 设施 |
| `cxx_fs` | C++ | 用 C++17 的 `std::filesystem`，**刻意触发 ABI 地板抬升** |
| `rust` | Rust | 默认 `x86_64-unknown-linux-gnu`，动态链接 glibc |
| `py` | Python | PyInstaller onefile，仅标准库（含 `ssl`、`ctypes`） |
| `py_native` | Python + C/C++ | 包内自带三类需编译扩展：raw CPython C API、pybind11 C++17、Cython |
| `py_wheels` | Python + 第三方 wheel | 依赖 numpy、lxml（C）与 cryptography、pydantic-core（Rust） |

三个 Python 被试不能合并，因为它们的 ABI 地板来源完全不同：纯标准库形态随解释器与 bootloader 走；自带扩展形态随基座编译器走（此时「Python 项目」实质是 C/C++ 项目）；第三方 wheel 形态则由 **pip 解析到的 wheel 的 manylinux 标签**决定——既不由你的代码决定，也不由基座编译器决定。这一条是实践中最容易失控的：某个依赖停止发布足够低的 manylinux 标签，交付面就会在一次 `pip install` 之后静默收窄。

### 2.2 判定口径

产物以 `--entrypoint` 形式直接执行，不经 shell，因此退出码与错误信息是内核与动态链接器的原始反馈而非 shell 的转述。归类逻辑写死在 `scripts/collect_d3_runmatrix.py` 的 `classify()` 里：

- `pass`：退出码 0 且 stdout 含 `PROBE_` 标记；
- `fail_glibc` / `fail_libstdcxx`：stderr 出现 ``version `GLIBC_...' not found`` 或 GLIBCXX / CXXABI 的同类诊断；
- `fail_interp`：`PT_INTERP` 指向的动态链接器不存在，表现为 exec 失败；
- `fail_shared_lib`、`fail_other`：其余，原文保留待人工归类。

不把失败归并成布尔值，是因为「为什么失败」比「是否失败」信息量更大——符号版本不足与解释器缺失对应完全不同的修法。

### 2.3 可复现性与已知边界

采集与分析严格分离：`collect_d*.py` 只把原始事实落盘，`analyze.py` 只读 `raw/` 只写 `derived/`，不联网也不调 docker。每个镜像记录 RepoDigest，每个软件源记录 `Release` 的 `Date`，每个产物记录 SHA-256 且由 `verify.py` 逐个复算。

边界必须提前交代清楚，详见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md)：

- **全部执行实验都在 x86_64 上完成。** 涉及 aarch64 / loongarch64 / sw64 / riscv64 的内容一律来自软件源元数据或镜像 manifest 的静态解析，不是执行结果。跨架构外推被本仓库的评审规则禁止。
- **本机出口在境外**，中国大陆站点直连。因此要区分「网络位置导致的不可达」与「策略性拒绝」：前者不能表述为厂商关闭了访问。
- **容器只隔离用户态。** 本报告的主张严格限定为：对自包含、不链接系统 GUI 工具链的可执行产物，容器内的符号版本检验与目标桌面等价。它不覆盖链接系统 Qt/GTK 的 GUI 程序、桌面运行时行为、内核相关行为与硬件加速。

## 3. 目标侧：厂商官方 server 镜像的 ABI 只有四档

20 个目标镜像的 glibc 落在 **4** 个档位（`n_target_glibc_tiers` = 4），最低 **2.28**，最高 **2.43**：

| glibc | 目标镜像 |
|---|---|
| **2.28** | 麒麟服务器 V10 SP1 / SP2 / SP3 / SP3-2403、UOS Server 20（三个来源）、openEuler 20.03、Anolis 8.8 |
| **2.34** | openEuler 22.03 |
| **2.38** | 麒麟服务器 V11 2503（minimal 与 micro）、openKylin 2.0 SP2、deepin 25 与 23、openEuler 24.03 与 25.09、Anolis 23.4、OpenCloudOS 9.6 |
| **2.43** | openKylin 3.0 |

完整事实（含 RepoDigest、libstdc++ soname、GLIBCXX / CXXABI 上限、包格式）见 [`derived/tables/t01_image_abi_facts.csv`](derived/tables/t01_image_abi_facts.csv)，分档图见图 `fig01_target_glibc_tiers.png`。

`2.28` 与 `2.38` 两档各占 9 个镜像，`2.34` 与 `2.43` 各只有 1 个。档内样本不均衡，因此本报告不做档间的统计推断，只做逐格的确定性判定。

### 3.1 第三方镜像的版本标签不足以确定 ABI

目标侧刻意纳入了两个来源的同版本 UOS Server 镜像：`cnxc/uos:server-20-1070a` 与 `macrosan/uos:v20-1070`，两者都自称 UOS Server 20 1070。实测它们的 libstdc++ 并不一致——前者是 `libstdc++.so.6.0.25`，后者是 `libstdc++.so.6.0.24`。

一个次版本号的差距对应 `GLIBCXX_3.4.25` 与 `GLIBCXX_3.4.24` 的可用性差异，足以让某些 C++ 产物在其中一个上跑通、另一个上失败。**结论：第三方转发镜像的 tag 不构成 ABI 承诺，必须逐镜像实测。** 如果只取其中一个来源，这个问题不会暴露——这也是把两者同时纳入的理由。

统信官方的 `registry.uniontech.com` 在本机探测不可达（网络位置所致，非策略拒绝），因此 UOS 一侧只能用第三方镜像作可复现替身，其官方性在 `config/images.json` 里明确标注为 `official: false`。

## 4. 桌面侧：从厂商源直接读出的基线

「server 镜像能否代理桌面版」这个问题的两端缺一不可。server 侧由上一节的容器实测给出，桌面侧则不能靠转述——必须从厂商自己的桌面软件源里把 `libc6` 与 `libstdc++6` 的版本号读出来。

对 11 个厂商桌面源发起探测（`n_desktop_sources_probed` = 11），其中 **9** 个匿名可访问、**2** 个被拒绝（`n_desktop_sources_accessible` = 9，`n_desktop_sources_denied` = 2）。完整结果见 [`derived/tables/t12_desktop_baselines.csv`](derived/tables/t12_desktop_baselines.csv)。

| 桌面产品 | libc6 | libstdc++6 | gcc |
|---|---|---|---|
| 银河麒麟桌面 V10 SP1 | `2.31-0kylin9.1k20.3` | `10.3.0-1kylin1~20.04` | `4:9.3.0-11.185.1kylin2k6` |
| 银河麒麟桌面 V11 (2503) | `2.38-1ok6.9k0.5` | `13.2.0-4ok3.3k0.1` | `4:12.2.0-ok1k0.2` |
| deepin 25 | `2.38-6deepin27` | `13.2.0-3deepin4` | `4:13.2.0+really12.3.0-0deepin2` |
| deepin 23 | `2.38-6deepin13+rb1` | `13.2.0-3deepin4` | 同上 |
| openKylin 2.0 | `2.38-1ok6.9` | `13.2.0-4ok3.3` | `4:12.2.0-ok1` |
| openKylin 3.0（公开档） | `2.43-ok2` | `15.2.0-16ok8` | `4:15.2.0-5-ok3` |
| openKylin 3.0（build 档） | `2.43-ok2` | `15.2.0-16ok8` | `4:15.2.0-5-ok3` |
| Loongnix 25.1 桌面 | `2.41-13.lnd.1` | `14.2.0-19.lnd.1+b1` | `4:14.2.0-1` |
| Loongnix 20.7 桌面 | `2.28-10.lnd.38` | `8.3.0-6.lnd.vec.44` | `4:8.3.0-1+nmu1` |
| 统信 UOS 桌面专业版 V20 (eagle) | HTTP **401** | — | — |
| 统信 UOS 桌面专业版 V25 (snipe) | HTTP **401** | — | — |

### 4.1 银河麒麟桌面 V11 就是 openKylin 2.0 的商业版

两行数字并排即可看出：麒麟桌面 V11 的 `libc6` 是 `2.38-1ok6.9k0.5`，openKylin 2.0 的是 `2.38-1ok6.9`。**上游构建号 `1ok6.9` 完全相同，麒麟只在其后追加了自己的分支号 `k0.5`。** libstdc++ 同理：`13.2.0-4ok3.3k0.1` 对 `13.2.0-4ok3.3`。

这条派生关系的工程含义是：`openkylin/openkylin:2.0` 这个**开源社区镜像**，是银河麒麟桌面 V11 这个**商业产品**的同源 ABI 代理。而麒麟官方 registry 上一个桌面镜像都没有（见第 5 节），所以这条替代路径是目前唯一可得的等价环境。

### 4.2 一处必须更正的既有认知

此前流传的一个说法是：openKylin 3.0 的公开镜像站停留在 glibc 2.38，而 ISO 与官方容器实际出自 `archive.build.openkylin.top` 的 2.43，两者差一代。

**截至基准日，这个说法已不成立。** 实测两个档的 `libc6` 都是 `2.43-ok2`，`libstdc++6` 都是 `15.2.0-16ok8`（`openkylin30_archives_converged` 为真）。`Release` 的 `Date` 字段显示公开档为 2026-08-28 03:58:34 UTC、build 档为 2026-08-28 14:32:34 UTC——同一天，公开档已经追上。

保留这条记录的意义在于：滚动发行的源随时会变，任何基于「某档落后」的结论都必须附带采集日期。

### 4.3 只扫 `main` 会得到假阴性

银河麒麟桌面的两个 suite（`10.1` 与 `11.0`）的 `libc6` 都位于 **`universe`** component，而不是 `main`（机器记录见 `stats.json` 的 `libc6_component_by_source`，异常项列在 `libc6_component_not_always_main`）。deepin、openKylin、Loongnix 的 `libc6` 都在 `main`。

第一次手工探查时因为只扫了 `main`，一度得出「该源不含 libc」的错误结论。`collect_d5_desktop_baselines.py` 因此逐 component 扫描，并记录每个关注包实际所在的 component。用 `debootstrap` 从麒麟源造 rootfs 时，`--components` 必须同时包含 `main` 与 `universe`，否则解析不到 Essential 集合。

## 5. 可获得性审计：拿不到的东西不能进选型

技术选型里最贵的错误不是选错版本，而是选了一个拿不到的东西。本节的全部数据来自 HTTP 实测，而非官网文案。

### 5.1 ISO：18 个探测目标全部匿名可下

对 18 个安装介质做 HEAD 加 Range GET（`n_isos_probed` = 18），**18** 个匿名可取到字节并验到 ISO9660 魔数 `CD001`（`n_isos_anonymous_ok` = 18）。逐条见 [`derived/tables/t11_iso_availability.csv`](derived/tables/t11_iso_availability.csv)。

麒麟一侧的链接不是硬编码的，而是从官方试用页 `https://www.kylinos.cn/support/trial/` 做了三级溯源：页面 HTML 解出 **38** 个下载入口、去重得 **27** 个不同 token（`kylin_trial_download_entries` = 38，`kylin_trial_distinct_tokens` = 27），再从每个 token 的分享页取出 `.iso` 文件名拼成直链。溯源链完整落盘在 `raw/d4_availability.json` 的 `kylin_iso_resolution` 字段。

值得单独指出的是，这批直链覆盖了桌面版的全部架构变体与两个 HWE 变体，且**均无需注册**：

- 银河麒麟桌面 V11 2603：X86_64（8,203,812,864 字节）、ARM64（8,390,717,440）、Loong64（5,918,664,704）、SW64（6,124,378,112）
- 银河麒麟桌面 V10 SP1 2503：X86_64（4,777,895,936）、ARM64（5,000,683,520）、LoongArch64（4,556,050,432）、SW64（4,009,150,464）、HWE（4,704,788,480）、HWE-PP（4,714,989,568）
- 银河麒麟桌面 V10 SP1 2403 mips64el：3,568,134,144
- 统信 UOS 桌面专业版 V25 2500u1：7,282,405,376；V20 1070：5,010,776,064
- deepin 25.2.0：6,976,131,072
- openKylin 3.0：8,068,329,472
- Loongnix 25.1 livecd：5,858,738,176；DLDVD：5,576,079,360；Loongnix 20.7 kde：3,587,981,312

「银河麒麟商业版 ISO 必须申请试用」这一广泛流传的说法与实测不符：试用页的 HTML 里直接内嵌真实下载入口，CDN 后端不校验身份。

### 5.2 软件源与 registry：开放程度差异极大

同为头部厂商，开放策略截然不同：

- **麒麟** `archive.kylinos.cn` 匿名可读，`Release` / `InRelease` / `Release.gpg` 齐备，`pool` 下的 deb 可直接取（实测取到 `libc6_2.38-1ok6.9k0.5_amd64.deb`）。容器仓 `cr.kylinos.cn` 是标准 Harbor，`/v2/` 返 401 但其 Harbor REST API 匿名可读，可列出公开 project 与 repository。
- **统信** 桌面软件源全部返回 **401**（`professional-packages.chinauos.com` 的 eagle 与 snipe、`home-packages.chinauos.com`），属策略性拒绝而非网络问题——同一批命令对 deepin 源全部 200。
- **deepin / openKylin** 完全开放。
- **麒麟信安** 镜像站根路径返回 **403**。

registry 与软件源的逐条探测结果见 [`derived/tables/t09_registry_probes.csv`](derived/tables/t09_registry_probes.csv) 与 [`derived/tables/t10_repo_probes.csv`](derived/tables/t10_repo_probes.csv)。

### 5.3 厂商官方容器里没有桌面镜像

对 `cr.kylinos.cn` 的 Harbor 搜索 API 以 `desktop` 与 `ukui` 为关键词查询，两次都返回空结果集。结合上一节的派生关系，工程上的可用路径是明确的：**麒麟桌面 V11 用 `openkylin/openkylin:2.0` 作等价环境，麒麟桌面 V10 SP1 只能自建 rootfs 或用 `ubuntu:20.04` 作数值等价替身。**

统信一侧更严格：官方 registry 无桌面仓库，在线源 401，社区镜像全是 Server 版。UOS 桌面唯一的零凭据路径是从匿名可下的 ISO 里抽 `live/filesystem.squashfs` 再 `docker import`。

## 6. 构建矩阵：能不能编出来

7 个基座 × 7 类被试共 **49** 次构建尝试（`n_builds_attempted` = 49），成功 **41** 个（`n_builds_ok` = 41）。逐条见 [`derived/tables/t02_build_matrix.csv`](derived/tables/t02_build_matrix.csv)，各基座的编译器版本见 [`derived/tables/t03_base_toolchains.csv`](derived/tables/t03_base_toolchains.csv)。

10 次失败全部集中在两处，且两处的性质完全不同——把它们分开是本节的主要工作。

### 6.1 C++17 的 `std::filesystem`：链接配置，不是基座能力

首轮采集里 `rocky8`（gcc 8.5）与 `ubuntu1804`（gcc 7.5）的 `cxx_fs` 构建失败。原因不是这两个基座不支持 C++17，而是 **gcc 7 与 gcc 8 把 `std::filesystem` 放在独立的 `libstdc++fs.a` 里，必须显式 `-lstdc++fs`**。若不区分这两种情形，报告会把「缺一个链接参数」写成「基座不支持 C++17」。

因此 `cxx_fs` 改为两次尝试：先按现代 gcc 的写法直接编，失败再补 `-lstdc++fs`，实际走了哪条路径记录在 `link_variant` 字段。结果是 `rocky8` 走 `needs_lstdcxxfs` 并成功，`ubuntu1804` 即使补了链接参数仍然失败（gcc 7.5 的 `std::filesystem` 实现不完整）。

### 6.2 产物的 ABI 需求完全由基座决定

同一份源码，不同基座编出来的产物对运行环境的要求相差很大：

| 基座 | gcc | `c` | `cxx_cons` | `cxx_fs` | `rust` |
|---|---|---|---|---|---|
| `ml2014` | 10.2.1 | `GLIBC_2.2.5` | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.11` | `GLIBC_2.16` |
| `ml_2_28` | 14.2.1 | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBC_2.17` / `GLIBCXX_3.4.21` | `GLIBC_2.28` |
| `rocky8` | 8.5.0 | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBCXX_3.4.21` | `GLIBC_2.28` |
| `ubuntu1804` | 7.5.0 | `GLIBC_2.4` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | 构建失败 | `GLIBC_2.18` |
| `ubuntu2004` | 9.4.0 | `GLIBC_2.4` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBC_2.14` / **`GLIBCXX_3.4.26`** | **`GLIBC_2.30`** |
| `ubuntu2204` | 11.x | **`GLIBC_2.34`** | **`GLIBC_2.34`** | **`GLIBC_2.34`** / **`GLIBCXX_3.4.26`** | **`GLIBC_2.34`** |
| `ubuntu2404` | 13.x | **`GLIBC_2.34`** | **`GLIBC_2.34`** | **`GLIBC_2.34`** / **`GLIBCXX_3.4.26`** | **`GLIBC_2.34`** |

两处值得单独指出：

**`manylinux_2_28` 用 gcc 14.2.1 编 C++17，产物只要求 `GLIBCXX_3.4.21`；`ubuntu2004` 用 gcc 9.4 编同一份源码，却要求 `GLIBCXX_3.4.26`。** 这不是笔误——manylinux 的 gcc-toolset 把新版 libstdc++ 里那部分符号静态链进产物，只让老符号走动态链接。「新编译器必然抬高 ABI 地板」是错的，取决于工具链怎么组织。

**跨过 glibc 2.34 之后，四条构建链一起被抬到 `GLIBC_2.34`，与语言无关。** 连只用 `printf` 与 `dlopen` 的纯 C 被试也不例外：glibc 2.34 把 `libpthread` / `libdl` / `librt` 合并进 `libc.so.6`，相关符号随之重新打上 2.34 的版本标记。这就是 `ubuntu2204` 与 `ubuntu2404` 的产物在 2.28 档目标上全线失败的机制。

图 `fig02_artifact_abi_by_base.png` 把这两点画在一起。

## 7. 运行矩阵：到底跑不跑得起来

把 41 个产物逐个丢进 20 个目标镜像执行，共 **820** 次（`n_matrix_cells` = 820），通过 **643** 次（`n_matrix_pass` = 643），通过率 **78.41%**（`matrix_pass_rate_pct` = 78.41）。热力图见 `fig03_run_matrix.png`，逐格原始 stdout / stderr 保存在 `raw/d3_runmatrix.json`。

### 7.1 失败全部是符号版本不足

177 次失败（`n_matrix_fail` = 177）的机制分布极其集中：`fail_glibc` **150** 次、`fail_libstdcxx` **27** 次，`fail_interp`、`fail_shared_lib`、`fail_other` **各 0 次**。分布图见 `fig05_failure_reasons.png`，比例见 [`derived/tables/t07_verdict_distribution.csv`](derived/tables/t07_verdict_distribution.csv)。

这个结果本身是有信息量的：在「自包含产物 + 国产目标系统」这个场景里，**动态链接器找不到解释器、共享库整体缺失这类问题一次都没有发生**，全部失败都收敛到符号版本这一个维度。这支持了本报告只围绕符号版本展开的设计。

### 7.2 基座越老，交付面越大

| 基座 | glibc | 成功构建的语言数 | 全 20 目标通过的语言数 | 矩阵格通过率 |
|---|---|---|---|---|
| `ml2014` | 2.17 | 4 | **4** | **100.0%** |
| `ml_2_28` | 2.28 | 4 | **4** | **100.0%** |
| **`rocky8`** | **2.28** | **7** | **7** | **100.0%** |
| `ubuntu1804` | 2.27 | 5 | **5** | **100.0%** |
| `ubuntu2004` | 2.31 | 7 | 2 | 67.9% |
| `ubuntu2204` | 2.35 | 7 | 0 | 52.9% |
| `ubuntu2404` | 2.39 | 7 | 0 | 52.9% |

完整数据见 [`derived/tables/t05_base_coverage.csv`](derived/tables/t05_base_coverage.csv) 与 `fig04_base_coverage.png`。全 20 目标通过的产物共 **22** 个（`n_fully_portable_artifacts` = 22），逐个列在 [`derived/tables/t04_artifact_coverage.csv`](derived/tables/t04_artifact_coverage.csv)。

**`rocky8` 是唯一做到「7 类构建链全部成功、且全部在 20 个目标上通过」的基座。** 它同时满足两个条件：glibc 2.28 的低地板，以及一个 `--enable-shared` 构建的系统 CPython（下一节说明为什么这一条是硬要求）。

「能构建」与「能落地」的差距值得单独看：`ubuntu2204` 与 `ubuntu2404` 七类全部构建成功，但没有任何一类能覆盖全部目标。**构建成功率不是交付面的代理指标。**

### 7.3 老系统才是约束方

从目标一侧看（[`derived/tables/t08_target_acceptance.csv`](derived/tables/t08_target_acceptance.csv)、`fig06_target_acceptance.png`），接受度呈严格单调：glibc **2.28** 档的 9 个目标各只接受 22/41 个产物（**53.7%**），而 **2.38** 与 **2.43** 档的目标全部接受 41/41（**100%**）。

这意味着兼容性矩阵的规模可以大幅压缩：**只要产物能在 2.28 档的任意一个目标上跑通，它在全部 20 个目标上都能跑通。** 在本次 820 格数据里，这条推论没有反例。

## 8. Python 链专章：静态扫描会骗你

Python 交付物的 ABI 地板问题比 C/C++/Rust 复杂，因为它有三个互不相干的来源。本节的结论是本报告里最容易被误用的部分，因此把方法与证据都摊开。

### 8.1 onefile 的静态符号扫描无效

D2 里三类 PyInstaller 产物无论在哪个基座上构建，扫描 onefile 得到的 `GLIBC_MAX` **恒为 `GLIBC_2.14`**。这个数字是错的——它只反映外层那个很小的 C bootloader，而真正决定能否运行的 `libpython3.x.so` 与各扩展模块都压缩在 payload 里，`grep .dynstr` 看不到。

D7 用 `--onedir` 重建同样的被试，扫描 dist 目录下**每一个 ELF** 取全局最大值，得到真实地板：

| 基座 | onefile 静态值 | `py` 真实地板 | `py_native` | `py_wheels` | 扫描的 ELF 数（`py_wheels`） |
|---|---|---|---|---|---|
| `ml_2_28` | `GLIBC_2.14` | **`GLIBC_2.28`** | 构建失败 | **`GLIBC_2.28`** | 94 |
| `rocky8` | `GLIBC_2.14` | **`GLIBC_2.28`** | **`GLIBC_2.28`** | **`GLIBC_2.28`** | 97 |
| `ubuntu1804` | `GLIBC_2.14` | **`GLIBC_2.25`** | **`GLIBC_2.25`** | 构建失败 | — |
| `ubuntu2004` | `GLIBC_2.14` | **`GLIBC_2.29`** | **`GLIBC_2.29`** | **`GLIBC_2.29`** | 74 |
| `ubuntu2204` | `GLIBC_2.14` | **`GLIBC_2.35`** | **`GLIBC_2.35`** | **`GLIBC_2.35`** | 75 |
| `ubuntu2404` | `GLIBC_2.14` | **`GLIBC_2.38`** | **`GLIBC_2.38`** | **`GLIBC_2.38`** | 69 |

静态值恒定，真实地板随基座走。运行矩阵印证了后者：`ubuntu2004` 的 Python 产物真实地板是 `GLIBC_2.29`，高于 2.28，于是它在全部 9 个 2.28 档目标上失败——D3 观察到的失败位置与这个数字完全对应。失败信息也直接点名了机制：

```
[PYI-7:ERROR] Failed to load Python shared library
  '/tmp/_MEI.../libpython3.8.so.1.0':
  /lib64/libm.so.6: version `GLIBC_2.29' not found
```

### 8.2 PyInstaller 要求共享库形式的 CPython

D6 逐基座逐解释器测定 `Py_ENABLE_SHARED`，并用一次最小 onefile 构建做独立验证（`raw/d6_pyinstaller_feasibility.json`）。结论分三种情形：

- **`manylinux2014`**：`/opt/python/*` 下 3 个解释器全部 `Py_ENABLE_SHARED=0`，全盘找不到 `libpython3*.so`，PyInstaller 无解。
- **`manylinux_2_28`**：`/opt/python/*` 同样全部静态，**但底座 AlmaLinux 8 另有一个 `python3`（3.12）是 `Py_ENABLE_SHARED=1`**，用它 PyInstaller 可以工作，真实地板 `GLIBC_2.28`。
- **其余基座**：系统 python 均为共享库构建，PyInstaller 可用。

因此「manylinux 不能做 PyInstaller 基座」这个说法**过强**。准确的表述是：**manylinux 自带的 `/opt/python/*` 不能，而 `manylinux_2_28` 底座里的系统 `python3` 可以。** 这个区别在实践中很重要，因为大多数教程都让你用 `/opt/python/cp3xx-cp3xx/bin/python`。

需要注意 `Py_ENABLE_SHARED` 才是判据，而不是「能否找到 `.so` 文件」：`ubuntu1804` 与 `ubuntu2004` 的系统 python 报 `Py_ENABLE_SHARED=1` 但按 `LIBDIR` 找不到 `.so`（Debian 系把它放在 `-dev` 包里），PyInstaller 在这两个基座上仍然工作正常。

### 8.3 第三方 wheel 的 manylinux 标签决定交付面

这是 Python 链最容易失控的一环：**产物的 ABI 地板既不由你的代码决定，也不完全由基座编译器决定，而由 pip 解析到的 wheel 的 manylinux 标签决定。** D7 记录了每个基座上 pip 实际选中的分发件名，`rocky8` 上是：

```
cryptography-50.0.1-cp311-abi3-manylinux_2_28_x86_64.whl
lxml-6.1.2-cp311-cp311-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl
numpy-2.4.6-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl
pydantic_core-2.48.0-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
pydantic-2.13.5-py3-none-any.whl
```

`cryptography` 只提供 `manylinux_2_28`，`numpy` 最低到 `manylinux_2_27`，`lxml` 最低 `manylinux_2_26`，而 Rust 编译的 `pydantic_core` 反而给到 `manylinux_2_17`。**整个依赖闭包的地板由其中最高的那个决定——本例是 `cryptography` 的 2.28。**

这解释了两件事：一是 `py_wheels` 在 `rocky8` 上的真实地板恰好是 `GLIBC_2.28`，与 `cryptography` 的标签一致；二是 `ubuntu1804`（glibc 2.27）的 `py_wheels` 构建失败——没有依赖提供足够低的标签，pip 退化为源码构建而该基座缺少相应的构建依赖。

工程含义：**你的 Python 交付面会在一次 `pip install` 之后静默收窄，而代码和基座都没有变。** 依赖升级前应当先看它还发不发你需要的那个 manylinux 标签。

### 8.4 包内自带扩展时，Python 项目就是 C/C++ 项目

`py_native` 被试同时包含 raw CPython C API、pybind11（C++17）与 Cython 三类扩展。它们在构建期由基座编译器就地编出，因此 ABI 需求继承基座——`ubuntu2204` 的 `py_native` 真实地板是 `GLIBC_2.35` / `GLIBCXX_3.4.30`，与该基座的 C++ 被试同档。

采集过程中这个被试一度**名不符实**：`pip install .` 默认在隔离环境里构建，venv 里的 pybind11 与 Cython 对 `setup.py` 不可见，两类扩展被 `try/except ImportError` 静默跳过，只有 raw C API 一类真的编出来，而构建仍返回成功。修法是 `--no-build-isolation`。详见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md) 第 6 条。

## 9. 判定规则：从危险到安全

把前面各节合起来，可以得到一条可执行的判定规则，并用 820 格数据检验它。规则分三级递进，逐级检验的完整结果见 [`derived/tables/t14_rule_progression.csv`](derived/tables/t14_rule_progression.csv)。

| 规则 | 内容 | 反例 | 漏报 | 误伤 |
|---|---|---|---|---|
| **A** | 产物 `GLIBC` 需求 ≤ 目标 glibc（扫描外层文件） | **96** | **96** | 0 |
| **B** | A 再加上 `GLIBCXX` 需求 ≤ 目标 `GLIBCXX` | **87** | **87** | 0 |
| **C** | B 再加上：自解压形态改用 payload 内全部 ELF 的最大需求 | **36** | **0** | 36 |

「漏报」指规则说能跑、实际跑不了——这类错误会让人把坏包发出去。「误伤」指规则说跑不了、实际能跑——只是白白缩小交付面。

**规则 A 与 B 的反例 100% 是漏报，规则 C 的反例 100% 是误伤。** 换言之，只查 glibc 或只查外层文件的做法不是「不够精确」，而是**方向性错误**：它系统性地高估交付面。规则 C 在 820 格上漏报为 0（`n_rule_c_false_pass` = 0，`n_rule_c_false_fail` = 36），是本报告唯一推荐用作 gate 的判据。

规则 C 的 36 个误伤集中在 `py_native` 与 `py_wheels`，原因是 PyInstaller 会把 `libstdc++.so.6` 等运行库一并打进 payload，payload 内某个 `.so` 的高 `GLIBCXX` 需求由 bundle 自带的运行库满足，不需要目标系统提供。因此对自解压 bundle，「payload 最大需求 ≤ 目标提供」是**充分不必要**条件。

## 10. 选型结论

### 10.1 构建基座

| 构建链 | 推荐基座 | 依据 |
|---|---|---|
| C / C++ / Rust | **`quay.io/pypa/manylinux_2_28_x86_64`** | glibc 2.28 地板 + gcc 14.2.1；C++17 产物只要求 `GLIBCXX_3.4.21`；矩阵格通过率 100% |
| C / C++ / Rust（需覆盖 CentOS 7 档） | `quay.io/pypa/manylinux2014_x86_64` | glibc 2.17，gcc 10.2.1；代价是工具链更老 |
| **Python（三种形态皆可）** | **`rockylinux:8`** | glibc 2.28 + 系统 `python3.11`（`Py_ENABLE_SHARED=1`）；**唯一 7 类构建链全部全目标通过的基座** |
| Python（若已在用 manylinux） | `manylinux_2_28` 的系统 `python3` | 注意不是 `/opt/python/*`，后者全部静态构建 |

**不推荐** `ubuntu:22.04` 及以上作为国产化交付的构建基座：跨过 glibc 2.34 之后，四条构建链一起失去 2.28 档的全部 9 个目标，矩阵格通过率从 100% 掉到 52.9%。`ubuntu:20.04` 居中（67.9%），代价是失去 2.28 档。

### 10.2 预检目标

由 §7.3 的单调性，兼容性矩阵可以压缩到 **1 个目标**：任取一个 glibc 2.28 档的镜像作为 gate 即可。若要保留厂商对应关系，推荐：

| 桌面目标 | 预检镜像 | 关系 |
|---|---|---|
| 银河麒麟桌面 V10 SP1（glibc 2.31） | `cr.kylinos.cn/kylin/kylin-server-minimal:v10sp1`（2.28） | 厂商官方，ABI 地板更低，**保守有效** |
| 银河麒麟桌面 V11（glibc 2.38） | `openkylin/openkylin:2.0`（2.38-1ok6.16） | **同上游血脉**（§4.1），近乎等价 |
| deepin 25 / 23（glibc 2.38） | `linuxdeepin/deepin:crimson`（2.38） | 官方镜像，同源同 suite |
| openEuler 桌面 spin（glibc 2.38） | `openeuler/openeuler:24.03-lts-sp4` | 官方镜像，与桌面 spin 同源 |
| 统信 UOS 桌面 V20 / V25 | 无官方桌面容器；ISO 抽 `live/filesystem.squashfs` | 在线源全 401（§5.2） |

**厂商 server 镜像可以作为对应桌面版的预检代理**，这是本报告开篇第一个问题的答案。理由不是「厂商保证」，而是可验证的两条：其一，同厂同版本的 server 镜像 ABI 地板不高于桌面版（麒麟 V10：server 2.28 vs 桌面 2.31；麒麟 V11：server 与桌面同为 2.38），因此是保守 gate；其二，对自包含产物，rpm 与 deb 的包格式差异不进入判定——820 格里没有一次失败与包格式有关。

### 10.3 一条可执行的检查

```bash
# 1) 在推荐基座里构建
docker run --rm -v "$PWD:/w" quay.io/pypa/manylinux_2_28_x86_64 \
  bash -c 'cd /w && g++ -O2 -std=c++17 -o app app.cpp'

# 2) 按规则 C 取产物真实地板（自解压形态需先 --onedir 展开再逐 ELF 扫描）
grep -ao 'GLIBC_2\.[0-9.]*[0-9]'  app | sort -V | tail -1
grep -ao 'GLIBCXX_3\.4\.[0-9]*'   app | sort -V | tail -1

# 3) 丢进 2.28 档 gate 实跑
docker run --rm -v "$PWD:/a" \
  --entrypoint /a/app cr.kylinos.cn/kylin/kylin-server-minimal:v10sp1
```

## 11. 局限

本节列出结论**不能**覆盖的范围，完整版见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md) 第三部分。

- **全部执行实验都在 x86_64 上完成。** 涉及 aarch64 / loongarch64 / sw64 / riscv64 的内容一律来自软件源元数据或镜像 manifest 的静态解析。LoongArch 还存在 old world / new world 两套不兼容 ABI，本实验无法执行 loong64 产物。跨架构外推被本仓库评审规则禁止（`REVIEW.md` L3）。
- **容器只隔离用户态。** 结论严格限定为：对自包含、不链接系统 GUI 工具链的可执行产物，容器内的符号版本检验与目标桌面等价。不覆盖链接系统 Qt/GTK 的 GUI 程序、桌面运行时行为（Wayland、输入法、D-Bus portal、字体）、内核相关行为（cgroup、seccomp、LSM、国产加固模块）与硬件加速。
- **网络位置影响可获得性结论。** 本机出口在境外，`registry.uniontech.com` 与 `uoscr.chinauos.com` 探测为不可达，这是网络位置所致，不能表述为厂商关闭了匿名访问。统信桌面源返回的 **401** 才是策略性拒绝，可据此下结论。
- **样本不均衡。** 20 个目标覆盖 4 个 glibc 档，2.28 档 9 个、2.38 档 9 个、2.34 与 2.43 各 1 个。因此只做逐格的确定性判定，不做档间统计推断。
- **时效。** registry tag 与软件源都在滚动更新。每个镜像记录了 RepoDigest，每个源记录了 `Release` 的 `Date`；复现时若 digest 不同，结论需重新验证。
- **规则 C 的误伤未逐条归因。** 36 个误伤中，「payload 自带 libstdc++ 因而不需要目标提供」是已验证的机制，但未逐格确认每一个误伤都由该机制导致。

## 12. 更正与过程记录

本仓库把采集过程中发现的错误留在文档里，而不是静默修掉。它们是可靠性的凭据。

**一处对外部既有认知的更正。** 此前流传的说法是 openKylin 3.0 的公开镜像站停留在 glibc 2.38、而 ISO 与官方容器出自 `archive.build.openkylin.top` 的 2.43，两档差一代。截至基准日**该说法已不成立**：两个档的 `libc6` 都是 `2.43-ok2`、`libstdc++6` 都是 `15.2.0-16ok8`（`openkylin30_archives_converged` 为真），`Release` 的 `Date` 显示公开档 2026-08-28 03:58:34 UTC、build 档同日 14:32:34 UTC。滚动发行的源随时会变，任何基于「某档落后」的结论都必须附采集日期。

**一处对本报告自身早期表述的更正。** 采集中期曾得出「manylinux 不能做 PyInstaller 基座」的结论，依据是 `manylinux2014` 的 10 个解释器全部 `Py_ENABLE_SHARED=0`。D7 在 `manylinux_2_28` 上找到底座自带的共享库 `python3`（3.12）并成功构建，说明原结论**过强**。已按 §8.2 修正为区分 `/opt/python/*` 与系统 `python3`。

**12 条采集期缺陷留档。** 全部记录在 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md)，共同特征是**静默产生错误数据而不报错**：`str.format` 吃掉 shell 花括号、非 UTF-8 响应导致整轮采集丢失、PREP 前置导致同基座不同语言拿到不同工具链、`curl -L` 后取第一个 `Content-Length` 把可下的 ISO 记成 162 字节、猜测的 URL 伪装成「资源不可获得」、pip 构建隔离让被试名不符实、CWD 遮蔽伪装成扩展编译失败、`-lstdc++fs` 缺失伪装成不支持 C++17、config 清单变更未同步重跑 D1、rootless docker 故障伪装成基座能力不足、`--only` 与 `--merge` 组合抹掉其余基座、只扫 `main` component 找不到 `libc6`。

其中两条被固化成了机器检查：`scripts/verify.py` 会复算每个产物的 SHA-256 并与采集记录比对，也会核对合并式重跑没有降低构建成功数。后者正是从「`--only` + `--merge` 抹掉 6 个基座」那次事故里提炼出来的。

## 附录 A：图目录

| 图 | 内容 |
|---|---|
| `fig01_target_glibc_tiers.png` | 20 个目标镜像的 glibc 分档与 2.34 断崖 |
| `fig02_artifact_abi_by_base.png` | 同一份源码在各基座上产物 ABI 需求的差异 |
| `fig03_run_matrix.png` | 820 格运行矩阵热力图 |
| `fig04_base_coverage.png` | 各基座的矩阵通过率与「能构建 vs 能落地」的差距 |
| `fig05_failure_reasons.png` | 失败机制分布 |
| `fig06_target_acceptance.png` | 各目标的产物接受度 |

## 附录 B：表目录

| 表 | 内容 |
|---|---|
| `t01_image_abi_facts.csv` | 27 个镜像的 ABI 事实与 RepoDigest |
| `t02_build_matrix.csv` | 49 次构建的结果与产物符号需求 |
| `t03_base_toolchains.csv` | 各基座的编译器与解释器版本 |
| `t04_artifact_coverage.csv` | 每个产物覆盖了哪些目标 |
| `t05_base_coverage.csv` | 各基座的语言数与通过率 |
| `t06_glibc_prediction_mismatches.csv` | 规则 A 的全部反例 |
| `t07_verdict_distribution.csv` | 失败机制的比例 |
| `t08_target_acceptance.csv` | 各目标的接受度 |
| `t09_registry_probes.csv` | 厂商 registry 探测结果 |
| `t10_repo_probes.csv` | 软件源探测结果 |
| `t11_iso_availability.csv` | 18 个 ISO 的可获得性 |
| `t12_desktop_baselines.csv` | 11 个桌面源的 ABI 基线 |
| `t13_config_vs_measured_glibc.csv` | config 声明与实测的交叉核对 |
| `t14_rule_progression.csv` | 三级规则的逐格预测与实际 |
