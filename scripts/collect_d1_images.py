#!/usr/bin/env python3
"""D1：对 config/images.json 里的每个镜像做 ABI 事实采集。

每个镜像记录：RepoDigest、镜像 created 时间、容器内 os-release、glibc 版本、
libstdc++ soname 与其提供的 GLIBCXX / CXXABI 上限、包格式、架构。原始 stdout
逐字保留在 raw_stdout 字段里，解析结果单独存放，便于事后复核解析是否正确。

用法：python3 scripts/collect_d1_images.py [--only ID,ID]
"""
from __future__ import annotations

import sys

from lib import (ABI_PROBE, CONFIG, docker_pull, image_created, image_digest,
                 run_in, utcnow, write_json)


def parse_kv(stdout: str) -> dict:
    out = {}
    for line in stdout.splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            out[k.strip()] = v.strip()
    return out


def probe(image: str) -> dict:
    rec: dict = {"image": image, "pull": None, "digest": None, "created": None,
                 "probe_exit": None, "raw_stdout": None, "raw_stderr": None,
                 "parsed": {}, "shell": None}
    pull = docker_pull(image)
    rec["pull"] = {"exit_code": pull["exit_code"], "stderr": pull["stderr"][-800:],
                   "wall_s": pull["wall_s"]}
    if pull["exit_code"] != 0:
        return rec
    rec["digest"] = image_digest(image)
    rec["created"] = image_created(image)
    for shell in ("sh", "bash"):
        r = run_in(image, ABI_PROBE, entrypoint=shell, timeout=180)
        if r["exit_code"] == 0 and r["stdout"].strip():
            rec["shell"] = shell
            rec["probe_exit"] = r["exit_code"]
            rec["raw_stdout"] = r["stdout"]
            rec["raw_stderr"] = r["stderr"][-2000:]
            rec["parsed"] = parse_kv(r["stdout"])
            return rec
        rec["probe_exit"] = r["exit_code"]
        rec["raw_stdout"] = r["stdout"]
        rec["raw_stderr"] = r["stderr"][-2000:]
    return rec


def main() -> int:
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))

    entries = []
    for role in ("bases", "targets"):
        for spec in CONFIG[role]:
            if only and spec["id"] not in only:
                continue
            entries.append((role[:-1], spec))

    results = []
    for i, (role, spec) in enumerate(entries, 1):
        print(f"[{i}/{len(entries)}] {role:6s} {spec['id']:28s} {spec['image']}",
              flush=True)
        rec = probe(spec["image"])
        rec["id"] = spec["id"]
        rec["role"] = role
        rec["spec"] = spec
        results.append(rec)
        p = rec["parsed"]
        print(f"           glibc={p.get('GLIBC','?'):8s} "
              f"{p.get('LIBSTDCXX_SONAME','?'):24s} {p.get('GLIBCXX_MAX','-')}",
              flush=True)

    write_json("raw/d1_images.json", {
        "collected_at": utcnow(),
        "host": {"note": "rootless docker 29.7.1 on Ubuntu 24.04.3 LTS, x86_64"},
        "n_images": len(results),
        "records": results,
    })
    print(f"\nwrote raw/d1_images.json  ({len(results)} images)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
