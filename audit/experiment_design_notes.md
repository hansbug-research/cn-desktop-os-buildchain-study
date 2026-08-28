# 实验设计说明与采集过程记录

本文件记录三类内容：被试为什么这样设计、采集过程中真实踩到的坑与修法、以及已知的效度边界。留下这些是为了让复核者能判断结论的可靠程度，而不是为了展示过程顺利。

## 一、被试为什么这样设计

### 为什么 C++ 要有两个被试

`src/probe_cxx_conservative.cpp` 只用 C++11 设施，`src/probe_cxx_fs.cpp` 用 C++17 的 `std::filesystem` 与 `std::string_view`。后者不是为了测试新特性，而是为了触发一个现实中极其常见的失效模式：**动态链接 `std::filesystem` 会把产物的 GLIBCXX 需求抬到 3.4.26 及以上**，而 glibc 2.28 一档的国产系统只提供到 `GLIBCXX_3.4.24` 或 `3.4.25`。很多团队把「升级到 C++17」当成纯语言层面的决定，实际上它同时改变了交付面。把这两个被试并列，才能把「语言标准」与「ABI 地板」这两件事分开观测。

### 为什么 PyInstaller 要有三个被试

`probe_py.py` 只用标准库（含 `ssl` 与 `ctypes`）；`probe_py_native.py` 依赖包内自带的三类需编译扩展（raw CPython C API、pybind11 C++17、Cython）；`probe_py_wheels.py` 依赖四个第三方 binary wheel（numpy、lxml 走 C，cryptography、pydantic-core 走 Rust）。

这三者的 ABI 地板来源完全不同，混在一起测会得出错误结论：

- 纯标准库形态的地板 = CPython 解释器 + PyInstaller bootloader 的地板，随构建基座走；
- 自带扩展形态的地板 = 基座编译器的地板，因此「Python 项目」实际上是 C/C++ 项目；
- 第三方 wheel 形态的地板 = **pip 解析到的 wheel 的 manylinux 标签**，既不由基座编译器决定，也不由你的代码决定。第三个才是实践中最容易失控的一类：某个依赖停止发布足够低的 manylinux 标签，你的交付面就会在一次 `pip install` 之后静默收窄。

### 为什么目标里放了两个来源的 UOS Server 镜像

`cnxc/uos:server-20-1070a` 与 `macrosan/uos:v20-1070` 都自称 UOS Server 20 1070。同时纳入是为了做交叉核对——结果两者的 `libstdc++` soname 并不一致（见 `derived/stats.json` 的 `uos_thirdparty_*` 键）。这条不一致本身就是结论：**第三方镜像的版本标签不足以确定 ABI**。如果只取其中一个，这个问题不会暴露。

### 为什么 rocky8 被临时加进基座清单

原始设计里低 glibc 档只有 `manylinux2014` 与 `manylinux_2_28`。实测发现 manylinux 自带的 CPython 是静态构建的（`Py_ENABLE_SHARED` 为假），而 PyInstaller 硬性要求共享库形式的 CPython，因此这两个基座**无法直接产出 PyInstaller 产物**。为了让 Python 链在 glibc 2.28 一档上仍有可用基座，加入 `rockylinux:8`：它与 `manylinux_2_28` 同为 glibc 2.28 档，但系统 `python3.11` 是 `--enable-shared` 构建。这一处改动发生在采集开始之后，属于设计缺陷的修补，记录在此。

## 二、采集过程中真实踩到的坑

下面每一条都是会**静默产生错误数据**、而不是直接报错的类型，因此值得逐条留档。它们全部发生在本轮采集过程中，修法与证据一并记录。

1. **`VENV_PREP` 里的 shell 花括号被 `str.format()` 吃掉。** 模板里含 `${...}` 与 `{ ...; }` 形式的 shell 语法，用 `.format(py=py)` 展开时 Python 把它们当作占位符，抛 `KeyError`。改为 `.replace("{py}", py)`。这个坑的危险之处在于：如果 shell 里恰好没有花括号，它会安静地工作，直到某天有人往模板里加了一段带花括号的 shell。

2. **`subprocess.run(text=True)` 默认解码会因厂商站点的非 UTF-8 响应整条崩掉。** 麒麟分享页里有非 UTF-8 字节，导致 D4 在 ISO 溯源阶段抛 `UnicodeDecodeError`，此前采集到的 registry 与软件源结果一并丢失。已在 `scripts/lib.py:sh()` 里固定 `encoding="utf-8", errors="replace"`。采集层任何解码失败都不应导致丢数据。

3. **PREP 被前置到每一条构建命令上，导致同一基座的不同语言可能拿到不同的工具链。** 最初的实现把 `apt-get install build-essential` 拼在每个构建脚本前面。除了慢（ubuntu 基座整轮从十几分钟涨到两小时以上），更严重的问题是：每次 apt 解析到的包版本可能不同，那样「同一基座」这个对照前提就不成立了。已改为 `prepare_base()` 只做一次并 `docker commit` 成 `cnstudy-prep/<base_id>:latest`，所有语言共享同一份已固定的工具链。rustup 也一并固化，否则每个语言各装一次、可能拿到不同的 rustc。

4. **`curl -L` 之后取第一个 `Content-Length`，会把可下的 ISO 记成几百字节。** 龙芯的 `pkg.loongnix.cn` 对 http 请求先返 301 跳到 https，`curl -sSIL` 的输出里于是有两段响应头。`analyze.py` 最初用 `re.search` 取第一个 `Content-Length`，拿到的是 301 响应体的 **162 字节**（nginx 的跳转页），三个 Loongnix ISO 因此在表里显示为 162 字节。这个错误尤其危险，因为同一行的「匿名可下」判据取自 Range GET 的 206 与 ISO9660 魔数，两者都正常，所以整行看起来自相矛盾却不报错。已改为取**最后**一个匹配（最终响应）。同一条同时修正了 `Last-Modified`。

5. **URL 不能靠猜。** 首次编写 D4 时，龙芯 ISO 的路径是我按 20 系的目录结构推测的（`/loongnix/isos/Loongnix-25.1/`），实测返回错误页。真实路径是 `/loongnix/25/isos/Loongnix-25.1/`——25 系与 20 系在**不同的目录树**下。一条猜错的 URL 会伪装成「该资源不可获得」这样的结论，比缺数据更糟。现在 D4 里所有厂商 URL 都来自目录逐级列举或官方页面解析，麒麟一侧更是从试用页做了三级溯源（页面 → 分享页 → 直链），溯源链完整落盘在 `raw/d4_availability.json` 的 `kylin_iso_resolution` 字段。

6. **`py_native` 被试一度名不符实：pip 的构建隔离让两类扩展被静默跳过。** `src/nativepkg/setup.py` 用 `try: import pybind11 / from Cython.Build import cythonize` 来决定编不编那两类扩展。但 `pip install .` 默认在**隔离**环境里构建，venv 里装好的 pybind11 与 Cython 对 setup.py 不可见，于是两个 `except ImportError` 分支被走到，**只有 raw CPython C API 一类扩展真的被编出来**，而构建仍然返回成功。这个被试名义上覆盖「C / C++ / Cython 三类扩展」，实际只覆盖了一类，且不会报错。修法是 `--no-build-isolation`。

7. **同一个被试还栽在 CWD 遮蔽上。** 配方里 `cd /tmp/np` 之后立刻 `python -c 'from nativepkg import cext'`，此时 Python 优先命中当前目录下的**源码包** `/tmp/np/nativepkg/`（里面没有编译好的 `.so`），得到 `ImportError: cannot import name 'cext'`。表现出来像是扩展没编成功，实际上 wheel 已经装好了。这个失败在 rocky8、ubuntu1804、ubuntu2004 三个基座上一致出现——**跨基座一致的失败通常指向配方缺陷而不是基座能力**，这条经验值得记下来。修法是 import 前 `cd /tmp` 离开源码目录。

8. **`cxx_fs` 在 gcc 7 / gcc 8 上的失败是链接配置问题，不是 C++17 支持问题。** gcc 7 与 gcc 8 把 `std::filesystem` 放在独立的 `libstdc++fs.a` 里，必须显式 `-lstdc++fs`。首轮采集里 `rocky8`（gcc 8.5）与 `ubuntu1804`（gcc 7.5）的 `cxx_fs` 因此构建失败。如果不区分这两种情形，报告会把「基座缺少链接参数」误写成「基座不支持 C++17」。已改为两次尝试（先直接编，失败再补 `-lstdc++fs`），实际走了哪条路径记录在 `link_variant` 字段。

9. **实验规格变更未同步采集：`rocky8` 一度缺失于 D1。** 因发现 manylinux 无共享库 CPython 而在采集中途把 `rockylinux:8` 加入基座清单时，只重跑了 D2（构建），没有重跑 D1（镜像 ABI 事实）。后果是 `derived/stats.json` 的 `_by_id` 里没有该基座，它在派生表与图里的 glibc 为空；热力图按缺失值（排序键 `-1`）把它排在最前，视觉上像是全场最低 glibc 的基座，而它实际是 2.28。已补跑 D1（27 个镜像），并在 `CLAUDE.md` 里加了「改 config 清单必须重跑 D1」的约束。变更前的快照保留为 `raw/d1_images.json.pre_rocky8.bak`。

10. **基础设施故障伪装成实验结果：rootless docker daemon 中途不可用。** `cxx_fs` 与 `py_native` 的 merge 补跑推进到 `ubuntu2404` 时，rootless docker 的 socket 掉了，两条构建都返回 `failed to connect to the docker API at unix:///run/user/.../docker.sock`。落盘结果是两个 `FAIL`，与「基座不支持」在表格里完全同形。日志里其实有信号——那一轮的 `CC=?  PY=?`（工具链探测也失败了），但如果只看构建结果表是看不出来的。而且这次故障让 `ubuntu2404` 的 `cxx_fs` 从首轮的 `ok / GLIBCXX_3.4.26` **回退**成 FAIL，属于重跑引入的数据退化。已在 docker 恢复后单独重跑该基座（`--only ubuntu2404 --langs cxx_fs,py_native --merge`），两轮快照分别保留为 `raw/d2_builds.json.pass1.bak` 与 `.pass2.bak`。**教训：合并式重跑必须核对「合并后成功数不低于合并前」，否则基础设施抖动会静默吃掉已有结果。**

11. **`--only` 与 `--merge` 组合会抹掉未选中的基座。** 为补跑 `ubuntu2404` 的两类构建，执行了 `--only ubuntu2404 --langs cxx_fs,py_native --merge`。`--merge` 的实现只在**基座内部**保留未重跑的语言，而 main() 的循环对未选中的基座直接 `continue`，它们根本不会进入 `out["records"]`。结果：一次针对单个基座的补跑把另外 6 个基座整体抹掉，成功构建数从 39 掉到 7。发现它靠的是紧接着跑 D3 时看到「7 个产物 × 20 个目标 = 140 次执行」——预期是 800 多。已修源头（merge 模式下把未选中基座原样带过去），并用 `scripts/repair_d2_merge.py` 以 pass2 快照为底修复数据集，`raw/d2_builds.json` 里留有 `merge_history` 字段记录四轮的来龙去脉。**这条也是「合并式重跑必须核对成功数不下降」那条 verify 断言的直接由来——如果当时已经有那条断言，事故会在提交前被拦住。**

12. **被试配方硬编码 `pydantic_core`，在 Python 3.6 上必然失败，却一度被写成 ABI 结论。** `ubuntu1804` 的 `py_wheels` 构建失败，正文最初归因为「没有依赖提供足够低的 manylinux 标签，pip 退化为源码构建」。查 `raw/d7_py_real_floor.json` 后发现完全不是：四个依赖**全部**解析到了 binary wheel。真实原因是 py3.6 上 pip 只能装到 pydantic **1.9.2**，而 pydantic 1.x 没有 `pydantic_core` 子包，配方里却写死了 `--collect-all pydantic_core`，PyInstaller 4.10 的 hook 因此报 `ImportError`。这与第 6、7、10 条是同一类失效——配方/工具链故障与基座能力在结果表里同形——但这一次它没有被识别出来，反而被当成证据写进了正文。**教训：我自己总结的「跨基座一致的失败指向配方缺陷」这条启发式，对只在单个基座上出现的失败没有触发。单基座失败同样需要读原始日志再下结论。**

13. **D7 的符号扫描把「版本定义」当成了「版本需求」。** 首版 `collect_d7_py_real_floor.py` 用 `grep -ao 'GLIBCXX_3\.4\.[0-9]*'` 对整个文件做字符串扫描，不区分 `.gnu.version_r`（needs）与 `.gnu.version_d`（defs）。对可执行文件无害，对共享库是致命的：PyInstaller 把 `libstdc++.so.6` 一并打进 payload，而这个库在自己的 `.gnu.version_d` 里**定义**了 `GLIBCXX_3.4.33` 之类的版本。逐文件溯源后发现，全部 `real_glibcxx_max` 的**唯一贡献者**都是这个自带的 libstdc++ 自身——数据里根本不存在需要 `3.4.33` 的 `.so`。于是 §9 的 36 个「误伤」里有相当部分是度量缺陷造出来的伪值，而不是「payload 自带运行库满足了需求」这种性质问题。GLIBC 一侧不受影响（PyInstaller 不打包 libc，payload 里没有 ELF 会定义 `GLIBC_*`），所以 `real_glibc_max` 一直是真需求，也与 D3 的失败信息逐条对得上。已改为只解析 `.gnu.version_r` 并重跑 D7，同时给读者的 §10.3 命令一并更正。**这条是全部 15 条里唯一一个「度量工具本身错了」的缺陷，也是最难自查的一类——因为它产生的数字看起来完全合理。**

14. **无延迟的重试等于没有重试。** D7 修正扫描口径后重跑，`ubuntu2004/2204/2404` 三个基座输出「解释器候选 0 个」，看起来像这些基座没有 Python。真因是 `docker image inspect cnstudy-prep/<base>` 在那一刻失败，脚本静默回退到**没装工具链的原始镜像**。我第一次修补时加了三次重试，但**三次都是无延迟的连续调用**，全部落在同一个故障窗口里——补跑结果与首次一模一样。改为退避重试（5s / 10s / 15s / 20s，共 5 次）后立即恢复正常。

    这是本仓库第三次被 docker 的瞬时故障污染数据（另两次见第 10 条与本条前半）。三次的共同模式是：**基础设施故障产生的结果，与真实的「基座能力不足」在结果表里完全同形**。现在的防线有三道——回退时打印显式警告、退避重试、以及 `verify.py` 里「合并式重跑不得降低成功数」的断言。

15. **只在 `main` component 里找 `libc6` 会得到假阴性。** 银河麒麟桌面的两个 suite（`10.1` 与 `11.0`）的 `libc6` 都在 **`universe`** 而不是 `main`（机器记录见 `stats.json` 的 `libc6_component_by_source`）。第一次手工探查时因为只扫了 `main`，一度以为该源不含 libc。`collect_d5_desktop_baselines.py` 因此逐 component 扫描并记录每个包的实际来源 component。

## 三、已知的效度边界

这些是结论**不能**覆盖的范围，写在这里以免被过度引用。

### 网络位置

本机出口在境外（经本地代理），中国大陆站点直连。因此：

- 真正因网络位置不可达的只有 `uoscr.chinauos.com`（`http_code=000`、`curl_exit=28`）。**`registry.uniontech.com` 不属此列**：它的 `/v2/` 返回 **401**、`curl_exit=0`、拿到完整的 `UNAUTHORIZED` 响应体，与 `cr.kylinos.cn`、`cr.loongnix.cn` 同为标准 registry 的匿名拒绝。把二者并列写成「不可达」，方向恰好是把厂商的策略性拒绝洗成「我们网络不行」，违反本仓库自己的 `REVIEW.md` L3.3。
- 需要区分两种「拿不到」：`unreachable_from_vantage`（网络位置）与策略性拒绝（HTTP 401 / 403）。统信桌面软件源返回的是 **401**，属于后者，可以据此下结论。

### 架构

**全部执行实验都在 x86_64 上完成。** 报告中涉及 aarch64、loongarch64、sw64、riscv64 的内容，全部来自软件源元数据或镜像 manifest 的静态解析，不是执行实验结果。特别地：

- LoongArch 存在 old world / new world 两套不兼容 ABI，本实验无法在 x86_64 宿主上执行 loong64 产物（无 binfmt 转译），因此 Loongnix 相关结论仅到「源里的 libc6 版本是多少」这一层。
- 跨架构外推被本仓库的评审规则明确禁止（见 `REVIEW.md` L3）。

### 容器与桌面的差距

容器只隔离用户态。本报告的主张严格限定为：**对自包含的、不链接系统 GUI 工具链的可执行产物，容器内的符号版本检验与目标桌面等价**。它不覆盖：

- 链接系统 Qt / GTK 的 GUI 程序（各发行版的 Qt 版本差异远大于 glibc 差异）；
- 依赖桌面运行时的行为（Wayland 合成器、输入法框架、D-Bus portal、字体配置）；
- 内核相关行为（cgroup 版本、seccomp、LSM、国产安全加固模块）；
- GPU 与硬件加速。

### 样本与时效

- 目标镜像共 20 个，覆盖 4 个 glibc 档。档内样本不均衡（2.28 档 9 个、2.34 档 1 个、2.38 档 9 个、2.43 档 1 个），因此不做档间的统计推断，只做逐格的确定性判定。档位归属以 `derived/stats.json` 的 `target_glibc_tiers` 为准。
- 所有 registry tag 与软件源都在滚动更新。报告里的每个镜像都记录了 RepoDigest，每个源都记录了 `Release` 的 `Date` 字段；复现时若 digest 不同，结论需重新验证。
