#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sign_audit.py - 签名型 m3u8 URL 分析（授权目标专用）。

对同一频道不同时间抓到的多条 URL 做对比，识别 token/exp/auth_key 的规律：
  1. 提取所有查询参数，找出随时间变化的字段
  2. 判断 exp/t 是否为 Unix 时间戳
  3. 检测常见签名算法特征（MD5 32位 / SHA1 40位 / JWT 三段式）
  4. 输出可直接重放/改 exp 的候选 URL

用法：
  python sign_audit.py --samples samples.txt
  samples.txt 每行一条 URL（同一频道、不同时间抓的多个）
"""
import argparse, re, time, urllib.parse, base64, json, hashlib


def parse_line(line):
    line = line.strip().lstrip("\ufeff")
    if not line or line.startswith("#"):
        return None
    p = urllib.parse.urlparse(line)
    params = dict(urllib.parse.parse_qsl(p.query, keep_blank_values=True))
    return {"raw": line, "scheme": p.scheme, "host": p.netloc, "path": p.path, "params": params}


def guess_hash(val):
    if re.fullmatch(r"[0-9a-fA-F]{32}", val):
        return "MD5-like(32 hex)"
    if re.fullmatch(r"[0-9a-fA-F]{40}", val):
        return "SHA1-like(40 hex)"
    if re.fullmatch(r"[0-9a-fA-F]{64}", val):
        return "SHA256-like(64 hex)"
    if val.count(".") == 2:
        try:
            part = val.split(".")[1]
            part += "=" * (-len(part) % 4)
            payload = json.loads(base64.urlsafe_b64decode(part))
            return f"JWT (payload keys: {list(payload)[:6]})"
        except Exception:
            return "JWT-like(3 segments)"
    if re.fullmatch(r"\d{10}", val):
        ts = int(val)
        fmt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        return f"Unix时间戳(秒): {fmt}"
    if re.fullmatch(r"\d{13}", val):
        ts = int(val) / 1000
        fmt = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(ts))
        return f"Unix时间戳(毫秒): {fmt}"
    return None


def analyze(samples):
    if not samples:
        print("无有效样本")
        return
    # 所有参数名的并集
    allkeys = set()
    for s in samples:
        allkeys |= set(s["params"].keys())
    print(f"样本数: {len(samples)} | 参数集合: {sorted(allkeys)}")

    # 逐参数分析取值变化
    for key in sorted(allkeys):
        vals = [s["params"].get(key, "<缺失>") for s in samples]
        distinct = len(set(vals))
        print(f"\n--- 参数 [{key}] 取值数={distinct} ---")
        for v in vals[:6]:
            g = guess_hash(v)
            print(f"    {v[:70]}" + (f"   => {g}" if g else ""))

    # 找出高价值可变字段
    print("\n=== 判读 ===")
    for key in sorted(allkeys):
        vals = list(dict.fromkeys(s["params"].get(key, "") for s in samples))
        if len(vals) > 1:
            g = guess_hash(vals[0])
            tag = "★时间/签名候选" if g else "可变字段"
            print(f"  [{key}] {tag}: {g or '需人工分析'}")


def replay_candidates(samples):
    print("\n=== 重放/延期候选 URL ===")
    for s in samples:
        p = dict(s["params"])
        # 把常见过期字段改到 2099 年
        changed = False
        for k in ("exp", "expires", "expire", "t", "timestamp", "ts"):
            if k in p and p[k].isdigit():
                p[k] = "4102444800" if len(p[k]) <= 10 else "4102444800000"
                changed = True
        if changed:
            q = urllib.parse.urlencode(p)
            print(f"  {s['scheme']}://{s['host']}{s['path']}?{q}")


def main():
    ap = argparse.ArgumentParser(description="签名型 URL 分析（授权目标）")
    ap.add_argument("--samples", required=True, help="样本文件，每行一条 URL")
    args = ap.parse_args()
    lines = open(args.samples, encoding="utf-8").read().splitlines()
    samples = [x for x in (parse_line(l) for l in lines) if x]
    analyze(samples)
    replay_candidates(samples)


if __name__ == "__main__":
    main()
