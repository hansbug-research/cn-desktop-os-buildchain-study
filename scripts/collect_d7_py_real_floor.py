#!/usr/bin/env python3
"""D7：测定 PyInstaller 产物的**真实** ABI 地板，以及 pip 实际选中的 wheel 标签。

为什么必须单独做这一组。D2 里 `py` 与 `py_wheels` 两类产物无论在哪个基座上构建，
静态扫描出来的 `GLIBC_MAX` 都是 `GLIBC_2.14`。这个数字是错的——不是采集出错，而是
**对 onefile 形态做静态符号扫描本身无效**：onefile 是自解压包，外层只有一个很小的
C bootloader（它确实只需要 2.14 级别的符号），真正决定能否运行的 `libpython3.x.so`
与各扩展模块 `.so` 都被压缩在 payload 里，`grep .dynstr` 看不到它们。

因此本脚本改用 `--onedir` 重新构建同样的三类被试，把 dist 目录里**每一个 ELF 文件**
的符号需求都扫出来，取全局最大值。这个最大值才是该 Python 交付物的真实地板，也才
能用来预测它在哪些目标系统上能跑。

同时记录 pip 为每个第三方依赖实际选中的分发件文件名——wheel 名里的 manylinux 标签
就是该依赖自带的 glibc 下限，这是 Python 交付面最容易失控的一环：某个依赖停止发布
足够低的标签，你的交付面会在一次 `pip install` 之后静默收窄。

用法：python3 scripts/collect_d7_py_real_floor.py [--only BASE_ID,...]
"""
from __future__ import annotations

import sys
import time

from lib import CONFIG, ROOT, image_digest, run_in, sh, utcnow, write_json

SRC = ROOT / "src"

# 扫描 dist 目录下所有 ELF 的符号需求，逐文件输出，最后给出全局最大值。
SCAN = r"""
# 扫描 dist 目录下所有 ELF 的符号**需求**，逐文件输出，最后给出全局最大值。
#
# 关键：必须只看 .gnu.version_r（version needs），不能对整个文件做 grep。
# payload 里自带的 libstdc++.so.6 在 .gnu.version_d 里**定义**了 GLIBCXX_3.4.33
# 之类的版本，全文件 grep 会把这个「提供」误计为「需求」，从而凭空造出一个根本
# 不存在的高地板。这个缺陷在首版 D7 里真实发生过：全部 real_glibcxx_max 的唯一
# 贡献者都是 bundle 自带的 libstdc++ 自身的版本定义表。
D="$1"
maxg=""; maxx=""; maxa=""; n=0
for f in $(find "$D" -type f 2>/dev/null); do
  head -c 4 "$f" 2>/dev/null | grep -q "ELF" || continue
  n=$((n+1))
  if command -v readelf >/dev/null 2>&1; then
    needs=$(readelf -W -V "$f" 2>/dev/null | awk '/Version needs section/,/^$/')
  else
    needs=$(objdump -p "$f" 2>/dev/null | awk '/Version References/,/^$/')
  fi
  g=$(printf '%s' "$needs" | grep -ao 'GLIBC_2\.[0-9.]*[0-9]' | sort -V | tail -1)
  x=$(printf '%s' "$needs" | grep -ao 'GLIBCXX_3\.4\.[0-9]*'  | sort -V | tail -1)
  a=$(printf '%s' "$needs" | grep -ao 'CXXABI_1\.3\.[0-9]*'   | sort -V | tail -1)
  printf 'ELF|%s|%s|%s|%s\n' "${f#$D/}" "${g:-none}" "${x:-none}" "${a:-none}"
  [ -n "$g" ] && maxg=$(printf '%s\n%s\n' "$maxg" "$g" | sort -V | tail -1)
  [ -n "$x" ] && maxx=$(printf '%s\n%s\n' "$maxx" "$x" | sort -V | tail -1)
  [ -n "$a" ] && maxa=$(printf '%s\n%s\n' "$maxa" "$a" | sort -V | tail -1)
done
printf 'N_ELF=%s\n' "$n"
printf 'REAL_GLIBC_MAX=%s\n' "${maxg:-none}"
printf 'REAL_GLIBCXX_MAX=%s\n' "${maxx:-none}"
printf 'REAL_CXXABI_MAX=%s\n' "${maxa:-none}"
"""


VENV = (
    "PY={py}; $PY -m venv /tmp/v >/dev/null 2>&1 || exit 90; . /tmp/v/bin/activate; "
    "python -m pip install --quiet --upgrade pip setuptools wheel >/dev/null 2>&1; "
    "python -c 'import sys;print(\"PYVER=\"+sys.version.split()[0])'; "
    "python -m pip install --quiet pyinstaller >/dev/null 2>&1 || exit 91; "
    "command -v readelf >/dev/null 2>&1 || "
    "  { command -v dnf >/dev/null 2>&1 && dnf install -y -q binutils >/dev/null 2>&1; "
    "    command -v apt-get >/dev/null 2>&1 && apt-get install -y -qq binutils >/dev/null 2>&1; }; "
    "python -c 'import PyInstaller as P;print(\"PYI=\"+P.__version__)'; "
)

VARIANTS = {
    # 纯标准库
    "py": VENV + (
        "pyinstaller --onedir --clean --log-level WARN --distpath /tmp/dist "
        "  --name v /src/probe_py.py >/tmp/l.log 2>&1 || "
        "  { echo BUILD_FAIL; tail -20 /tmp/l.log; exit 92; }; "
    ),
    # 包内自带需编译扩展
    "py_native": VENV + (
        "python -m pip install --quiet pybind11 cython >/dev/null 2>&1; "
        "cp -r /src/nativepkg /tmp/np && cd /tmp/np && "
        "python -m pip install --quiet --no-build-isolation . >/tmp/e.log 2>&1 || "
        "  { echo EXT_FAIL; tail -20 /tmp/e.log; exit 93; }; "
        "cd /tmp; "
        "pyinstaller --onedir --clean --log-level WARN --distpath /tmp/dist "
        "  --collect-all nativepkg --name v /src/probe_py_native.py >/tmp/l.log 2>&1 || "
        "  { echo BUILD_FAIL; tail -20 /tmp/l.log; exit 92; }; "
    ),
    # 第三方 binary wheel（含 Rust 编译产物）
    "py_wheels": VENV + (
        # 先只下载不安装，把 pip 实际选中的分发件名记下来——wheel 名里的 manylinux
        # 标签就是该依赖自带的 glibc 下限。
        "for pkg in numpy lxml cryptography pydantic pydantic-core; do "
        "  python -m pip download --quiet --no-deps -d /tmp/dl \"$pkg\" >/dev/null 2>&1 || "
        "    echo \"DLFAIL=$pkg\"; done; "
        "for f in /tmp/dl/*; do echo \"DIST=$(basename \"$f\")\"; done; "
        "python -m pip install --quiet numpy lxml cryptography pydantic >/tmp/d.log 2>&1 || "
        "  { echo DEPS_FAIL; tail -25 /tmp/d.log; exit 94; }; "
        "python -c \"import numpy,cryptography,pydantic;"
        "print('DEPVER=numpy '+numpy.__version__+' cryptography '+cryptography.__version__+"
        "' pydantic '+pydantic.VERSION)\"; "
        "pyinstaller --onedir --clean --log-level WARN --distpath /tmp/dist "
        "  --collect-all numpy --collect-all lxml --collect-all cryptography "
        "  --collect-all pydantic --collect-all pydantic_core "
        "  --name v /src/probe_py_wheels.py >/tmp/l.log 2>&1 || "
        "  { echo BUILD_FAIL; tail -20 /tmp/l.log; exit 92; }; "
    ),
}


def main() -> int:
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))

    merge = "--merge" in sys.argv
    prev = {}
    if merge:
        pth = ROOT / "raw" / "d7_py_real_floor.json"
        if pth.exists():
            import json as _json
            old = _json.loads(pth.read_text(encoding="utf-8"))
            prev = {r["base_id"]: r for r in old.get("records", [])}
            print(f"merge 模式：已有 {len(prev)} 个基座的记录\n", flush=True)

    out = {"collected_at": utcnow(),
           "why": "onefile 形态的静态符号扫描只能看到外层 bootloader；本组用 --onedir "
                  "重建并扫描 dist 下每一个 ELF，逐 ELF 只解析 .gnu.version_r（版本需求），"
                  "取全局最大值作为真实 ABI 地板。",
           "records": []}

    for spec in CONFIG["bases"]:
        bid, image = spec["id"], spec["image"]
        if only and bid not in only:
            # merge 模式下必须把未选中的基座原样带过去，否则针对单个基座的补跑
            # 会把其余基座整体抹掉（D2 上真实发生过，见 audit 第 11 条）。
            if merge and bid in prev:
                out["records"].append(prev[bid])
            continue
        prep = f"cnstudy-prep/{bid}:latest"
        # 重试三次：docker 的瞬时故障会让 inspect 失败，从而静默回退到没装工具链的
        # 原始镜像，表现为「解释器候选 0 个」——看起来像基座没有 Python，实为基础设施抖动。
        found = False
        for attempt in range(5):
            if sh(f"docker image inspect {prep}", timeout=60)["exit_code"] == 0:
                found = True
                break
            # 退避重试：无延迟的连续重试会全部落在同一个故障窗口里，等于没重试。
            # 本仓库已三次被 docker 的瞬时故障污染数据（audit 第 10 条与本条）。
            time.sleep(5 * (attempt + 1))
        use = prep if found else image
        if not found:
            print(f"    警告：未找到 prep 镜像 {prep}，回退到 {image}", flush=True)
        print(f"\n=== {bid}  ({use})", flush=True)

        # 找一个可用解释器：优先 Py_ENABLE_SHARED=1 的
        pick = run_in(use, r'''
          for p in python3.11 python3.12 /opt/python/cp39-cp39/bin/python3 python3; do
            command -v "$p" >/dev/null 2>&1 || [ -x "$p" ] || continue
            s=$("$p" -c 'import sysconfig;print(sysconfig.get_config_var("Py_ENABLE_SHARED"))' 2>/dev/null)
            v=$("$p" -c 'import sys;print("%d.%d"%sys.version_info[:2])' 2>/dev/null)
            printf 'CAND|%s|%s|%s\n' "$p" "$v" "$s"
          done
        ''', entrypoint="bash", timeout=240)
        cands = []
        for line in pick["stdout"].splitlines():
            if line.startswith("CAND|"):
                _, path, ver, shared = (line.split("|") + [""] * 4)[:4]
                cands.append({"path": path, "version": ver, "shared": shared})
        chosen = next((c for c in cands if c["shared"] == "1"), cands[0] if cands else None)
        print(f"    解释器候选 {len(cands)} 个，选用 "
              f"{chosen['path'] if chosen else '无'} "
              f"(shared={chosen['shared'] if chosen else '-'})", flush=True)

        rec = {"base_id": bid, "image": image, "probed_image": use,
               "digest": image_digest(use), "interpreter_candidates": cands,
               "chosen_interpreter": chosen, "variants": {}}

        if not chosen:
            out["records"].append(rec)
            continue

        for name, script in VARIANTS.items():
            s = script.replace("{py}", chosen["path"])
            scan = SCAN.replace('D="$1"', 'D="/tmp/dist/v"')
            r = run_in(use, s + "\n" + scan,
                       entrypoint="bash", timeout=3600,
                       mounts=[(str(SRC), "/src")])
            v: dict = {"exit_code": r["exit_code"], "elves": [], "dists": [],
                       "stdout_tail": r["stdout"][-2500:],
                       "stderr_tail": r["stderr"][-1200:]}
            for line in r["stdout"].splitlines():
                t = line.strip()
                if t.startswith("ELF|"):
                    _, f, g, x, ab = (t.split("|") + [""] * 5)[:5]
                    v["elves"].append({"file": f, "glibc_max": g, "glibcxx_max": x,
                                       "cxxabi_max": ab})
                elif t.startswith("DIST="):
                    v["dists"].append(t[5:])
                elif t.startswith(("N_ELF=", "REAL_GLIBC_MAX=", "REAL_GLIBCXX_MAX=",
                                   "REAL_CXXABI_MAX=",
                                   "PYVER=", "PYI=", "DEPVER=", "DLFAIL=")):
                    k, _, val = t.partition("=")
                    v[k.lower()] = val
                elif t in ("BUILD_FAIL", "DEPS_FAIL", "EXT_FAIL"):
                    v["failure_stage"] = t
            rec["variants"][name] = v
            print(f"    {name:10s} exit={r['exit_code']:<4} "
                  f"ELF={v.get('n_elf','-'):<4} "
                  f"真实地板 glibc={v.get('real_glibc_max','-')} "
                  f"glibcxx={v.get('real_glibcxx_max','-')}", flush=True)
        out["records"].append(rec)

    write_json("raw/d7_py_real_floor.json", out)
    print("\nwrote raw/d7_py_real_floor.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
