#!/usr/bin/env python3
"""申万一二级历史缺口补齐 (GitHub Actions 版, 走 trend/ 全量接口).

背景: 本地申万库缺一级 12-24 (31 家) 与二级 11 个交易日 (121 家, 12-07 除外、
12-07 全世界无源)。trend/ 一次拉一家全量日线 (~6500 行), 本脚本按给定
日期范围抽出缺失日, 写成 data/backfill/YYYY-MM-DD.json (与 daily 同格式),
由 workflow 提交回仓库; bee 再从仓库取回写进本地申万库。

用法:
  python3 backfill.py --start YYYY-MM-DD --end YYYY-MM-DD [--level L1|L2|all]
  默认 level=all (一二级全部 155 家), 日期范围含首尾。
  幂等: 某日文件已存在则跳过该日 (不重复写); 同一日重复跑只补缺失的家。
  每次请求间停 0.3 秒; 单家失败记入失败清单、继续跑其余家, 最后汇总退出码。

注意: trend/ 返回全量历史 (~1.5MB/家), 155 家约 230MB, 一次跑完需数分钟,
属一次性活, 不挂定时任务, 只手动触发 (workflow_dispatch)。
"""
import json
import os
import ssl
import sys
import time
import urllib.parse
import urllib.request
import urllib.error

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://www.swsresearch.com/",
    "Accept": "application/json",
}

# 申万证书链缺 GeoTrust G2 中间证书, 正常校验会报 CERTIFICATE_VERIFY_FAILED。
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

TREND_URL = "https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode=%s&period=DAY"

HERE = os.path.dirname(os.path.abspath(__file__))


def load_codes(level):
    codes = {}
    if level in ("L1", "all"):
        with open(os.path.join(HERE, "sw_codes_l1.txt")) as f:
            for line in f:
                c = line.strip()
                if c:
                    codes[c] = "L1"
    if level in ("L2", "all"):
        with open(os.path.join(HERE, "sw_codes_l2.txt")) as f:
            for line in f:
                c = line.strip()
                if c:
                    codes[c] = "L2"
    return codes


def fetch_trend(code, timeout=60):
    url = TREND_URL % code
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError("HTTP %s" % e.code)
    except Exception as e:
        raise RuntimeError("%s: %s" % (type(e).__name__, e))
    data = json.loads(raw.decode("utf-8"))
    d = data.get("data")
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        return d.get("results", []) or d.get("list", [])
    return []


def main():
    start = end = None
    level = "all"
    args = sys.argv[1:]
    i = 0
    while i < len(args):
        if args[i] == "--start" and i + 1 < len(args):
            start = args[i + 1]
            i += 2
        elif args[i] == "--end" and i + 1 < len(args):
            end = args[i + 1]
            i += 2
        elif args[i] == "--level" and i + 1 < len(args):
            level = args[i + 1]
            i += 2
        else:
            i += 1
    if not start or not end:
        print("用法: backfill.py --start YYYY-MM-DD --end YYYY-MM-DD [--level L1|L2|all]", flush=True)
        return 2
    print("补齐范围 %s ~ %s, level=%s" % (start, end, level), flush=True)

    codes = load_codes(level)
    print("共 %d 家" % len(codes), flush=True)

    out_dir = os.path.join(HERE, "data", "backfill")
    os.makedirs(out_dir, exist_ok=True)

    # 已有文件的日期跳过 (幂等)
    existing = set()
    for fn in os.listdir(out_dir):
        if fn.endswith(".json"):
            existing.add(fn[:-5])
    print("已有 backfill 文件 %d 个日期" % len(existing), flush=True)

    by_date = {}   # date -> list of rows
    failed = []
    done = 0
    for code, lv in sorted(codes.items()):
        try:
            rows = fetch_trend(code)
        except Exception as e:
            failed.append((code, str(e)))
            print("  %s 失败: %s" % (code, e), flush=True)
            time.sleep(0.3)
            continue
        # rows 按日期升序; 找目标范围内的行, prev_close 取前一行的 close
        prev_close = None
        for rec in rows:
            d = rec.get("bargaindate")
            if not d:
                continue
            close = float(rec.get("closeindex", 0))
            if start <= d <= end and d not in existing:
                chg = float(rec.get("markup", 0))
                by_date.setdefault(d, []).append({
                    "code": code,
                    "level": lv,
                    "name": "",
                    "open": float(rec.get("openindex", 0)),
                    "high": float(rec.get("maxindex", 0)),
                    "low": float(rec.get("minindex", 0)),
                    "close": close,
                    "prev_close": prev_close if prev_close is not None else close,
                    "chg_pct": round(chg, 4),
                    "volume": float(rec.get("bargainamount", 0)),
                    "amount": float(rec.get("bargainsum", 0)),
                })
            prev_close = close
        done += 1
        if done % 20 == 0:
            print("  已取 %d/%d 家" % (done, len(codes)), flush=True)
        time.sleep(0.3)

    n_files = 0
    for d in sorted(by_date.keys()):
        rows = sorted(by_date[d], key=lambda r: (r["level"], r["code"]))
        payload = {
            "date": d,
            "source": "swsresearch.com trend/",
            "collected_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "count": len(rows),
            "indices": rows,
        }
        out_path = os.path.join(out_dir, d + ".json")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=1)
        print("  %s: %d 家写入 %s" % (d, len(rows), out_path), flush=True)
        n_files += 1

    print("完成: 取回 %d 家, 写出 %d 个日期文件" % (done, n_files), flush=True)
    if failed:
        print("失败 %d 家: %s" % (len(failed), [c for c, _ in failed][:20]), flush=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
