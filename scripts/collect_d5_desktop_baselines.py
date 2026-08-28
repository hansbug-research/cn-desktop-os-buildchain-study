#!/usr/bin/env python3
"""D5：直接从厂商公开软件源测定**桌面版**的 ABI 基线。

为什么必须有这一组数据。本报告的核心主张是「厂商官方 server 容器镜像可以作为对应
桌面版的兼容性预检代理」。这个主张的两端缺一不可：server 侧由 D1 实测容器得到，
桌面侧则不能靠转述——必须从厂商自己的桌面软件源里把 libc6 / libstdc++6 的版本号
读出来。没有这一组，整份报告就只是一半证据。

方法。对每个可匿名访问的桌面源：
  1) 取 dists/<suite>/Release，记录 Origin / Codename / Architectures / Date；
  2) 逐个 component 取 binary-<arch>/Packages.gz，解出关注包的 Version 字段；
  3) 记录该包所在的 component（实测麒麟 10.1 与 11.0 两个 suite 的 libc6 **都在 universe**，
     只 grep main 会得到假阴性，这个坑必须落盘）。

不可访问的源（例如统信桌面源全部 HTTP 401）同样记录，作为「拿不到」的证据。

用法：python3 scripts/collect_d5_desktop_baselines.py
"""
from __future__ import annotations

import gzip
import io
import re
import sys

from lib import sh, utcnow, write_json

WATCH = ["libc6", "libc-bin", "libstdc++6", "gcc", "g++", "python3",
         "libqt5core5a", "libqt6core6", "ukui-panel", "dde-session-shell",
         "base-files", "linux-libc-dev"]

SOURCES = [
    {"id": "kylin_desktop_v10sp1", "vendor": "麒麟软件",
     "desktop_product": "银河麒麟桌面操作系统 V10 SP1",
     "base": "http://archive.kylinos.cn/kylin/KYLIN-ALL", "suite": "10.1",
     "components": ["main", "universe", "restricted", "multiverse"], "arch": "amd64"},
    {"id": "kylin_desktop_v11", "vendor": "麒麟软件",
     "desktop_product": "银河麒麟桌面操作系统 V11 (2503)",
     "base": "http://archive.kylinos.cn/kylin/KYLIN-ALL", "suite": "11.0",
     "components": ["main", "universe", "restricted", "multiverse", "pty"],
     "arch": "amd64"},
    {"id": "deepin_25_crimson", "vendor": "深之度",
     "desktop_product": "deepin 25",
     "base": "https://community-packages.deepin.com/beige", "suite": "crimson",
     "components": ["main", "commercial", "community"], "arch": "amd64"},
    {"id": "deepin_23_beige", "vendor": "深之度",
     "desktop_product": "deepin 23",
     "base": "https://community-packages.deepin.com/beige", "suite": "beige",
     "components": ["main", "commercial", "community"], "arch": "amd64"},
    {"id": "openkylin_20_nile", "vendor": "开放原子",
     "desktop_product": "openKylin 2.0",
     "base": "https://archive.openkylin.top/openkylin", "suite": "nile",
     "components": ["main", "cross", "pty"], "arch": "amd64"},
    {"id": "openkylin_30_huanghe_public", "vendor": "开放原子",
     "desktop_product": "openKylin 3.0（公开发布档）",
     "base": "https://archive.openkylin.top/openkylin", "suite": "huanghe",
     "components": ["main", "cross", "pty"], "arch": "amd64"},
    {"id": "openkylin_30_huanghe_build", "vendor": "开放原子",
     "desktop_product": "openKylin 3.0（build 档，ISO 与官方容器实际出处）",
     "base": "http://archive.build.openkylin.top/openkylin", "suite": "huanghe",
     "components": ["main", "cross", "pty"], "arch": "amd64"},
    {"id": "loongnix_25_desktop", "vendor": "龙芯中科",
     "desktop_product": "Loongnix 25.1 桌面",
     "base": "http://pkg.loongnix.cn/loongnix/25", "suite": "loongnix-stable",
     "components": ["main"], "arch": "loong64"},
    {"id": "loongnix_20_desktop", "vendor": "龙芯中科",
     "desktop_product": "Loongnix 20.7 桌面",
     "base": "http://pkg.loongnix.cn/loongnix/20", "suite": "DaoXiangHu-stable",
     "components": ["main"], "arch": "loongarch64"},
    {"id": "uos_desktop_professional_eagle", "vendor": "统信软件",
     "desktop_product": "统信 UOS 桌面专业版 V20 (eagle)",
     "base": "https://professional-packages.chinauos.com/desktop-professional",
     "suite": "eagle", "components": ["main"], "arch": "amd64"},
    {"id": "uos_desktop_professional_snipe", "vendor": "统信软件",
     "desktop_product": "统信 UOS 桌面专业版 V25 (snipe)",
     "base": "https://professional-packages.chinauos.com/desktop-professional-V25",
     "suite": "snipe", "components": ["main"], "arch": "amd64"},
]


def fetch_bytes(url: str, timeout: int = 180) -> tuple[int | None, bytes, str]:
    out = "/tmp/_d5blob"
    r = sh(f"curl -sSL --max-time {timeout} -o {out} -w '%{{http_code}}' '{url}'",
           timeout=timeout + 40)
    code = None
    m = re.search(r"(\d{3})\s*$", r["stdout"].strip())
    if m:
        code = int(m.group(1))
    data = b""
    try:
        with open(out, "rb") as f:
            data = f.read()
    except OSError:
        pass
    return code, data, r["stderr"][-300:]


def parse_release(text: str) -> dict:
    out = {}
    for key in ("Origin", "Label", "Suite", "Codename", "Version", "Date",
                "Architectures", "Components", "Description"):
        m = re.search(rf"^{key}:\s*(.+)$", text, re.M)
        if m:
            out[key] = m.group(1).strip()
    return out


def scan_packages(blob: bytes) -> dict:
    """从 Packages(.gz) 里抽 WATCH 里那些包的 Version。返回 {pkg: version}。"""
    try:
        text = gzip.decompress(blob).decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        text = blob.decode("utf-8", "replace")
    found: dict[str, str] = {}
    cur = None
    for line in text.splitlines():
        if line.startswith("Package: "):
            cur = line[9:].strip()
        elif line.startswith("Version: ") and cur in WATCH and cur not in found:
            found[cur] = line[9:].strip()
    return found


def main() -> int:
    out = {"collected_at": utcnow(), "watched_packages": WATCH, "sources": []}
    for src in SOURCES:
        print(f"\n=== {src['id']}  ({src['desktop_product']})", flush=True)
        rec = {**src, "release": None, "release_http": None,
               "components_scanned": {}, "packages": {},
               "package_component_origin": {}, "accessible": False}

        rel_url = f"{src['base']}/dists/{src['suite']}/Release"
        code, blob, err = fetch_bytes(rel_url, 120)
        rec["release_http"] = code
        rec["release_url"] = rel_url
        if code == 200 and blob:
            text = blob.decode("utf-8", "replace")
            rec["release"] = parse_release(text)
            rec["release_bytes"] = len(blob)
            rec["accessible"] = True
            print(f"    Release {code}  Origin={rec['release'].get('Origin')} "
                  f"Codename={rec['release'].get('Codename')} "
                  f"Date={rec['release'].get('Date')}", flush=True)
        else:
            rec["release_error"] = err
            print(f"    Release {code}  —— 不可访问，记录为拿不到", flush=True)
            out["sources"].append(rec)
            continue

        for comp in src["components"]:
            purl = f"{src['base']}/dists/{src['suite']}/{comp}/binary-{src['arch']}/Packages.gz"
            code, blob, err = fetch_bytes(purl, 300)
            rec["components_scanned"][comp] = {"url": purl, "http": code,
                                               "bytes": len(blob)}
            if code != 200 or not blob:
                continue
            got = scan_packages(blob)
            for k, v in got.items():
                if k not in rec["packages"]:
                    rec["packages"][k] = v
                    rec["package_component_origin"][k] = comp
            print(f"    {comp:12s} {code} {len(blob):>10,}B  "
                  f"新增 {len(set(got) - set(rec['packages']) | set(got))} 个关注包",
                  flush=True)

        key = {k: rec["packages"].get(k) for k in
               ("libc6", "libstdc++6", "gcc", "python3")}
        print(f"    → libc6={key['libc6']}  libstdc++6={key['libstdc++6']}  "
              f"gcc={key['gcc']}  python3={key['python3']}", flush=True)
        out["sources"].append(rec)

    write_json("raw/d5_desktop_baselines.json", out)
    print("\nwrote raw/d5_desktop_baselines.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
