#!/usr/bin/env python3
"""GitHub Actions 连通性测试: 这个 runner 能不能够到申万官网?
测申万官方两个 JSON 接口 (trend/ 全量日线、current/ 当日清单), 再测 akshare
的 index_hist_sw (调的是同一个 trend/ 接口)。
每项打印 PASS/FAIL; 最后给 VERDICT。exit 0 = trend/ 可达, exit 1 = 不可达。
用法: python3 test_sw_connectivity.py
"""
import json
import ssl
import sys
import urllib.parse
import urllib.request
import urllib.error

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36",
    "Referer": "https://www.swsresearch.com/",
    "Accept": "application/json",
}

# 申万官网证书链缺 GeoTrust G2 中间证书, 正常校验会报
# CERTIFICATE_VERIFY_FAILED (GitHub Actions 首测即因此失败)。
# akshare 走 verify=False 能通, 这里同样跳过校验, 只测连通性。
CTX = ssl.create_default_context()
CTX.check_hostname = False
CTX.verify_mode = ssl.CERT_NONE

TREND_URL = "https://www.swsresearch.com/institute-sw/api/index_publish/trend/?swindexcode=801010&period=DAY"
CURRENT_URL = ("https://www.swsresearch.com/institute-sw/api/index_publish/current/"
               "?page=1&page_size=300&indextype=" + urllib.parse.quote("一级行业", safe=""))


def fetch(url, timeout=30):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=CTX) as r:
            return {"ok": True, "status": r.status, "body": r.read()}
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": "HTTP %s" % e.code}
    except Exception as e:
        return {"ok": False, "error": "%s: %s" % (type(e).__name__, e)}


def trend_rows(data):
    d = data.get("data")
    if isinstance(d, list):
        return d
    if isinstance(d, dict):
        return d.get("results", []) or d.get("list", [])
    return []


def main():
    results = {}
    # 1. trend/ (801010 全量日线, 直连 urllib)
    t = fetch(TREND_URL)
    if t.get("ok"):
        try:
            data = json.loads(t["body"].decode("utf-8"))
            rows = trend_rows(data)
            last = rows[-1] if rows else None
            print("trend/ 801010: PASS status=%s bytes=%s rows=%s last=%s"
                  % (t["status"], len(t["body"]), len(rows), last))
            results["trend"] = True
        except Exception as e:
            print("trend/ 801010: FAIL (bad JSON: %s)" % e)
            results["trend"] = False
    else:
        print("trend/ 801010: FAIL (%s)" % t.get("error"))
        results["trend"] = False
    # 2. current/ (一级 31 家当日, 直连 urllib)
    c = fetch(CURRENT_URL)
    if c.get("ok"):
        try:
            data = json.loads(c["body"].decode("utf-8"))
            n = len(data.get("data", {}).get("results", []))
            print("current/ L1: PASS status=%s bytes=%s industries=%s"
                  % (c["status"], len(c["body"]), n))
            results["current"] = True
        except Exception as e:
            print("current/ L1: FAIL (bad JSON: %s)" % e)
            results["current"] = False
    else:
        print("current/ L1: FAIL (%s)" % c.get("error"))
        results["current"] = False
    # 3. akshare index_hist_sw (同一 trend/ 接口, 走 akshare)
    try:
        import akshare as ak
        df = ak.index_hist_sw(symbol="801010")
        last = df.iloc[-1]["日期"] if len(df) else None
        print("akshare index_hist_sw 801010: PASS rows=%s last=%s" % (len(df), last))
        results["akshare"] = True
    except ImportError:
        print("akshare: SKIP (not installed)")
        results["akshare"] = None
    except Exception as e:
        print("akshare index_hist_sw 801010: FAIL (%s: %s)" % (type(e).__name__, e))
        results["akshare"] = False
    ok = results.get("trend") is True
    print("VERDICT: %s" % ("申万官网可达, GitHub Actions 可用"
                            if ok else "申万官网不可达, GitHub Actions 被拦"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
