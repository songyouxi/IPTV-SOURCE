#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""聚合上游源 -> 去重 -> 输出订阅订阅地址（不生成 channels.m3u）。

注意：channels.m3u 的唯一生成者是 scripts/build_carrier.py（S2 裁决：订阅真相源唯一）。
本脚本旧版本曾写 channels.m3u 与 channels-validated.m3u，已废弃该写入，
仅为兼容手动 --no-fetch 场景保留订阅 JSON 生成；urls 一律指向 GitHub raw 的 channels.m3u。
"""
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
    print(f"[INFO] 去重后 {len(channels)} 个频道（仅用于统计，不再写 channels.m3u）")

    # [已废弃] 旧版本在此写 sources/channels.m3u 与 sources/ipv6.m3u，
    # 与 build_carrier.py 形成双写冲突，导致线上/GitHub raw/本地三份哈希不一致。
    # S2 裁决后：channels.m3u 由 build_carrier.py 唯一生成，本脚本不再写任何 m3u 文件。

    # 生成订阅：真相源唯一 —— urls 只指向 GitHub raw 的 channels.m3u（build_carrier.py 产物）
    # 注意：常规自动更新链路（update.yml）只跑 build_carrier.py + gen_kv_seed.py，
    # 并随 channels.m3u 一起提交 subscription.json，从代码层消除双轨与哈希漂移。
    REPO_RAW = "https://gh.962528.xyz/https://raw.githubusercontent.com/songyouxi/IPTV-SOURCE/main"
    sub = {
        "name": "IPTV聚合订阅",
        "description": f"公开IPTV源聚合 · 自动去重 · TVBOX兼容 · {len(channels)}个频道",
        "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "urls": [
            f"{REPO_RAW}/sources/channels.m3u"
        ]
    }
    with open(args.output, "w", encoding="utf-8") as f:
        json.dump(sub, f, ensure_ascii=False, indent=2)
    print(f"[INFO] 订阅已写入 {args.output}")


if __name__ == "__main__":
    main()
