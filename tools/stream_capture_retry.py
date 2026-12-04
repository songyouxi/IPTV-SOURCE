#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定向复测：仅重测 results.json 中 ok=false 的线路，低并发(3) + 新 ffmpeg 参数，
把复测成功的更新进 results.json，保证测试方法不引入假失败。"""
import os
import sys
import json
import importlib.util
from concurrent.futures import ThreadPoolExecutor, as_completed

spec = importlib.util.spec_from_file_location(
    "sc", os.path.join(os.path.dirname(__file__), "stream_capture.py"))
sc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sc)

ROOT = sc.ROOT
results = sc.load_results()
fail_idx = {r["idx"] for r in results if not r.get("ok")}
chs = [c for c in sc.parse_m3u(sc.M3U) if c["idx"] in fail_idx]
print("[retry] 待复测失败线路 %d 条，并发=3" % len(chs), flush=True)

newres = {}
with ThreadPoolExecutor(max_workers=3) as ex:
    futs = {ex.submit(sc.capture, c): c for c in chs}
    done = 0
    for f in as_completed(futs):
        r = f.result()
        newres[r["idx"]] = r
        done += 1
        if done % 10 == 0:
            print("[retry] %d/%d 复测出画面=%d" % (
                done, len(chs), sum(1 for x in newres.values() if x["ok"])), flush=True)

fixed = 0
for i, r in enumerate(results):
    if r["idx"] in newres and newres[r["idx"]]["ok"]:
        results[i] = newres[r["idx"]]
        fixed += 1
    elif r["idx"] in newres:
        # 保留最新失败原因（新分类更准）
        results[i]["result"] = newres[r["idx"]]["result"]
        results[i]["stderr"] = newres[r["idx"]]["stderr"]

sc.save_results(results)
summary = sc.write_report(results, "全量 287 条（含失败项低并发定向复测）")
print("[retry] 复测修正成功 %d 条" % fixed)
print("[retry] " + json.dumps({k: summary[k] for k in ("total", "ok", "fail", "fails")}, ensure_ascii=False))
