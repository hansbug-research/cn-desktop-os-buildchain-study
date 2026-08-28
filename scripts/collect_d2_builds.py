#!/usr/bin/env python3
"""D2：在每个构建基座上编出四类被试产物，并记录产物自身的 ABI 需求。

四类被试对应四条主流构建链：
  c        C，只用 C89 库函数 + libm + libdl
  cxx_cons C++，只用 C++11 设施
  cxx_fs   C++17 std::filesystem —— 现实中最常见的「升级标准即抬高 ABI 地板」入口
  rust     Rust，默认 x86_64-unknown-linux-gnu，动态链接 glibc
  py       PyInstaller onefile，刻意引入 ssl 与 ctypes

对每个产物记录：编译器版本、产物 SHA-256、大小、readelf 解出的 PT_INTERP、
以及 .dynstr 里出现的 GLIBC_* / GLIBCXX_* / CXXABI_* 符号版本上限。后者是判定
「这个产物能跑在哪些系统上」的唯一依据，全部由容器内工具算出并逐字落盘。

用法：python3 scripts/collect_d2_builds.py [--only BASE_ID,...] [--langs c,cxx_fs,...]
"""
from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

from lib import (CONFIG, ROOT, docker_pull, image_digest, run_in, sh,
                 sha256_file, utcnow, write_json)

SRC = ROOT / "src"
ART = ROOT / "artifacts"

# 产物自身 ABI 需求的提取脚本。刻意用 grep 扫 .dynstr 而不是 readelf --version-info，
# 因为 micro 档与 manylinux 镜像里 binutils 不一定齐全，而 grep 到处都有。
SYMS = r'''
f="$1"
printf 'SIZE=%s\n' "$(wc -c < "$f")"
printf 'GLIBC_MAX=%s\n' "$(grep -ao 'GLIBC_2\.[0-9.]*[0-9]' "$f" | sort -V | tail -1)"
printf 'GLIBCXX_MAX=%s\n' "$(grep -ao 'GLIBCXX_3\.4\.[0-9]*' "$f" | sort -V | tail -1)"
printf 'CXXABI_MAX=%s\n' "$(grep -ao 'CXXABI_1\.3\.[0-9]*' "$f" | sort -V | tail -1)"
printf 'GLIBC_ALL=%s\n' "$(grep -ao 'GLIBC_2\.[0-9.]*[0-9]' "$f" | sort -Vu | tr '\n' ' ')"
printf 'GLIBCXX_ALL=%s\n' "$(grep -ao 'GLIBCXX_3\.4\.[0-9]*' "$f" | sort -Vu | tr '\n' ' ')"
if command -v readelf >/dev/null 2>&1; then
  printf 'INTERP=%s\n' "$(readelf -l "$f" 2>/dev/null | grep -o '/lib[^]]*' | head -1)"
  printf 'NEEDED=%s\n' "$(readelf -d "$f" 2>/dev/null | grep NEEDED | sed 's/.*\[\(.*\)\]/\1/' | tr '\n' ' ')"
  printf 'ELFTYPE=%s\n' "$(readelf -h "$f" 2>/dev/null | awk '/Type:/{print $2}')"
fi
'''

# 各基座上准备编译器的命令。设计原则：优先用基座自带的工具链，需要装的一律记录下来。
PREP = {
    "prepped": "true",   # 已由 prepare_base() 固化工具链并 commit 成镜像
    "manylinux": "true",  # manylinux 自带 gcc-toolset 与多版本 CPython
    "rocky": (
        "dnf install -y -q python3.11 python3.11-devel python3.11-pip gcc gcc-c++ "
        "  make binutils findutils tar gzip which >/dev/null 2>&1; "
        "command -v curl >/dev/null 2>&1 || dnf install -y -q curl >/dev/null 2>&1; true"
    ),
    "ubuntu": (
        "export DEBIAN_FRONTEND=noninteractive; "
        "apt-get update -qq >/dev/null 2>&1 && "
        "apt-get install -y -qq build-essential python3 python3-pip python3-venv "
        "binutils curl ca-certificates >/dev/null 2>&1; true"
    ),
}

BUILD_CMDS = {
    "c":        "{cc} -O2 -o /out/{out} /src/probe_c.c -lm -ldl",
    "cxx_cons": "{cxx} -O2 -std=c++11 -o /out/{out} /src/probe_cxx_conservative.cpp",
    # cxx_fs 做两次尝试：先按现代 gcc 的写法直接编，失败再补 -lstdc++fs。
    # gcc 7 与 gcc 8 把 std::filesystem 放在独立的 libstdc++fs.a 里，必须显式链接；
    # 不区分这两种情形，会把「构建配置不对」误判成「基座不支持 C++17」。
    # 实际用了哪条路径记录在 link_variant 字段，是报告里区分二者的依据。
    "cxx_fs":   ("{cxx} -O2 -std=c++17 -o /out/{out} /src/probe_cxx_fs.cpp"
                 " || {cxx} -O2 -std=c++17 -o /out/{out} /src/probe_cxx_fs.cpp -lstdc++fs"),
}

LANGS = ["c", "cxx_cons", "cxx_fs", "rust", "py", "py_native", "py_wheels"]

# PyInstaller 三类被试共用的 venv 准备。刻意不加 --no-binary，因为「pip 会挑哪个
# manylinux 标签的 wheel」本身就是被观测对象。
VENV_PREP = (
    "PY={py}; "
    "$PY -m venv /tmp/venv >/dev/null 2>&1 || "
    "  { $PY -m pip install --quiet virtualenv >/dev/null 2>&1 && "
    "    $PY -m virtualenv /tmp/venv >/dev/null 2>&1; }; "
    ". /tmp/venv/bin/activate; "
    "python -m pip install --quiet --upgrade pip setuptools wheel >/dev/null 2>&1; "
    "python -c 'import sys;print(\"PYVER=\"+sys.version.split()[0])'; "
)


def prepare_base(image: str, family: str, base_id: str) -> dict:
    """把 PREP（装编译器/Python）做一次，commit 成中间镜像供后续所有构建复用。

    为什么要这一步：PREP 里的 apt-get install build-essential 在 ubuntu 基座上要几分钟，
    如果每个语言都重跑一遍，整轮采集会从十几分钟变成两个多小时。更重要的是——每次
    apt 解析到的包版本可能不同，那样同一基座下不同语言的产物就不再共享同一个工具链，
    整个对照失去意义。commit 成镜像后，所有语言共享同一份已固定的工具链。
    """
    prep_tag = f"cnstudy-prep/{base_id}:latest"
    cname = f"cnstudy_prep_{base_id}"
    sh(f"docker rm -f {cname}", timeout=60)
    # 一次性做完：系统编译器 + rustup 稳定版。rustup 也在这里装，否则每个语言重装一遍，
    # 且不同语言可能拿到不同的 rustc 版本。
    prep_script = (
        PREP[family] + "; "
        "export CARGO_HOME=/opt/cargo RUSTUP_HOME=/opt/rustup; "
        "if ! command -v rustc >/dev/null 2>&1; then "
        "  curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs -o /tmp/ru.sh "
        "    && sh /tmp/ru.sh -y --profile minimal --default-toolchain stable "
        "       >/tmp/rustup.log 2>&1; "
        "fi; "
        "gcc --version >/dev/null 2>&1; "
        "/opt/cargo/bin/rustc --version 2>/dev/null || true"
    )
    r = sh(
        f"docker run --name {cname} --entrypoint bash {image} -c "
        + __import__("shlex").quote(prep_script),
        timeout=3000,
    )
    c = sh(f"docker commit {cname} {prep_tag}", timeout=300)
    sh(f"docker rm -f {cname}", timeout=60)
    return {"prep_image": prep_tag if c["exit_code"] == 0 else image,
            "committed": c["exit_code"] == 0,
            "prep_exit": r["exit_code"],
            "prep_stdout_tail": r["stdout"][-400:],
            "prep_stderr_tail": r["stderr"][-600:],
            "commit_stdout": c["stdout"].strip(),
            "prep_script_installs": ["system toolchain via PREP", "rustup stable -> /opt/cargo"]}


def find_toolchain(image: str, family: str) -> dict:
    """在基座里定位可用的 cc / c++ / python3，并记下它们的版本。"""
    script = (
        PREP[family] + "; "
        r'''
        for c in gcc cc clang; do command -v $c >/dev/null 2>&1 && { echo "CC=$c"; break; }; done
        for c in g++ c++ clang++; do command -v $c >/dev/null 2>&1 && { echo "CXX=$c"; break; }; done
        echo "CC_VER=$(gcc --version 2>/dev/null | head -1)"
        echo "CXX_VER=$(g++ --version 2>/dev/null | head -1)"
        echo "LD_VER=$(ld --version 2>/dev/null | head -1)"
        for p in /opt/python/cp39-cp39/bin/python3 /opt/python/cp38-cp38/bin/python3 \
                 python3.11 python3.12 python3; do
          [ -x "$p" ] || command -v "$p" >/dev/null 2>&1 || continue
          echo "PY=$p"; echo "PY_VER=$($p --version 2>&1)"; break
        done
        echo "CARGO=$(command -v cargo 2>/dev/null)"
        echo "RUSTC_VER=$(rustc --version 2>/dev/null)"
        '''
    )
    r = run_in(image, script, entrypoint="bash", timeout=900)
    kv = {}
    for line in r["stdout"].splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    kv["_prep_exit"] = r["exit_code"]
    kv["_prep_stderr_tail"] = r["stderr"][-500:]
    return kv


def build_native(image: str, family: str, base_id: str, lang: str, tc: dict) -> dict:
    out_name = f"{base_id}__{lang}"
    outdir = ART / base_id
    outdir.mkdir(parents=True, exist_ok=True)
    cc = tc.get("CC", "gcc")
    cxx = tc.get("CXX", "g++")
    cmd = BUILD_CMDS[lang].format(cc=cc, cxx=cxx, out=out_name)
    script = f"{PREP[family]}; set -x; {cmd}"
    r = run_in(image, script, entrypoint="bash", timeout=900,
               mounts=[(str(SRC), "/src"), (str(outdir), "/out")])
    rec = {"lang": lang, "build_cmd": cmd, "build_exit": r["exit_code"],
           "build_stderr_tail": r["stderr"][-1500:], "artifact": None}
    if lang == "cxx_fs":
        # set -x 会把两次尝试都回显到 stderr；出现第二条即说明第一次失败、
        # 需要显式链接 libstdc++fs 才能通过。
        rec["link_variant"] = ("needs_lstdcxxfs" if "-lstdc++fs" in r["stderr"]
                               else "plain")
    p = outdir / out_name
    if r["exit_code"] == 0 and p.exists():
        rec["artifact"] = {"path": f"artifacts/{base_id}/{out_name}",
                           "sha256": sha256_file(p), "bytes": p.stat().st_size}
        rec["symbols"] = extract_symbols(image, family, base_id, out_name)
    return rec


def build_rust(image: str, family: str, base_id: str, tc: dict) -> dict:
    out_name = f"{base_id}__rust"
    outdir = ART / base_id
    outdir.mkdir(parents=True, exist_ok=True)
    # 基座都不自带 Rust，统一用 rustup 装稳定版；装不上就如实记录失败。
    script = (
        PREP[family] + "; set -e; "
        "export PATH=/opt/cargo/bin:$PATH CARGO_HOME=/opt/cargo RUSTUP_HOME=/opt/rustup; "
        "rustc --version; "
        f"rustc -O -o /out/{out_name} /src/probe_rust.rs"
    )
    r = run_in(image, script, entrypoint="bash", timeout=1800,
               mounts=[(str(SRC), "/src"), (str(outdir), "/out")])
    rec = {"lang": "rust", "build_cmd": "rustc -O (stable via rustup)",
           "build_exit": r["exit_code"], "build_stdout_tail": r["stdout"][-600:],
           "build_stderr_tail": r["stderr"][-1500:], "artifact": None}
    for line in r["stdout"].splitlines():
        if line.startswith("rustc "):
            rec["rustc_version"] = line.strip()
    p = outdir / out_name
    if r["exit_code"] == 0 and p.exists():
        rec["artifact"] = {"path": f"artifacts/{base_id}/{out_name}",
                           "sha256": sha256_file(p), "bytes": p.stat().st_size}
        rec["symbols"] = extract_symbols(image, family, base_id, out_name)
    return rec


def build_py(image: str, family: str, base_id: str, tc: dict) -> dict:
    out_name = f"{base_id}__py"
    outdir = ART / base_id
    outdir.mkdir(parents=True, exist_ok=True)
    py = tc.get("PY", "python3")
    script = (
        PREP[family] + "; set -e; "
        + VENV_PREP.replace("{py}", py) +
        "python -m pip install --quiet pyinstaller >/dev/null; "
        "python -c 'import PyInstaller,sys;print(\"PYINSTALLER=\"+PyInstaller.__version__)'; "
        "cd /tmp && pyinstaller --onefile --clean --log-level WARN "
        f"  --name {out_name} /src/probe_py.py >/tmp/pyi.log 2>&1 || "
        f"  {{ tail -40 /tmp/pyi.log; exit 1; }}; "
        f"cp /tmp/dist/{out_name} /out/{out_name}"
    )
    r = run_in(image, script, entrypoint="bash", timeout=2400,
               mounts=[(str(SRC), "/src"), (str(outdir), "/out")])
    rec = {"lang": "py", "build_cmd": "pyinstaller --onefile",
           "build_exit": r["exit_code"], "build_stdout_tail": r["stdout"][-800:],
           "build_stderr_tail": r["stderr"][-1500:], "artifact": None}
    for line in r["stdout"].splitlines():
        if line.startswith(("PYINSTALLER=", "PYVER=")):
            k, v = line.split("=", 1)
            rec[k.lower()] = v.strip()
    p = outdir / out_name
    if r["exit_code"] == 0 and p.exists():
        rec["artifact"] = {"path": f"artifacts/{base_id}/{out_name}",
                           "sha256": sha256_file(p), "bytes": p.stat().st_size}
        rec["symbols"] = extract_symbols(image, family, base_id, out_name)
    return rec


def build_py_native(image: str, family: str, base_id: str, tc: dict) -> dict:
    """包内自带需编译扩展（raw C API + pybind11 C++17 + Cython）的 PyInstaller 产物。"""
    out_name = f"{base_id}__py_native"
    outdir = ART / base_id
    outdir.mkdir(parents=True, exist_ok=True)
    py = tc.get("PY", "python3")
    script = (
        PREP[family] + "; set -e; "
        + VENV_PREP.replace("{py}", py) +
        "python -m pip install --quiet pybind11 cython pyinstaller >/dev/null; "
        "python -c 'import pybind11,Cython,PyInstaller as P;"
        "print(\"DEPS=pybind11 \"+pybind11.__version__+\" cython \"+Cython.__version__+"
        "\" pyinstaller \"+P.__version__)'; "
        "cp -r /src/nativepkg /tmp/np && cd /tmp/np && "
        # --no-build-isolation：否则 pip 会在隔离环境里构建，venv 里的 pybind11 与
        # Cython 对 setup.py 不可见，两类扩展被 try/except 静默跳过，被试名不符实。
        "python -m pip install --quiet --no-build-isolation . 2>/tmp/ext.log || "
        "  { echo EXT_BUILD_FAILED; tail -30 /tmp/ext.log; exit 1; }; "
        # 必须离开源码目录再 import：留在 /tmp/np 时 Python 会优先命中同名的源码包
        # （其中没有编译好的 .so），得到 ImportError，看起来像扩展没编出来。
        "cd /tmp; "
        "python -c 'from nativepkg import cext;print(\"EXT_C_OK\", cext.fnv1a(\"x\"))'; "
        "python -c 'from nativepkg import pybext;print(\"EXT_PYBIND_OK\")' || echo EXT_PYBIND_MISSING; "
        "python -c 'from nativepkg import cymod;print(\"EXT_CYTHON_OK\")' || echo EXT_CYTHON_MISSING; "
        "pyinstaller --onefile --clean --log-level WARN "
        "  --collect-all nativepkg "
        f"  --name {out_name} /src/probe_py_native.py >/tmp/pyi.log 2>&1 || "
        f"  {{ echo PYI_FAILED; tail -40 /tmp/pyi.log; exit 1; }}; "
        f"cp /tmp/dist/{out_name} /out/{out_name}"
    )
    return _finish_py(image, family, base_id, out_name, outdir, script,
                      "py_native", "pyinstaller --onefile (包内 C/C++/Cython 扩展)")


def build_py_wheels(image: str, family: str, base_id: str, tc: dict) -> dict:
    """依赖第三方 binary wheel（含 Rust 编译产物）的 PyInstaller 产物。"""
    out_name = f"{base_id}__py_wheels"
    outdir = ART / base_id
    outdir.mkdir(parents=True, exist_ok=True)
    py = tc.get("PY", "python3")
    script = (
        PREP[family] + "; set -e; "
        + VENV_PREP.replace("{py}", py) +
        "python -m pip install --quiet pyinstaller >/dev/null; "
        # 逐个装并记录 pip 实际选中的分发件名（wheel 标签 or sdist），这是 ABI 地板的来源
        "for pkg in numpy lxml cryptography pydantic; do "
        "  python -m pip download --quiet --no-deps -d /tmp/dl $pkg >/dev/null 2>&1 || true; "
        "done; "
        "ls /tmp/dl 2>/dev/null | sed 's/^/DIST=/'; "
        "python -m pip install --quiet numpy lxml cryptography pydantic 2>/tmp/pipdep.log || "
        "  { echo DEPS_INSTALL_FAILED; tail -40 /tmp/pipdep.log; exit 1; }; "
        "python -c \"import numpy,lxml.etree,cryptography,pydantic;"
        "print('DEPVER=numpy '+numpy.__version__+' cryptography '+cryptography.__version__+"
        "' pydantic '+pydantic.VERSION)\"; "
        "cd /tmp && pyinstaller --onefile --clean --log-level WARN "
        "  --collect-all numpy --collect-all lxml --collect-all cryptography "
        "  --collect-all pydantic --collect-all pydantic_core "
        f"  --name {out_name} /src/probe_py_wheels.py >/tmp/pyi.log 2>&1 || "
        f"  {{ echo PYI_FAILED; tail -40 /tmp/pyi.log; exit 1; }}; "
        f"cp /tmp/dist/{out_name} /out/{out_name}"
    )
    return _finish_py(image, family, base_id, out_name, outdir, script,
                      "py_wheels", "pyinstaller --onefile (numpy/lxml/cryptography/pydantic)")


def _finish_py(image, family, base_id, out_name, outdir, script, lang, cmd_desc) -> dict:
    r = run_in(image, script, entrypoint="bash", timeout=3600,
               mounts=[(str(SRC), "/src"), (str(outdir), "/out")])
    rec = {"lang": lang, "build_cmd": cmd_desc, "build_exit": r["exit_code"],
           "build_stdout_tail": r["stdout"][-2500:],
           "build_stderr_tail": r["stderr"][-1500:], "artifact": None,
           "dists_seen": [], "ext_status": []}
    for line in r["stdout"].splitlines():
        s = line.strip()
        if s.startswith("DIST="):
            rec["dists_seen"].append(s[5:])
        elif s.startswith(("EXT_", "DEPS=", "DEPVER=", "PYVER=")):
            rec["ext_status"].append(s)
    p = outdir / out_name
    if r["exit_code"] == 0 and p.exists():
        rec["artifact"] = {"path": f"artifacts/{base_id}/{out_name}",
                           "sha256": sha256_file(p), "bytes": p.stat().st_size}
        rec["symbols"] = extract_symbols(image, family, base_id, out_name)
    return rec


def extract_symbols(image: str, family: str, base_id: str, out_name: str) -> dict:
    outdir = ART / base_id
    r = run_in(image, f"{SYMS}", entrypoint="bash", timeout=180,
               mounts=[(str(outdir), "/out")],
               extra="")
    # SYMS 需要参数；改为直接内联路径
    script = SYMS.replace('f="$1"', f'f="/out/{out_name}"')
    r = run_in(image, script, entrypoint="bash", timeout=180,
               mounts=[(str(outdir), "/out")])
    kv = {}
    for line in r["stdout"].splitlines():
        if "=" in line:
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()
    kv["_exit"] = r["exit_code"]
    return kv


def main() -> int:
    only = None
    if "--only" in sys.argv:
        only = set(sys.argv[sys.argv.index("--only") + 1].split(","))
    langs = LANGS
    if "--langs" in sys.argv:
        langs = sys.argv[sys.argv.index("--langs") + 1].split(",")

    merge = "--merge" in sys.argv
    prev = {}
    if merge and (ROOT / "raw" / "d2_builds.json").exists():
        old = json.loads((ROOT / "raw" / "d2_builds.json").read_text(encoding="utf-8"))
        prev = {r["base_id"]: r for r in old["records"]}
        print(f"merge 模式：已有 {len(prev)} 个基座的记录，"
              f"本轮只跑 {langs} 并合并\n", flush=True)

    out = {"collected_at": utcnow(), "langs": langs, "records": []}
    if merge:
        out["merged_from"] = {"prev_collected_at": old.get("collected_at"),
                              "prev_langs": old.get("langs")}
    for spec in CONFIG["bases"]:
        if only and spec["id"] not in only:
            # merge 模式下必须把未选中的基座原样带过去，否则一次针对单个基座的补跑
            # 会把其余基座整体抹掉（本仓库真实发生过，成功构建从 39 掉到 7）。
            if merge and spec["id"] in prev:
                out["records"].append(prev[spec["id"]])
            continue
        bid, image, family = spec["id"], spec["image"], spec["family"]
        print(f"\n=== base {bid}  {image}", flush=True)
        docker_pull(image)
        prep = prepare_base(image, family, bid)
        build_image = prep["prep_image"]
        build_family = "prepped" if prep.get("committed") else family
        if prep.get("committed"):
            print(f"    prep 已固化为 {build_image}", flush=True)
        tc = find_toolchain(build_image, build_family)
        print(f"    CC={tc.get('CC_VER','?')[:60]}  PY={tc.get('PY_VER','?')}",
              flush=True)
        rec = {"base_id": bid, "image": image, "family": family,
               "digest": image_digest(image), "prep": prep,
               "toolchain": tc, "builds": []}
        if merge and bid in prev:
            rec["builds"] = [b for b in prev[bid]["builds"]
                             if b["lang"] not in langs]
            rec["toolchain"] = prev[bid].get("toolchain", tc)
        for lang in langs:
            print(f"    build {lang} ...", end="", flush=True)
            if lang == "rust":
                b = build_rust(build_image, build_family, bid, tc)
            elif lang == "py":
                b = build_py(build_image, build_family, bid, tc)
            elif lang == "py_native":
                b = build_py_native(build_image, build_family, bid, tc)
            elif lang == "py_wheels":
                b = build_py_wheels(build_image, build_family, bid, tc)
            else:
                b = build_native(build_image, build_family, bid, lang, tc)
            ok = b["build_exit"] == 0 and b.get("artifact")
            s = b.get("symbols", {})
            print(f" {'ok' if ok else 'FAIL'}  "
                  f"{s.get('GLIBC_MAX','-')} / {s.get('GLIBCXX_MAX','-')}", flush=True)
            rec["builds"].append(b)
        out["records"].append(rec)

    write_json("raw/d2_builds.json", out)
    print("\nwrote raw/d2_builds.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
