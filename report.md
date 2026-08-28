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
| **2.28** | 麒麟服务器 V10 SP1 / SP2 / SP3 / SP3-2403、UOS Server 20（两个来源、三个镜像）、openEuler 20.03、Anolis 8.8 |
| **2.34** | openEuler 22.03 |
| **2.38** | 麒麟服务器 V11 2503（minimal 与 micro）、openKylin 2.0 SP2、deepin 25 与 23、openEuler 24.03 与 25.09、Anolis 23.4、OpenCloudOS 9.6 |
| **2.43** | openKylin 3.0 |

完整事实（含 RepoDigest、libstdc++ soname、GLIBCXX / CXXABI 上限、包格式）见 [`derived/tables/t01_image_abi_facts.csv`](derived/tables/t01_image_abi_facts.csv)，分档图见图 `fig01_target_glibc_tiers.png`。

`2.28` 与 `2.38` 两档各占 9 个镜像，`2.34` 与 `2.43` 各只有 1 个。档内样本不均衡，因此本报告不做档间的统计推断，只做逐格的确定性判定。

### 3.1 第三方镜像的版本标签不足以确定 ABI

目标侧刻意纳入了两个来源的同版本 UOS Server 镜像：`cnxc/uos:server-20-1070a` 与 `macrosan/uos:v20-1070`，两者都自称 UOS Server 20 1070。实测它们的 libstdc++ 并不一致——前者是 `libstdc++.so.6.0.25`，后者是 `libstdc++.so.6.0.24`。

一个次版本号的差距对应 `GLIBCXX_3.4.25` 与 `GLIBCXX_3.4.24` 的可用性差异，足以让某些 C++ 产物在其中一个上跑通、另一个上失败。**结论：第三方转发镜像的 tag 不构成 ABI 承诺，必须逐镜像实测。** 如果只取其中一个来源，这个问题不会暴露——这也是把两者同时纳入的理由。

统信官方的 `registry.uniontech.com` 对 `/v2/` 匿名 ping 返回 **HTTP 401**（`curl` 退出码 0，拿到完整的 `UNAUTHORIZED` 响应体），属标准 registry 的匿名拒绝，与 `cr.kylinos.cn`、`cr.loongnix.cn` 同类；真正不可达的是 `uoscr.chinauos.com`（三条探测均 `http_code=000`、`curl_exit=28`，属本机网络位置所致）。因此 UOS 一侧只能用第三方镜像作可复现替身，其官方性在 `config/images.json` 里明确标注为 `official: false`。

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

**8** 次失败（`n_builds_failed` = 8）集中在两处，且两处的性质完全不同——把它们分开是本节的主要工作：`manylinux2014` 与 `manylinux_2_28` 上三类 PyInstaller 被试各失败一次（共 6 次，机制见 §8.2），以及 `ubuntu1804` 的 `cxx_fs` 与 `py_wheels` 各一次。

### 6.1 C++17 的 `std::filesystem`：链接配置，不是基座能力

首轮采集里 `rocky8`（gcc 8.5）与 `ubuntu1804`（gcc 7.5）的 `cxx_fs` 构建失败。原因不是这两个基座不支持 C++17，而是 **gcc 7 与 gcc 8 把 `std::filesystem` 放在独立的 `libstdc++fs.a` 里，必须显式 `-lstdc++fs`**。若不区分这两种情形，报告会把「缺一个链接参数」写成「基座不支持 C++17」。

因此 `cxx_fs` 改为两次尝试：先按现代 gcc 的写法直接编，失败再补 `-lstdc++fs`，实际走了哪条路径记录在 `link_variant` 字段。结果是 `rocky8` 走 `needs_lstdcxxfs` 并成功，`ubuntu1804` 即使补了链接参数仍然失败，但原因不是「实现不完整」——stderr 是 `fatal error: filesystem: No such file or directory`，gcc 7 里该头文件在 `<experimental/filesystem>`，是**头文件位置**问题。把它写成「不支持 C++17」与本小节反对的那类误写同源。

### 6.2 产物的 ABI 需求完全由基座决定

同一份源码，不同基座编出来的产物对运行环境的要求相差很大：

| 基座 | gcc | `c` | `cxx_cons` | `cxx_fs` | `rust` |
|---|---|---|---|---|---|
| `ml2014` | 10.2.1 | `GLIBC_2.2.5` | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.11` | `GLIBC_2.16` |
| `ml_2_28` | 14.2.1 | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBC_2.17` / `GLIBCXX_3.4.21` | `GLIBC_2.28` |
| `rocky8` | 8.5.0 | `GLIBC_2.2.5` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBC_2.14` / `GLIBCXX_3.4.21`（需 `-lstdc++fs`） | `GLIBC_2.28` |
| `ubuntu1804` | 7.5.0 | `GLIBC_2.4` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | 构建失败 | `GLIBC_2.18` |
| `ubuntu2004` | 9.4.0 | `GLIBC_2.4` | `GLIBC_2.14` / `GLIBCXX_3.4.21` | `GLIBC_2.14` / **`GLIBCXX_3.4.26`** | **`GLIBC_2.30`** |
| `ubuntu2204` | 11.4.0 | **`GLIBC_2.34`** | **`GLIBC_2.34`** / `GLIBCXX_3.4.21` | **`GLIBC_2.34`** / **`GLIBCXX_3.4.26`** | **`GLIBC_2.34`** |
| `ubuntu2404` | 13.3.0 | **`GLIBC_2.34`** | **`GLIBC_2.34`** / `GLIBCXX_3.4.21` | **`GLIBC_2.34`** / **`GLIBCXX_3.4.26`** | **`GLIBC_2.34`** |

两处值得单独指出：

**`manylinux_2_28` 用 gcc 14.2.1 编 C++17，产物只要求 `GLIBCXX_3.4.21`；`ubuntu2004` 用 gcc 9.4 编同一份源码，却要求 `GLIBCXX_3.4.26`。** 机制是 gcc-toolset 的 `libstdc++.so` 其实是一个 linker script，把 `libstdc++_nonshared.a` 插在系统 `libstdc++.so.6` 之前，于是新版符号被静态链进产物，只有老符号走动态链接。

这条对照要注意三点，否则容易被过度解读：

1. **它是双因子的。** gcc 版本与工具链组织方式同时变了，本实验没有做单变量拆分。
2. **该机制并非 manylinux 独有。** 任何 gcc 加 `-static-libstdc++ -static-libgcc` 都能达到同样效果（本实验未测，列为待补对照，见 §11）。
3. **`rocky8` 那一格是另一条路径。** 它的 `link_variant` 是 `needs_lstdcxxfs`，走的是 gcc 8 的 `libstdc++fs.a`，与 nonshared 归档无关。表格把两者并列，但它们不是同一种「静态化」。

因此「新编译器必然抬高 ABI 地板」这个说法是错的——但推荐 `manylinux_2_28` 的**首要理由是它 glibc 2.28 的地板**（对比 `ubuntu2404` 的 2.39），GLIBCXX 上的优势是附带的、且可用一个编译参数在别处复现。另需注意 nonshared 静态化会把同一份 type_info 与异常表复制进每个 DSO，跨 DSO 抛异常或 `dynamic_cast` 有已知风险。

**跨过 glibc 2.34 之后，C / C++ / Rust 三条原生链的产物一起被抬到 `GLIBC_2.34`，与用了哪些 API 无关**（Python 链不适用，见本节末）。

机制不是常被引用的那个「libpthread/libdl/librt 合并」，而是 **`__libc_start_main` 的重版本化**：glibc 2.34 起该函数的 init 参数恒为 NULL（`__libc_csu_init` / `__libc_csu_fini` 被移除，初始化折进 libc 内部），符号因此升为 `__libc_start_main@@GLIBC_2.34`，`@GLIBC_2.2.5` 退为 compat。它由 `Scrt1.o` 引用，**任何**在 glibc ≥ 2.34 上链接的可执行文件都会带上。

判别证据是 `cxx_cons`——它只用 `std::vector` / `std::sort` / `printf`，不碰 pthread、dl、rt 中的任何一个，其唯一的 2.34 符号仍是 `__libc_start_main@GLIBC_2.34`；而 `c` 被试因为用了 `dlopen`，才额外带上 `dlopen@GLIBC_2.34`。合并确实发生了（Rust 被试可见 `pthread_key_create@GLIBC_2.34`，且 `NEEDED` 从旧基座的 `libpthread.so.0` 变为纯 `libc.so.6`），但它只影响真正用到那些 API 的产物，**不是这条规律的主因**。

这就是 `ubuntu2204` 与 `ubuntu2404` 的原生产物在 2.28 档目标上全线失败的机制。Python 产物走的是另一条路径：它们的外层 bootloader 恒为 `GLIBC_2.14`，失败源于 payload 内的发行版库（见 §8.1），与 `__libc_start_main` 无关。

图 `fig02_artifact_abi_by_base.png` 把这两点画在一起。

## 7. 运行矩阵：到底跑不跑得起来

把 41 个产物逐个丢进 20 个目标镜像执行，共 **820** 次（`n_matrix_cells` = 820），通过 **643** 次（`n_matrix_pass` = 643），通过率 **78.41%**（`matrix_pass_rate_pct` = 78.41）。热力图见 `fig03_run_matrix.png`，逐格原始 stdout / stderr 保存在 `raw/d3_runmatrix.json`。

### 7.1 失败全部是符号版本不足

177 次失败（`n_matrix_fail` = 177）的机制分布极其集中：`fail_glibc` **150** 次、`fail_libstdcxx` **27** 次，`fail_interp`、`fail_shared_lib`、`fail_other` **各 0 次**。分布图见 `fig05_failure_reasons.png`，比例见 [`derived/tables/t07_verdict_distribution.csv`](derived/tables/t07_verdict_distribution.csv)。

需要克制地解读这个结果。`fail_interp` 与 `fail_shared_lib` 为 0 **在很大程度上是被试设计的必然结果**，而不是一项发现：全部被试同架构、同 glibc 家族，依赖集合限于 libc / libm / libstdc++ / libgcc_s / libz / libdl，本来就不可能出现解释器缺失或整库缺失。用这个 0 去论证「符号版本是唯一维度」是循环论证。

它能支持的较弱结论是：**在本报告界定的那类交付物上，符号版本足以解释全部失败**，因此把预检简化为符号版本比较是可行的。跨架构、musl 目标、依赖系统 Qt/GTK 的产物都不在此列。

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

从目标一侧看（[`derived/tables/t08_target_acceptance.csv`](derived/tables/t08_target_acceptance.csv)、`fig06_target_acceptance.png`），接受度随 glibc 单调不减：glibc **2.28** 档的 9 个目标各只接受 22/41 个产物（**53.7%**），**2.34** 档的 `openeuler_2203` 接受 35/41（**85.4%**），**2.38** 与 **2.43** 档的目标全部接受 41/41（**100%**）。注意 2.38 与 2.43 两档并列 100%，因此是弱单调而非严格单调。

这意味着兼容性矩阵的规模可以压缩。但**压缩的判据不是「glibc 最低」，而是「在全部版本命名空间上同时取下界」**——这一点必须说清楚，否则会与 §3.1 自相矛盾。

2.28 档内部的 GLIBCXX 并不齐平：麒麟 V10 四个镜像、`macrosan/uos:v20-1070`、`openeuler:20.03` 提供到 `GLIBCXX_3.4.24`，而 `cnxc/uos` 两个与 `anolis_88` 提供到 `3.4.25`。§3.1 已经指出这个差距「足以让某些 C++ 产物在其中一个上跑通、另一个上失败」。因此**「任取一个 2.28 档镜像作 gate」是不安全的**：一个恰好需要 `GLIBCXX_3.4.25` 的 C++ 产物会在 `anolis_88` 上通过、在麒麟 V10 上失败。本数据集没有暴露这一点，只是因为 C++ 被试的需求落在 3.4.21 与 3.4.26 两端，没有落在 3.4.24 与 3.4.25 之间。

正确的 gate 是逐点下界 **`glibc 2.28 + GLIBCXX_3.4.24 + CXXABI_1.3.11`**，符合的有 6 个镜像（麒麟 V10 的四个、`macrosan/uos:v20-1070`、`openeuler:20.03-lts-sp4`）。在这个前提下，「在 gate 上跑通 ⇒ 在全部 20 个目标上跑通」在本次 41 个产物上没有反例。

需要注意这条蕴含是在 **41 个产物**上检验的，不是 820 个独立观测——41 个产物只来自 7 个基座 × 7 种被试，独立的 ABI 剖面约 7 个。另外单调性有三个已知失效条件：目标集合在某个版本命名空间上不全序（本数据集已经出现）；新系统**移除**旧能力（`libcrypt.so.1` 消失、OpenSSL 1.1→3、Python 主版本切换，这类「新反而不兼容」在国产桌面上真实存在，而单调性假设「提供只增不减」）；以及基线 ISA 抬升（`-march=x86-64-v2/v3`），后者的失败表现是 SIGILL 而非符号错误，本实验的 `classify()` 会把它归入 `fail_other`。

## 8. Python 链专章：静态扫描会骗你

Python 交付物的 ABI 地板问题比 C/C++/Rust 复杂，因为它有三个互不相干的来源。本节的结论是本报告里最容易被误用的部分，因此把方法与证据都摊开。

### 8.1 onefile 的静态符号扫描无效

D2 里三类 PyInstaller 产物无论在哪个基座上构建，扫描 onefile 得到的 `GLIBC_MAX` **恒为 `GLIBC_2.14`**。这个数字是错的，而且它恒定的原因值得说清楚：**PyInstaller 的 bootloader 并不在各基座上现编，而是从 wheel 里原样解包出来的预编译二进制。** pip 解析到的是 `pyinstaller-6.22.2-py3-none-manylinux2014_x86_64.whl`，其中 `PyInstaller/bootloader/Linux-64bit-intel/run` 的符号集合恰好是 `GLIBC_2.2.5 / 2.3 / 2.3.4 / 2.4 / 2.7 / 2.14`——`GLIBC_2.14` 是 manylinux2014 的地板，不是 onefile 形态的内在属性。若用 `pip install --no-binary pyinstaller` 重编 bootloader，这个值会跟着基座走（本实验未测，列为待补对照）。

真正决定能否运行的 `libpython3.x.so` 与各扩展模块都压缩在 payload 里，对外层做 `grep .dynstr` 看不到它们。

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

- **`manylinux2014`**：枚举到的 **10** 个解释器全部 `Py_ENABLE_SHARED=0`，全盘找不到 `libpython3*.so`，PyInstaller 无解。
- **`manylinux_2_28`**：`/opt/python/*` 同样全部静态，**但底座 AlmaLinux 8 另有一个 `python3`（3.12）是 `Py_ENABLE_SHARED=1`**，用它 PyInstaller 可以工作，真实地板 `GLIBC_2.28`。
- **其余基座**：系统 python 均为共享库构建，PyInstaller 可用。

因此「manylinux 不能做 PyInstaller 基座」这个说法**过强**。准确的表述是：**manylinux 自带的 `/opt/python/*` 不能，而 `manylinux_2_28` 底座里的系统 `python3` 可以。** 这个区别在实践中很重要，因为大多数教程都让你用 `/opt/python/cp3xx-cp3xx/bin/python`。

需要注意 `Py_ENABLE_SHARED` 才是判据，而不是「能否找到 `.so` 文件」：`ubuntu1804` 与 `ubuntu2004` 的系统 python 报 `Py_ENABLE_SHARED=1` 但按 `LIBDIR` 找不到 `.so`（Debian 系把它放在 `-dev` 包里），PyInstaller 在这两个基座上仍然工作正常。

### 8.3 第三方 wheel 的 manylinux 标签决定交付面

这一节讲的是一个**机制假设**，而不是本实验观测到的效应——先把这一点说清楚。

**本实验从未观测到「第三方依赖抬高交付面地板」。** D7 的数据显示，`py`（零第三方依赖）与 `py_wheels`（四个第三方 binary wheel）的真实地板在每一个可比基座上都是同一个数。原因是结构性的：pip 总是挑当前解释器与 glibc **能装的最高标签**，被选中的 wheel 标签因此必然不高于基座 glibc，永远不会成为约束。要让这个效应显现，需要一个 wheel 标签**高于**基座 glibc 的构型（例如在 glibc 2.17 的基座上强装只发 `manylinux_2_28` 的包），而这个构型不在被试内。

在此前提下，机制本身仍然值得交代：**产物的 ABI 地板既不由你的代码决定，也不完全由基座编译器决定，而由 pip 解析到的 wheel 的 manylinux 标签共同决定。** D7 记录了每个基座上 pip 实际选中的分发件名，`rocky8` 上是：

```
cryptography-50.0.1-cp311-abi3-manylinux_2_28_x86_64.whl
lxml-6.1.2-cp311-cp311-manylinux_2_26_x86_64.manylinux_2_28_x86_64.whl
numpy-2.4.6-cp311-cp311-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl
pydantic_core-2.48.0-cp311-cp311-manylinux_2_17_x86_64.manylinux2014_x86_64.whl
pydantic-2.13.5-py3-none-any.whl
```

在这个基座上 pip 为 `cryptography` 选中的是 `manylinux_2_28` 版本，`numpy` 是 `manylinux_2_27`，`lxml` 是 `manylinux_2_26`，而 Rust 编译的 `pydantic_core` 给到 `manylinux_2_17`。**依赖闭包的地板由其中最高的那个决定——本例是 `cryptography` 的 2.28。**

必须强调这是**单基座的标签快照，不是对这些包的全称判断**：同一份 D7 数据里，`ubuntu2204` 与 `ubuntu2404` 上 pip 为 `cryptography` 选中的是 `manylinux_2_34` 版本。pip 的选择随基座变化，因此「某包只发某标签」这种说法在本实验里没有依据。

还要注意本例的两个解释在这一格上**不可分辨**：`rocky8` 基座本身就是 glibc 2.28，同基座的纯标准库 `py` 地板也是 2.28。「地板由 cryptography 的标签决定」与「地板由基座决定」给出同一个数字，本实验没有能区分二者的设计。

这解释了两件事：一是 `py_wheels` 在 `rocky8` 上的真实地板恰好是 `GLIBC_2.28`，与 `cryptography` 的标签一致；至于 `ubuntu1804` 的 `py_wheels` 构建失败，**它不是 ABI 或标签问题**：D7 记录显示四个依赖全部解析到了 binary wheel（`cryptography-40.0.2` / `lxml-5.4.0` / `pydantic-1.9.2` 均为 `manylinux_2_17`，`numpy-1.19.5` 为 `manylinux2010`），没有任何 sdist。真实原因是被试配方缺陷——Python 3.6 上 pip 只能装到 pydantic **1.9.2**，而 pydantic 1.x 根本没有 `pydantic_core` 子包，配方里却硬编码了 `--collect-all pydantic_core`，于是 PyInstaller 4.10 的 hook 报 `ImportError`。这与 `audit/` 里第 6、7、10 条属于同一类失效（配方/工具链故障与基座能力在结果表里同形），已补记为第 12 条。

工程含义：**你的 Python 交付面会在一次 `pip install` 之后静默收窄，而代码和基座都没有变。** 依赖升级前应当先看它还发不发你需要的那个 manylinux 标签。

### 8.4 包内自带扩展时，Python 项目就是 C/C++ 项目

`py_native` 被试同时包含 raw CPython C API、pybind11（C++17）与 Cython 三类扩展。它们在构建期由基座编译器就地编出，因此 ABI 需求继承基座——`ubuntu2204` 的 `py_native` 真实地板是 `GLIBC_2.35` / `GLIBCXX_3.4.29`（`t15_py_real_floor.csv`）。注意 `3.4.29` 与该基座 C++ 被试的需求（`cxx_cons` 3.4.21、`cxx_fs` 3.4.26）都不相同——它来自 pybind11 扩展所链接的 libstdc++ 符号，而 `3.4.30` 是该基座**提供**的上限，不是任何东西的需求。

采集过程中这个被试一度**名不符实**：`pip install .` 默认在隔离环境里构建，venv 里的 pybind11 与 Cython 对 `setup.py` 不可见，两类扩展被 `try/except ImportError` 静默跳过，只有 raw C API 一类真的编出来，而构建仍返回成功。修法是 `--no-build-isolation`。详见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md) 第 6 条。

## 9. 判定规则：从危险到安全

把前面各节合起来，可以得到一条可执行的判定规则，并用 820 格数据检验它。规则分三级递进，逐级检验的完整结果见 [`derived/tables/t14_rule_progression.csv`](derived/tables/t14_rule_progression.csv)。

| 规则 | 内容 | 反例 | 漏报 | 误伤 |
|---|---|---|---|---|
| **A** | 产物 `GLIBC` 需求 ≤ 目标 glibc（扫描外层文件） | **96** | **96** | 0 |
| **B** | A 再加上 `GLIBCXX` 需求 ≤ 目标 `GLIBCXX` | **87** | **87** | 0 |
| **C** | B 再加上：自解压形态改用 payload 内全部 ELF 的需求上界 | **0** | **0** | **0** |

「漏报」指规则说能跑、实际跑不了——这类错误会让人把坏包发出去。「误伤」指规则说跑不了、实际能跑——只是白白缩小交付面。

**规则 A 与 B 的反例 100% 是漏报。** 换言之，只查 glibc、或只扫外层文件的做法不是「不够精确」，而是**方向性错误**：它系统性地高估交付面，会让人把跑不起来的包发出去。

**规则 C 在 820 格上完全正确**：`n_rule_c_mismatches` = 0，`n_rule_c_false_pass` = 0，`n_rule_c_false_fail` = 0。

这个「0」来之不易，值得说明它是怎么来的。首版规则 C 有 36 个误伤，当时的解释是「PyInstaller 把 `libstdc++.so.6` 打进 payload，因此 payload 内的高 `GLIBCXX` 需求由 bundle 自带的运行库满足」。**这个解释是错的**——真正的原因是 D7 的扫描口径缺陷：它用 `grep` 扫整个文件，不区分 `.gnu.version_r`（需求）与 `.gnu.version_d`（定义），于是把 payload 里自带的 `libstdc++.so.6` **自己定义的**版本当成了需求。逐文件溯源发现，全部 36 个伪高值的唯一贡献者都是这个自带的 libstdc++，数据里根本不存在需要那些版本的 `.so`。

改为只解析 `.gnu.version_r` 并重跑 D7 后，误伤归零。这条修正的完整记录见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md) 第 13 条——它是全部 15 条采集缺陷里唯一一个「度量工具本身错了」的，也是最难自查的一类，因为它产生的数字看起来完全合理。

需要强调规则 C 的适用范围比这个「0」看起来窄，具体见 §11：它的分支判据实质是「是不是 Python」而非「是否携带额外 ELF」，因此对带插件 `.so` 的 C++ 产物仍是漏报的；它也没查 `CXXABI` 与 `NEEDED` soname 的存在性。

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

由 §7.3，兼容性矩阵可以压缩到 **1 个 gate**——但该 gate 必须是**全部版本命名空间上的逐点下界** `glibc 2.28 + GLIBCXX_3.4.24 + CXXABI_1.3.11`，符合的有 6 个镜像（麒麟 V10 的四个、`macrosan/uos:v20-1070`、`openeuler:20.03-lts-sp4`）。**不能任取一个 2.28 档镜像**，理由见 §7.3。若要保留厂商对应关系，推荐：

| 桌面目标 | 预检镜像 | 关系 |
|---|---|---|
| 银河麒麟桌面 V10 SP1（glibc 2.31） | `cr.kylinos.cn/kylin/kylin-server-minimal:v10sp1`（2.28） | 厂商官方，ABI 地板更低，**保守有效** |
| 银河麒麟桌面 V11（glibc 2.38） | `openkylin/openkylin:2.0`（容器实测 2.38-1ok6.16） | **同上游血脉**（§4.1）。注意两处口径不同：§4.1 的 `2.38-1ok6.9` 来自 openKylin **软件源**的包版本，此处 `1ok6.16` 来自**容器实测**的 `ldd` 字符串——容器已滚动到更新的修订号，同属 `1ok6` 系列 |
| deepin 25 / 23（glibc 2.38） | `linuxdeepin/deepin:crimson`（2.38） | 官方镜像，同源同 suite |
| openEuler 桌面 spin（glibc 2.38） | `openeuler/openeuler:24.03-lts-sp4` | 官方镜像，与桌面 spin 同源 |
| 统信 UOS 桌面 V20 / V25 | 无官方桌面容器；ISO 抽 `live/filesystem.squashfs` | 在线源全 401（§5.2） |

**厂商 server 镜像可以作为对应桌面版的预检代理**，这是本报告开篇第一个问题的答案。但这个答案的证据强度有限，必须如实交代：

- **支持它的直接证据只有 2 个数据点，且都来自麒麟。** 麒麟 V10：server glibc 2.28 / GLIBCXX_3.4.24 vs 桌面 glibc 2.31 / libstdc++6 10.3.0；麒麟 V11：server glibc 2.38 / GLIBCXX_3.4.30 vs 桌面 glibc 2.38 / libstdc++6 13.2.0。两轴上 server 都不高于桌面，因此是保守 gate。**但 n=2，且统信、deepin、openEuler 三家没有做同样的两轴比较**，不能外推。
- **「820 格里没有一次失败与包格式有关」不构成证据。** 被试全部以 `--entrypoint` 直接执行自包含二进制，包格式在设计上就不可能进入判定，这个命题在本实验里不可证伪。正确的表述是：**本实验不覆盖包格式相关的失效模式**（依赖名、maintainer script、systemd unit、签名与仓库元数据、SELinux 上下文）。
- 桌面侧的 libstdc++ 版本来自软件源元数据（`libstdc++6` 的包版本），server 侧来自容器实测的 `.so` 符号上限，两者口径不同，比较是近似的。

### 10.3 一条可执行的检查

```bash
# 1) 在推荐基座里构建
docker run --rm -v "$PWD:/w" quay.io/pypa/manylinux_2_28_x86_64 \
  bash -c 'cd /w && g++ -O2 -std=c++17 -o app app.cpp'

# 2) 取产物的符号**需求**。必须只读 .gnu.version_r，不能对整个文件 grep——
#    共享库会在 .gnu.version_d 里定义自己提供的版本，全文件 grep 会把「提供」
#    误计为「需求」，凭空造出高地板（本报告首版就栽在这里，见 audit 第 13 条）。
readelf -W -V app | awk '/Version needs section/,/^$/' \
  | grep -oE 'GLIBC_2\.[0-9.]*[0-9]|GLIBCXX_3\.4\.[0-9]+|CXXABI_1\.3\.[0-9]+' \
  | sort -V | tail -3

# 2b) 自解压形态（PyInstaller onefile）不能只看外层：外层只是预编译 bootloader。
#     用 --onedir 重建，对 dist 下每一个 ELF 重复上面的检查，取全局上界。

# 3) 丢进 2.28 档 gate 实跑
docker run --rm -v "$PWD:/a" \
  --entrypoint /a/app cr.kylinos.cn/kylin/kylin-server-minimal:v10sp1
```

## 11. 局限

本节列出结论**不能**覆盖的范围。`audit/experiment_design_notes.md` 第三部分是本节的子集（只含网络位置、架构、容器与桌面差距、样本与时效四项），被试覆盖面盲区只在本节列出。

- **全部执行实验都在 x86_64 上完成。** 涉及 aarch64 / loongarch64 / sw64 / riscv64 的内容一律来自软件源元数据或镜像 manifest 的静态解析。LoongArch 还存在 old world / new world 两套不兼容 ABI，本实验无法执行 loong64 产物。跨架构外推被本仓库评审规则禁止（`REVIEW.md` L3）。
- **容器只隔离用户态。** 结论严格限定为：对自包含、不链接系统 GUI 工具链的可执行产物，容器内的符号版本检验与目标桌面等价。不覆盖链接系统 Qt/GTK 的 GUI 程序、桌面运行时行为（Wayland、输入法、D-Bus portal、字体）、内核相关行为（cgroup、seccomp、LSM、国产加固模块）与硬件加速。
- **「不可达」与「被拒绝」必须分开。** 本机出口在境外。真正因网络位置不可达的只有 `uoscr.chinauos.com`（`http_code=000`、`curl_exit=28`）。`registry.uniontech.com` 的 `/v2/` 返回 **401**、统信桌面软件源返回 **401**、麒麟信安镜像站返回 **403**——这三者都是策略性拒绝，可据此下结论，不能记为「我们网络不行」。
- **样本不均衡。** 20 个目标覆盖 4 个 glibc 档，2.28 档 9 个、2.38 档 9 个、2.34 与 2.43 各 1 个。因此只做逐格的确定性判定，不做档间统计推断。
- **时效。** registry tag 与软件源都在滚动更新。每个镜像记录了 RepoDigest，每个源记录了 `Release` 的 `Date`；复现时若 digest 不同，结论需重新验证。
- **被试覆盖面有明确盲区，以下常见形态本实验一个都没测。** 这一条是评审指出后补上的，此前 §11 完全没有承认：
  - `-static-libstdc++` / `-static-libgcc`——最常见的 ABI 地板压制手段，且正是 §6.2 归因给 manylinux 的那个机制的通用版。不测它，§6.2 的对照就是混杂的。
  - 完全静态链接与 musl 目标。「不折腾 ABI，直接静态」在现实中相当主流，本报告的整个符号版本不等式框架对这类产物不适用。
  - **Go**。纯 Go（无 cgo）产物静态链接、无 `PT_INTERP`，对全部 20 个目标天然通过；带 cgo 又回到 glibc 规则。国产化交付里 Go 占比不低，零覆盖。
  - Rust 的 `crt-static` 与 `x86_64-unknown-linux-musl` 目标（只测了默认 gnu 动态目标）。
  - 符号版本降级技巧：`.symver` 强制绑定 `memcpy@GLIBC_2.2.5`、`glibc_version_header`、`-Wl,--wrap`。这些恰恰是团队撞上 2.34 断崖后的第一反应，而本报告给出的唯一解是「换基座」。
  - **携带插件 `.so` 或运行期 `dlopen` 自带库的 C++ 产物**。这是规则 C 的结构性漏报通道，见下条。
  - LTO、`_FORTIFY_SOURCE=3`（后者会引入 `__*_chk` 系列符号）。
- **规则 C 的分支维度分错了，其「漏报 0」的适用范围比看起来窄。** 现行实现的判据实质是「D7 表里查不查得到」，等价于「是不是 Python」。但正确的判据应当是「产物是否携带或在运行期加载额外的 ELF」。一个同目录带插件 `.so` 的 C++ 产物会走外层静态扫描分支，完全看不见那些 `.so`——这正是 PyInstaller payload 问题的 C++ 版本，而规则 C 对它是漏报的。本实验没有这类被试，所以「漏报 0」只在「不携带额外 ELF 的原生产物 + PyInstaller 产物」这个范围内成立。
- **规则 C 只查 GLIBC 与 GLIBCXX，没查 CXXABI，也没查 `NEEDED` soname 是否存在。** `CXXABI_1.3.x` 与 `GLIBCXX_3.4.x` 是两个独立的版本命名空间，本轮恰好没有绑定（全部目标 ≥ `CXXABI_1.3.11`）纯属被试保守。另外每个 onefile 产物都 `NEEDED libpthread.so.0 / libdl.so.2`，在 glibc ≥ 2.34 的系统上这两个只是空 stub，一旦某发行版停止提供 stub，规则 C 会判 pass 而实际 exec 失败——这是一个已知的结构性漏报通道。
- **D3 跑的是 onefile 产物，规则 C 用的却是 D7 用 `--onedir` 重新构建出来的地板。** 两次独立构建、两次独立 pip 解析。已核对 5 个有 D3 格子的基座在 D2 与 D7 上的解释器版本与 PyInstaller 版本一致（例如 `rocky8` 均为 3.11.13 + 6.22.2），因此替代是受控的，但它仍是一个替代假设而非同一产物的测量。
- **`--onedir` 的扫描集合大于运行时实际加载的集合。** dist 目录里有 `numpy/core/_umath_tests.so` 这类运行时根本不会 import 的测试模块，它们也进了扫描。本轮的 GLIBC 最大值恰好都由必然加载的库贡献，所以没有由此产生的误伤——但这是运气，不是设计保障。
- **规则 C 的「零反例」是在本被试集合上取得的，不是普遍性质。** 41 个产物、7 个基座、约 7 个独立 ABI 剖面。上面列出的盲区（静态链接、musl、Go、插件 `.so`、`CXXABI`、`NEEDED` stub）任何一条被触及，都可能产生反例。

## 12. 更正与过程记录

本仓库把采集过程中发现的错误留在文档里，而不是静默修掉。它们是可靠性的凭据。

**一处对外部既有认知的更正。** 此前流传的说法是 openKylin 3.0 的公开镜像站停留在 glibc 2.38、而 ISO 与官方容器出自 `archive.build.openkylin.top` 的 2.43，两档差一代。截至基准日**该说法已不成立**：两个档的 `libc6` 都是 `2.43-ok2`、`libstdc++6` 都是 `15.2.0-16ok8`（`openkylin30_archives_converged` 为真），`Release` 的 `Date` 显示公开档 2026-08-28 03:58:34 UTC、build 档同日 14:32:34 UTC。滚动发行的源随时会变，任何基于「某档落后」的结论都必须附采集日期。

**一处对本报告自身早期表述的更正。** 采集中期曾得出「manylinux 不能做 PyInstaller 基座」的结论，依据是 `manylinux2014` 的 10 个解释器全部 `Py_ENABLE_SHARED=0`。D6 的逐解释器枚举在 `manylinux_2_28` 上找到底座自带的共享库 `python3`（3.12），smoke 构建成功（`raw/d6_pyinstaller_feasibility.json` 的 `smoke.pyinstaller_usable`），说明原结论**过强**。已按 §8.2 修正为区分 `/opt/python/*` 与系统 `python3`。

**15 条采集期缺陷留档。** 全部记录在 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md)，共同特征是**静默产生错误数据而不报错**：`str.format` 吃掉 shell 花括号、非 UTF-8 响应导致整轮采集丢失、PREP 前置导致同基座不同语言拿到不同工具链、`curl -L` 后取第一个 `Content-Length` 把可下的 ISO 记成 162 字节、猜测的 URL 伪装成「资源不可获得」、pip 构建隔离让被试名不符实、CWD 遮蔽伪装成扩展编译失败、`-lstdc++fs` 缺失伪装成不支持 C++17、config 清单变更未同步重跑 D1、rootless docker 故障伪装成基座能力不足、`--only` 与 `--merge` 组合抹掉其余基座、只扫 `main` component 找不到 `libc6`、**配方硬编码 `pydantic_core` 被写成 ABI 结论**、**度量工具把符号「定义」当成「需求」凭空造出 36 个误伤**、**无延迟重试等于没重试**。

其中三条被固化成了机器检查：`scripts/verify.py` 会复算每个产物的 SHA-256 并与采集记录比对，也会核对合并式重跑没有降低构建成功数。后者正是从「`--only` + `--merge` 抹掉 6 个基座」那次事故里提炼出来的；第三条是采集脚本回退到非 prep 镜像时打印显式警告，避免基础设施故障静默伪装成基座能力不足。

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
| `t15_py_real_floor.csv` | 三类 PyInstaller 被试的真实 ABI 地板与 pip 选中的分发件 |
| `t16_pyinstaller_feasibility.csv` | 逐基座的解释器数、`Py_ENABLE_SHARED` 与 smoke 结果 |
