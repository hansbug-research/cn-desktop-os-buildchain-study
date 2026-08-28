#!/usr/bin/env python3
"""D4：厂商资源可获得性审计——registry、软件源、ISO 三类端点的实测结果。

这一组数据回答的是「工程上拿不拿得到」，而不是「官网说不说有」。因此每一条都记录
HTTP 状态码、Content-Length、Last-Modified 与响应头片段，而不是网页文案。

三类端点：
  registry  厂商容器镜像仓：/v2/ 探活、匿名 token 流程、Harbor / Quay 的公开 API
  repo      软件源：Release / repomd.xml 是否匿名可读，以及能否取到 libc6 / glibc 包
  iso       安装介质：HEAD 或 Range GET 能否匿名取到字节

刻意区分「不可达」与「被拒绝」：前者是网络位置问题（本机在境外出口），后者是策略问题。
两者都记录，并在 verdict 字段里标明依据。

用法：python3 scripts/collect_d4_availability.py
"""
from __future__ import annotations

import json
import sys

from lib import sh, utcnow, write_json

CURL = "curl -sS -o /dev/null --max-time {t} -w '%{{http_code}}|%{{size_download}}|%{{time_total}}'"


def head(url: str, timeout: int = 30, extra: str = "") -> dict:
    """HEAD 探活。返回状态码与响应头。"""
    r = sh(f"curl -sSIL --max-time {timeout} {extra} -w '\\n__EFF__%{{url_effective}}' "
           + json.dumps(url), timeout=timeout + 20)
    code = None
    for line in r["stdout"].splitlines():
        if line.upper().startswith("HTTP/"):
            parts = line.split()
            if len(parts) >= 2 and parts[1].isdigit():
                code = int(parts[1])
    eff = r["stdout"].rpartition("__EFF__")[2].strip() or None
    return {"url": url, "final_url": eff, "method": "HEAD(-L)", "http_code": code,
            "headers": r["stdout"][:1500], "curl_exit": r["exit_code"],
            "stderr": r["stderr"][-400:], "wall_s": r["wall_s"]}


def range_get(url: str, nbytes: int = 1048575, timeout: int = 90) -> dict:
    """Range GET 前 1 MiB，确认真的能取到字节（而不只是 HEAD 通）。"""
    r = sh(
        f"curl -sSL --max-time {timeout} -r 0-{nbytes} -o /tmp/_d4chunk.bin "
        f"-w '%{{http_code}}|%{{size_download}}' " + json.dumps(url),
        timeout=timeout + 30,
    )
    code, size = (r["stdout"].split("|") + ["", ""])[:2]
    magic = sh("dd if=/tmp/_d4chunk.bin bs=1 skip=32769 count=5 2>/dev/null | od -c | head -1",
               timeout=30)
    return {"url": url, "method": f"GET range 0-{nbytes}", "http_code": code,
            "bytes": size, "iso9660_magic_at_32769": magic["stdout"].strip(),
            "curl_exit": r["exit_code"], "stderr": r["stderr"][-400:]}


def get_text(url: str, timeout: int = 60, maxlen: int = 2500) -> dict:
    r = sh(f"curl -sSL --max-time {timeout} -w '\\n__CODE__%{{http_code}}' " + json.dumps(url),
           timeout=timeout + 20)
    body, _, code = r["stdout"].rpartition("__CODE__")
    return {"url": url, "method": "GET", "http_code": code.strip(),
            "body_head": body[:maxlen], "curl_exit": r["exit_code"],
            "stderr": r["stderr"][-400:]}


REGISTRIES = [
    {"id": "cr_kylinos", "vendor": "麒麟软件", "host": "cr.kylinos.cn",
     "probes": [
         ("v2_ping", "https://cr.kylinos.cn/v2/"),
         ("harbor_projects", "https://cr.kylinos.cn/api/v2.0/projects?page_size=50"),
         ("harbor_repos_kylin", "https://cr.kylinos.cn/api/v2.0/projects/kylin/repositories?page_size=100"),
         ("harbor_search_desktop", "https://cr.kylinos.cn/api/v2.0/search?q=desktop"),
         ("harbor_search_ukui", "https://cr.kylinos.cn/api/v2.0/search?q=ukui"),
     ]},
    {"id": "uoscr_chinauos", "vendor": "统信软件", "host": "uoscr.chinauos.com",
     "probes": [
         ("v2_ping", "https://uoscr.chinauos.com/v2/"),
         ("api_projects", "https://uoscr.chinauos.com/api/v2.0/projects?page_size=50"),
         ("api_systeminfo", "https://uoscr.chinauos.com/api/v2.0/systeminfo"),
     ]},
    {"id": "registry_uniontech", "vendor": "统信软件", "host": "registry.uniontech.com",
     "probes": [
         ("v2_ping", "https://registry.uniontech.com/v2/"),
     ]},
    {"id": "cr_loongnix", "vendor": "龙芯中科", "host": "cr.loongnix.cn",
     "probes": [
         ("v2_ping", "https://cr.loongnix.cn/v2/"),
         ("quay_public_repos", "https://cr.loongnix.cn/api/v1/repository?public=true&limit=5"),
     ]},
]

REPOS = [
    {"id": "kylin_desktop_10_1", "vendor": "麒麟软件", "kind": "apt",
     "probes": [
         ("release", "http://archive.kylinos.cn/kylin/KYLIN-ALL/dists/10.1/Release"),
         ("inrelease", "http://archive.kylinos.cn/kylin/KYLIN-ALL/dists/10.1/InRelease"),
         ("release_gpg", "http://archive.kylinos.cn/kylin/KYLIN-ALL/dists/10.1/Release.gpg"),
     ]},
    {"id": "kylin_desktop_11_0", "vendor": "麒麟软件", "kind": "apt",
     "probes": [
         ("release", "http://archive.kylinos.cn/kylin/KYLIN-ALL/dists/11.0/Release"),
         ("inrelease", "http://archive.kylinos.cn/kylin/KYLIN-ALL/dists/11.0/InRelease"),
         ("libc6_deb", "http://archive.kylinos.cn/kylin/KYLIN-ALL/pool/universe/g/glibc/libc6_2.38-1ok6.9k0.5_amd64.deb"),
     ]},
    {"id": "uos_desktop_professional", "vendor": "统信软件", "kind": "apt",
     "probes": [
         ("release_eagle", "https://professional-packages.chinauos.com/desktop-professional/dists/eagle/Release"),
         ("inrelease_eagle", "https://professional-packages.chinauos.com/desktop-professional/dists/eagle/InRelease"),
         ("release_snipe", "https://professional-packages.chinauos.com/desktop-professional-V25/dists/snipe/InRelease"),
         ("home_eagle", "https://home-packages.chinauos.com/home/dists/eagle/Release"),
     ]},
    {"id": "deepin_community", "vendor": "深之度", "kind": "apt",
     "probes": [
         ("release_crimson", "https://community-packages.deepin.com/beige/dists/crimson/Release"),
         ("release_beige", "https://community-packages.deepin.com/beige/dists/beige/Release"),
     ]},
    {"id": "openkylin_public", "vendor": "开放原子", "kind": "apt",
     "probes": [
         ("release_nile", "https://archive.openkylin.top/openkylin/dists/nile/Release"),
         ("release_huanghe_public", "https://archive.openkylin.top/openkylin/dists/huanghe/Release"),
         ("release_huanghe_build", "http://archive.build.openkylin.top/openkylin/dists/huanghe/Release"),
     ]},
    {"id": "loongnix_25", "vendor": "龙芯中科", "kind": "apt",
     "probes": [
         ("release", "http://pkg.loongnix.cn/loongnix/25/dists/loongnix-stable/Release"),
     ]},
    {"id": "kylinsec_mirror", "vendor": "麒麟信安", "kind": "mixed",
     "probes": [
         ("mirrorlist_root", "https://mirrorlists.kylinsec.com.cn/"),
     ]},
]

KYLIN_TRIAL = "https://www.kylinos.cn/support/trial/"


def resolve_kylin_isos() -> dict:
    """从麒麟官方试用页出发，逐级解析到真实 ISO 直链。

    溯源链共三级，全部落盘，避免报告里出现「我从哪儿弄到这个 URL」说不清的情况：
      1) 试用页 HTML         → (产品名, 架构标签, 分享页 token URL)
      2) 分享页 HTML         → 该 token 下的 .iso 文件名
      3) token URL + 文件名  → 直链，再对直链做 HEAD 与 Range GET
    """
    import re as _re

    page = get_text(KYLIN_TRIAL, timeout=60, maxlen=200)
    raw = sh(f"curl -sSL --max-time 60 -o /tmp/_kylin_trial.html -w '%{{http_code}}' "
             + json.dumps(KYLIN_TRIAL), timeout=90)
    html = ""
    try:
        html = open("/tmp/_kylin_trial.html", encoding="utf-8", errors="replace").read()
    except OSError:
        pass

    entries = []
    for blk in _re.split(r"<h2[^>]*>", html)[1:]:
        title = _re.sub(r"\s+", " ", _re.sub(r"<[^>]+>", "", blk.split("</h2>")[0])).strip()
        parts = blk.split("down-item-box", 1)
        if len(parts) < 2:
            continue
        for m in _re.finditer(
            r'href="(https://iso\.kylinos\.cn/[^"]+)"[^>]*class="down-item"><h3>([^<]*)</h3>',
            parts[1][:8000],
        ):
            entries.append({"product": title, "arch_label": m.group(2).strip(),
                            "share_url": m.group(1)})

    # 去重：同一 token 会被多个架构标签复用（说明一个镜像覆盖多颗 CPU）
    by_token: dict[str, dict] = {}
    for e in entries:
        t = e["share_url"]
        by_token.setdefault(t, {"share_url": t, "products": set(), "arch_labels": []})
        by_token[t]["products"].add(e["product"])
        by_token[t]["arch_labels"].append(e["arch_label"])

    resolved = []
    for t, info in by_token.items():
        r = sh(f"curl -sSL --max-time 60 " + json.dumps(t), timeout=90)
        names = sorted(set(_re.findall(r"([A-Za-z0-9._-]+\.iso)", r["stdout"])))
        resolved.append({
            "share_url": t,
            "products": sorted(info["products"]),
            "arch_labels": sorted(set(info["arch_labels"])),
            "share_page_exit": r["exit_code"],
            "iso_filenames": names,
            "direct_urls": [t.rstrip("/") + "/" + n for n in names],
        })

    return {"trial_page": {"url": KYLIN_TRIAL, "http_code": page["http_code"],
                           "bytes": len(html), "curl_code": raw["stdout"]},
            "n_download_entries": len(entries),
            "n_distinct_tokens": len(by_token),
            "resolved": resolved}


ISOS = [
    {"id": "uos_desktop_v25_2500u1_amd64", "vendor": "统信软件",
     "url": "https://cdimage-download.chinauos.com/desktop-professional/2500u1/beta/uos-desktop-25-professional-2500-amd64-202604.iso"},
    {"id": "uos_desktop_v20_1070_amd64", "vendor": "统信软件",
     "url": "https://cdimage-download.chinauos.com/desktop-professional/1070/release/uos-desktop-20-professional-1070-amd64.iso"},
    {"id": "deepin_25_2_0_amd64", "vendor": "深之度",
     "url": "https://cdimage.deepin.com/releases/25.2.0/amd64/deepin-desktop-community-25.2.0-amd64.iso"},
    {"id": "openkylin_3_0_x86", "vendor": "开放原子",
     "url": "https://releases.openkylin.top/3.0/openKylin-Desktop-V3.0-20260827-x86_64.iso"},
    {"id": "loongnix_25_1_loong64_livecd", "vendor": "龙芯中科",
     "url": "http://pkg.loongnix.cn/loongnix/25/isos/Loongnix-25.1/Loongnix-25.1.livecd.kde-loong64.hybrid.iso",
     "note": "路径由 pkg.loongnix.cn 目录逐级列举得到（25 系在 /loongnix/25/isos/，"
             "与 20 系的 /loongnix/isos/ 不同目录树）"},
    {"id": "loongnix_25_1_loong64_dvd", "vendor": "龙芯中科",
     "url": "http://pkg.loongnix.cn/loongnix/25/isos/Loongnix-25.1/Loongnix-25.1-loong64-DLDVD-1.iso"},
    {"id": "loongnix_20_7_loongarch64_kde", "vendor": "龙芯中科",
     "url": "http://pkg.loongnix.cn/loongnix/isos/Loongnix-20.7/Loongnix-20.7.livecd.kde.loongarch64.iso"},
]


def main() -> int:
    out = {"collected_at": utcnow(),
           "vantage": {"note": "本机出口在境外（经本地 v2ray 代理）；中国大陆站点直连，"
                               "代理仅用于 Docker Hub / quay.io 等国际站点。"
                               "凡因网络位置导致的不可达，verdict 记为 unreachable_from_vantage。"},
           "registries": [], "repos": [], "isos": []}

    print("=== registry")
    for reg in REGISTRIES:
        rec = {"id": reg["id"], "vendor": reg["vendor"], "host": reg["host"], "probes": {}}
        for name, url in reg["probes"]:
            r = get_text(url, timeout=40)
            rec["probes"][name] = r
            print(f"  {reg['id']:22s} {name:24s} {r['http_code']}")
        rec["www_authenticate"] = head(f"https://{reg['host']}/v2/", 30)["headers"]
        out["registries"].append(rec)

    print("=== repo")
    for repo in REPOS:
        rec = {"id": repo["id"], "vendor": repo["vendor"], "kind": repo["kind"], "probes": {}}
        for name, url in repo["probes"]:
            r = head(url, timeout=40)
            rec["probes"][name] = r
            print(f"  {repo['id']:26s} {name:24s} {r['http_code']}")
        out["repos"].append(rec)

    print("=== kylin iso 溯源（官方试用页 → 分享页 → 直链）")
    ky = resolve_kylin_isos()
    out["kylin_iso_resolution"] = ky
    print(f"  试用页 {ky['trial_page']['http_code']}，"
          f"{ky['n_download_entries']} 个入口 / {ky['n_distinct_tokens']} 个不同 token")
    # 把解析出的桌面版直链纳入 ISO 实测清单
    for item in ky["resolved"]:
        for u in item["direct_urls"]:
            if "Desktop" not in u:
                continue
            ISOS.append({
                "id": "kylin_" + u.rsplit("/", 1)[-1].replace(".iso", ""),
                "vendor": "麒麟软件",
                "url": u,
                "note": "由 " + KYLIN_TRIAL + " → " + item["share_url"] + " 两级解析得到；"
                        "覆盖架构标签 " + "/".join(item["arch_labels"]),
            })

    print("=== iso")
    for iso in ISOS:
        rec = {"id": iso["id"], "vendor": iso["vendor"], "url": iso["url"],
               "note": iso.get("note")}
        rec["head"] = head(iso["url"], timeout=60)
        rec["range"] = range_get(iso["url"], timeout=120)
        out["isos"].append(rec)
        print(f"  {iso['id']:34s} HEAD={rec['head']['http_code']} "
              f"RANGE={rec['range']['http_code']} bytes={rec['range']['bytes']}")

    write_json("raw/d4_availability.json", out)
    print("\nwrote raw/d4_availability.json")
    return 0


if __name__ == "__main__":
    sys.exit(main())
