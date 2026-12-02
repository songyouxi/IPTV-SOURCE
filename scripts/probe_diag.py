#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""精准测活诊断：多 UA、重试、慢速源兼容，找出真正可播的央视卫视高清源。"""
import urllib.request, concurrent.futures, re, time, json

UAS = [
    "TVBox/3.2.0 (Linux; Android 11)",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64)",
    "okhttp/4.9.0",
]

def probe_multi(url, timeout=10):
    """多 UA 重试测活，任一成功即算可播。"""
    for ua in UAS:
        for attempt in range(2):
            try:
                req = urllib.request.Request(url, headers={'User-Agent': ua, 'Referer': ''}, method='GET')
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    body = r.read(2048).decode('utf-8', 'ignore')
                    if '#EXTM3U' in body or '#EXTINF' in body or r.status == 200:
                        res = re.search(r'RESOLUTION=(\d+)x(\d+)', body)
                        bw = re.findall(r'BANDWIDTH=(\d+)', body)
                        return {'ok': True, 'ua': ua[:12], 'status': r.status,
                                'width': int(res.group(1)) if res else 0,
                                'bw': max([int(b) for b in bw]) if bw else 0}
            except Exception:
                continue
    return {'ok': False, 'status': 0, 'width': 0, 'bw': 0}

# 读取现有全量源
lines = open('sources/channels.m3u', encoding='utf-8').read().splitlines()
channels = []
cur = None
for ln in lines:
    if ln.startswith('#EXTINF'):
        gm = re.search(r'group-title="([^"]+)"', ln)
        name = ln.split(',', 1)[-1]
        cur = {'name': name, 'group': gm.group(1) if gm else ''}
    elif cur and ln.startswith('http'):
        cur['url'] = ln
        channels.append(cur)
        cur = None

print(f'待测 {len(channels)} 条线路（央视+卫视）')
results = []
with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
    futs = {ex.submit(probe_multi, c['url']): c for c in channels}
    for fut in concurrent.futures.as_completed(futs):
        c = futs[fut]
        p = fut.result()
        results.append({**c, **p})

ok = [r for r in results if r['ok']]
cctv_ok = [r for r in ok if r['group'] == '央视']
sat_ok = [r for r in ok if r['group'] == '卫视']
print(f'可播 {len(ok)}/{len(results)} | 央视 {len(cctv_ok)} | 卫视 {len(sat_ok)}')

# 央视可播频道覆盖
cctv_names = set(re.sub(r' \[.*?\]', '', r['name']).split()[0] for r in cctv_ok)
print(f'央视可播频道: {sorted(cctv_names)}')
print('高清(1920+):', sum(1 for r in ok if r['width'] >= 1920))
json.dump(results, open('sources/live-status.json', 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
