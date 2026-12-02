#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""probe.py - Xtream 面板接口探测：账号信息 / 频道列表 / 流地址 / 到期时间。
授权测试目标专用，所有参数运行时注入，不硬编码真实信息。"""
import argparse, json, urllib.request, urllib.error, urllib.parse

UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AuditTool/1.0"}
TIMEOUT = 15


def http_get(url):
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)
    except Exception as e:
        return 0, str(e).encode(), {}


def get_info(base, user, pwd):
    url = f"{base}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pwd)}"
    code, body, _ = http_get(url)
    print(f"[info] GET {url} -> {code}")
    try:
        data = json.loads(body)
        ui = data.get("user_info", {})
        print(json.dumps({
            "username": ui.get("username"),
            "active": ui.get("active"),
            "exp_date": ui.get("exp_date"),
            "max_connections": ui.get("max_connections"),
            "is_trial": ui.get("is_trial"),
            "allowed_ips": ui.get("allowed_ips"),
            "status": ui.get("status"),
        }, ensure_ascii=False, indent=2))
        return data
    except Exception:
        print("[WARN] 非 JSON 响应，前 300 字节:", body[:300].decode("utf-8", "ignore"))
        return None


def get_categories(base, user, pwd, kind="live"):
    url = f"{base}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pwd)}&action=get_live_categories"
    code, body, _ = http_get(url)
    print(f"[cat] {kind} -> {code}")
    try:
        return json.loads(body)
    except Exception:
        return []


def get_streams(base, user, pwd):
    url = f"{base}/player_api.php?username={urllib.parse.quote(user)}&password={urllib.parse.quote(pwd)}&action=get_live_streams"
    code, body, _ = http_get(url)
    print(f"[streams] -> {code}, {len(body)} bytes")
    try:
        return json.loads(body)
    except Exception:
        print("[WARN] 解析失败:", body[:200].decode("utf-8", "ignore"))
        return []


def build_m3u(base, user, pwd, streams, out):
    u = urllib.parse.quote(user); p = urllib.parse.quote(pwd)
    lines = ["#EXTM3U"]
    for s in streams:
        name = s.get("name", "unknown")
        sid = s.get("stream_id")
        logo = s.get("stream_icon", "")
        group = s.get("category_name", "Live")
        url = f"{base}/live/{u}/{p}/{sid}.m3u8"
        lines.append(f'#EXTINF:-1 tvg-logo="{logo}" group-title="{group}",{name}')
        lines.append(url)
    with open(out, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    print(f"[OK] 写入 {out}: {len(streams)} 个频道")


def main():
    ap = argparse.ArgumentParser(description="Xtream 面板接口探测")
    ap.add_argument("--base", required=True, help="面板根地址，如 http://HOST:PORT")
    ap.add_argument("--user", required=True, help="用户名（占位符或授权账号）")
    ap.add_argument("--pass", dest="pwd", required=True, help="密码（占位符或授权账号）")
    ap.add_argument("--info", action="store_true", help="查看账号信息/到期时间")
    ap.add_argument("--streams", action="store_true", help="拉取频道列表")
    ap.add_argument("--out", help="导出 m3u 路径（配合 --streams）")
    args = ap.parse_args()

    base = args.base.rstrip("/")
    if args.info or not (args.streams):
        get_info(base, args.user, args.pwd)
    if args.streams:
        streams = get_streams(base, args.user, args.pwd)
        if args.out:
            build_m3u(base, args.user, args.pwd, streams, args.out)
        else:
            for s in streams[:30]:
                print(f"  {s.get('stream_id')}: {s.get('name')} [{s.get('category_name')}]")


if __name__ == "__main__":
    main()
