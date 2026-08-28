# 本仓库的工作约定

这是一个**可审计的实测研究仓库**，不是软件项目。它的产物是「用哪个基座编、能落到哪些国产桌面上」这个选型结论，而结论的全部价值取决于证据链是否完整。因此这里的约定大多是关于「什么不许做」。

## 不可协商的四条

1. **正文里的每个数字都必须来自 `derived/stats.json`。** 不许在 Markdown 里手写一个统计量。需要新数字就在 `scripts/analyze.py` 里算出来、落进 `stats.json`、在 `scripts/verify.py` 里加一条断言，然后才能写进正文。**这条约定的执行程度以 `verify.py` 实际断言集为准**——它当前覆盖规模量、ABI 分档、每个目标的 glibc、ISO 字节数、三级规则的全部计数与方向、Python 真实地板、构建失败数、结构性检查（产物 SHA-256、合并不回退、图表被引用、断言自计数）。未被断言覆盖的数字仍需人工核对，不要把「verify 全绿」等同于「每个数字都被机器核过」。
2. **`raw/` 只写不改。** 那里是容器执行与 HTTP 探测的原始输出，任何编辑都会让整条证据链失效。数据有问题就新增一个采集脚本并记录原因，不要修补旧文件。
3. **失败必须留在数据里。** 构建失败、执行失败、探测被拒都是结论的一部分。`raw/` 与表格里必须能看到它们；只留成功记录等于伪造。
4. **「官方」一词受限使用。** 只有能给出 registry 域名归属或厂商页面链接证据的镜像才能称官方，其余一律写「第三方转发」。判据落在 `config/images.json` 的 `official` 字段，且该字段的依据要写在 `report.md` 的对应小节。

## 提交前必须全绿

```bash
python3 scripts/analyze.py && python3 scripts/plot.py && python3 scripts/verify.py
```

`verify.py` 非 0 退出即不得提交。它同时核对断言总数自洽——正文声明的条数必须等于实际执行的条数，所以新增断言时记得同步更新 `report.md` 与 `README.md` 抬头的数字。

## 采集脚本的分工

采集与分析严格分离。`collect_d*.py` 只负责把原始事实抓下来落盘，不做任何判断；`analyze.py` 只读 `raw/`、只写 `derived/`，不联网也不调用 docker。这条分界线的意义是：重跑分析不需要重跑实验，而重跑实验一定会产生新的 `raw/` 文件而不是覆盖旧的。

- `collect_d1_images.py` 27 个镜像的 ABI 事实（glibc / libstdc++ / 符号上限 / 包格式 / digest）
- `collect_d2_builds.py` 在 7 个基座上编 7 类被试产物，并解出每个产物自身的符号需求
- `collect_d3_runmatrix.py` 主实验：每个产物 × 每个目标镜像实跑，逐格记录
- `collect_d4_availability.py` 厂商 registry / 软件源 / ISO 三类端点的可获得性审计
- `collect_d5_desktop_baselines.py` 从厂商公开桌面源直接读出的桌面版 ABI 基线
- `collect_d6_pyinstaller_feasibility.py` 逐基座逐解释器的 `Py_ENABLE_SHARED` 与 smoke 构建
- `collect_d7_py_real_floor.py` `--onedir` 重建后逐 ELF 解析 `.gnu.version_r` 求真实地板

`--merge` 开关只用于在已有 `raw/d2_builds.json` 上补跑某几类语言，合并时保留其余语言的原记录。用了它就要在提交说明里写清补跑了哪几类。

**改动 `config/images.json` 的被试清单后，必须重跑 `collect_d1_images.py`。** 这条是踩过坑写下来的：采集中途往 `bases` 里加了 `rocky8`，只重跑了 D2 而没重跑 D1，于是 `stats.json` 的 `_by_id` 里没有该基座，派生表与图里它的 glibc 是空值，热力图按缺失值把它排到了最低 glibc 的位置——看起来完全合理，实际错位。凡是既进 `config` 又被 `analyze.py` 按 id 查表的东西，清单一变就要重采 D1。

## 实验纪律

- **网络位置要交代。** 本机出口在境外（经本地代理），中国大陆站点直连。凡探测失败必须区分「网络位置导致的不可达」与「策略性拒绝」，前者记 `unreachable_from_vantage`，不得表述为厂商关闭了访问。
- **架构不外推。** 全部执行实验都在 x86_64 上完成。aarch64 / loongarch64 / sw64 的结论只能来自软件源元数据或镜像层静态解析，必须在正文里标明它不是执行实验结果。
- **判定口径写死在代码里。** 通过 / 失败的归类逻辑在 `collect_d3_runmatrix.py:classify()`，改它就等于改实验定义，必须同步更新 `report.md` 的方法一节。
- **被试源码不许为了让结果好看而改。** `src/` 下每个被试的设计意图写在文件头注释里；`probe_cxx_fs.cpp` 之所以用 `std::filesystem` 就是为了触发 ABI 地板抬升，把它换成保守写法会让整个对照失去意义。

## 写作约定

- **自然段内不硬换行。** 一个自然段写成一行长句，由渲染器负责折行。表格、代码块、列表不受此限。
- 中文正文，代码、配置、commit message 用英文惯例。
- 结论的强度不得超出证据：单镜像观测不得写成厂商承诺，两个第三方镜像的一致只能说交叉核对通过。
- 版本号写全，含厂商后缀（`2.38-1ok6.9k0.5`，不是 `2.38`）。符号版本同理（`GLIBCXX_3.4.32`，不是 `3.4.32`）。
- 每个可能有偏的指标都要注明偏差方向。
- 被推翻的早期结论、未处理的遗留项都留在文档里，不许静默删除。这些是可靠性的凭据，不是瑕疵。

## 在 Markdown 里写 LaTeX

本仓库正文基本不用公式；若要加，遵守 GitHub 渲染管线的先后顺序（先 Markdown 转义与强调解析，再交给 MathJax）：公式内不出现「反斜杠 + ASCII 标点」，花括号用 `\lbrace` / `\rbrace`，百分号放到公式外，`$$` 独占一行，公式里不放中文与 `*`，正文里的美元符号写 `\$`。

## 出图

`scripts/plot.py` 里的设计令牌与配色槽位不要临时改动：分类色按固定槽位顺序取用、从不循环生成；顺序量用单色由浅到深；**绝不使用双 y 轴**（两个量纲就出小多图）。图表标题写结论，不写「XX 分布图」。中文字体固定为 `Noto Sans CJK JP`——注意这不是笔误：fontconfig 认得 `Noto Sans CJK SC`，但 matplotlib 只读 `.ttc` 集合的第一个 face，注册名就是 JP，而该 face 含完整 CJK 字形。写 SC 会静默回退成方框。换字体前先在目标环境里跑 `python3 -c "import matplotlib.font_manager as fm;print([f.name for f in fm.fontManager.ttflist if 'CJK' in f.name])"` 确认。

新增图后记得在 `report.md` 附录里登记，否则 `verify.py` 的「图被引用」断言会失败。
