#!/usr/bin/env python3
"""申万一二级日线「当日行」每日采集 (GitHub Actions 版).

背景: 本机出口 IP 被申万官网拒, jina 匿名池长期 429, 但 GitHub Actions
的 runner 能直连申万官网 (2026-12-25 实测通过, 证书链缺中间证书故跳过校验,
与 akshare 的 verify=False 同理)。本脚本每天收盘后跑一次, 取 current/
一二级全部 155 家当日 OHLC, 写成 data/daily/YYYY-MM-DD.json 并由 workflow
提交回仓库; bee 再从仓库取回写进本地申万库。

current/ 字段 (经 akshare index_spot_sw 图例 + 801010 实测核对):
  l3 昨收盘, l4 今开盘, l5 成交额(万元), l6 最高价, l7 最低价, l8 最新价(收盘后=收盘价),
  l11 成交量(万股)。current/ 无日期字段, 日期由调用方 (当日 CST 日期) 给定,
  故本脚本只在收盘后跑 (workflow 定在 15:30 CST); 量/额单位已校准:
  l5/l11 除以 100 换算成亿元/亿股再写盘 (与本地库口径一致; 2026-12-26 修正,
  此前 2026-12-25 一日未换算、量/额约大 100 倍, 库内已纠回)。

写盘前校验 (任一失败即整轮停手、零写入、不提交):
  1. L1 须 31 家、L2 须 124 家;
  2. high >= max(open, close) 且 low <= min(open, close)。
幂等: 同日重复跑, 文件内容相同则 workflow 的 git 提交自动跳过。

用法: python3 collect_daily.py [--date YYYY-MM-DD]
  默认目标日为当日 (CST); --date 仅供手动补跑某日 (取的仍是 current/ 当日,
  故只在当天补跑当天有意义, 跨日补跑请用 backfill.py 走 trend/)。
"""
import json
import os
import ssl
import sys
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, date

try:
    from zoneinfo import ZoneInfo
    CST = ZoneInfo("Asia/Shanghai")
except Exception:
    CST = None

BASE = "https://www.swsresearch.com/institute-sw/api/index_publish/current/?page=1&page_size=300&indextype=%s"

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://www.swsresearch.com/",
    "Accept": "application/json",
}

# 申万证书链缺 GeoTrust G2 中间证书, 正常校验会报 CERTIFICATE_VERIFY_FAILED。
# akshare 走 verify=False 能通, 这里同样跳过校验, 只测连通性、只取数。
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

FIELD_MAP = {"l3": "prev_close", "l4": "open", "l5": "amount",
             "l6": "high", "l7": "low", "l8": "close", "l11": "volume"}


def fetch_current(level):
    indextype = urllib.parse.quote("一级行业" if level == "L1" else "二级行业", safe="")
    url = BASE % indextype
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=60, context=CTX) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        raise RuntimeError("current/ 请求失败 HTTP %s" % e.code)
    except Exception as e:
        raise RuntimeError("current/ 请求失败 %s: %s" % (type(e).__name__, e))
    data = json.loads(raw.decode("utf-8"))
    results = data["data"]["results"]
    out = {}
    for rec in results:
        code = rec["swindexcode"]
        row = {FIELD_MAP[k]: float(rec[k]) for k in FIELD_MAP}
        # 单位换算: current/ 的 l5 成交额为万元、l11 成交量为万股, 本地库口径
        # 是亿元/亿股, 除以 100 再写盘。只在此处换算, 同步端原样写入, 不重复除。
        row["volume"] = row["volume"] / 100.0
        row["amount"] = row["amount"] / 100.0
        row["code"] = code
        row["level"] = level
        # 名称字段若有则带上, 没有也不报错 (code 才是主键)
        for nk in ("swindexname", "swindexName", "name", "indexname"):
            if rec.get(nk):
                row["name"] = rec[nk]
                break
        out[code] = row
    return out


def main():
    target = None
    if "--date" in sys.argv:
        target = sys.argv[sys.argv.index("--date") + 1]
    if target is None:
        target = (datetime.now(CST).date() if CST else date.today()).isoformat()
    print("目标日 %s" % target, flush=True)

    fetched = {}
    counts = {}
    for level in ("L1", "L2"):
        before = len(fetched)
        fetched.update(fetch_current(level))
        counts[level] = len(fetched) - before
        print("%s 取回 %d 家" % (level, counts[level]), flush=True)
    if counts.get("L1") != 31 or counts.get("L2") != 124:
        print("current/ 取回家数不对: L1 %s / L2 %s, 应为 31/124 (停手零写入)" % (counts.get("L1"), counts.get("L2")), flush=True)
        return 2

    # 校验: high/low 包住 open/close
    bad_ohlc = []
    for code, v in fetched.items():
        if not (v["high"] >= max(v["open"], v["close"]) and v["low"] <= min(v["open"], v["close"])):
            bad_ohlc.append(code)
    if bad_ohlc:
        print("OHLC 包络失败 %d 家: %s (停手零写入)" % (len(bad_ohlc), bad_ohlc[:10]), flush=True)
        return 3

    # 写盘: data/daily/YYYY-MM-DD.json, 全部 155 家, 按 level+code 排序
    rows = []
    for code in sorted(fetched.keys()):
        v = fetched[code]
        chg = (v["close"] - v["prev_close"]) / v["prev_close"] * 100 if v["prev_close"] else 0.0
        rows.append({
            "code": code,
            "level": v["level"],
            "name": v.get("name", ""),
            "open": v["open"],
            "high": v["high"],
            "low": v["low"],
            "close": v["close"],
            "prev_close": v["prev_close"],
            "chg_pct": round(chg, 4),
            "volume": v["volume"],
            "amount": v["amount"],
        })
    payload = {
        "date": target,
        "source": "swsresearch.com current/",
        "collected_at_utc": datetime.utcnow().isoformat() + "Z",
        "count": len(rows),
        "indices": rows,
    }
    out_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "daily")
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, target + ".json")
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    print("完成: %d 家写入 %s" % (len(rows), out_path), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
