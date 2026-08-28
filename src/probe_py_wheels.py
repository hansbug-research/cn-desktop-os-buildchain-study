"""被试：PyInstaller 打包一个依赖「第三方 binary wheel」的应用。

刻意选四个 ABI 来源不同的依赖：
  numpy        C / Fortran 风格数值扩展，manylinux wheel
  lxml         C 扩展（libxml2 静态并入 wheel）
  cryptography wheel 内含 Rust 编译产物（pyo3 / rust-openssl）
  pydantic     其核心 pydantic-core 同样是 Rust 编译产物

关键机制：pip 会按宿主 glibc 选择 manylinux 标签，因此**产物的 ABI 地板由 wheel
决定，而不只由构建基座的编译器决定**。若某依赖已不再提供足够低的 manylinux 标签，
pip 会退化为源码构建，届时是否成功取决于基座里有没有对应的编译器与 Rust 工具链。
"""
import json
import sys

payload = {"py": sys.version.split()[0]}

import numpy as np  # noqa: E402
payload["numpy"] = np.__version__
payload["numpy_sum"] = float(np.arange(10, dtype=np.float64).sum())

from lxml import etree  # noqa: E402
payload["lxml"] = etree.__version__
payload["lxml_tag"] = etree.fromstring("<os name='kylin'/>").get("name")

import cryptography  # noqa: E402
from cryptography.hazmat.primitives import hashes  # noqa: E402
d = hashes.Hash(hashes.SHA256())
d.update(b"domestic-desktop-os")
payload["cryptography"] = cryptography.__version__
payload["sha256_prefix"] = d.finalize().hex()[:16]

import pydantic  # noqa: E402
class M(pydantic.BaseModel):
    name: str
    ver: int
payload["pydantic"] = pydantic.VERSION
payload["pydantic_ok"] = M(name="uos", ver=25).ver

print("PROBE_PY_WHEELS ok " + json.dumps(payload, sort_keys=True, separators=(",", ":")))
