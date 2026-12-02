#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""探测源可用性：并发 HEAD/GET 请求，剔除超时或错误的地址。"""
import argparse
import concurrent.futures
import os
import sys
import urllib.request
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from utils import parse_m3u

UA = "Mozilla/5.0 IPTV-TVBOX-Validator/1.0"


def check(url, timeout=8):
    req = urllib.request.Request(url, headers={"User-Agent": UA}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            # 只读少量字节，避免拉完整流
            resp.read(1024)
            return True, resp.status
    except Exception as exc:  # noqa
        return False, str(exc)[:80]


def main():
    ap = argparse.ArgumentParser(description="校验 m3u 源可用性")
    ap.add_argument("m3u", help="待校验的 m3u 文件")
    ap.add_argument("--out", help="输出可用源到新文件")
    ap.add_argument("--workers", type=int, default=20)
    ap.add_argument("--timeout", type=int, default=8)
    args = ap.parse_args()

    with open(args.m3u, "r", encoding="utf-8") as f:
        channels = parse_m3u(f.read())

    print(f"[INFO] 待校验 {len(channels)} 条，并发 {args.workers}")
    ok = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futures = {ex.submit(check, url, args.timeout): (name, url, group)
                   for name, url, group in channels}
        for fut in concurrent.futures.as_completed(futures):
            name, url, group = futures[fut]
            alive, info = fut.result()
            if alive:
                ok.append((name, url, group))

    print(f"[INFO] 可用 {len(ok)} / {len(channels)}")
    if args.out:
        lines = ["#EXTM3U"]
        for name, url, group in ok:
            g = group or "未分组"
            lines.append(f'#EXTINF:-1 tvg-name="{name}" group-title="{g}",{name}')
            lines.append(url)
        with open(args.out, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        print(f"[INFO] 已写入 {args.out}")


if __name__ == "__main__":
    main()
