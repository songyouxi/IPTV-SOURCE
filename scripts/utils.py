#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公共工具函数：HTTP 抓取、m3u 解析、频道名规范化、去重。"""
import re
import urllib.request
import urllib.error

USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) IPTV-TVBOX-Updater/1.0"


def fetch(url, timeout=30):
    """抓取文本内容，失败返回 None。"""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = resp.read()
        for enc in ("utf-8-sig", "utf-8", "gbk"):
            try:
                return data.decode(enc)
            except UnicodeDecodeError:
                continue
        return data.decode("utf-8", errors="ignore")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        print(f"[WARN] 抓取失败 {url}: {exc}")
        return None


def parse_m3u(text):
    """解析 m3u/m3u8 文本，返回 [(频道名, 地址, 分组), ...]。"""
    if not text:
        return []
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    channels = []
    current_name = None
    current_group = ""
    for line in lines:
        if line.startswith("#EXTINF"):
            current_group = ""
            m = re.search(r'group-title="([^"]*)"', line)
            if m:
                current_group = m.group(1)
            name = line.split(",", 1)[-1].strip()
            m2 = re.search(r'tvg-name="([^"]*)"', line)
            if m2 and not name:
                name = m2.group(1)
            current_name = name
        elif line.startswith("#"):
            continue
        elif current_name and (line.startswith("http://") or line.startswith("https://") or
                               line.startswith("rtp://") or line.startswith("udp://")):
            channels.append((current_name, line, current_group))
            current_name = None
    return channels


def norm_name(name):
    """频道名规范化，用于去重：去标记、统一大小写与空白。"""
    name = re.sub(r"\[.*?\]|【.*?】|\(.*?\)|（.*?）", "", name)
    name = re.sub(r"\s+", "", name)
    return name.upper()


def dedupe(channels):
    """按规范化频道名去重，优先保留带分组的条目。"""
    seen = {}
    result = []
    for name, url, group in channels:
        key = norm_name(name)
        if not key:
            continue
        if key in seen:
            # 已存在：若新条目有分组而旧的没有，则替换
            old_idx = seen[key]
            old_name, old_url, old_group = result[old_idx]
            if group and not old_group:
                result[old_idx] = (name, url, group)
            continue
        seen[key] = len(result)
        result.append((name, url, group))
    return result
