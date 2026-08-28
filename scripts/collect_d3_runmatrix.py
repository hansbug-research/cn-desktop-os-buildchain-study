#!/usr/bin/env python3
"""D3：把 D2 产出的每个产物，丢进每个目标容器实跑，记录原始结果。

这是本仓库的主实验。矩阵规模 = 构建基座数 × 语言数 × 目标镜像数。

判定口径。产物以 --entrypoint 形式直接执行，不经 shell，因此：
  exit_code == 0 且 stdout 含 PROBE_ 前缀   → pass
  stderr 含 "version `GLIBC"                 → fail_glibc（动态链接器符号版本不满足）
  stderr 含 "version `GLIBCXX" / "CXXABI"    → fail_libstdcxx
  stderr 含 "no such file or directory" 且指向解释器 → fail_interp（PT_INTERP 缺失）
  其余非 0                                    → fail_other（原文保留，人工归类）

失败信息一律逐字落盘。不把 fail 归并成布尔值，是因为「为什么失败」比「是否失败」
更有信息量：符号版本不足与解释器缺失对应完全不同的修法。

用法：python3 scripts/collect_d3_runmatrix.py [--bases ID,..] [--targets ID,..]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from lib import CONFIG, ROOT, docker_pull, exec_artifact, load_json, utcnow, write_json

ART = ROOT / "artifacts"


def classify(r: dict) -> str:
    out, err = r["stdout"], r["stderr"]
    if r["timed_out"]:
        return "fail_timeout"
    if r["exit_code"] == 0 and "PROBE_" in out:
        return "pass"
    blob = err + out
    if re.search(r"version `GLIBCXX_", blob):
        return "fail_libstdcxx"
    if re.search(r"version `CXXABI_", blob):
        return "fail_libstdcxx"
    if re.search(r"version `GLIBC_", blob):
        return "fail_glibc"
    if re.search(r"(no such file or directory|not found)", blob, re.I) and \
       re.search(r"(ld-linux|ld\.so|ld-musl)", blob):
        return "fail_interp"
    if re.search(r"exec .*(no such file|format error)", blob, re.I):
        return "fail_interp"
    if re.search(r"error while loading shared libraries", blob):
        return "fail_shared_lib"
    if r["exit_code"] == 0:
        return "fail_no_marker"
    return "fail_other"


def main() -> int:
    d2 = load_json("raw/d2_builds.json")

    bases_filter = None
    if "--bases" in sys.argv:
        bases_filter = set(sys.argv[sys.argv.index("--bases") + 1].split(","))
    targets_filter = None
    if "--targets" in sys.argv:
        targets_filter = set(sys.argv[sys.argv.index("--targets") + 1].split(","))

    # 收集所有成功构建的产物
    artifacts = []
    for rec in d2["records"]:
        if bases_filter and rec["base_id"] not in bases_filter:
            continue
        for b in rec["builds"]:
            if b.get("artifact"):
                artifacts.append({
                    "base_id": rec["base_id"],
                    "base_image": rec["image"],
                    "lang": b["lang"],
                    "rel": b["artifact"]["path"],
                    "sha256": b["artifact"]["sha256"],
                    "bytes": b["artifact"]["bytes"],
                    "req_glibc": b.get("symbols", {}).get("GLIBC_MAX"),
                    "req_glibcxx": b.get("symbols", {}).get("GLIBCXX_MAX"),
                    "req_cxxabi": b.get("symbols", {}).get("CXXABI_MAX"),
                })

    targets = [t for t in CONFIG["targets"]
               if not targets_filter or t["id"] in targets_filter]

    print(f"矩阵：{len(artifacts)} 个产物 × {len(targets)} 个目标 "
          f"= {len(artifacts) * len(targets)} 次执行\n", flush=True)

    for t in targets:
        docker_pull(t["image"])

    cells = []
    n = 0
    total = len(artifacts) * len(targets)
    for a in artifacts:
        host_dir = str((ROOT / a["rel"]).parent)
        fname = Path(a["rel"]).name
        line = []
        for t in targets:
            n += 1
            r = exec_artifact(t["image"], host_dir, fname, timeout=240)
            verdict = classify(r)
            cells.append({
                "base_id": a["base_id"], "lang": a["lang"],
                "artifact_sha256": a["sha256"],
                "req_glibc": a["req_glibc"], "req_glibcxx": a["req_glibcxx"],
                "target_id": t["id"], "target_image": t["image"],
                "verdict": verdict,
                "exit_code": r["exit_code"],
                "stdout": r["stdout"][:1200],
                "stderr": r["stderr"][-1200:],
                "wall_s": r["wall_s"],
            })
            line.append("." if verdict == "pass" else
                        ("G" if verdict == "fail_glibc" else
                         ("X" if verdict == "fail_libstdcxx" else
                          ("I" if verdict == "fail_interp" else "?"))))
        print(f"[{n:4d}/{total}] {a['base_id']:12s} {a['lang']:9s} "
              f"req={str(a['req_glibc']):14s} {''.join(line)}", flush=True)

    write_json("raw/d3_runmatrix.json", {
        "collected_at": utcnow(),
        "legend": {".": "pass", "G": "fail_glibc", "X": "fail_libstdcxx",
                   "I": "fail_interp", "?": "other"},
        "n_artifacts": len(artifacts), "n_targets": len(targets),
        "n_cells": len(cells),
        "artifacts": artifacts,
        "targets": [{"id": t["id"], "image": t["image"]} for t in targets],
        "cells": cells,
    })
    print(f"\nwrote raw/d3_runmatrix.json  ({len(cells)} cells)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
