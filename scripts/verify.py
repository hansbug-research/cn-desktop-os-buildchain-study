#!/usr/bin/env python3
"""对 report.md 与 README.md 的每一条事实性主张做机器核对。

设计意图。本仓库主张「正文里的每个数字都可以被追溯到落盘数据」。这个主张本身必须是
可执行的，否则它只是一句自我表扬。本脚本把它变成一个通过/失败的判定：每条断言由
derived/stats.json（或落盘的 CSV / 文件系统）算出一个字符串，再要求该字符串**逐字出现**
在正文中。任何一条不匹配即退出码非 0。

用法：
    python3 scripts/verify.py            # 全量核对，失败时退出码 1
    python3 scripts/verify.py --list     # 只列出全部断言及其期望值
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
S = json.loads((ROOT / "derived" / "stats.json").read_text(encoding="utf-8"))
REPORT = (ROOT / "report.md").read_text(encoding="utf-8") if (ROOT / "report.md").exists() else ""
README = (ROOT / "README.md").read_text(encoding="utf-8") if (ROOT / "README.md").exists() else ""
CORPUS = REPORT + "\n" + README

CHECKS: list[tuple[str, str, bool]] = []
NOTES: list[str] = []


def a(label: str, needle: str, corpus: str = CORPUS) -> None:
    CHECKS.append((label, str(needle), str(needle) in corpus))


def a_num(label: str, value: str, corpus: str = CORPUS) -> None:
    """数值断言：裸数字与千分位写法都算命中。

    正文里大数（ISO 字节数）用千分位更易读，而 stats/CSV 里存的是裸数字。
    与其强迫正文写成难读的形式，不如让断言接受两种等价写法。
    """
    v = str(value)
    forms = {v}
    if v.isdigit():
        forms.add(f"{int(v):,}")
    hit = any(f in corpus for f in forms)
    CHECKS.append((label, " 或 ".join(sorted(forms)), hit))


def num(x) -> str:
    f = float(x)
    return str(int(f)) if f == int(f) else str(x)


def table(name: str) -> list[dict]:
    p = ROOT / "derived" / "tables" / name
    if not p.exists():
        return []
    with p.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


# ---------------- 规模类 ----------------
a("镜像总数", num(S["n_images_probed"]))
a("基座数", num(S["n_bases"]))
a("目标镜像数", num(S["n_targets"]))
a("构建尝试数", num(S["n_builds_attempted"]))
a("构建成功数", num(S["n_builds_ok"]))
if S.get("n_matrix_cells"):
    a("矩阵格数", num(S["n_matrix_cells"]))
    a("矩阵通过数", num(S["n_matrix_pass"]))
    a("矩阵通过率", f"{S['matrix_pass_rate_pct']}%")
    a("全目标通过的产物数", num(S["n_fully_portable_artifacts"]))

# ---------------- ABI 分档 ----------------
a("目标 glibc 最低档", S["target_glibc_min"])
a("目标 glibc 最高档", S["target_glibc_max"])
a("目标 glibc 档数", num(S["n_target_glibc_tiers"]))

# ---------------- 第三方镜像一致性 ----------------
if "uos_thirdparty_soname_agree" in S:
    a("第三方 UOS 镜像 A 的 libstdc++", S["uos_thirdparty_a_soname"])
    a("第三方 UOS 镜像 B 的 libstdc++", S["uos_thirdparty_b_soname"])

# ---------------- 每个目标镜像的 ABI 事实都要在正文出现 ----------------
for row in table("t01_image_abi_facts.csv"):
    if row["role"] != "target":
        continue
    a(f"目标 {row['id']} 的 glibc", row["glibc"])

# ---------------- ISO 可获得性 ----------------
if S.get("n_isos_probed"):
    a("ISO 探测数", num(S["n_isos_probed"]))
    a("ISO 匿名可下数", num(S["n_isos_anonymous_ok"]))
for row in table("t11_iso_availability.csv"):
    if row["content_length"]:
        a_num(f"ISO {row['iso_id']} 的字节数", row["content_length"])

# ---------------- glibc 地板规则 ----------------
if "n_glibc_prediction_mismatches" in S:
    a("glibc 地板规则反例数", num(S["n_glibc_prediction_mismatches"]))

# ---------------- 构建与失败机制（评审指出此前完全未覆盖） ----------------
a("构建失败数", num(S["n_builds_failed"]))
for k, v in S.get("matrix_verdict_counts", {}).items():
    a(f"矩阵判定 {k} 的计数", num(v))

# ---------------- 三级规则的计数与方向 ----------------
for lvl in ("a", "b", "c"):
    key = f"n_rule_{lvl}_mismatches"
    if key in S:
        a(f"规则 {lvl.upper()} 反例数", num(S[key]))
if "n_rule_c_false_pass" in S:
    a("规则 C 漏报数", num(S["n_rule_c_false_pass"]))
    a("规则 C 误伤数", num(S["n_rule_c_false_fail"]))
for lvl, d in (S.get("rule_direction") or {}).items():
    a(f"规则 {lvl} 的漏报数", num(d["false_pass"]))

# ---------------- 各基座的覆盖率（此前完全未覆盖） ----------------
for row in table("t05_base_coverage.csv"):
    a(f"基座 {row['base_id']} 的格通过率", f"{row['pass_pct']}%")
    a(f"基座 {row['base_id']} 全目标通过的语言数", row["n_langs_full_coverage"])

# ---------------- 目标接受度 ----------------
_seen_acc = set()
for row in table("t08_target_acceptance.csv"):
    p_ = f"{row['accept_pct']}%"
    if p_ not in _seen_acc:
        _seen_acc.add(p_)
        a(f"接受度档位 {p_}（{row['target_id']} 等）", p_)

# ---------------- 桌面源与可获得性 ----------------
for k, label in (("n_desktop_sources_probed", "桌面源探测数"),
                 ("n_desktop_sources_accessible", "桌面源可访问数"),
                 ("n_desktop_sources_denied", "桌面源被拒数"),
                 ("kylin_trial_download_entries", "麒麟试用页入口数"),
                 ("kylin_trial_distinct_tokens", "麒麟不同 token 数")):
    if k in S:
        a(label, num(S[k]))

# ---------------- 桌面版基线版本号必须逐字出现 ----------------
for row in table("t12_desktop_baselines.csv"):
    if row.get("libc6"):
        a(f"桌面 {row['source_id']} 的 libc6", row["libc6"])

# ---------------- Python 真实地板（此前整章绕过 derived 层） ----------------
for row in table("t15_py_real_floor.csv"):
    if row.get("real_glibc_max") and row["real_glibc_max"] != "none":
        a(f"{row['base_id']}/{row['variant']} 的真实 glibc 地板", row["real_glibc_max"])

# ---------------- PyInstaller 可行性 ----------------
for row in table("t16_pyinstaller_feasibility.csv"):
    if row.get("n_interpreters"):
        a(f"{row['base_id']} 的解释器数", row["n_interpreters"])

# ---------------- 产物完整性：磁盘上的字节必须与采集时记录的 SHA-256 一致 ----------------
# 这条不是核对正文，而是核对证据本身。采集脚本被中断重跑时，artifacts/ 里可能残留
# 上一轮的文件；若某个产物的 sha256 与 raw/d2_builds.json 不符，说明矩阵结果对应的
# 二进制已经不是当时那一个，整条运行矩阵的结论就不能采信。
def check_artifact_integrity() -> None:
    import hashlib

    p = ROOT / "raw" / "d2_builds.json"
    if not p.exists():
        return
    d2 = json.loads(p.read_text(encoding="utf-8"))
    n_ok = n_bad = n_missing = 0
    bad_list: list[str] = []
    for rec in d2["records"]:
        for b in rec["builds"]:
            art = b.get("artifact")
            if not art:
                continue
            f = ROOT / art["path"]
            if not f.exists():
                n_missing += 1
                bad_list.append(f"{art['path']} 缺失")
                continue
            h = hashlib.sha256()
            with f.open("rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    h.update(chunk)
            if h.hexdigest() == art["sha256"]:
                n_ok += 1
            else:
                n_bad += 1
                bad_list.append(f"{art['path']} SHA-256 不符")
    total = n_ok + n_bad + n_missing
    # artifacts/ 不入库（270 MB），刚 clone 的仓库里一个都不在。这种情形不算失败：
    # 断言的用途是「重建之后能立刻发现字节级差异」，而不是要求二进制随仓库分发。
    # 但只要有一个在场，就说明本地重建过，此时任何不符或部分缺失都必须报错。
    if n_missing == total and total > 0:
        NOTES.append(f"产物完整性：artifacts/ 下 {total} 个产物均不在本地"
                     "（未入库，属预期）；重建后本条断言才会真正校验")
        CHECKS.append(("全部产物 SHA-256 与采集记录一致（本地无产物，跳过）",
                       "__artifact_integrity_skipped__", True))
        return
    CHECKS.append(("全部产物 SHA-256 与采集记录一致",
                   "__artifact_integrity__", n_bad == 0 and n_missing == 0))
    NOTES.append(f"产物完整性：{n_ok} 个一致，{n_bad} 个不符，{n_missing} 个缺失")
    for x in bad_list[:10]:
        NOTES.append("  " + x)


check_artifact_integrity()


# ---------------- 合并式重跑不得让成功数下降 ----------------
# 这条来自一次真实事故：merge 补跑推进到某个基座时 rootless docker 的 socket 掉了，
# 两条构建返回连接失败并被记为 FAIL，把首轮已经成功的结果覆盖掉了。表格里它与
# 「基座不支持」完全同形。凡 raw/ 下留有 *.bak 快照，就核对当前成功数不低于快照。
def check_merge_no_regression() -> None:
    cur = ROOT / "raw" / "d2_builds.json"
    if not cur.exists():
        return

    def n_ok(p: Path) -> int:
        d = json.loads(p.read_text(encoding="utf-8"))
        return sum(1 for r in d["records"] for b in r["builds"] if b.get("artifact"))

    now = n_ok(cur)
    worst = None
    for bak in sorted((ROOT / "raw").glob("d2_builds.json.*.bak")):
        k = n_ok(bak)
        NOTES.append(f"快照 {bak.name}: 成功 {k} 个构建")
        worst = k if worst is None else max(worst, k)
    CHECKS.append(("合并式重跑未降低构建成功数",
                   "__merge_no_regression__",
                   worst is None or now >= worst))
    NOTES.append(f"当前 raw/d2_builds.json: 成功 {now} 个构建"
                 + (f"（历史最高快照 {worst}）" if worst is not None else ""))


check_merge_no_regression()

# ---------------- 图必须被正文引用 ----------------
figs = sorted(p.name for p in (ROOT / "figures").glob("*.png"))
for f in figs:
    CHECKS.append((f"图 {f} 被正文引用", f, f in CORPUS))
NOTES.append(f"figures/ 下共 {len(figs)} 张图")

# ---------------- 表必须被正文引用 ----------------
tabs = sorted(p.name for p in (ROOT / "derived" / "tables").glob("*.csv"))
for t in tabs:
    CHECKS.append((f"表 {t} 被正文引用", t, t in CORPUS))
NOTES.append(f"derived/tables/ 下共 {len(tabs)} 张表")

# ---------------- 计数类数字必须与文件系统一致 ----------------
# 这一类断言补的是一个结构性缺口：其余断言都是「期望字符串出现在正文里」，
# 对**陈旧数字**天然失明——正文写「14 张表」而实际有 16 张时，只要 14 这个
# 字符串还在，断言照样绿。复评在 146 条全绿的仓库里找出 8 处陈旧计数，
# 全部逃过了检查。这里改为从文件系统导出真值，并要求陈旧值**不出现**。
def check_counts() -> None:
    import re as _re

    n_tab = len(list((ROOT / "derived" / "tables").glob("*.csv")))
    n_fig = len(list((ROOT / "figures").glob("*.png")))
    n_ds = len(list((ROOT / "raw").glob("d?_*.json")))
    n_script = len(list((ROOT / "scripts").glob("collect_d*.py")))
    audit = (ROOT / "audit" / "experiment_design_notes.md").read_text(encoding="utf-8")
    n_audit = len(_re.findall(r"^\d+\. \*\*", audit, _re.M))

    for label, n, patterns in (
        ("可复算表数", n_tab, [r"可复算表 \*\*(\d+)\*\* 张", r"(\d+) 张可复算表"]),
        ("图数", n_fig, [r"图 \*\*(\d+)\*\* 张"]),
        ("一手数据集数", n_ds, [r"一手数据集 \*\*(\d+)\*\* 组", r"(\d+) 组数据"]),
        ("采集脚本数", n_script, [r"(\d+) 个采集脚本"]),
        ("审计缺陷条数", n_audit,
         [r"采集期缺陷留档 \*\*(\d+)\*\* 条", r"\*\*(\d+) 条采集期缺陷留档\*\*",
          r"(\d+) 条采集期缺陷留档", r"全部 (\d+) 条里唯一"]),
    ):
        found = set()
        for pat in patterns:
            found |= {int(m) for m in _re.findall(pat, CORPUS + "\n" + audit)}
        bad = sorted(found - {n})
        CHECKS.append((f"{label}与文件系统一致（实际 {n}）",
                       f"__count_{label}__", not bad))
        if bad:
            NOTES.append(f"{label}：实际 {n}，但正文里出现了陈旧值 {bad}")
        else:
            NOTES.append(f"{label}：实际 {n}，正文一致")


check_counts()

# ---------------- 断言总数自洽 ----------------
def selfcheck() -> None:
    n = len(CHECKS) + 1  # 含本条
    m = re.search(r"机器核对断言\s*\*\*(\d+)\s*条\*\*", CORPUS)
    declared = int(m.group(1)) if m else None
    ok = declared == n
    CHECKS.append(("断言总数与正文声明一致",
                   f"机器核对断言 **{n} 条**", ok))
    if not ok and declared is not None:
        NOTES.append(f"正文声明 {declared} 条，实际 {n} 条")
    elif declared is None:
        NOTES.append(f"正文尚未声明断言条数；实际 {n} 条")


selfcheck()


def main() -> int:
    if "--list" in sys.argv:
        for label, needle, _ in CHECKS:
            print(f"{label}\t{needle}")
        return 0
    bad = [(l, n) for l, n, ok in CHECKS if not ok]
    for label, needle in bad:
        print(f"FAIL  {label}: 期望正文出现 {needle!r}")
    for note in NOTES:
        print(f"note  {note}")
    print(f"\n{len(CHECKS) - len(bad)}/{len(CHECKS)} 条断言通过")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
