"""被试：PyInstaller 打包一个「包内自带需编译扩展」的应用。

三类扩展同时在场：raw CPython C API（C）、pybind11（C++17）、Cython（生成 C）。
它们在构建期由基座的编译器就地编出，因此其 ABI 需求继承构建基座，而不是继承
PyInstaller 或 CPython 本身。这正是「Python 项目其实是 C/C++ 项目」的那一类情形。
"""
import json
import sys

from nativepkg import cext

payload = {"py": sys.version.split()[0], "fnv1a": cext.fnv1a("kylin-uos-deepin")}

try:
    from nativepkg import pybext
    payload["pybind11_sorted"] = pybext.sorted_unique(["b", "a", "b"])
    payload["pybind11_svlen"] = pybext.sv_len("openkylin")
except Exception as e:  # noqa: BLE001
    payload["pybind11_error"] = type(e).__name__

try:
    from nativepkg import cymod
    payload["cython_poly"] = round(cymod.poly_eval(1.01, 50), 6)
except Exception as e:  # noqa: BLE001
    payload["cython_error"] = type(e).__name__

print("PROBE_PY_NATIVE ok " + json.dumps(payload, sort_keys=True, separators=(",", ":")))
