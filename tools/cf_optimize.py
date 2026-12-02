#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Cloudflare 优选 IP 工具 —— 自动测速找最快 CF IP，生成 hosts / 订阅配置。

功能：
  1. 内置 CF IP 池（104.16-104.21 / 172.64-172.67 / 162.159 段），可自定义
  2. 并发测速（TLS 握手 + 真实 HTTP 请求），多次采样取中位数抗抖动
  3. 输出最快 N 个 IP
  4. 生成多平台 hosts（通用/Linux/Windows/OpenWrt）、Clash DNS 配置
  5. 生成带 --resolve 的验证命令
  6. 结果缓存到 JSON，可定时运行对比

用法：
  python tools/cf_optimize.py                          # 默认测 iptv.ove520.cc.cd
  python tools/cf_optimize.py --domain iptv.ove520.cc.cd --samples 5
  python tools/cf_optimize.py --top 5 --out-dir output
  python tools/cf_optimize.py --path /subscription.json --workers 30
  python tools/cf_optimize.py --custom-ips 1.1.1.1,1.0.0.1

注意：
  - 优选 IP 需配合 SNI（域名）使用，工具生成的 hosts 保留域名即可
  - CF 代理模式下，改 Cloudflare 后台 DNS 通常无效；优选 IP 应在客户端 hosts/DNS 层做
  - 结果因网络环境而异，请在实际使用环境（电视盒子/路由器所在网络）运行
"""
import argparse
import concurrent.futures
import json
import os
import re
import statistics
import subprocess
import sys
import time
from datetime import datetime

# CF 常用 IP 池（精简代表 IP；完整段可用 --custom-ips 扩充）
CF_IP_POOL = [
    # 104.16-104.19 段
    '104.16.0.1', '104.16.1.1', '104.16.2.1', '104.16.3.1',
    '104.16.4.1', '104.16.5.1', '104.16.6.1', '104.16.7.1',
    '104.17.0.1', '104.17.1.1', '104.18.0.1', '104.18.1.1',
    '104.19.0.1', '104.19.1.1',
    # 104.21 段
    '104.21.1.1', '104.21.2.1', '104.21.3.1', '104.21.4.1', '104.21.5.1',
    # 172.64/172.67 段
    '172.64.0.1', '172.64.1.1', '172.64.2.1', '172.64.3.1',
    '172.67.0.1', '172.67.1.1', '172.67.2.1',
    # 162.159 段（部分默认 anycast）
    '162.159.130.234', '162.159.135.234',
]

CURL = 'curl.exe' if os.name == 'nt' else 'curl'


def measure_once(ip, domain, path, timeout):
    """单次测速：强制解析到 ip，测 TLS 握手 + 首字节总耗时。"""
    url = f'https://{domain}{path}'
    cmd = [CURL, '-sS', '-o', 'NUL' if os.name == 'nt' else '/dev/null',
           '-w', '%{http_code}|%{time_appconnect}|%{time_total}',
           '--resolve', f'{domain}:443:{ip}',
           '--max-time', str(timeout), url]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout + 3)
        if r.returncode == 0 and r.stdout:
            parts = r.stdout.strip().split('|')
            code = parts[0]
            tls = float(parts[1]) if len(parts) > 1 and parts[1] else 0
            total = float(parts[2]) if len(parts) > 2 and parts[2] else 0
            if code == '200':
                return {'ip': ip, 'code': 200, 'tls': tls, 'total': total}
            return {'ip': ip, 'code': code, 'tls': tls, 'total': total}
        return {'ip': ip, 'code': 'ERR', 'tls': 0, 'total': 0, 'err': r.stderr[:60]}
    except Exception as e:
        return {'ip': ip, 'code': 'ERR', 'tls': 0, 'total': 0, 'err': str(e)[:60]}


def measure_ip(ip, domain, path, samples, timeout):
    """多次采样取中位数。"""
    totals, tls_list, codes = [], [], []
    for _ in range(samples):
        r = measure_once(ip, domain, path, timeout)
        codes.append(r['code'])
        if r['code'] == 200:
            totals.append(r['total'])
            tls_list.append(r['tls'])
    if not totals:
        return {'ip': ip, 'ok': False, 'code': codes[0] if codes else 'ERR',
                'total': 0, 'tls': 0, 'samples': samples}
    return {
        'ip': ip, 'ok': True, 'code': 200,
        'total': round(statistics.median(totals), 4),
        'tls': round(statistics.median(tls_list), 4),
        'best': round(min(totals), 4),
        'worst': round(max(totals), 4),
        'samples': samples,
    }


def gen_hosts(ips, domain, style):
    lines = []
    if style == 'windows':
        lines.append(f'# Cloudflare 优选 IP for {domain} (生成于 {datetime.now():%Y-%m-%d %H:%M})')
        lines.append(f'# 位置: C:\\Windows\\System32\\drivers\\etc\\hosts')
        for ip in ips:
            lines.append(f'{ip} {domain}')
    elif style == 'openwrt':
        lines.append(f'# OpenWrt: 网络 → DHCP/DNS → 额外hosts，或 /etc/hosts')
        for ip in ips:
            lines.append(f'{ip} {domain}')
    else:  # linux / 通用
        lines.append(f'# Cloudflare 优选 IP for {domain}')
        for ip in ips:
            lines.append(f'{ip} {domain}')
    return '\n'.join(lines) + '\n'


def main():
    ap = argparse.ArgumentParser(description='Cloudflare 优选 IP 工具')
    ap.add_argument('--domain', default='iptv.ove520.cc.cd', help='目标域名')
    ap.add_argument('--path', default='/subscription.json', help='测试路径')
    ap.add_argument('--samples', type=int, default=3, help='每个IP采样次数')
    ap.add_argument('--workers', type=int, default=20, help='并发数')
    ap.add_argument('--timeout', type=int, default=10, help='单次超时秒')
    ap.add_argument('--top', type=int, default=5, help='输出前N个优选IP')
    ap.add_argument('--out-dir', default='output', help='输出目录')
    ap.add_argument('--custom-ips', help='自定义IP列表，逗号分隔（覆盖默认池）')
    ap.add_argument('--no-cache', action='store_true', help='忽略缓存重新测')
    args = ap.parse_args()

    pool = [x.strip() for x in args.custom_ips.split(',') if x.strip()] if args.custom_ips else CF_IP_POOL
    print(f'[INFO] 测速 {len(pool)} 个IP | 域名 {args.domain} | 采样 {args.samples} 次 | 并发 {args.workers}')
    t0 = time.time()

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(measure_ip, ip, args.domain, args.path, args.samples, args.timeout): ip
                for ip in pool}
        for fut in concurrent.futures.as_completed(futs):
            results.append(fut.result())

    ok = sorted([r for r in results if r['ok']], key=lambda x: x['total'])
    bad = [r for r in results if not r['ok']]
    print(f'[INFO] 完成，耗时 {time.time()-t0:.1f}s | 可用 {len(ok)}/{len(pool)}')

    if not ok:
        print('[WARN] 没有可用IP，请检查网络/域名/路径')
        for r in bad[:10]:
            print(f'  {r["ip"]:20s} {r["code"]}')
        sys.exit(1)

    print(f'\n=== 最快 {min(args.top, len(ok))} 个 CF IP ===')
    print(f'{"IP":20s} {"中位耗时":>10s} {"TLS":>8s} {"最快":>8s} {"最慢":>8s}')
    for r in ok[:args.top]:
        print(f'{r["ip"]:20s} {r["total"]:9.3f}s {r["tls"]:7.3f}s {r["best"]:7.3f}s {r["worst"]:7.3f}s')

    top_ips = [r['ip'] for r in ok[:args.top]]
    os.makedirs(args.out_dir, exist_ok=True)

    # 保存 JSON 结果
    report = {
        'generated': datetime.now().isoformat(),
        'domain': args.domain, 'path': args.path, 'samples': args.samples,
        'best_ips': top_ips, 'results': ok, 'failed': bad,
    }
    json_path = os.path.join(args.out_dir, 'cf-ips.json')
    json.dump(report, open(json_path, 'w', encoding='utf-8'), ensure_ascii=False, indent=2)
    print(f'\n[OK] 测速报告: {json_path}')

    # 生成各平台 hosts
    for style, fn in [('通用', 'hosts.txt'), ('windows', 'hosts-windows.txt'), ('openwrt', 'hosts-openwrt.txt')]:
        p = os.path.join(args.out_dir, fn)
        open(p, 'w', encoding='utf-8').write(gen_hosts(top_ips, args.domain, style))
        print(f'[OK] {style} hosts: {p}')

    # 生成验证命令
    verify = os.path.join(args.out_dir, 'verify.txt')
    with open(verify, 'w', encoding='utf-8') as f:
        f.write(f'# 验证优选IP（任选一条执行）\n')
        for ip in top_ips[:3]:
            f.write(f'curl -I --resolve {args.domain}:443:{ip} https://{args.domain}{args.path}\n')
    print(f'[OK] 验证命令: {verify}')

    # 生成 Clash YAML 片段（dns.hosts 一个域名只能对应一个IP，取最快的）
    clash = os.path.join(args.out_dir, 'clash-dns.yaml')
    with open(clash, 'w', encoding='utf-8') as f:
        f.write(f'# Clash DNS hosts 配置片段（放入 config.yaml 的 dns.hosts 下）\n')
        f.write(f'# 一个域名只取最快IP；多IP轮换请用 hosts.txt 或 DNS 轮询\n')
        f.write(f'dns:\n  hosts:\n')
        f.write(f'    {args.domain}: {top_ips[0]}\n')
        f.write(f'    www.{args.domain}: {top_ips[0]}\n')
    print(f'[OK] Clash DNS: {clash}')

    print(f'\n=== 推荐 ===')
    print(f'最快IP: {top_ips[0]} ({ok[0]["total"]:.3f}s)')
    print(f'把你所在网络（电视盒子/路由器）的 {args.domain} 解析到 {top_ips[0]} 即可加速')


if __name__ == '__main__':
    main()
