#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""运营级 IPTV 源构建器 v3：央视/卫视全覆盖 + 多线路冗余 + 智能排序。

设计原则（运营级）：
  1. 央视 CCTV1-17 + 全部卫视必须齐全，不因单点测活失败而删除
  2. 每个频道聚合多条线路（咪咕/教育网/移动组播/电信/公网），标注来源
  3. 测活作为排序权重：可播线路排前，但运营商内网源保留（云环境测不到≠用户端不能播）
  4. 4K 频道优先；同频道多线路供 TVBOX 自动容灾切换

产出：
  sources/cctv.m3u8          - 央视（CCTV1-17，多线路冗余）
  sources/satellite.m3u8     - 卫视（多线路冗余）
  sources/channels.m3u       - 全量合并（订阅主源）
  sources/quality-report.json - 线路质量报告
"""
import os, sys, re, json, urllib.request, concurrent.futures
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from utils import parse_m3u

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA_FETCH = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64) IPTVBuilder/3.0"}
# 央视/卫视源普遍需要盒子类 UA，多 UA 轮测提升命中
UA_PROBE_LIST = [
    {"User-Agent": "TVBox/3.2.0 (Linux; Android 11)"},
    {"User-Agent": "okhttp/4.9.0"},
    {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"},
]

UPSTREAMS = [
    # 高质量源置顶：家庭宽带+TVBox UA 实测可播率高（Jasonjie 85%、akiralereal 91%），状态码几乎全 200
    ("Jasonjie高清央视卫视", "https://raw.githubusercontent.com/Jasonjie1991/IPTV/main/iptv.m3u"),
    ("akiralereal高清卫视国际", "https://raw.githubusercontent.com/akiralereal/iptv/main/IPTV.m3u"),
    # 补充源：CCTV8-17 等长尾频道与冗余线路，失效线路会被测活过滤降到后面
    ("myIPTV", "https://raw.githubusercontent.com/suxuang/myIPTV/main/ipv4.m3u"),
    ("ChinaIPTV", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/cnTV1_ALL.m3u8"),
    ("Global", "https://raw.githubusercontent.com/hujingguang/ChinaIPTV/main/Global.m3u8"),
]

CCTV_STD = {
    'CCTV1':'CCTV-1 综合','CCTV2':'CCTV-2 财经','CCTV3':'CCTV-3 综艺','CCTV4':'CCTV-4 中文国际',
    'CCTV5':'CCTV-5 体育','CCTV5+':'CCTV-5+ 体育赛事','CCTV6':'CCTV-6 电影','CCTV7':'CCTV-7 国防军事',
    'CCTV8':'CCTV-8 电视剧','CCTV9':'CCTV-9 纪录','CCTV10':'CCTV-10 科教','CCTV11':'CCTV-11 戏曲',
    'CCTV12':'CCTV-12 社会与法','CCTV13':'CCTV-13 新闻','CCTV14':'CCTV-14 少儿','CCTV15':'CCTV-15 音乐',
    'CCTV16':'CCTV-16 奥林匹克','CCTV17':'CCTV-17 农业农村',
}
SATELLITE_KEYWORDS = '卫视'

# ---- 台标（tvg-logo）映射 ------------------------------------------------
# 台标图托管在 gitee 公共仓库 suxuang/logo（https，实测稳定 200），
# 覆盖 CCTV1-17/CCTV5+ 与全国主流卫视。长尾频道按分组用通用台标兜底。
LOGO_BASE = 'https://gitee.com/suxuang/logo/raw/master/mylogo/'
# 已实测 http 200 的卫视台标文件名（不含 .png），其余走分组兜底
SATELLITE_LOGO_NAMES = {
    '安多卫视','安徽卫视','兵团卫视','大湾区卫视','东方卫视','东南卫视','甘肃卫视',
    '广东卫视','广西卫视','贵州卫视','海南卫视','海峡卫视','河北卫视','河南卫视',
    '黑龙江卫视','湖北卫视','湖南卫视','吉林卫视','江苏卫视','江西卫视','辽宁卫视',
    '内蒙古卫视','宁夏卫视','农林卫视','青海卫视','三沙卫视','厦门卫视','山东卫视',
    '山东教育卫视','山西卫视','陕西卫视','深圳卫视','四川卫视','天津卫视','西藏卫视',
    '香港卫视','新疆卫视','延边卫视','云南卫视','浙江卫视','重庆卫视','哈哈炫动',
}
# 分组兜底台标：央视用 CCTV1，卫视用一个稳定可访问的主流台标
LOGO_FALLBACK = {'央视': 'CCTV1.png', '卫视': '湖南卫视.png'}


def _logo_url(filename):
    """把中文文件名做 URL 编码，拼成完整 https 台标 URL。"""
    from urllib.parse import quote
    return LOGO_BASE + quote(filename)


def logo_for(std, group_name):
    """按标准频道名/分组返回 tvg-logo URL（https）。"""
    if group_name == '央视':
        m = re.match(r'CCTV[-]?(\d+\+?)', std.upper().replace(' ', ''))
        if m:
            key = 'CCTV' + m.group(1)
            return _logo_url(key + '.png')  # CCTV1.png ... CCTV17.png / CCTV5+.png
        return _logo_url(LOGO_FALLBACK['央视'])
    # 卫视：去掉 4K/HD 等后缀后精确匹配
    base = re.sub(r'\s*(4K|HD|高清)\s*$', '', std, flags=re.I).strip()
    if base in SATELLITE_LOGO_NAMES:
        return _logo_url(base + '.png')
    if '山东教育' in base:
        return _logo_url('山东教育卫视.png')
    if '哈哈炫动' in base:
        return _logo_url('哈哈炫动.png')
    return _logo_url(LOGO_FALLBACK['卫视'])


def fetch(url):
    try:
        d = urllib.request.urlopen(urllib.request.Request(url, headers=UA_FETCH), timeout=60).read()
        for e in ('utf-8-sig','utf-8','gbk'):
            try: return d.decode(e)
            except: pass
        return d.decode('utf-8','ignore')
    except Exception as e:
        print(f"[WARN] 抓取失败 {url}: {e}")
        return None


def norm_cctv(name):
    n = name.upper().replace(' ','').replace('高清','').replace('HD','')
    m = re.match(r'^CCTV[-]?(\d+\+?)', n)
    if m:
        key = 'CCTV' + m.group(1)
        return CCTV_STD.get(key)
    return None


def line_source(url):
    """识别线路来源类型。"""
    if '061899' in url or 'migu' in url.lower(): return '咪咕'
    if 'edu.cn' in url: return '教育网'
    if 'chinamobile' in url or 'gmcc' in url: return '移动'
    if 'chinatelecom' in url or '189.cn' in url: return '电信'
    if 'unicom' in url or '10010' in url: return '联通'
    if '4k' in url.lower(): return '4K'
    if 'bestv' in url: return '百视通'
    return '公网'


def probe(url, timeout=8):
    """多 UA 重试测活：任一 UA 能拉到 m3u8 即算可播。"""
    for headers in UA_PROBE_LIST:
        try:
            req = urllib.request.Request(url, headers=headers, method='GET')
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read(4096).decode('utf-8','ignore')
                if '#EXTM3U' in body or '#EXTINF' in body or r.status == 200:
                    res = re.search(r'RESOLUTION=(\d+)x(\d+)', body)
                    bw = re.findall(r'BANDWIDTH=(\d+)', body)
                    return {'ok': True, 'status': r.status,
                            'width': int(res.group(1)) if res else 0,
                            'bw': max([int(b) for b in bw]) if bw else 0}
        except Exception:
            continue
    return {'ok': False, 'status': 0, 'width': 0, 'bw': 0, 'err': 'all UA failed'}


def line_score(p):
    if not p['ok']: return 0
    s = 100
    if p['width'] >= 3840: s += 60
    elif p['width'] >= 1920: s += 40
    elif p['width'] >= 1280: s += 20
    if p['bw'] >= 8000000: s += 30
    elif p['bw'] >= 4000000: s += 20
    elif p['bw'] >= 2000000: s += 10
    return s


def main():
    print("[1/5] 抓取上游")
    all_ch = []
    for name, url in UPSTREAMS:
        t = fetch(url)
        ch = parse_m3u(t)
        print(f"  {name:12s} -> {len(ch)} 频道")
        for c in ch: all_ch.append((name,) + c)

    print("[2/5] 分类聚合")
    cctv = {}   # 标准名 -> [ {url,source,upstream,orig} ]
    sat = {}
    for up, name, url, group in all_ch:
        cn = norm_cctv(name)
        if cn:
            cctv.setdefault(cn, []).append({'url': url, 'source': line_source(url),
                                             'upstream': up, 'orig': name})
        elif SATELLITE_KEYWORDS in name or SATELLITE_KEYWORDS in group:
            # 卫视标准化：去掉"上海东方卫视"→"东方卫视"等
            key = name.replace('上海','').strip()
            sat.setdefault(key, []).append({'url': url, 'source': line_source(url),
                                             'upstream': up, 'orig': name})
    print(f"  央视 {len(cctv)} 频道 / {sum(len(v) for v in cctv.values())} 线路")
    print(f"  卫视 {len(sat)} 频道 / {sum(len(v) for v in sat.values())} 线路")

    # 检查央视完整性
    missing = [v for k, v in CCTV_STD.items() if v not in cctv]
    print(f"  央视缺失: {missing if missing else '无，CCTV1-17 全覆盖'}")

    print("[3/5] 并发测活（排序参考，不删除）")
    tasks = []
    for std, lines in list(cctv.items()) + list(sat.items()):
        for ln in lines:
            tasks.append(ln)
    with concurrent.futures.ThreadPoolExecutor(max_workers=20) as ex:
        futs = {ex.submit(probe, ln['url']): ln for ln in tasks}
        for fut in concurrent.futures.as_completed(futs):
            ln = futs[fut]
            p = fut.result()
            ln['probe'] = p
            ln['score'] = line_score(p)

    print("[4/5] 生成运营级 m3u（多线路冗余，可播优先）")
    def build(path, channel_map, group_name, only_ok=False):
        lines = ['#EXTM3U']
        total_lines = 0
        for std, chs in sorted(channel_map.items()):
            # 可播优先，其次按分数；不可播的运营商源保留在后面
            chs = sorted(chs, key=lambda x: (-x['score'], 0 if x['probe']['ok'] else 1))
            if only_ok:
                chs = [c for c in chs if c['probe']['ok']]
                if not chs: continue
            # 去重 URL
            seen = set()
            idx = 0
            for ln in chs:
                if ln['url'] in seen: continue
                seen.add(ln['url'])
                idx += 1
                if idx > 5: break  # 每频道最多5条线路
                is4k = '4K' in std or ln['source'] == '4K' or ln['probe']['width'] >= 3840
                src = ln['source']
                # 第一条主线路用标准名，备用标注来源
                label = std if idx == 1 else f"{std} [{src}{' 4K' if is4k else ''}]"
                extra = ' vcodec="4K"' if is4k else ''
                logo = logo_for(std, group_name)
                lines.append(f'#EXTINF:-1 tvg-id="" tvg-name="{std}" tvg-logo="{logo}" group-title="{group_name}"{extra},{label}')
                lines.append(ln['url'])
                total_lines += 1
        with open(path, 'w', encoding='utf-8') as f:
            f.write('\n'.join(lines) + '\n')
        return total_lines

    n1 = build(os.path.join(ROOT,'sources','cctv.m3u8'), cctv, '央视')
    n2 = build(os.path.join(ROOT,'sources','satellite.m3u8'), sat, '卫视')
    # 仅云端验证可播的优选源（订阅默认指向它）
    v1 = build(os.path.join(ROOT,'sources','cctv-verified.m3u8'), cctv, '央视', only_ok=True)
    v2 = build(os.path.join(ROOT,'sources','satellite-verified.m3u8'), sat, '卫视', only_ok=True)

    # 合并全量
    merged = open(os.path.join(ROOT,'sources','cctv.m3u8'),encoding='utf-8').read().rstrip() + '\n' + \
             '\n'.join(open(os.path.join(ROOT,'sources','satellite.m3u8'),encoding='utf-8').read().splitlines()[1:])
    open(os.path.join(ROOT,'sources','channels.m3u'),'w',encoding='utf-8').write(merged)
    # 合并验证版
    vmerged = open(os.path.join(ROOT,'sources','cctv-verified.m3u8'),encoding='utf-8').read().rstrip() + '\n' + \
              '\n'.join(open(os.path.join(ROOT,'sources','satellite-verified.m3u8'),encoding='utf-8').read().splitlines()[1:])
    open(os.path.join(ROOT,'sources','verified.m3u'),'w',encoding='utf-8').write(vmerged)

    print("[5/5] 报告")
    report = {
        'cctv_channels': list(cctv.keys()),
        'satellite_channels': list(sat.keys()),
        'cctv_lines': n1, 'satellite_lines': n2,
        'verified_cctv_lines': v1, 'verified_satellite_lines': v2,
        'cctv_coverage': f"{len(cctv)}/{len(CCTV_STD)}",
        'probe_stats': {
            'total': len(tasks),
            'ok': sum(1 for ln in tasks if ln.get('probe',{}).get('ok')),
        },
        'details': {std: [{'url':ln['url'],'source':ln['source'],'ok':ln['probe']['ok'],
                           'width':ln['probe']['width'],'score':ln['score']} for ln in chs]
                    for std, chs in cctv.items()}
    }
    json.dump(report, open(os.path.join(ROOT,'sources','quality-report.json'),'w',encoding='utf-8'), ensure_ascii=False, indent=1)
    print(f"  全量: 央视 {n1} + 卫视 {n2} 线路")
    print(f"  验证可播: 央视 {v1} + 卫视 {v2} 线路 | 云端可播 {report['probe_stats']['ok']}/{report['probe_stats']['total']}")
    print("[DONE]")


def inject_logos_in_place(path):
    """就地给已有 m3u 的每条 EXTINF 注入/修正 tvg-logo（不重新抓取、不测活，保持源内容稳定）。"""
    with open(path, encoding='utf-8') as f:
        lines = f.read().split('\n')
    out, cnt = [], 0
    for line in lines:
        if line.startswith('#EXTINF'):
            label = line.rsplit(',', 1)[-1].strip()
            names = re.findall(r'tvg-name="([^"]*)"', line)
            name = ''
            for n in reversed(names):
                n = n.strip()
                if n and not n.startswith('tvg-id') and not n.startswith('tvg-name'):
                    name = n
                    break
            if not name:
                name = label.split(' [')[0].strip()
            if re.match(r'^CCTV', name, re.I) or norm_cctv(name) or '央视' in line:
                group = '央视'
            else:
                group = '卫视'
            logo = logo_for(name, group)
            extra = ' vcodec="4K"' if 'vcodec="4K"' in line else ''
            line = f'#EXTINF:-1 tvg-id="" tvg-name="{name}" tvg-logo="{logo}" group-title="{group}"{extra},{label}'
            cnt += 1
        out.append(line)
    with open(path, 'w', encoding='utf-8') as f:
        f.write('\n'.join(out))
    return cnt


def inject_all():
    files = ['cctv.m3u8', 'satellite.m3u8', 'cctv-verified.m3u8',
             'satellite-verified.m3u8', 'channels.m3u', 'verified.m3u']
    for fn in files:
        p = os.path.join(ROOT, 'sources', fn)
        if os.path.exists(p):
            n = inject_logos_in_place(p)
            print(f'[inject] {fn}: {n} 条 EXTINF 注入 tvg-logo')
    print('[DONE] 台标注入完成')


if __name__ == '__main__':
    if '--inject' in sys.argv:
        inject_all()
    else:
        main()
