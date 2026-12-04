#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
逐线路真实播放截图验收（测试负责人产出，叶子任务）

对 sources/channels.m3u 每条线路用 ffmpeg 真实拉流解码，抽第一帧存 jpg，
用 Pillow 判定画面非纯色（有画面），分类记录失败原因，归档截图并生成证据台账。

- 不改业务代码（scripts/cloudflare-worker/web 均不触碰），不部署。
- 不写明文密码/token。
- 失败如实记录，不掩盖；截图真实产生，不伪造/复制。

用法：
  python tools/stream_capture.py --selftest          # 中文水印 + 真实拉流自检
  python tools/stream_capture.py --scope all         # 全量 287 条
  python tools/stream_capture.py --scope cctv        # 仅央视 90 条
  python tools/stream_capture.py --scope sample      # 央视主线路18 + 4K卫视 + 抽样30
  python tools/stream_capture.py --report-only       # 仅据 results.json 重新生成报告+自检
"""
import os
import re
import sys
import json
import random
import argparse
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone, timedelta

import imageio_ffmpeg
from PIL import Image, ImageStat

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
M3U = os.path.join(ROOT, "sources", "channels.m3u")
SHOT_DIR = os.path.join(ROOT, "screenshots")
DOC = os.path.join(ROOT, "docs", "线路播放截图验收.md")
RESULTS_JSON = os.path.join(SHOT_DIR, "results.json")
FF = imageio_ffmpeg.get_ffmpeg_exe()
FONT = r"C:/Windows/Fonts/msyh.ttc"          # drawtext 用微软雅黑，支持中文
UA = "TVBox/3.2.0"
RW_TIMEOUT = "15000000"                      # 15 秒 socket 读超时（微秒）
PROC_TIMEOUT = 25                            # 外层硬超时（秒），防整体卡死
VAR_THRESHOLD = 3.0                          # stddev 均值下限，低于判为纯色/无画面

CCTV_TOTAL = 18                              # CCTV-1..17 + CCTV-5+
CCTV4K = ["湖南", "浙江", "江苏", "东方", "河北"]  # 卫视主力 4K 抽样关键字


def sanitize(s):
    """文件名 sanitize：去 Windows/Unix 非法字符，控制长度。"""
    s = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s[:60] or "unnamed"


def parse_m3u(path):
    lines = open(path, "r", encoding="utf-8").read().splitlines()
    channels, cur = [], None
    for ln in lines:
        ln = ln.strip()
        if ln.startswith("#EXTINF"):
            m = re.search(r'tvg-name="([^"]*)"', ln)
            name = m.group(1).strip() if m else ""
            gm = re.search(r'group-title="([^"]*)"', ln)
            group = gm.group(1).strip() if gm else "未分组"
            disp = ln.split(",", 1)[1].strip() if "," in ln else name
            cur = {"name": name or disp, "display": disp or name,
                   "group": group, "url": None}
        elif ln.startswith("http://") or ln.startswith("https://"):
            if cur is not None and cur.get("url") is None:
                cur["url"] = ln
                channels.append(cur)
                cur = None
    for i, c in enumerate(channels, 1):
        c["idx"] = i
    return channels


def esc_filter(s):
    """filtergraph 单引号字符串内特殊字符转义。"""
    return (s.replace("\\", "\\\\").replace("'", "\\'")
             .replace(":", "\\:").replace("%", "\\%"))


def build_vf(name):
    font_esc = FONT.replace(":", "\\:")
    text_esc = esc_filter(name)
    return ("scale=320:-1,drawtext=fontfile='%s':text='%s':x=5:y=5:fontsize=16:"
            "fontcolor=white:box=1:boxcolor=black@0.6") % (font_esc, text_esc)


def classify_fail(rc, timed_out, stderr):
    s = (stderr or "").lower()
    if timed_out:
        return "超时"
    if re.search(r"\b403\b|forbidden", s):
        return "403"
    if re.search(r"\b401\b|unauthorized", s):
        return "401"
    if re.search(r"\b404\b|not found", s):
        return "404"
    if re.search(r"server returned 5xx|5xx server error|\b50[023]\b|"
                 r"internal server error|bad gateway|service unavailable", s):
        return "5XX服务端错误"
    if re.search(r"\b429\b|too many requests", s):
        return "429限流"
    if re.search(r"\b4xx client error", s):
        return "4XX客户端错误"
    if re.search(r"tls fatal alert|peer certificate failed|certificate verify|"
                 r"ssl error|handshake", s):
        return "TLS证书/握手错误"
    if re.search(r"stream ends prematurely|premature", s):
        return "流提前结束"
    if re.search(r"error number -138|connection reset|error reading http response", s):
        return "连接中断"
    if re.search(r"moov atom not found|invalid data found when processing input", s):
        return "无有效媒体数据"
    if re.search(r"cookie|m3u8.*empty|empty playlist|404 in playlist", s):
        return "源返回空/鉴权"
    if re.search(r"invalid data|failed to recognize|could not find codec|"
                 r"invalid nal|error submitting|codec not supported|"
                 r"no decod|decode error", s):
        return "解码失败"
    if re.search(r"timed out|timeout|connection refused|no route|"
                 r"network is unreachable|failed to connect|connection reset", s):
        return "网络不可达/超时"
    return "其它失败"


def judge_image(path):
    """返回 (ok, size, stddev)。"""
    im = Image.open(path).convert("RGB")
    st = ImageStat.Stat(im)
    sd = [round(x, 1) for x in st.stddev]
    ok = max(sd) >= VAR_THRESHOLD
    return ok, im.size, sd


def capture(ch):
    idx, name, group, url = ch["idx"], ch["name"], ch["group"], ch["url"]
    gdir = os.path.join(SHOT_DIR, sanitize(group))
    os.makedirs(gdir, exist_ok=True)
    shot = os.path.join(gdir, "%s_%03d.jpg" % (sanitize(name), idx))

    # 断点续跑：已有有效截图则直接复用（真缓存，不复制伪造）
    if os.path.exists(shot):
        try:
            ok, size, sd = judge_image(shot)
            if ok:
                return dict(idx=idx, name=name, display=ch["display"], group=group,
                            url=url, ok=True, result="有画面",
                            shot=os.path.relpath(shot, ROOT).replace("\\", "/"),
                            size=list(size), stddev=sd, stderr="", cached=True)
        except Exception:
            pass
        try:
            os.remove(shot)
        except OSError:
            pass

    vf = build_vf(ch["display"] or name)
    cmd = [FF, "-hide_banner", "-loglevel", "error", "-user_agent", UA,
           "-rw_timeout", RW_TIMEOUT, "-tls_verify", "0",
           "-i", url, "-frames:v", "1", "-vf", vf, "-y", shot]
    timed_out, err, rc = False, "", -1
    try:
        r = subprocess.run(cmd, capture_output=True, text=True,
                           timeout=PROC_TIMEOUT, errors="replace")
        rc, err = r.returncode, (r.stderr or "")[-800:]
    except subprocess.TimeoutExpired as e:
        timed_out = True
        raw = e.stderr
        if isinstance(raw, bytes):
            raw = raw.decode("utf-8", "replace")
        err = (raw or "")[-800:]
    except Exception as e:
        err = repr(e)

    ok, result, size, sd = False, "", None, None
    if rc == 0 and os.path.exists(shot):
        try:
            ok, size, sd = judge_image(shot)
            result = "有画面" if ok else "无画面(纯色)"
        except Exception as e:
            result = "截图无法读取"
            err += " " + repr(e)
    else:
        result = classify_fail(rc, timed_out, err)

    if not ok and os.path.exists(shot):
        try:
            os.remove(shot)  # 失败不留半张/纯色图，保证截图目录只含有效画面
        except OSError:
            pass

    return dict(idx=idx, name=name, display=ch["display"], group=group, url=url,
                ok=ok, result=result,
                shot=(os.path.relpath(shot, ROOT).replace("\\", "/") if ok else ""),
                size=list(size) if size else None, stddev=sd,
                stderr=(err or "").strip(), cached=False)


def save_results(results):
    results.sort(key=lambda x: x["idx"])
    os.makedirs(SHOT_DIR, exist_ok=True)
    with open(RESULTS_JSON, "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=1)


def load_results():
    if not os.path.exists(RESULTS_JSON):
        return []
    return json.load(open(RESULTS_JSON, "r", encoding="utf-8"))


def selfcheck(results, n=5, seed=42):
    """随机抽 n 张截图用 Pillow 打开确认非空非纯色。"""
    valid = [r for r in results if r.get("ok") and r.get("shot")]
    random.seed(seed)
    picked = random.sample(valid, min(n, len(valid))) if valid else []
    out = []
    for r in picked:
        p = os.path.join(ROOT, r["shot"].replace("/", os.sep))
        item = dict(idx=r["idx"], name=r["name"], shot=r["shot"])
        try:
            ok, size, sd = judge_image(p)
            b = os.path.getsize(p)
            item.update(open_ok=True, size_bytes=b, resolution=list(size),
                        stddev=sd, non_solid=(max(sd) >= VAR_THRESHOLD))
        except Exception as e:
            item.update(open_ok=False, error=repr(e))
        out.append(item)
    return dict(seed=seed, sampled=len(picked), total_valid=len(valid), items=out)


def cctv_coverage(results):
    """央视 18 个编号中，哪些编号有真实画面截图。"""
    by_no = {}
    for r in results:
        if r.get("group") != "央视":
            continue
        m = re.search(r"CCTV-(\d+)", r.get("name", ""), re.I)
        if not m:
            continue
        no = m.group(1)
        # 规范化：01->1
        no = str(int(no))
        if no == "5" and "+" in r.get("name", ""):
            no = "5+"
        cur = by_no.setdefault(no, {"any_shot": False, "channels": set()})
        cur["channels"].add(r["name"])
        if r.get("ok"):
            cur["any_shot"] = True
    covered = sorted([k for k, v in by_no.items() if v["any_shot"]],
                     key=lambda x: (x == "5+", int(x) if x.isdigit() else 99))
    return dict(covered=covered, covered_count=len(covered),
                total=CCTV_TOTAL, with_shot_names=sorted(
                    {r["name"] for r in results
                     if r.get("group") == "央视" and r.get("ok")}),
                by_no={k: {"has_shot": v["any_shot"],
                           "channels": sorted(v["channels"])}
                       for k, v in sorted(by_no.items())})


def write_report(results, scope_desc):
    total = len(results)
    ok_n = sum(1 for r in results if r.get("ok"))
    fails = Counter(r["result"] for r in results if not r.get("ok"))
    fails_dict = dict(fails.most_common())
    cov = cctv_coverage(results)
    chk = selfcheck(results)
    now = datetime.now(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S CST")

    lines = []
    lines.append("# 线路播放截图验收台账（逐线路真实解码）")
    lines.append("")
    lines.append(f"> 生成时间：{now}  ")
    lines.append(f"> 测试方式：ffmpeg 真实拉流解码 + 抽取首帧 + Pillow 非纯色判定（**非 HTTP 200 探测**）  ")
    lines.append(f"> 本次范围：{scope_desc}  ")
    lines.append(f"> UA：`{UA}`，socket 超时 `{int(RW_TIMEOUT)/1e6:.0f}s`，外层硬超时 `{PROC_TIMEOUT}s`，并发见运行参数。")
    lines.append("")
    lines.append("## 一、总览")
    lines.append("")
    lines.append("| 指标 | 数值 |")
    lines.append("|---|---|")
    lines.append(f"| 被测线路数 | {total} |")
    lines.append(f"| 成功解码出画面 | {ok_n} |")
    lines.append(f"| 失败线路数 | {total - ok_n} |")
    lines.append(f"| 成功率 | {ok_n/total*100:.1f}% |" if total else "| 成功率 | - |")
    lines.append(f"| 央视频道覆盖（有真实画面） | {cov['covered_count']}/{CCTV_TOTAL} |")
    lines.append("")
    lines.append("失败分类统计：" + ("、".join(f"{k} {v}" for k, v in fails_dict.items()) or "无"))
    lines.append("")
    lines.append("## 二、结论")
    lines.append("")
    if ok_n > 0:
        cctv_line = "、".join(cov["covered"]) if cov["covered"] else "无"
        lines.append(f"- 共 **{ok_n}/{total}** 条线路经 ffmpeg 真实解码出非纯色画面，截图落盘于 `screenshots/<分组>/`，"
                     f"每条一行、逐线路留证，非 HTTP 探测。")
        lines.append(f"- 央视有真实画面的频道编号：{cctv_line}（{cov['covered_count']}/{CCTV_TOTAL}）。")
    else:
        lines.append("- 未获得可确认的真实画面，测试阻断。")
    lines.append("- 失败线路如实登记原因（超时 / 403 / 解码失败 / 无画面 / 网络不可达），未掩盖。")
    lines.append("")
    lines.append("## 三、截图完整性自检")
    lines.append("")
    lines.append(f"随机种子 `{chk['seed']}`，从 {chk['total_valid']} 张有效截图中抽 {chk['sampled']} 张，"
                 f"用 Pillow 重新打开验证非空、非纯色：")
    lines.append("")
    lines.append("| 序号 | 频道 | 截图 | 分辨率 | stddev(R/G/B) | 字节 | 判定 |")
    lines.append("|---|---|---|---|---|---|---|")
    for it in chk["items"]:
        if it.get("open_ok"):
            lines.append(f"| {it['idx']} | {it['name']} | `{it['shot']}` | {'x'.join(map(str,it['resolution']))} | "
                         f"{it['stddev']} | {it['size_bytes']} | {'非纯色✓' if it['non_solid'] else '纯色✗'} |")
        else:
            lines.append(f"| {it['idx']} | {it['name']} | `{it['shot']}` | - | - | - | 打开失败:{it.get('error')} |")
    lines.append("")
    lines.append("## 四、逐线路明细")
    lines.append("")
    lines.append("| 频道名 | 分组 | URL | 结果 | 截图相对路径 | 分辨率 |")
    lines.append("|---|---|---|---|---|---|")
    for r in results:
        url = r["url"].replace("|", "\\|")
        res = r["result"]
        shot = f"`{r['shot']}`" if r.get("shot") else "—"
        size = "x".join(map(str, r["size"])) if r.get("size") else "—"
        lines.append(f"| {r['name']} | {r['group']} | {url} | {res} | {shot} | {size} |")
    lines.append("")
    lines.append("> 备注：`有画面` = ffmpeg 退出码 0 且截图可被 Pillow 打开且 RGB 标准差最大值 ≥ "
                 f"{VAR_THRESHOLD}（排除纯黑/纯白/纯色占位帧）。")
    os.makedirs(os.path.dirname(DOC), exist_ok=True)
    open(DOC, "w", encoding="utf-8").write("\n".join(lines) + "\n")
    return dict(total=total, ok=ok_n, fail=total-ok_n, fails=fails_dict,
                coverage=cov, selfcheck=chk)


def selftest():
    t = dict(idx=999, name="CCTV-13 新闻", display="CCTV-13 新闻 [测试]",
             group="央视", url="http://74.91.26.218:82/live/cctv13hd.m3u8")
    res = capture(t)
    print("[selftest] " + json.dumps(res, ensure_ascii=False))
    if res["ok"]:
        print("[selftest] PASS 中文 drawtext 水印 + 真实拉流解码正常，画面 stddev=%s" % res["stddev"])
    else:
        print("[selftest] FAIL 结果=%s stderr=%s" % (res["result"], res["stderr"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scope", default="all", choices=["all", "cctv", "sample"])
    ap.add_argument("--workers", type=int, default=10)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest()
        return

    if args.report_only:
        results = load_results()
        desc = "据已有 results.json 重生成报告"
        s = write_report(results, desc)
        print("[report-only] " + json.dumps({k: s[k] for k in ("total", "ok", "fail")}, ensure_ascii=False))
        return

    chs = parse_m3u(M3U)
    if args.scope == "cctv":
        chs = [c for c in chs if c["group"] == "央视"]
        desc = "央视分组（%d 条线路）" % len(chs)
    elif args.scope == "sample":
        sel = [c for c in chs if c["group"] == "央视"]
        # 央视每个编号主线路（首条）
        seen, primary = set(), []
        for c in sel:
            m = re.search(r"CCTV-(\d+)", c["name"], re.I)
            key = m.group(1) if m else c["name"]
            if key not in seen:
                seen.add(key)
                primary.append(c)
        rest = [c for c in chs if c not in primary]
        fourk = [c for c in rest if any(k in c["name"] for k in CCTV4K) and ("4K" in c["name"] or "超清" in c["name"])]
        fourk = fourk[:10]
        need = 30 - len(primary)
        sample = [c for c in rest if c not in fourk][:max(need, 0)]
        chs = primary + fourk + sample
        # 去重 idx
        uniq, ids = [], set()
        for c in chs:
            if c["idx"] not in ids:
                ids.add(c["idx"]); uniq.append(c)
        chs = uniq
        desc = "抽样（央视主线路%d + 4K卫视%d + 其它抽样%d = %d 条）" % (
            len(primary), len(fourk), len(sample), len(chs))
    else:
        desc = "全量 %d 条线路" % len(chs)

    print("[run] ffmpeg=%s" % FF)
    print("[run] scope=%s total=%d workers=%d" % (args.scope, len(chs), args.workers))
    t0 = time_time()
    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(capture, c): c for c in chs}
        done = 0
        for f in as_completed(futs):
            try:
                r = f.result()
            except Exception as e:
                c = futs[f]
                r = dict(idx=c["idx"], name=c["name"], display=c["display"],
                         group=c["group"], url=c["url"], ok=False,
                         result="执行异常", shot="", size=None, stddev=None,
                         stderr=repr(e), cached=False)
            results.append(r)
            done += 1
            if done % 10 == 0 or done == len(chs):
                save_results(results)
                ok_n = sum(1 for x in results if x["ok"])
                print("[progress] %d/%d ok=%d elapsed=%.1fs" % (
                    done, len(chs), ok_n, time_time() - t0), flush=True)
    save_results(results)
    s = write_report(results, desc)
    print("[done] " + json.dumps({k: s[k] for k in ("total", "ok", "fail", "fails")}, ensure_ascii=False))
    print("[done] report=%s" % DOC)


def time_time():
    import time
    return time.time()


if __name__ == "__main__":
    main()
