#!/usr/bin/env python3
"""采集脚本共用的最小工具层。

设计意图。本仓库的证据链要求「每一次容器执行的原始输出都能被追溯」，因此这里的
run_docker() 不做任何输出裁剪或规整，原样返回 stdout / stderr / 退出码，由调用方
整体落盘。任何清洗都发生在 analyze.py，而不是采集阶段。
"""
from __future__ import annotations

import hashlib
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = json.loads((ROOT / "config" / "images.json").read_text(encoding="utf-8"))

# 本机 docker 为 rootless，且 ~/.docker/config.json 里带一个会失效的 LAN 代理地址。
# 中国大陆 registry（cr.kylinos.cn）必须直连，Docker Hub 必须走代理。
PROXY = "http://127.0.0.1:17777"
NO_PROXY_HOSTS = "cr.kylinos.cn,archive.kylinos.cn,pkg.loongnix.cn,cr.loongnix.cn,registry.uniontech.com"


def sh(cmd: str, timeout: int = 600, env_extra: dict | None = None) -> dict:
    """执行 shell 命令，原样返回三元组。不抛异常——失败也是数据。"""
    env = os.environ.copy()
    env.setdefault("https_proxy", PROXY)
    env.setdefault("http_proxy", PROXY)
    env["no_proxy"] = NO_PROXY_HOSTS
    env["NO_PROXY"] = NO_PROXY_HOSTS
    if env_extra:
        env.update(env_extra)
    t0 = time.time()
    try:
        # errors="replace"：厂商站点会返回非 UTF-8 字节（GBK 页面、二进制片段），
        # 采集阶段不能因为解码失败而丢掉整条记录。
        p = subprocess.run(
            cmd, shell=True, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout, env=env
        )
        return {
            "cmd": cmd,
            "exit_code": p.returncode,
            "stdout": p.stdout,
            "stderr": p.stderr,
            "timed_out": False,
            "wall_s": round(time.time() - t0, 3),
        }
    except subprocess.TimeoutExpired as e:
        return {
            "cmd": cmd,
            "exit_code": None,
            "stdout": (e.stdout or b"").decode("utf-8", "replace")
            if isinstance(e.stdout, bytes)
            else (e.stdout or ""),
            "stderr": (e.stderr or b"").decode("utf-8", "replace")
            if isinstance(e.stderr, bytes)
            else (e.stderr or ""),
            "timed_out": True,
            "wall_s": round(time.time() - t0, 3),
        }


def docker_pull(image: str, timeout: int = 900) -> dict:
    return sh(f"docker pull -q {shlex.quote(image)}", timeout=timeout)


def image_digest(image: str) -> str | None:
    r = sh(
        "docker inspect --format '{{index .RepoDigests 0}}' " + shlex.quote(image),
        timeout=60,
    )
    if r["exit_code"] == 0 and "@" in r["stdout"]:
        return r["stdout"].strip().split("@", 1)[1]
    return None


def image_created(image: str) -> str | None:
    r = sh("docker inspect --format '{{.Created}}' " + shlex.quote(image), timeout=60)
    return r["stdout"].strip() or None if r["exit_code"] == 0 else None


def run_in(image: str, script: str, mounts: list[tuple[str, str]] | None = None,
           entrypoint: str = "sh", timeout: int = 180, extra: str = "") -> dict:
    """在 image 里执行 script。mounts 为 (host, container) 列表。"""
    m = " ".join(f"-v {shlex.quote(h)}:{shlex.quote(c)}" for h, c in (mounts or []))
    cmd = (
        f"docker run --rm {m} {extra} --entrypoint {entrypoint} "
        f"{shlex.quote(image)} -c {shlex.quote(script)}"
    )
    return sh(cmd, timeout=timeout)


def exec_artifact(image: str, host_dir: str, rel_path: str, timeout: int = 180) -> dict:
    """把 host_dir 挂到 /a，直接以 artifact 为 entrypoint 运行。

    刻意不经过 shell：这样 exit code 与错误信息就是内核 / 动态链接器的原始反馈，
    而不是 shell 的转述。缺失解释器会得到 docker 的 exec 失败，缺失符号会得到
    ld.so 的诊断，两者可区分。
    """
    cmd = (
        f"docker run --rm -v {shlex.quote(host_dir)}:/a "
        f"--entrypoint {shlex.quote('/a/' + rel_path)} {shlex.quote(image)}"
    )
    return sh(cmd, timeout=timeout)


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json(rel: str, obj) -> Path:
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=False) + "\n",
                 encoding="utf-8")
    return p


def load_json(rel: str):
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def utcnow() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# 容器内探测脚本：只用 POSIX sh + coreutils，因为 micro 档镜像没有 bash/python。
ABI_PROBE = r'''
set -u
name="?"; vid="?"; idd="?"
if [ -r /etc/os-release ]; then
  name=$(. /etc/os-release 2>/dev/null; printf %s "${PRETTY_NAME:-?}")
  vid=$(. /etc/os-release 2>/dev/null; printf %s "${VERSION_ID:-?}")
  idd=$(. /etc/os-release 2>/dev/null; printf %s "${ID:-?}")
fi
printf 'OSREL_PRETTY=%s\n' "$name"
printf 'OSREL_ID=%s\n' "$idd"
printf 'OSREL_VERSION_ID=%s\n' "$vid"
printf 'UNAME_M=%s\n' "$(uname -m 2>/dev/null || echo '?')"

gl="?"
if command -v getconf >/dev/null 2>&1; then
  gl=$(getconf GNU_LIBC_VERSION 2>/dev/null | awk '{print $2}')
fi
if [ "$gl" = "?" ] || [ -z "$gl" ]; then
  for l in /lib64/libc.so.6 /lib/x86_64-linux-gnu/libc.so.6 /usr/lib64/libc.so.6; do
    [ -e "$l" ] && { gl=$("$l" 2>/dev/null | head -1 | grep -oE '[0-9]+\.[0-9]+' | head -1); break; }
  done
fi
printf 'GLIBC=%s\n' "${gl:-?}"

if command -v ldd >/dev/null 2>&1; then
  printf 'LDD_FIRSTLINE=%s\n' "$(ldd --version 2>/dev/null | head -1)"
fi

L=$(ls /usr/lib64/libstdc++.so.6.0.* /usr/lib/*/libstdc++.so.6.0.* 2>/dev/null | head -1)
if [ -n "$L" ]; then
  printf 'LIBSTDCXX_SONAME=%s\n' "$(basename "$L")"
  printf 'GLIBCXX_MAX=%s\n' "$(grep -ao 'GLIBCXX_3\.4\.[0-9]*' "$L" | sort -V | tail -1)"
  printf 'CXXABI_MAX=%s\n' "$(grep -ao 'CXXABI_1\.3\.[0-9]*' "$L" | sort -V | tail -1)"
else
  printf 'LIBSTDCXX_SONAME=absent\n'
fi

C=$(ls /lib64/libc.so.6 /lib/x86_64-linux-gnu/libc.so.6 /usr/lib64/libc.so.6 2>/dev/null | head -1)
[ -n "$C" ] && printf 'GLIBC_SYMVER_MAX=%s\n' "$(grep -ao 'GLIBC_2\.[0-9]*' "$C" | sort -V | tail -1)"

printf 'PKGFMT=%s\n' "$( { command -v rpm >/dev/null 2>&1 && printf rpm; } ; { command -v dpkg >/dev/null 2>&1 && printf deb; } ; printf '' )"
printf 'HAS_LD_LOONGARCH=%s\n' "$(ls /lib64/ld-linux-loongarch*.so.1 2>/dev/null | head -1)"
printf 'PYTHON3=%s\n' "$(python3 --version 2>&1 | head -1)"
printf 'GCC=%s\n' "$(gcc --version 2>&1 | head -1)"
'''
