#!/usr/bin/env python3
"""derived/ → figures/。所有图只读 derived/，不重新计算任何统计量。

出图纪律（与参照仓库一致）：
  - 分类色按固定槽位取用，从不循环生成；顺序量用单色由浅到深。
  - 绝不使用双 y 轴。两个量纲就出小多图。
  - 图标题写结论，不写「XX 分布图」。
  - 新增图必须在 report.md 附录里登记，否则 verify.py 的「图被引用」断言会失败。

用法：python3 scripts/plot.py
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

ROOT = Path(__file__).resolve().parent.parent
FIG = ROOT / "figures"
S = json.loads((ROOT / "derived" / "stats.json").read_text(encoding="utf-8"))

# ---- 设计令牌 ----------------------------------------------------------------
plt.rcParams.update({
    # 字体名有个坑：fontconfig 认得 "Noto Sans CJK SC"，但 matplotlib 只读 .ttc
    # 集合里的第一个 face，注册出来的名字是 "Noto Sans CJK JP"。该 face 含完整 CJK
    # 字形（简繁共享字形表），中文可正常渲染。写 SC 会静默回退成方框。
    "font.family": ["Noto Sans CJK JP", "AR PL UMing CN", "DejaVu Sans"],
    "font.size": 10.5,
    "axes.titlesize": 12,
    "axes.titleweight": "bold",
    "axes.labelsize": 10,
    "axes.edgecolor": "#B4C1C8",
    "axes.linewidth": 0.9,
    "axes.grid": True,
    "grid.color": "#E2E9EC",
    "grid.linewidth": 0.7,
    "figure.facecolor": "white",
    "axes.facecolor": "white",
    "savefig.dpi": 190,
    "savefig.bbox": "tight",
    "legend.frameon": False,
})

INK = "#16202A"
INK2 = "#4A5C68"
# 固定槽位：0 主调（勃兰特蓝），1 通过（绿），2 警示（琥珀），3 失败（砖红），4 中性
SLOT = ["#1F5673", "#2F7D52", "#A8690F", "#A32E2E", "#8794A0",
        "#5B8CA6", "#6BA583"]


def ver_tuple(s):
    if not s:
        return (-1,)
    n = re.findall(r"\d+", str(s))
    return tuple(int(x) for x in n) if n else (-1,)


def save(fig, name: str) -> None:
    FIG.mkdir(parents=True, exist_ok=True)
    fig.savefig(FIG / name)
    plt.close(fig)
    print("  wrote figures/" + name)


# ---- 图 1：目标镜像的 glibc 分档 ------------------------------------------------
def fig01():
    by_id = S["_by_id"]
    tgts = [(k, v) for k, v in by_id.items() if v["role"] == "target"]
    tgts.sort(key=lambda kv: (ver_tuple(kv[1]["glibc"]), kv[0]))
    labels = [k for k, _ in tgts]
    vals = [float(re.sub(r"[^0-9.]", "", v["glibc"] or "0") or 0) for _, v in tgts]
    official = [bool(v["spec"].get("official")) for _, v in tgts]

    fig, ax = plt.subplots(figsize=(9.2, 6.4))
    colors = [SLOT[0] if o else SLOT[4] for o in official]
    ax.barh(range(len(labels)), vals, color=colors, height=0.68)
    ax.set_yticks(range(len(labels)))
    ax.set_yticklabels(labels, fontsize=8.6)
    ax.invert_yaxis()
    ax.set_xlim(2.10, 2.48)
    ax.set_xlabel("glibc 版本")
    ax.axvline(2.34, color=SLOT[3], lw=1.6, ls="--", zorder=3)
    ax.text(2.343, len(labels) - 0.4, "2.34 断崖\npthread/dl/rt 并入 libc",
            color=SLOT[3], fontsize=8.6, va="bottom")
    for i, v in enumerate(vals):
        ax.text(v + 0.004, i, f"{v}", va="center", fontsize=8.2, color=INK2)
    ax.set_title("厂商官方 server 镜像的 glibc 只落在四档，且 2.34 两侧各成一群",
                 loc="left")
    ax.legend(handles=[Patch(facecolor=SLOT[0], label="厂商/社区官方镜像"),
                       Patch(facecolor=SLOT[4], label="第三方转发镜像")],
              loc="lower right", fontsize=9)
    save(fig, "fig01_target_glibc_tiers.png")


# ---- 图 2：构建基座 × 语言 的产物 ABI 需求 -------------------------------------
def fig02():
    art = S.get("_art_index", {})
    bases = sorted({k.split("|")[0] for k in art},
                   key=lambda b: ver_tuple(S["_by_id"].get(b, {}).get("glibc")))
    langs = [l for l in S.get("build_langs", []) if any(f"|{l}" in k for k in art)]
    if not langs:
        langs = sorted({k.split("|")[1] for k in art})

    fig, axes = plt.subplots(1, 2, figsize=(12.4, 4.6), sharey=True)
    for ax, field, title in (
        (axes[0], "req_glibc", "产物要求的 GLIBC 符号版本上限"),
        (axes[1], "req_glibcxx", "产物要求的 GLIBCXX 符号版本上限"),
    ):
        for li, lang in enumerate(langs):
            xs, ys = [], []
            for bi, b in enumerate(bases):
                v = art.get(f"{b}|{lang}", {}).get(field)
                if not v:
                    continue
                nums = re.findall(r"\d+", v)
                if field == "req_glibc":
                    y = float(f"{nums[0]}.{nums[1]}") if len(nums) >= 2 else None
                else:
                    y = float(f"3.4{int(nums[2]):03d}") if len(nums) >= 3 else None
                if y is None:
                    continue
                xs.append(bi)
                ys.append(y)
            ax.plot(xs, ys, "o-", color=SLOT[li % len(SLOT)], label=lang,
                    lw=1.5, ms=5.5)
        ax.set_xticks(range(len(bases)))
        ax.set_xticklabels(
            [f"{b}\n{S['_by_id'].get(b, {}).get('glibc', '')}" for b in bases],
            fontsize=8.4)
        ax.set_title(title, loc="left", fontsize=11)
    axes[0].axhline(2.34, color=SLOT[3], lw=1.4, ls="--")
    axes[0].text(0.02, 2.345, "2.34 断崖", color=SLOT[3], fontsize=8.6)
    axes[0].set_ylabel("符号版本")
    axes[1].legend(fontsize=8.6, ncol=2, loc="upper left")
    fig.suptitle("同一份源码，产物的 ABI 地板完全由构建基座决定；manylinux 用新编译器换不到高地板",
                 x=0.008, ha="left", fontsize=12.4, fontweight="bold")
    save(fig, "fig02_artifact_abi_by_base.png")


# ---- 图 3：运行矩阵热力图 -------------------------------------------------------
def fig03():
    per = S.get("_per_art", {})
    by_id = S["_by_id"]
    if not per:
        return
    d3 = json.loads((ROOT / "raw" / "d3_runmatrix.json").read_text(encoding="utf-8"))
    targets = [t["id"] for t in d3["targets"]]
    targets.sort(key=lambda t: (ver_tuple(by_id.get(t, {}).get("glibc")), t))
    arts = sorted(per.keys(),
                  key=lambda k: (ver_tuple(by_id.get(k.split("|")[0], {}).get("glibc")),
                                 k.split("|")[1]))
    code = {"pass": 0, "fail_glibc": 1, "fail_libstdcxx": 2, "fail_interp": 3}
    grid = [[4] * len(targets) for _ in arts]
    ai = {(c["base_id"], c["lang"], c["target_id"]): c["verdict"] for c in d3["cells"]}
    for i, a in enumerate(arts):
        b, l = a.split("|")
        for j, t in enumerate(targets):
            grid[i][j] = code.get(ai.get((b, l, t), "other"), 4)

    cmap = matplotlib.colors.ListedColormap(
        [SLOT[1], SLOT[3], SLOT[2], "#5A3E8C", "#C9D2D7"])
    fig, ax = plt.subplots(figsize=(13.2, 0.34 * len(arts) + 3.2))
    ax.imshow(grid, cmap=cmap, vmin=0, vmax=4, aspect="auto",
              interpolation="nearest")
    ax.set_xticks(range(len(targets)))
    ax.set_xticklabels([f"{t}\n{by_id.get(t, {}).get('glibc', '')}" for t in targets],
                       rotation=90, fontsize=7.4)
    ax.set_yticks(range(len(arts)))
    ax.set_yticklabels([a.replace("|", "  ") for a in arts], fontsize=7.8)
    ax.set_xticks([x - 0.5 for x in range(1, len(targets))], minor=True)
    ax.set_yticks([y - 0.5 for y in range(1, len(arts))], minor=True)
    ax.grid(which="minor", color="white", lw=0.8)
    ax.grid(which="major", visible=False)
    ax.tick_params(which="minor", length=0)
    ax.set_title(f"运行矩阵：{S['n_matrix_cells']} 次实际执行，"
                 f"通过 {S['n_matrix_pass']}（{S['matrix_pass_rate_pct']}%）",
                 loc="left")
    ax.legend(handles=[Patch(facecolor=SLOT[1], label="通过"),
                       Patch(facecolor=SLOT[3], label="glibc 符号缺失"),
                       Patch(facecolor=SLOT[2], label="libstdc++ 符号缺失"),
                       Patch(facecolor="#5A3E8C", label="解释器缺失"),
                       Patch(facecolor="#C9D2D7", label="其他")],
              loc="upper center", bbox_to_anchor=(0.5, -0.28), ncol=5, fontsize=9)
    save(fig, "fig03_run_matrix.png")


# ---- 图 4：每个基座的覆盖率 -----------------------------------------------------
def fig04():
    pb = S.get("_per_base", {})
    if not pb:
        return
    bases = sorted(pb.keys(),
                   key=lambda b: ver_tuple(S["_by_id"].get(b, {}).get("glibc")))
    pct = [100.0 * pb[b]["pass"] / pb[b]["cells"] for b in bases]
    full = [pb[b]["full"] for b in bases]
    nl = [pb[b]["langs"] for b in bases]

    fig, axes = plt.subplots(1, 2, figsize=(12.0, 4.3))
    ax = axes[0]
    cols = [SLOT[1] if p == 100 else (SLOT[2] if p >= 60 else SLOT[3]) for p in pct]
    ax.bar(range(len(bases)), pct, color=cols, width=0.62)
    for i, p in enumerate(pct):
        ax.text(i, p + 1.4, f"{p:.0f}%", ha="center", fontsize=9, color=INK2)
    ax.set_xticks(range(len(bases)))
    ax.set_xticklabels([f"{b}\n{S['_by_id'].get(b, {}).get('glibc', '')}" for b in bases],
                       fontsize=8.4)
    ax.set_ylim(0, 112)
    ax.set_ylabel("矩阵格通过率 %")
    ax.set_title("构建基座的 glibc 越低，产物覆盖面越大", loc="left", fontsize=11)

    ax = axes[1]
    ax.bar(range(len(bases)), nl, color="#C9D2D7", width=0.62, label="成功构建的语言数")
    ax.bar(range(len(bases)), full, color=SLOT[0], width=0.62, label="全目标通过的语言数")
    ax.set_xticks(range(len(bases)))
    ax.set_xticklabels([b for b in bases], fontsize=8.4, rotation=18)
    ax.set_ylabel("语言数")
    ax.legend(fontsize=9)
    ax.set_title("能构建 ≠ 能落地：两者的差就是被 ABI 地板挡住的部分",
                 loc="left", fontsize=11)
    save(fig, "fig04_base_coverage.png")


# ---- 图 5：失败原因构成 ---------------------------------------------------------
def fig05():
    vc = S.get("matrix_verdict_counts", {})
    if not vc:
        return
    items = [(k, v) for k, v in vc.items() if k != "pass"]
    items.sort(key=lambda kv: -kv[1])
    if not items:
        return
    fig, ax = plt.subplots(figsize=(8.4, 3.4))
    names = [k for k, _ in items]
    vals = [v for _, v in items]
    colmap = {"fail_glibc": SLOT[3], "fail_libstdcxx": SLOT[2],
              "fail_interp": "#5A3E8C", "fail_shared_lib": SLOT[0]}
    ax.barh(range(len(names)), vals,
            color=[colmap.get(n, SLOT[4]) for n in names], height=0.6)
    ax.set_yticks(range(len(names)))
    ax.set_yticklabels(names, fontsize=9.2)
    ax.invert_yaxis()
    for i, v in enumerate(vals):
        ax.text(v + max(vals) * 0.012, i, str(v), va="center", fontsize=9, color=INK2)
    ax.set_xlabel("矩阵格数")
    ax.set_title("失败几乎全部落在符号版本不足，而不是解释器或共享库缺失", loc="left")
    save(fig, "fig05_failure_reasons.png")


# ---- 图 6：目标接受度 -----------------------------------------------------------
def fig06():
    pt = S.get("_per_tgt", {})
    if not pt:
        return
    by_id = S["_by_id"]
    tg = sorted(pt.keys(), key=lambda t: (ver_tuple(by_id.get(t, {}).get("glibc")), t))
    pct = [100.0 * pt[t]["pass"] / pt[t]["total"] for t in tg]
    fig, ax = plt.subplots(figsize=(9.6, 5.6))
    cols = [SLOT[0] if by_id.get(t, {}).get("spec", {}).get("official") else SLOT[4]
            for t in tg]
    ax.barh(range(len(tg)), pct, color=cols, height=0.66)
    ax.set_yticks(range(len(tg)))
    ax.set_yticklabels([f"{t}  ({by_id.get(t, {}).get('glibc', '')})" for t in tg],
                       fontsize=8.4)
    ax.invert_yaxis()
    ax.set_xlim(0, 108)
    ax.set_xlabel("接受的产物比例 %")
    for i, p in enumerate(pct):
        ax.text(p + 1.2, i, f"{p:.0f}%", va="center", fontsize=8.4, color=INK2)
    ax.set_title("glibc 越低的目标越挑食：老系统才是兼容性的约束方", loc="left")
    save(fig, "fig06_target_acceptance.png")


def main() -> int:
    for f in (fig01, fig02, fig03, fig04, fig05, fig06):
        try:
            f()
        except Exception as e:  # noqa: BLE001
            print(f"  SKIP {f.__name__}: {type(e).__name__}: {e}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
