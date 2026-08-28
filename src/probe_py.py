"""Python 侧被试：将由 PyInstaller 打成 onefile 可执行文件。

刻意引入 ssl 与 ctypes：前者会把 libssl / libcrypto 拖进依赖闭包，后者会在运行期
dlopen libc，两者都是 PyInstaller 产物在异构发行版上最常见的失败入口。
"""
import ctypes
import ctypes.util
import json
import platform
import ssl
import sys


def main() -> int:
    libc_name = ctypes.util.find_library("c")
    libc = ctypes.CDLL(libc_name) if libc_name else None
    payload = {
        "py": sys.version.split()[0],
        "machine": platform.machine(),
        "ssl": ssl.OPENSSL_VERSION.split()[1] if ssl.OPENSSL_VERSION else "?",
        "libc_found": bool(libc),
        "json_roundtrip": json.loads(json.dumps({"a": [1, 2, 3]}))["a"][-1],
    }
    print("PROBE_PY ok " + json.dumps(payload, sort_keys=True, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
