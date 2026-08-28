# 国产桌面操作系统的 ABI 分档与构建链路选型

> 基准日 **2026-08-28** ｜ 实测镜像 **27** 个 ｜ 构建 **49** 次 ｜ 运行矩阵 **820** 格 ｜ 图 **6** 张 ｜ 可复算表 **14** 张 ｜ 机器核对断言 **146 条**（`python3 scripts/verify.py`）｜ 一手数据集 **6** 组 ｜ 采集期缺陷留档 **15** 条

一份编译好的产物，能不能在客户那台银河麒麟或统信 UOS 上跑起来？本仓库用可复现的容器实验回答这个问题：测定当前仍在维护的国产桌面系统各大版本的 ABI 分档，检验厂商官方 server 容器镜像能否作为对应桌面版的预检代理，并在 **C、C++、Rust、Python** 四条构建链上给出经 820 次实际执行验证过的基座选型。

**完整报告：[`report.md`](report.md)**

---

## 主要结论

| # | 结论 | 证据 |
|---|---|---|
| 1 | **`rockylinux:8` 是唯一做到「7 类构建链全部成功、且全部在 20 个目标上通过」的基座。** 它同时满足 glibc 2.28 的低地板与一个 `--enable-shared` 的系统 CPython | [§7.2](report.md#72-基座越老交付面越大)、`fig04_base_coverage.png` |
| 2 | **跨过 glibc 2.34，四条构建链一起失去 2.28 档的全部 9 个目标，与语言无关。** 连只用 `printf` 与 `dlopen` 的纯 C 被试也不例外——2.34 把 `libpthread`/`libdl`/`librt` 并入了 `libc.so.6` | [§6.2](report.md#62-产物的-abi-需求完全由基座决定)、`fig02_artifact_abi_by_base.png` |
| 3 | **「新编译器必然抬高 ABI 地板」是错的。** `manylinux_2_28` 用 gcc 14.2.1 编 C++17，产物只要求 `GLIBCXX_3.4.21`；`ubuntu2004` 用 gcc 9.4 编同一份源码却要求 `GLIBCXX_3.4.26` | [§6.2](report.md#62-产物的-abi-需求完全由基座决定) |
| 4 | **PyInstaller onefile 的静态符号扫描无效。** 扫描外层恒得 `GLIBC_2.14`，而 `--onedir` 展开后逐 ELF 扫描出的真实地板随基座从 `2.25` 到 `2.38`。运行矩阵印证后者 | [§8.1](report.md#81-onefile-的静态符号扫描无效) |
| 5 | **判定规则只查 glibc 或只扫外层文件不是「不够精确」，而是方向性错误。** 规则 A 的 96 个反例、规则 B 的 87 个反例**全部是漏报**（会让人发出跑不起来的包）；补上 payload 的真实需求后，规则 C 在 820 格上**反例为 0** | [§9](report.md#9-判定规则从危险到安全)、`t14_rule_progression.csv` |
| 6 | **银河麒麟桌面 V11 就是 openKylin 2.0 的商业版。** 桌面源里 `libc6` 为 `2.38-1ok6.9k0.5`，openKylin 2.0 为 `2.38-1ok6.9`——上游构建号相同，只多一个厂商分支号 | [§4.1](report.md#41-银河麒麟桌面-v11-就是-openkylin-20-的商业版) |
| 7 | **厂商 server 镜像可以作为对应桌面版的预检代理**，理由不是厂商保证，而是同厂同版本的 server 镜像 ABI 地板不高于桌面版，且 820 格里没有一次失败与 rpm/deb 包格式有关 | [§10.2](report.md#102-预检目标) |
| 8 | **兼容性矩阵可压缩到 1 个目标。** 接受度严格单调：2.28 档目标只接受 53.7% 的产物，2.38 及以上全部接受 100%。在 820 格里，「2.28 档跑通 ⇒ 全部跑通」没有反例 | [§7.3](report.md#73-老系统才是约束方)、`fig06_target_acceptance.png` |
| 9 | **「依赖抬高交付面地板」是机制假设，本实验一次都没观测到。** 5 个可比基座上，带四个第三方 wheel 的产物与纯标准库产物地板完全相同——因为 pip 总选能装的最高标签，被选中的标签必然不高于基座 glibc。要观测该效应需要标签高于基座 glibc 的构型，不在被试内 | [§8.3](report.md#83-第三方-wheel-的-manylinux-标签决定交付面) |
| 10 | **18 个国产桌面 ISO 全部匿名可下**，含麒麟的 HWE / LoongArch64 / SW64 / mips64el 变体。「银河麒麟商业版必须申请试用」与实测不符 | [§5.1](report.md#51-iso18-个探测目标全部匿名可下)、`t11_iso_availability.csv` |
| 11 | **失败全部收敛到符号版本这一个维度。** 177 次失败中 `fail_glibc` 150、`fail_libstdcxx` 27，解释器缺失与共享库缺失**各 0 次** | [§7.1](report.md#71-失败全部是符号版本不足)、`fig05_failure_reasons.png` |
| 12 | **第三方镜像的版本标签不构成 ABI 承诺。** 两个都自称 UOS Server 20 1070 的镜像，libstdc++ 一个是 `6.0.25` 一个是 `6.0.24` | [§3.1](report.md#31-第三方镜像的版本标签不足以确定-abi) |

## 三处更正

- **对外部既有认知**：「openKylin 3.0 公开源停在 glibc 2.38、build 档才是 2.43」**已不成立**——截至基准日两档都是 `2.43-ok2`，`Release` 日期同为 2026-08-28。→ [§12](report.md#12-更正与过程记录)
- **对本报告自身早期表述**：曾得出「manylinux 不能做 PyInstaller 基座」，依据是 `manylinux2014` 的 10 个解释器全部 `Py_ENABLE_SHARED=0`。D6 的逐解释器枚举在 `manylinux_2_28` 底座找到共享库 `python3` 并构建成功，原结论**过强**，已修正为区分 `/opt/python/*` 与系统 `python3`。→ [§8.2](report.md#82-pyinstaller-要求共享库形式的-cpython)
- **对本报告自身的度量工具**：首版 D7 用 `grep` 扫整个文件求符号需求，把 payload 里自带 `libstdc++.so.6` **定义**的版本当成了**需求**，凭空造出 36 个「误伤」，并据此写了一段关于「充分不必要条件」的解释。改为只解析 `.gnu.version_r` 后误伤归零，那段解释也随之作废。→ [§9](report.md#9-判定规则从危险到安全)、`audit/` 第 13 条

## 选型速查

```
C / C++ / Rust        →  quay.io/pypa/manylinux_2_28_x86_64   glibc 2.28 + gcc 14.2.1
需覆盖 CentOS 7 档     →  quay.io/pypa/manylinux2014_x86_64    glibc 2.17 + gcc 10.2.1
Python（三种形态）     →  rockylinux:8                          glibc 2.28 + python3.11 (shared)
预检 gate（任选其一）  →  cr.kylinos.cn/kylin/kylin-server-minimal:v10sp1   glibc 2.28

不推荐 ubuntu:22.04 及以上作为国产化交付基座：矩阵格通过率 100% → 52.9%
```

## 目录结构

```
report.md                     学术正文（问题 → 方法 → 目标侧 → 桌面侧 → 可获得性 →
                              构建矩阵 → 运行矩阵 → Python 专章 → 判定规则 → 选型 → 局限 → 更正）
config/
  images.json                 实验的唯一被试清单：7 个构建基座 + 20 个目标镜像 + 明确排除项
src/                          被试源码，每个文件头注释写明设计意图
  probe_c.c                     C，只用 C89 库函数 + libm + libdl
  probe_cxx_conservative.cpp    C++11
  probe_cxx_fs.cpp              C++17 std::filesystem —— 刻意触发 ABI 地板抬升
  probe_rust.rs                 Rust，动态链接 glibc
  probe_py.py                   PyInstaller，仅标准库（含 ssl / ctypes）
  probe_py_native.py            PyInstaller + 包内自带 C / pybind11 / Cython 三类扩展
  probe_py_wheels.py            PyInstaller + numpy / lxml / cryptography / pydantic
  nativepkg/                    上述三类扩展的源码与 setup.py
raw/                          一手数据，容器执行与 HTTP 探测的原始输出逐字落盘
  d1_images.json                27 个镜像的 ABI 事实与 RepoDigest
  d2_builds.json                49 次构建的结果、工具链版本、产物 SHA-256 与符号需求
  d3_runmatrix.json             主实验：820 格执行结果，含逐格 stdout / stderr
  d4_availability.json          registry / 软件源 / ISO 三类端点探测，含麒麟 ISO 三级溯源
  d5_desktop_baselines.json     11 个厂商桌面源直接读出的 libc6 / libstdc++6 / gcc
  d6_pyinstaller_feasibility.json  逐基座逐解释器的 Py_ENABLE_SHARED 与 smoke 构建
  d7_py_real_floor.json         --onedir 展开后逐 ELF 扫描的真实地板 + pip 选中的 wheel 标签
  manifest.json                 每个数据文件的来源、命令、规模与 SHA-256
  *.bak                         采集过程中的快照，用于核对合并式重跑没有丢数据
derived/
  stats.json                    正文所有数字的唯一来源
  tables/*.csv                  14 张可复算表
figures/*.png                   6 张图
artifacts/<base>/<base>__<lang>  41 个构建产物，SHA-256 由 verify.py 逐个复算
audit/
  experiment_design_notes.md    被试设计意图 + 12 条采集期缺陷留档 + 效度边界
scripts/
  lib.py                        采集共用工具层
  collect_d1_images.py …        六个采集脚本，只写 raw/，不做判断
  repair_d2_merge.py            一次性修复工具（--only 与 --merge 组合的缺陷）
  analyze.py                    raw/ → derived/，不联网不调 docker
  plot.py                       derived/ → figures/
  gen_manifest.py               生成 raw/manifest.json
  verify.py                     机器核对正文里的每一个数字
CLAUDE.md                       工作约定（不可协商的四条 + 实验纪律 + 写作与出图规范）
AGENTS.md                       → CLAUDE.md 的符号链接
REVIEW.md                       本仓库自身的评审规则（L1 机器 verifier → L4 表述检查）
CITATION.cff                    引用信息
```

## 复现

数据分析与核对不需要重跑容器实验：

```bash
python3 scripts/analyze.py && python3 scripts/plot.py && python3 scripts/verify.py
```

重跑实验需要能访问 `cr.kylinos.cn`（中国大陆直连）与 Docker Hub，以及约 40 GB 磁盘：

```bash
python3 scripts/collect_d1_images.py            # 27 个镜像的 ABI 事实
python3 scripts/collect_d2_builds.py            # 7 基座 × 7 语言构建
python3 scripts/collect_d3_runmatrix.py         # 主实验，820 格
python3 scripts/collect_d4_availability.py      # registry / 源 / ISO
python3 scripts/collect_d5_desktop_baselines.py # 厂商桌面源基线
python3 scripts/collect_d6_pyinstaller_feasibility.py
python3 scripts/collect_d7_py_real_floor.py
```

改动 `config/images.json` 的被试清单后必须重跑 `collect_d1_images.py`，否则 `derived/stats.json` 的 `_by_id` 与 config 不一致（这条是踩过坑写下来的，见 `audit/` 第 9 条）。

## 效度边界

- **全部执行实验都在 x86_64 上完成。** aarch64 / loongarch64 / sw64 / riscv64 的内容一律来自软件源元数据或镜像 manifest 的静态解析，不是执行结果。
- **容器只隔离用户态。** 结论限定为「自包含、不链接系统 GUI 工具链的可执行产物」，不覆盖链接系统 Qt/GTK 的 GUI 程序、桌面运行时行为、内核相关行为与硬件加速。
- **网络位置影响可获得性结论。** 本机出口在境外；`registry.uniontech.com` 与 `uoscr.chinauos.com` 的不可达是网络位置所致，统信桌面源的 **401** 才是策略性拒绝。
- 完整版见 [`audit/experiment_design_notes.md`](audit/experiment_design_notes.md) 第三部分与 [`report.md` §11](report.md#11-局限)。
