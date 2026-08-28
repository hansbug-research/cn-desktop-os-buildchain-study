#!/usr/bin/env python3
"""raw/ → derived/。正文里出现的每一个统计量都必须从这里产出。

约定（与 CLAUDE.md 一致）：
  1. 本脚本只读 raw/，只写 derived/。不联网、不调用 docker。
  2. 产物是 derived/stats.json（正文所有数字的唯一来源）与 derived/tables/*.csv。
  3. 任何解析歧义都在这里显式处理并留下 caveat 字段，而不是在正文里打补丁。

用法：python3 scripts/analyze.py
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"
DER = ROOT / "derived"
TAB = DER / "tables"


def load(name: str):
    p = RAW / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def ver_tuple(s: str | None) -> tuple:
    """把 GLIBC_2.38 / GLIBCXX_3.4.32 / 2.38 一律转成可比较的元组。缺失排最前。"""
    if not s:
        return (-1,)
    nums = re.findall(r"\d+", s)
    return tuple(int(x) for x in nums) if nums else (-1,)


def write_csv(name: str, header: list[str], rows: list[list]) -> None:
    TAB.mkdir(parents=True, exist_ok=True)
    with (TAB / name).open("w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)


def main() -> int:
    S: dict = {}
    caveats: list[str] = []

    d1 = load("d1_images.json")
    d2 = load("d2_builds.json")
    d3 = load("d3_runmatrix.json")
    d4 = load("d4_availability.json")

    # ---------------- D1：镜像 ABI 事实 ----------------
    if d1:
        recs = d1["records"]
        S["n_images_probed"] = len(recs)
        S["n_bases"] = sum(1 for r in recs if r["role"] == "base")
        S["n_targets"] = sum(1 for r in recs if r["role"] == "target")
        S["d1_collected_at"] = d1["collected_at"]

        rows = []
        by_id = {}
        for r in recs:
            p = r["parsed"]
            row = [r["id"], r["role"], r["spec"]["image"], r.get("digest") or "",
                   p.get("OSREL_PRETTY", ""), p.get("GLIBC", ""),
                   p.get("LIBSTDCXX_SONAME", ""), p.get("GLIBCXX_MAX", ""),
                   p.get("CXXABI_MAX", ""), p.get("PKGFMT", ""),
                   p.get("UNAME_M", ""), r.get("created") or ""]
            rows.append(row)
            by_id[r["id"]] = {"glibc": p.get("GLIBC"), "glibcxx": p.get("GLIBCXX_MAX"),
                              "soname": p.get("LIBSTDCXX_SONAME"),
                              "pretty": p.get("OSREL_PRETTY"),
                              "pkgfmt": p.get("PKGFMT"), "role": r["role"],
                              "image": r["spec"]["image"], "digest": r.get("digest"),
                              "spec": r["spec"]}
        write_csv("t01_image_abi_facts.csv",
                  ["id", "role", "image", "digest", "os_release", "glibc",
                   "libstdcxx_soname", "glibcxx_max", "cxxabi_max", "pkgfmt",
                   "arch", "image_created"], rows)
        S["_by_id"] = by_id

        # glibc 分档
        tiers: dict[str, list[str]] = {}
        for tid, v in by_id.items():
            if v["role"] != "target":
                continue
            tiers.setdefault(v["glibc"] or "?", []).append(tid)
        S["target_glibc_tiers"] = {k: sorted(v) for k, v in
                                   sorted(tiers.items(), key=lambda kv: ver_tuple(kv[0]))}
        S["n_target_glibc_tiers"] = len(tiers)
        S["target_glibc_min"] = min((v["glibc"] for v in by_id.values()
                                     if v["role"] == "target" and v["glibc"]),
                                    key=ver_tuple)
        S["target_glibc_max"] = max((v["glibc"] for v in by_id.values()
                                     if v["role"] == "target" and v["glibc"]),
                                    key=ver_tuple)

        # 第三方 UOS 镜像的一致性核对
        a = by_id.get("uos_srv_20_1070a", {})
        b = by_id.get("uos_srv_v20_1070_macrosan", {})
        if a and b:
            S["uos_thirdparty_same_claimed_version"] = "UOS Server 20 1070"
            S["uos_thirdparty_a_soname"] = a.get("soname")
            S["uos_thirdparty_b_soname"] = b.get("soname")
            S["uos_thirdparty_soname_agree"] = a.get("soname") == b.get("soname")
            if not S["uos_thirdparty_soname_agree"]:
                caveats.append(
                    "两个自称同版本（UOS Server 20 1070）的第三方镜像 libstdc++ soname 不一致："
                    f"cnxc={a.get('soname')} vs macrosan={b.get('soname')}；"
                    "说明非官方镜像的版本标签不足以确定 ABI，必须逐镜像实测。")

    # ---------------- D2：构建产物 ----------------
    if d2:
        rows = []
        n_ok = n_fail = 0
        art_index = {}
        for rec in d2["records"]:
            bid = rec["base_id"]
            tc = rec.get("toolchain", {})
            for b in rec["builds"]:
                ok = bool(b.get("artifact"))
                n_ok += ok
                n_fail += (not ok)
                sym = b.get("symbols", {})
                key = (bid, b["lang"])
                art_index[key] = {
                    "ok": ok,
                    "req_glibc": sym.get("GLIBC_MAX"),
                    "req_glibcxx": sym.get("GLIBCXX_MAX"),
                    "req_cxxabi": sym.get("CXXABI_MAX"),
                    "bytes": (b.get("artifact") or {}).get("bytes"),
                    "sha256": (b.get("artifact") or {}).get("sha256"),
                    "interp": sym.get("INTERP"),
                    "needed": sym.get("NEEDED"),
                    "dists": b.get("dists_seen", []),
                    "ext": b.get("ext_status", []),
                    "fail_tail": (b.get("build_stderr_tail") or
                                  b.get("build_stdout_tail") or "")[-400:],
                }
                rows.append([bid, rec["image"], b["lang"], "ok" if ok else "fail",
                             sym.get("GLIBC_MAX", ""), sym.get("GLIBCXX_MAX", ""),
                             sym.get("CXXABI_MAX", ""),
                             (b.get("artifact") or {}).get("bytes", ""),
                             (b.get("artifact") or {}).get("sha256", ""),
                             tc.get("CC_VER", ""), b.get("rustc_version", ""),
                             b.get("pyver", ""), b.get("pyinstaller", "")])
        write_csv("t02_build_matrix.csv",
                  ["base_id", "base_image", "lang", "build", "req_glibc_max",
                   "req_glibcxx_max", "req_cxxabi_max", "bytes", "sha256",
                   "cc_version", "rustc_version", "python", "pyinstaller"], rows)
        S["n_builds_attempted"] = n_ok + n_fail
        S["n_builds_ok"] = n_ok
        S["n_builds_failed"] = n_fail
        S["_art_index"] = {f"{k[0]}|{k[1]}": v for k, v in art_index.items()}
        S["d2_collected_at"] = d2["collected_at"]
        S["build_langs"] = d2.get("langs", [])

        # 编译器版本表
        trows = []
        for rec in d2["records"]:
            tc = rec.get("toolchain", {})
            trows.append([rec["base_id"], rec["image"], rec.get("digest", ""),
                          tc.get("CC_VER", ""), tc.get("CXX_VER", ""),
                          tc.get("LD_VER", ""), tc.get("PY_VER", "")])
        write_csv("t03_base_toolchains.csv",
                  ["base_id", "image", "digest", "cc", "cxx", "ld", "python"], trows)

    # ---------------- D3：运行矩阵 ----------------
    if d3:
        cells = d3["cells"]
        S["n_matrix_cells"] = len(cells)
        S["n_matrix_artifacts"] = d3["n_artifacts"]
        S["n_matrix_targets"] = d3["n_targets"]
        S["d3_collected_at"] = d3["collected_at"]

        verdict_counts: dict[str, int] = {}
        for c in cells:
            verdict_counts[c["verdict"]] = verdict_counts.get(c["verdict"], 0) + 1
        S["matrix_verdict_counts"] = dict(sorted(verdict_counts.items()))
        S["n_matrix_pass"] = verdict_counts.get("pass", 0)
        S["n_matrix_fail"] = len(cells) - S["n_matrix_pass"]
        S["matrix_pass_rate_pct"] = round(100.0 * S["n_matrix_pass"] / len(cells), 2)

        # 每个 (base, lang) 的通过数
        per_art: dict[tuple, dict] = {}
        for c in cells:
            k = (c["base_id"], c["lang"])
            d = per_art.setdefault(k, {"pass": 0, "total": 0, "fails": []})
            d["total"] += 1
            if c["verdict"] == "pass":
                d["pass"] += 1
            else:
                d["fails"].append((c["target_id"], c["verdict"]))
        rows = []
        for (bid, lang), d in sorted(per_art.items()):
            ai = (S.get("_art_index") or {}).get(f"{bid}|{lang}", {})
            rows.append([bid, lang, ai.get("req_glibc", ""), ai.get("req_glibcxx", ""),
                         d["pass"], d["total"],
                         round(100.0 * d["pass"] / d["total"], 1),
                         ";".join(f"{t}:{v}" for t, v in d["fails"])])
        write_csv("t04_artifact_coverage.csv",
                  ["base_id", "lang", "req_glibc_max", "req_glibcxx_max",
                   "n_pass", "n_targets", "pass_pct", "failures"], rows)
        S["_per_art"] = {f"{k[0]}|{k[1]}": {"pass": v["pass"], "total": v["total"],
                                            "fails": v["fails"]}
                         for k, v in per_art.items()}

        # 全通过的 (base, lang) 组合
        full = sorted(f"{b}|{l}" for (b, l), d in per_art.items()
                      if d["pass"] == d["total"])
        S["fully_portable_artifacts"] = full
        S["n_fully_portable_artifacts"] = len(full)
        bases_full = sorted({x.split("|")[0] for x in full})
        S["bases_with_any_full_coverage"] = bases_full

        # 每个基座：有多少语言做到了全目标通过
        per_base: dict[str, dict] = {}
        for (bid, lang), d in per_art.items():
            pb = per_base.setdefault(bid, {"langs": 0, "full": 0, "cells": 0, "pass": 0})
            pb["langs"] += 1
            pb["full"] += int(d["pass"] == d["total"])
            pb["cells"] += d["total"]
            pb["pass"] += d["pass"]
        rows = []
        for bid, pb in sorted(per_base.items(), key=lambda kv: kv[0]):
            g = (S.get("_by_id") or {}).get(bid, {}).get("glibc", "")
            rows.append([bid, g, pb["langs"], pb["full"], pb["pass"], pb["cells"],
                         round(100.0 * pb["pass"] / pb["cells"], 1)])
        write_csv("t05_base_coverage.csv",
                  ["base_id", "base_glibc", "n_langs_built", "n_langs_full_coverage",
                   "n_pass_cells", "n_cells", "pass_pct"], rows)
        S["_per_base"] = per_base

        # 2.34 断崖检验：产物需求 ≥ GLIBC_2.34 时，是否恰好在 glibc < 2.34 的目标上失败
        cliff_rows = []
        cliff_consistent = True
        for c in cells:
            req = ver_tuple(c.get("req_glibc"))
            tgt_glibc = (S.get("_by_id") or {}).get(c["target_id"], {}).get("glibc")
            tg = ver_tuple(tgt_glibc)
            predicted = "pass" if req <= tg else "fail"
            actual = "pass" if c["verdict"] == "pass" else "fail"
            if predicted != actual:
                cliff_consistent = False
                cliff_rows.append([c["base_id"], c["lang"], c["target_id"],
                                   c.get("req_glibc", ""), tgt_glibc or "",
                                   predicted, c["verdict"], c["stderr"][:200]])
        write_csv("t06_glibc_prediction_mismatches.csv",
                  ["base_id", "lang", "target_id", "req_glibc_max", "target_glibc",
                   "predicted", "actual_verdict", "stderr_head"], cliff_rows)
        S["n_glibc_prediction_mismatches"] = len(cliff_rows)
        S["glibc_floor_rule_holds"] = cliff_consistent
        if cliff_rows:
            caveats.append(
                f"「产物 GLIBC 需求 ≤ 目标 glibc ⇔ 可运行」这条规则有 {len(cliff_rows)} "
                "个反例，逐条见 derived/tables/t06_glibc_prediction_mismatches.csv。"
                "反例通常来自 libstdc++ 或其他共享库，而非 glibc 本身。")

        # 三级判定规则的逐级检验。这是本报告的方法学核心：
        #   规则 A（朴素）：产物 GLIBC 需求 ≤ 目标 glibc
        #   规则 B（加 C++）：再要求 GLIBCXX 需求 ≤ 目标 GLIBCXX
        #   规则 C（加 payload）：对 PyInstaller 这类自解压形态，用 D7 扫出的
        #                        真实地板替换外层静态值
        # 逐级统计反例数，用数据说明每一级修正各消掉了哪一类误判。
        d7_for_rule = load("d7_py_real_floor.json")
        real_floor: dict[tuple, dict] = {}
        if d7_for_rule:
            for rec in d7_for_rule["records"]:
                for vname, v in rec.get("variants", {}).items():
                    if v.get("real_glibc_max") and v["real_glibc_max"] != "none":
                        real_floor[(rec["base_id"], vname)] = {
                            "glibc": v.get("real_glibc_max"),
                            "glibcxx": v.get("real_glibcxx_max"),
                        }

        rule_rows = []
        counts = {"A": 0, "B": 0, "C": 0}
        for c in cells:
            tinfo = (S.get("_by_id") or {}).get(c["target_id"], {})
            tg = ver_tuple(tinfo.get("glibc"))
            tx = ver_tuple(tinfo.get("glibcxx"))
            actual = "pass" if c["verdict"] == "pass" else "fail"

            req_g = c.get("req_glibc")
            req_x = c.get("req_glibcxx")
            pa = "pass" if ver_tuple(req_g) <= tg else "fail"
            pb = "pass" if (ver_tuple(req_g) <= tg and ver_tuple(req_x) <= tx) else "fail"

            rf = real_floor.get((c["base_id"], c["lang"]))
            if rf:
                pc = "pass" if (ver_tuple(rf["glibc"]) <= tg
                                and ver_tuple(rf["glibcxx"]) <= tx) else "fail"
            else:
                pc = pb

            for name, pred in (("A", pa), ("B", pb), ("C", pc)):
                if pred != actual:
                    counts[name] += 1
            if pa != actual or pb != actual or pc != actual:
                rule_rows.append([c["base_id"], c["lang"], c["target_id"],
                                  req_g or "", req_x or "",
                                  (rf or {}).get("glibc", ""), (rf or {}).get("glibcxx", ""),
                                  tinfo.get("glibc", ""), tinfo.get("glibcxx", ""),
                                  pa, pb, pc, actual, c["stderr"][:180]])
        write_csv("t14_rule_progression.csv",
                  ["base_id", "lang", "target_id", "req_glibc_outer", "req_glibcxx_outer",
                   "real_glibc_payload", "real_glibcxx_payload", "target_glibc",
                   "target_glibcxx", "pred_rule_A", "pred_rule_B", "pred_rule_C",
                   "actual", "stderr_head"], rule_rows)
        S["rule_mismatches"] = counts
        S["n_rule_a_mismatches"] = counts["A"]
        S["n_rule_b_mismatches"] = counts["B"]
        S["n_rule_c_mismatches"] = counts["C"]
        S["rule_c_holds"] = counts["C"] == 0

        # 反例的**方向**比数量更重要。漏报（预测能跑、实际跑不了）会让人发出坏包，
        # 误伤（预测跑不了、实际能跑）只是白白缩小交付面。一个可用的 gate 允许后者，
        # 绝不允许前者。
        direction = {}
        for name, idx in (("A", 9), ("B", 10), ("C", 11)):
            fp = sum(1 for r in rule_rows if r[idx] == "pass" and r[12] == "fail")
            fn = sum(1 for r in rule_rows if r[idx] == "fail" and r[12] == "pass")
            direction[name] = {"false_pass": fp, "false_fail": fn}
        S["rule_direction"] = direction
        S["n_rule_c_false_pass"] = direction["C"]["false_pass"]
        S["n_rule_c_false_fail"] = direction["C"]["false_fail"]
        S["rule_c_zero_false_pass"] = direction["C"]["false_pass"] == 0
        if direction["C"]["false_pass"] == 0 and direction["C"]["false_fail"] > 0:
            caveats.append(
                f"规则 C 的 {direction['C']['false_fail']} 个反例全部是保守方向"
                "（预测跑不了、实际能跑），漏报为 0。原因是 PyInstaller 会把 "
                "libstdc++.so.6 等运行库一并打进 payload，payload 内某个 .so 的高 "
                "GLIBCXX 需求由 bundle 自带的运行库满足，不需要目标系统提供。"
                "因此对自解压 bundle，「payload 最大需求 ≤ 目标提供」是充分不必要条件。")

        # 失败原因分布
        rows = [[k, v, round(100.0 * v / len(cells), 2)]
                for k, v in sorted(verdict_counts.items())]
        write_csv("t07_verdict_distribution.csv",
                  ["verdict", "n_cells", "pct_of_all_cells"], rows)

        # 目标侧：每个目标接受了多少产物
        per_tgt: dict[str, dict] = {}
        for c in cells:
            d = per_tgt.setdefault(c["target_id"], {"pass": 0, "total": 0})
            d["total"] += 1
            d["pass"] += int(c["verdict"] == "pass")
        rows = []
        for tid, d in sorted(per_tgt.items(),
                             key=lambda kv: ver_tuple(
                                 (S.get("_by_id") or {}).get(kv[0], {}).get("glibc"))):
            info = (S.get("_by_id") or {}).get(tid, {})
            spec = info.get("spec", {})
            rows.append([tid, info.get("image", ""), info.get("glibc", ""),
                         info.get("glibcxx", ""), spec.get("official", ""),
                         spec.get("desktop_counterpart", ""),
                         spec.get("gate_relation", ""),
                         d["pass"], d["total"],
                         round(100.0 * d["pass"] / d["total"], 1)])
        write_csv("t08_target_acceptance.csv",
                  ["target_id", "image", "glibc", "glibcxx_max", "official",
                   "desktop_counterpart", "gate_relation", "n_accepted",
                   "n_artifacts", "accept_pct"], rows)
        S["_per_tgt"] = per_tgt

    # ---------------- D4：可获得性 ----------------
    if d4:
        S["d4_collected_at"] = d4["collected_at"]
        rows = []
        for reg in d4.get("registries", []):
            for name, p in reg["probes"].items():
                rows.append([reg["id"], reg["vendor"], reg["host"], name,
                             p.get("http_code", ""), p.get("curl_exit", ""),
                             (p.get("body_head") or "")[:160].replace("\n", " ")])
        write_csv("t09_registry_probes.csv",
                  ["registry_id", "vendor", "host", "probe", "http_code",
                   "curl_exit", "body_head"], rows)

        rows = []
        for repo in d4.get("repos", []):
            for name, p in repo["probes"].items():
                rows.append([repo["id"], repo["vendor"], repo["kind"], name,
                             p.get("http_code", ""), p.get("curl_exit", ""),
                             p.get("url", "")])
        write_csv("t10_repo_probes.csv",
                  ["repo_id", "vendor", "kind", "probe", "http_code", "curl_exit",
                   "url"], rows)

        rows = []
        n_iso_ok = 0
        for iso in d4.get("isos", []):
            hc = iso["head"].get("http_code")
            rc = iso["range"].get("http_code")
            magic_ok = "C   D   0   0   1" in (iso["range"].get(
                "iso9660_magic_at_32769") or "")
            # 注意：head() 用了 -L，响应头里会依次出现 301 与最终 200 两段。
            # 必须取**最后**一个 Content-Length / Last-Modified，否则拿到的是重定向
            # 响应体的长度（典型为 162 字节的 nginx 301 页面），会把可下的 ISO
            # 误记成几百字节。这个坑真实发生过，见 audit/experiment_design_notes.md。
            hdrs = iso["head"].get("headers", "")
            cls = re.findall(r"(?i)content-length:\s*(\d+)", hdrs)
            cl = cls[-1] if cls else ""
            lms = re.findall(r"(?i)last-modified:\s*([^\r\n]+)", hdrs)
            lm = lms[-1].strip() if lms else ""
            ok = str(rc) == "206" and magic_ok
            n_iso_ok += ok
            rows.append([iso["id"], iso["vendor"], hc, rc, cl, lm,
                         "yes" if magic_ok else "no", "yes" if ok else "no",
                         iso["url"]])
        write_csv("t11_iso_availability.csv",
                  ["iso_id", "vendor", "head_code", "range_code", "content_length",
                   "last_modified", "iso9660_magic", "anonymous_ok", "url"], rows)
        S["n_isos_probed"] = len(d4.get("isos", []))
        S["n_isos_anonymous_ok"] = n_iso_ok

        ky = d4.get("kylin_iso_resolution")
        if ky:
            S["kylin_trial_download_entries"] = ky["n_download_entries"]
            S["kylin_trial_distinct_tokens"] = ky["n_distinct_tokens"]

    # ---------------- D5：桌面版基线，以及与 config 声明的交叉核对 ----------------
    d5 = load("d5_desktop_baselines.json")
    if d5:
        S["d5_collected_at"] = d5["collected_at"]
        rows = []
        desk: dict[str, dict] = {}
        n_acc = 0
        for src in d5["sources"]:
            pkgs = src.get("packages", {})
            acc = src.get("accessible", False)
            n_acc += acc
            rel = src.get("release") or {}
            libc = pkgs.get("libc6", "")
            desk[src["id"]] = {
                "product": src["desktop_product"],
                "libc6": libc,
                "glibc_short": (re.match(r"(\d+\.\d+)", libc).group(1)
                                if re.match(r"(\d+\.\d+)", libc) else ""),
                "libstdcxx": pkgs.get("libstdc++6", ""),
                "gcc": pkgs.get("gcc", ""),
                "python3": pkgs.get("python3", ""),
                "accessible": acc,
                "release_http": src.get("release_http"),
                "libc6_component": src.get("package_component_origin", {}).get("libc6", ""),
            }
            rows.append([src["id"], src["vendor"], src["desktop_product"],
                         src.get("release_http", ""), rel.get("Origin", ""),
                         rel.get("Codename", ""), rel.get("Date", ""),
                         rel.get("Architectures", ""),
                         libc, src.get("package_component_origin", {}).get("libc6", ""),
                         pkgs.get("libstdc++6", ""), pkgs.get("gcc", ""),
                         pkgs.get("python3", ""), src.get("release_url", "")])
        write_csv("t12_desktop_baselines.csv",
                  ["source_id", "vendor", "desktop_product", "release_http",
                   "origin", "codename", "release_date", "architectures",
                   "libc6", "libc6_component", "libstdcxx6", "gcc", "python3",
                   "release_url"], rows)
        S["_desktop"] = desk
        S["n_desktop_sources_probed"] = len(d5["sources"])
        S["n_desktop_sources_accessible"] = n_acc
        S["n_desktop_sources_denied"] = len(d5["sources"]) - n_acc

        # libc6 所在 component 的差异——这是「只 grep main 会得到假阴性」的证据
        comps = {k: v["libc6_component"] for k, v in desk.items()
                 if v["accessible"] and v["libc6_component"]}
        S["libc6_component_by_source"] = comps
        S["libc6_component_not_always_main"] = sorted(
            k for k, v in comps.items() if v != "main")

        # 与 config 声明的交叉核对：目标镜像标注的 counterpart_glibc 是否与 D5 实测一致
        prod_to_glibc = {v["product"]: v["glibc_short"] for v in desk.values()
                         if v["glibc_short"]}
        mism = []
        for t in json.loads((ROOT / "config" / "images.json").read_text(
                encoding="utf-8"))["targets"]:
            claimed = t.get("counterpart_glibc")
            if not claimed:
                continue
            hit = None
            for prod, g in prod_to_glibc.items():
                key = prod.split("（")[0].replace(" ", "")
                if key and key[:12] in t.get("desktop_counterpart", "").replace(" ", ""):
                    hit = (prod, g)
                    break
            if hit and hit[1] != claimed:
                mism.append([t["id"], t.get("desktop_counterpart", ""), claimed,
                             hit[0], hit[1]])
        write_csv("t13_config_vs_measured_glibc.csv",
                  ["target_id", "desktop_counterpart", "config_claimed_glibc",
                   "matched_d5_product", "d5_measured_glibc"], mism)
        S["n_config_glibc_mismatches"] = len(mism)
        if mism:
            caveats.append(
                f"config/images.json 里有 {len(mism)} 条 counterpart_glibc 与 D5 实测不一致，"
                "逐条见 derived/tables/t13_config_vs_measured_glibc.csv。"
                "正文一律采用 D5 实测值。")

        # openKylin 公开档与 build 档是否已收敛（此前的调研认为两者差一代）
        pub = desk.get("openkylin_30_huanghe_public", {})
        bld = desk.get("openkylin_30_huanghe_build", {})
        if pub and bld:
            S["openkylin30_public_libc6"] = pub.get("libc6")
            S["openkylin30_build_libc6"] = bld.get("libc6")
            S["openkylin30_archives_converged"] = (
                pub.get("libc6") == bld.get("libc6") != "")

    # ---------------- D7：Python 真实地板，必须进 stats（此前整章绕过 derived 层）---------
    d7 = load("d7_py_real_floor.json")
    if d7:
        S["d7_collected_at"] = d7["collected_at"]
        rows = []
        floors: dict[str, dict] = {}
        for rec in d7["records"]:
            bid = rec["base_id"]
            ch = rec.get("chosen_interpreter") or {}
            floors[bid] = {"interpreter": ch.get("path"), "py": ch.get("version"),
                           "shared": ch.get("shared"),
                           "n_interpreters": len(rec.get("interpreter_candidates", [])),
                           "n_shared": sum(1 for c in rec.get("interpreter_candidates", [])
                                           if c.get("shared") == "1")}
            for vname, v in rec.get("variants", {}).items():
                g = v.get("real_glibc_max") or ""
                x = v.get("real_glibcxx_max") or ""
                floors[bid][vname] = {"glibc": g, "glibcxx": x,
                                      "n_elf": v.get("n_elf"),
                                      "exit": v.get("exit_code"),
                                      "stage": v.get("failure_stage")}
                rows.append([bid, vname, v.get("exit_code"), v.get("failure_stage", ""),
                             v.get("n_elf", ""), g, x,
                             ";".join(v.get("dists", []))])
        write_csv("t15_py_real_floor.csv",
                  ["base_id", "variant", "exit_code", "failure_stage", "n_elf",
                   "real_glibc_max", "real_glibcxx_max", "resolved_distributions"], rows)
        S["_py_floor"] = floors
        # 关键对照：纯标准库与带第三方 wheel 的地板是否相同
        same = []
        for bid, f in floors.items():
            a_ = (f.get("py") or {}).get("glibc") if isinstance(f.get("py"), dict) else None
            b_ = (f.get("py_wheels") or {}).get("glibc") if isinstance(f.get("py_wheels"), dict) else None
            if a_ and b_:
                same.append((bid, a_, b_, a_ == b_))
        S["py_vs_pywheels_floor"] = [{"base": b, "py": p_, "py_wheels": w, "same": s_}
                                     for b, p_, w, s_ in same]
        S["n_bases_where_wheels_raise_floor"] = sum(1 for *_, s_ in same if not s_)
        if same and S["n_bases_where_wheels_raise_floor"] == 0:
            caveats.append(
                "在全部 " + str(len(same)) + " 个可比基座上，带第三方 binary wheel 的产物真实地板"
                "与纯标准库产物**完全相同**——本实验从未观测到「依赖抬高交付面地板」这一效应。"
                "原因是 pip 总是选当前解释器与 glibc 能装的最高标签，被选中的 wheel 标签必然"
                "不高于基座 glibc。要观测该效应需要 wheel 标签高于基座 glibc 的构型，不在被试内。")
        # manylinux 解释器统计（正文曾误写为 3 个）
        d6 = load("d6_pyinstaller_feasibility.json")
        if d6:
            S["_pyinstaller"] = {r["base_id"]: {
                "n_interpreters": r.get("n_interpreters"),
                "n_shared": r.get("n_shared_interpreters"),
                "has_shared": r.get("has_shared_python"),
                "smoke_usable": (r.get("smoke") or {}).get("pyinstaller_usable"),
                "smoke_interpreter": (r.get("smoke") or {}).get("interpreter"),
                "pyinstaller_version": (r.get("smoke") or {}).get("pyinstaller_version"),
            } for r in d6["bases"]}
            rows = [[k, v["n_interpreters"], v["n_shared"], v["has_shared"],
                     v["smoke_usable"], v["smoke_interpreter"] or "",
                     v["pyinstaller_version"] or ""]
                    for k, v in S["_pyinstaller"].items()]
            write_csv("t16_pyinstaller_feasibility.csv",
                      ["base_id", "n_interpreters", "n_shared_interpreters",
                       "has_shared_python", "smoke_usable", "smoke_interpreter",
                       "pyinstaller_version"], rows)

    S["caveats"] = caveats
    S["n_caveats"] = len(caveats)

    DER.mkdir(parents=True, exist_ok=True)
    (DER / "stats.json").write_text(
        json.dumps(S, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print(f"wrote derived/stats.json  ({len(S)} keys)")
    print(f"wrote {len(list(TAB.glob('*.csv')))} tables in derived/tables/")
    for c in caveats:
        print("  CAVEAT:", c[:120])
    return 0


if __name__ == "__main__":
    sys.exit(main())
