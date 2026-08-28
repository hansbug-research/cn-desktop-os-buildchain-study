#!/usr/bin/env python3
"""生成 raw/manifest.json：每个一手数据文件的来源、规模与校验和。

这个文件的作用是让复核者不必信任 README 的描述，就能判断 raw/ 里到底有什么、
是什么时候采的、由哪条命令产生、有没有被改动过。

用法：python3 scripts/gen_manifest.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw"

PROVENANCE = {
    "d1_images.json": {
        "producer": "scripts/collect_d1_images.py",
        "command": "python3 scripts/collect_d1_images.py",
        "what": "config/images.json 里全部镜像的 ABI 事实：os-release、glibc、"
                "libstdc++ soname 与其提供的 GLIBCXX / CXXABI 上限、包格式、架构、RepoDigest",
        "counts": lambda d: {"images": d.get("n_images")},
    },
    "d2_builds.json": {
        "producer": "scripts/collect_d2_builds.py",
        "command": "python3 scripts/collect_d2_builds.py",
        "what": "每个构建基座上 7 类被试产物的构建结果、工具链版本、产物 SHA-256，"
                "以及从产物 .dynstr 解出的符号版本需求",
        "counts": lambda d: {
            "bases": len(d.get("records", [])),
            "builds": sum(len(r.get("builds", [])) for r in d.get("records", [])),
            "artifacts": sum(1 for r in d.get("records", [])
                             for b in r.get("builds", []) if b.get("artifact")),
        },
    },
    "d3_runmatrix.json": {
        "producer": "scripts/collect_d3_runmatrix.py",
        "command": "python3 scripts/collect_d3_runmatrix.py",
        "what": "主实验：每个产物 × 每个目标镜像的实际执行结果，含退出码与 stdout/stderr",
        "counts": lambda d: {"cells": d.get("n_cells"),
                             "artifacts": d.get("n_artifacts"),
                             "targets": d.get("n_targets")},
    },
    "d4_availability.json": {
        "producer": "scripts/collect_d4_availability.py",
        "command": "python3 scripts/collect_d4_availability.py",
        "what": "厂商 registry / 软件源 / ISO 三类端点的可获得性实测，"
                "含麒麟 ISO 从官方试用页起的三级溯源",
        "counts": lambda d: {"registries": len(d.get("registries", [])),
                             "repos": len(d.get("repos", [])),
                             "isos": len(d.get("isos", []))},
    },
    "d5_desktop_baselines.json": {
        "producer": "scripts/collect_d5_desktop_baselines.py",
        "command": "python3 scripts/collect_d5_desktop_baselines.py",
        "what": "从厂商公开桌面软件源直接读出的桌面版 ABI 基线（libc6 / libstdc++6 / gcc / python3），"
                "以及每个包实际所在的 component",
        "counts": lambda d: {"sources": len(d.get("sources", [])),
                             "accessible": sum(1 for s in d.get("sources", [])
                                               if s.get("accessible"))},
    },
    "d7_py_real_floor.json": {
        "producer": "scripts/collect_d7_py_real_floor.py",
        "command": "python3 scripts/collect_d7_py_real_floor.py",
        "what": "用 --onedir 重建三类 PyInstaller 被试，逐 ELF 解析 .gnu.version_r 求真实 "
                "ABI 地板；同时记录 pip 为每个第三方依赖实际选中的分发件名（manylinux 标签）",
        "counts": lambda d: {"bases": len(d.get("records", [])),
                             "variants": sum(len(r.get("variants", {}))
                                             for r in d.get("records", []))},
    },
    "d6_pyinstaller_feasibility.json": {
        "producer": "scripts/collect_d6_pyinstaller_feasibility.py",
        "command": "python3 scripts/collect_d6_pyinstaller_feasibility.py",
        "what": "逐基座逐解释器测定 Py_ENABLE_SHARED 与 libpython 共享库是否存在，"
                "并用一次最小 onefile 构建判定 PyInstaller 可用性",
        "counts": lambda d: {"bases": len(d.get("bases", []))},
    },
}


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    entries = []
    for name in sorted(PROVENANCE):
        p = RAW / name
        meta = PROVENANCE[name]
        if not p.exists():
            entries.append({"file": name, "present": False,
                            "producer": meta["producer"],
                            "note": "本轮未采集"})
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        try:
            counts = meta["counts"](d)
        except Exception:  # noqa: BLE001
            counts = {}
        entries.append({
            "file": name, "present": True,
            "producer": meta["producer"], "command": meta["command"],
            "what": meta["what"],
            "collected_at": d.get("collected_at"),
            "bytes": p.stat().st_size,
            "sha256": sha256(p),
            "counts": counts,
        })

    extra = sorted(p.name for p in RAW.glob("*.json")
                   if p.name not in PROVENANCE and p.name != "manifest.json")

    # 快照（*.bak）不是一手数据，但 verify.py 会读它们来核对「合并式重跑没有降低
    # 成功数」，因此同样需要校验记录，否则那条断言的输入本身不可审计。
    snapshots = []
    for b in sorted(RAW.glob("*.bak")):
        snapshots.append({"file": b.name, "bytes": b.stat().st_size,
                          "sha256": sha256(b),
                          "why": "采集过程中的快照，供 verify.py 核对重跑未丢数据"})

    out = {
        "note": "本文件由 scripts/gen_manifest.py 生成，勿手工编辑。"
                "raw/ 下的文件只写不改：采集脚本重跑会产生新的内容，"
                "但任何对既有记录的手工修补都会让证据链失效。",
        "host": {
            "os": "Ubuntu 24.04.3 LTS",
            "arch": "x86_64",
            "docker": "29.7.1 (rootless)",
            "network": "出口在境外，经本地代理访问国际站点；中国大陆站点直连",
        },
        "files": entries,
        "snapshots": snapshots,
        "unlisted_files": extra,
    }
    (RAW / "manifest.json").write_text(
        json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    n = sum(1 for e in entries if e.get("present"))
    print(f"wrote raw/manifest.json  ({n}/{len(entries)} 个数据文件在场)")
    for e in entries:
        if e.get("present"):
            print(f"  {e['file']:34s} {e['bytes']:>10,}B  {e['counts']}")
        else:
            print(f"  {e['file']:34s} 缺失")
    return 0


if __name__ == "__main__":
    sys.exit(main())
