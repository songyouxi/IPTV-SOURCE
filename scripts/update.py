#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""聚合上游源 -> 去重 -> 输出 channels.m3u / ipv6.m3u / subscription.json。"""
import argparse
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from utils import fetch, parse_m3u, dedupe, norm_name

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_sources():
    path = os.path.join(ROOT, "configs", "sources.json")
    with open(path, "r", encoding="utf-8") as f:
        cfg = json.load(f)
    return [s for s in cfg.get("sources", []) if s.get("enabled", True)]


def write_m3u(path, channels, title):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    lines = ["#EXTM3U", f'#EXTINF:-1 tvg-id="" group-title="聚合",{title}']
    # 上面那行仅为描述，真正的频道在下面重写
    lines = ["#EXTM3U"]
    last_group = None
    for name, url, group in channels:
        g = group or "未分组"
        if g != last_group:
            lines.append(f'#EXTGRP:{g}')
            last_group = g
        lines.append(f'#EXTINF:-1 tvg-name="{name}" group-title="{g}",{name}')
        lines.append(url)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return len(channels)


def main():
    ap = argparse.ArgumentParser(description="生成 TVBOX 播放源订阅")
    ap.add_argument("--output", default=os.path.join(ROOT, "subscription.json"),
                    help="订阅 JSON 输出路径")
    ap.add_argument("--no-fetch", action="store_true", help="不抓取上游，用现有文件")
    args = ap.parse_args()

    sources = load_sources()
    all_channels = []
    for src in sources:
        print(f"[INFO] 抓取源: {src['name']} -> {src['url']}")
        text = fetch(src["url"])
        ch = parse_m3u(text)
        print(f"[INFO]   解析到 {len(ch)} 个频道")
        all_channels.extend(ch)

    channels = dedupe(all_channels)
    print(f"[INFO] 去重后 {len(channels)} 个频道")

    m3u_path = os.path.join(ROOT, "sources", "channels.m3u")
    count = write_m3u(m3u_path, channels, "聚合直播")
    print(f"[INFO] 写入 {m3u_path} ({count} 条)")

    # IPv6 源单独输出（按 URL 含 ipv6 或源名判断）
    ipv6 = [(n, u, g) for (n, u, g) in channels if "ipv6" in u.lower()]
    if ipv6:
        write_m3u(os.path.join(ROOT, "sources", "ipv6.m3u"), ipv6, "IPv6直播")
        print(f"[INFO] IPv6 频道 {len(ipv6)} 条")

    # 生成订阅：直接指向本仓库的真实 raw 地址，保证 Actions 自动更新后链接不失效
    REPO_RAW = "https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main"
    sub = {
        "name": "IPTV聚合订阅",
        "description": f"公开IPTV源聚合 · 自动去重 · TVBOX兼容 · {len(channels)}个频道",
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "urls": [
            f"{REPO_RAW}/sources/channels-validated.m3u"
        ]
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(sub, f, ensure_ascii=False, indent=2)
    print(f"[INFO] 订阅已写入 {args.output}")


if __name__ == "__main__":
    main()
