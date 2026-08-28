#!/usr/bin/env python3
"""D6：逐基座测定「能不能做 PyInstaller 构建」，并给出失败的机制性原因。

为什么单独一组。D2 里 manylinux 基座的三类 Python 被试全部构建失败，但 D2 只记录了
失败的 stderr 尾部。要把它变成可引用的结论，需要回答的是**为什么**失败——而这个原因
是可以独立探测的：PyInstaller 要求 CPython 以 `--enable-shared` 构建（存在
libpython3.x.so），而 manylinux 提供的解释器全部是静态构建。

本脚本对每个基座逐个解释器记录：版本、`Py_ENABLE_SHARED`、`LDLIBRARY`、
libpython 共享库是否真实存在、以及 PyInstaller 能否被安装并完成一次最小 onefile 构建。
最后一项是判据本身，前几项解释它。

用法：python3 scripts/collect_d6_pyinstaller_feasibility.py
"""
from __future__ import annotations

import sys

from lib import CONFIG, ROOT, docker_pull, image_digest, run_in, sh, utcnow, write_json

ENUM = r'''
found=0
for p in /opt/python/*/bin/python3 /usr/bin/python3.13 /usr/bin/python3.12 \
         /usr/bin/python3.11 /usr/bin/python3.10 /usr/bin/python3 ; do
  [ -x "$p" ] || continue
  v=$("$p" -c 'import sys;print("%d.%d.%d"%sys.version_info[:3])' 2>/dev/null) || continue
  sh=$("$p" -c 'import sysconfig;print(sysconfig.get_config_var("Py_ENABLE_SHARED"))' 2>/dev/null)
  ld=$("$p" -c 'import sysconfig;print(sysconfig.get_config_var("LDLIBRARY"))' 2>/dev/null)
  libdir=$("$p" -c 'import sysconfig;print(sysconfig.get_config_var("LIBDIR"))' 2>/dev/null)
  so=$(ls "$libdir"/libpython*.so* 2>/dev/null | head -1)
  printf 'PY|%s|%s|%s|%s|%s\n' "$p" "$v" "$sh" "$ld" "${so:-none}"
  found=1
done
[ "$found" = 1 ] || printf 'PY|none|||\n'
printf 'ANY_LIBPYTHON_SO=%s\n' "$(find / -name 'libpython3*.so*' -not -path '*/proc/*' 2>/dev/null | head -3 | tr '\n' ' ')"
'''

# 最小 onefile 构建：只有 print，排除依赖解析带来的干扰，判据纯粹是「PyInstaller 能否工作」
SMOKE = r'''
set -u
PY="$1"
"$PY" -m venv /tmp/v >/dev/null 2>&1 || { echo VENV_FAIL; exit 90; }
. /tmp/v/bin/activate
python -m pip install --quiet --upgrade pip setuptools wheel >/dev/null 2>&1
python -m pip install --quiet pyinstaller >/tmp/pip.log 2>&1 || {
  echo PIP_PYINSTALLER_FAIL; tail -6 /tmp/pip.log; exit 91; }
python -c 'import PyInstaller;print("PYINSTALLER_VERSION="+PyInstaller.__version__)'
printf 'print("SMOKE_OK")\n' > /tmp/s.py
cd /tmp && pyinstaller --onefile --clean --log-level WARN --name smoke /tmp/s.py \
  >/tmp/pyi.log 2>&1 || { echo PYINSTALLER_BUILD_FAIL; grep -iE 'error|shared' /tmp/pyi.log | head -4; exit 92; }
/tmp/dist/smoke && echo SMOKE_RUN_OK
'''


def main() -> int:
    out = {"collected_at": utcnow(), "bases": []}
    for spec in CONFIG["bases"]:
        bid, image = spec["id"], spec["image"]
        prep = f"cnstudy-prep/{bid}:latest"
        # 优先用 D2 固化好的 prep 镜像，保证与 D2 的工具链一致
        exists = sh(f"docker image inspect {prep}", timeout=60)["exit_code"] == 0
        use = prep if exists else image
        if not exists:
            docker_pull(image)
        print(f"\n=== {bid}  ({use})", flush=True)

        rec = {"base_id": bid, "image": image, "probed_image": use,
               "used_prep_image": exists, "digest": image_digest(use),
               "interpreters": [], "any_libpython_so": None, "smoke": None}

        r = run_in(use, ENUM, entrypoint="bash", timeout=300)
        rec["enum_exit"] = r["exit_code"]
        rec["enum_raw"] = r["stdout"]
        best = None
        for line in r["stdout"].splitlines():
            if line.startswith("PY|"):
                _, path, ver, shared, ldlib, so = (line.split("|") + [""] * 6)[:6]
                if path == "none":
                    continue
                item = {"path": path, "version": ver, "py_enable_shared": shared,
                        "ldlibrary": ldlib, "libpython_so": so}
                rec["interpreters"].append(item)
                print(f"    {path:38s} py={ver:8s} shared={shared:4s} so={so}",
                      flush=True)
                if shared == "1" and best is None:
                    best = path
            elif line.startswith("ANY_LIBPYTHON_SO="):
                rec["any_libpython_so"] = line.split("=", 1)[1].strip() or None

        rec["n_interpreters"] = len(rec["interpreters"])
        rec["n_shared_interpreters"] = sum(
            1 for i in rec["interpreters"] if i["py_enable_shared"] == "1")
        rec["has_shared_python"] = rec["n_shared_interpreters"] > 0

        cand = best or (rec["interpreters"][0]["path"] if rec["interpreters"] else None)
        if cand:
            sr = run_in(use, SMOKE.replace('PY="$1"', f'PY="{cand}"'),
                        entrypoint="bash", timeout=1800)
            rec["smoke"] = {
                "interpreter": cand,
                "exit_code": sr["exit_code"],
                "stdout": sr["stdout"][-1500:],
                "stderr_tail": sr["stderr"][-800:],
                "pyinstaller_usable": "SMOKE_RUN_OK" in sr["stdout"],
            }
            print(f"    smoke: {'可用' if rec['smoke']['pyinstaller_usable'] else '不可用'}"
                  f"  (exit={sr['exit_code']})", flush=True)
            for line in sr["stdout"].splitlines():
                if line.startswith("PYINSTALLER_VERSION="):
                    rec["smoke"]["pyinstaller_version"] = line.split("=", 1)[1]
                if line.strip() in ("PYINSTALLER_BUILD_FAIL", "PIP_PYINSTALLER_FAIL",
                                    "VENV_FAIL"):
                    rec["smoke"]["failure_stage"] = line.strip()
        out["bases"].append(rec)

    write_json("raw/d6_pyinstaller_feasibility.json", out)
    print("\nwrote raw/d6_pyinstaller_feasibility.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
