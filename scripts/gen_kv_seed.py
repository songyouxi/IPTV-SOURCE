#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从全量源生成 Cloudflare KV 种子数据（央视卫视齐全，可播线路已排最前）。"""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from utils import parse_m3u

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# 全量源：央视 CCTV1-17 + 卫视齐全，且经测活后把可播线路排在前面
# 订阅用它保证"频道齐全"；TVBOX 从上往下自动选第一个可播线路
src = os.path.join(ROOT, 'sources', 'channels.m3u')
ch = parse_m3u(open(src, encoding='utf-8').read())

items = [{'name': n, 'url': u, 'group': g} for n, u, g in ch]
out = os.path.join(ROOT, 'cloudflare-worker', 'worker-seed.json')
json.dump(items, open(out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
cctv = sum(1 for x in items if x['group'] == '央视')
sat = sum(1 for x in items if x['group'] == '卫视')
print(f'[OK] KV种子 {len(items)} 条（央视 {cctv} / 卫视 {sat}）-> {out}')
