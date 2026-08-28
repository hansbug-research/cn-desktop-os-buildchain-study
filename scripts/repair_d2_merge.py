#!/usr/bin/env python3
"""修复 D2 数据集：把某一轮 `--only <base> --merge` 丢掉的其余基座补回来。

背景（这也是本仓库记录的第 11 条采集缺陷）。`collect_d2_builds.py` 的 `--merge`
只在**基座内部**保留未被本轮重跑的语言，却没有保留未被 `--only` 选中的**其他基座**：
main() 循环里 `if only and spec["id"] not in only: continue` 直接跳过，于是那些基座
根本不会进入 `out["records"]`。结果是一次针对单个基座的补跑，把另外 6 个基座的记录
整体抹掉，成功构建数从 39 掉到 7。

本脚本以指定快照为底，用当前文件里存在的基座逐个覆盖，并在输出里写下 merge_history。
它是一次性修复工具，但保留在仓库里，因为 raw/ 的任何变动都必须有脚本可追溯。

用法：python3 scripts/repair_d2_merge.py <底稿快照> [当前文件]
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

HISTORY = [
    "pass1: 全 7 基座 × 7 语言，共 49 次构建",
    "pass2: --langs cxx_fs,py_native --merge —— 修复 pip 构建隔离与 CWD 遮蔽后重跑这两类",
    "pass3: --only ubuntu2404 --langs cxx_fs,py_native --merge —— rootless docker "
    "daemon 故障导致 pass2 在该基座上误记为 FAIL，故障恢复后补跑",
    "repair: pass3 因 `--only` 与 `--merge` 组合的实现缺陷丢失其余 6 个基座，"
    "由 scripts/repair_d2_merge.py 以 pass2 快照为底补回",
]


def n_ok(d: dict) -> int:
    return sum(1 for r in d["records"] for b in r["builds"] if b.get("artifact"))


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__)
        return 2
    snap = Path(sys.argv[1])
    cur_p = Path(sys.argv[2]) if len(sys.argv) > 2 else ROOT / "raw" / "d2_builds.json"

    base = json.loads(snap.read_text(encoding="utf-8"))
    cur = json.loads(cur_p.read_text(encoding="utf-8"))
    print(f"底稿 {snap.name}: 基座 {len(base['records'])}，成功 {n_ok(base)}")
    print(f"当前 {cur_p.name}: 基座 {len(cur['records'])}，成功 {n_ok(cur)}")

    new_by_id = {r["base_id"]: r for r in cur["records"]}
    merged = []
    for r in base["records"]:
        nb = new_by_id.get(r["base_id"])
        if nb is None:
            merged.append(r)
            continue
        langs_new = {b["lang"] for b in nb["builds"]}
        keep = [b for b in r["builds"] if b["lang"] not in langs_new]
        rec = dict(nb)
        rec["builds"] = keep + nb["builds"]
        merged.append(rec)
    # 当前文件里若有底稿没有的基座，也补进去
    known = {r["base_id"] for r in merged}
    for bid, nb in new_by_id.items():
        if bid not in known:
            merged.append(nb)

    out = dict(base)
    out["records"] = merged
    out["collected_at"] = cur.get("collected_at", base.get("collected_at"))
    out["merge_history"] = HISTORY
    cur_p.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n",
                     encoding="utf-8")

    print(f"合并后: 基座 {len(merged)}，成功 {n_ok(out)}")
    for r in merged:
        oks = sum(1 for b in r["builds"] if b.get("artifact"))
        print(f"  {r['base_id']:12s} {oks}/{len(r['builds'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
