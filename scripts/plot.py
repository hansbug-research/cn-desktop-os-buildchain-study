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
    """两个量纲分开画，且不共用 y 轴。

    此前有两个缺陷：语言清单取自 S["build_langs"]（那是**最后一轮 merge** 的语言列表，
    只有两类），以及 sharey=True 把 GLIBCXX 压成一条平线。前者让「四条链一起被抬到
    2.34」的证据根本不在图上，后者让 3.4.21 与 3.4.26 的差别看不出来。
    """
    art = S.get("_art_index", {})
    bases = sorted({k.split("|")[0] for k in art},
                   key=lambda b: ver_tuple(S["_by_id"].get(b, {}).get("glibc")))
    # 语言全集从 _art_index 推导，不要用 build_langs（那是最后一轮 merge 的清单）
    langs = sorted({k.split("|")[1] for k in art})

    fig, axes = plt.subplots(1, 2, figsize=(13.0, 4.8))

    # 左：GLIBC。**必须用序数轴**——版本号不是小数：版本序上 2.4 < 2.14 < 2.34，
    # 而按浮点 2.4 > 2.34，线性轴会把 GLIBC_2.4 画到 2.34 断崖上方，完全反了。
    ax = axes[0]
    gcats = sorted({art.get(f"{b}|{l}", {}).get("req_glibc")
                    for b in bases for l in langs
                    if art.get(f"{b}|{l}", {}).get("req_glibc")}, key=ver_tuple)
    gpos = {c: i for i, c in enumerate(gcats)}
    for li, lang in enumerate(langs):
        # 构建失败的基座留 NaN 缺口：跳过索引会把两侧连成实线，看起来像有数据
        ys = [gpos.get(art.get(f"{b}|{lang}", {}).get("req_glibc"), float("nan"))
              for b in bases]
        # 多条线在同一 y 值上会互相遮盖（py/py_native/py_wheels 都在 GLIBC_2.14），
        # 给每条线一个很小的纵向偏移，使重叠处仍可分辨。
        off = (li - (len(langs) - 1) / 2) * 0.10
        ax.plot(range(len(bases)), [y + off if y == y else y for y in ys],
                "o-", color=SLOT[li % len(SLOT)], label=lang, lw=1.6, ms=5.5,
                alpha=0.9)
    if "GLIBC_2.34" in gpos:
        # 断崖线用独立的中性深色，不能占用 SLOT[3]——那是 langs 第 4 条线（py）的颜色，
        # 同色会让读者以为虚线和 py 有关。
        y = gpos["GLIBC_2.34"] - 0.5
        ax.axhline(y, color="#5A3E8C", lw=1.6, ls="--", zorder=1)
        ax.text(-0.42, y + 0.16, "2.34 断崖", color="#5A3E8C",
                fontsize=9, fontweight="bold", ha="left", va="bottom")
    ax.set_yticks(range(len(gcats)))
    ax.set_yticklabels([c.replace("GLIBC_", "") for c in gcats], fontsize=9)
    ax.set_ylim(-0.5, len(gcats) - 0.5)
    ax.set_xticks(range(len(bases)))
    ax.set_xticklabels([f"{b}\n{S['_by_id'].get(b, {}).get('glibc', '')}" for b in bases],
                       fontsize=8.4)
    ax.set_ylabel("要求的 GLIBC 符号版本（序数轴）")
    ax.set_title("GLIBC：跨过 2.34 后原生三链一起被抬升", loc="left", fontsize=11)
    ax.legend(fontsize=8.2, ncol=4, loc="upper center",
              bbox_to_anchor=(1.05, -0.16), frameon=False)

    # 右：GLIBCXX，离散类别轴（伪浮点编码会把 3.4.21 与 3.4.26 压在一起）
    ax = axes[1]
    cats = sorted({art.get(f"{b}|{l}", {}).get("req_glibcxx")
                   for b in bases for l in langs
                   if art.get(f"{b}|{l}", {}).get("req_glibcxx")},
                  key=ver_tuple)
    pos = {c: i for i, c in enumerate(cats)}
    for li, lang in enumerate(langs):
        ys = [pos.get(art.get(f"{b}|{lang}", {}).get("req_glibcxx"), float("nan"))
              for b in bases]
        off = (li - (len(langs) - 1) / 2) * 0.06
        ax.plot(range(len(bases)), [y + off if y == y else y for y in ys],
                "o-", color=SLOT[li % len(SLOT)], label=lang, lw=1.6, ms=5.5,
                alpha=0.9)
    ax.set_yticks(range(len(cats)))
    ax.set_yticklabels([c.replace("GLIBCXX_", "") for c in cats], fontsize=9)
    ax.set_ylim(-0.5, len(cats) - 0.5)
    ax.set_xticks(range(len(bases)))
    ax.set_xticklabels([b for b in bases], fontsize=8.4, rotation=18)
    ax.set_ylabel("要求的 GLIBCXX 符号版本")
    ax.set_title("GLIBCXX：manylinux_2_28 用 gcc 14 却只要 3.4.21", loc="left", fontsize=11)

    fig.suptitle("同一份源码，产物的 ABI 地板由构建基座决定；新编译器不必然抬高地板",
                 x=0.008, ha="left", fontsize=12.6, fontweight="bold")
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
