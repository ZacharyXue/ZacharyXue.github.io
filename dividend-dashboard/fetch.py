#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
红利资产看板 · 数据抓取
用法: cd dividend-dashboard && python3 fetch.py
产出: cache/dividend_data.json

数据源（全部走 data-source-router / 官方公开源，不编造）:
  - 中证官网 index-perf: 日线 + PE(TTM) + 成交额
  - 中证官网 indicator.xls: 最近 20 交易日 PE/股息率
  - 中证官网 industry-weight: 中证一级行业权重
  - 天天基金 ttskill TTFUND_INDEX_INFO: PE/PB 分位、ROE、细分行业、前十大
  - 天天基金 ttskill TTFUND_NAV_INFO: 519981 累计净值（标普100等权）
  - 腾讯行情/ETF K线: 159545 ETF 价格序列（HSHYLV 技术面）
  - Yahoo chart: ^GSPC（标普500）
  - 恒生指数公司 HSHYLV factsheet: 股息率/PE/行业权重（月度）
  - 中债收益率曲线: 10Y 国债收益率
  - 中证一级行业指数 / 中证港股通行业综合指数: 行业估值代理（方案 A）
"""
import json
import math
import os
import re
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, "cache")
os.makedirs(CACHE, exist_ok=True)
OUT = os.path.join(CACHE, "dividend_data.json")

UA = {"User-Agent": "Mozilla/5.0", "Referer": "https://www.csindex.com.cn/"}
TT_ENV = {"PATH": "/root/.local/bin:/usr/local/bin:/usr/bin:/bin"}
PDF_PY = "/root/pdfenv/bin/python"
PDF_HELPER = os.path.join(HERE, "pdf_text.py")

sys.path.insert(0, "/root/zach-skills/data-source-router")
try:
    import data_router as DSR
except Exception as e:  # pragma: no cover
    DSR = None
    print("WARN: data_router import failed:", e)

ASSETS = [
    dict(id="csi_div", name="中证红利", group="A股红利", kind="csi", index_code="000922",
         vehicle="ETF 515180", note="中证官网日线 / PE / 股息率"),
    dict(id="csi_div_lv", name="中证红利低波", group="A股红利", kind="csi", index_code="H30269",
         vehicle="ETF 563020", note="中证官网日线 / PE / 股息率"),
    dict(id="dfh_div_lv", name="东证红利低波", group="A股红利", kind="csi", index_code="931446",
         vehicle="012708", note="中证官网日线 / PE / 股息率"),
    dict(id="hk_div_lv", name="港股通红利低波", group="港股红利", kind="hsi", index_code="HSHYLV",
         etf_symbol="sz159545", vehicle="ETF 159545 / 联接 021457", note="ETF 价格做技术面；估值用天天基金 + 恒生月报"),
    dict(id="hk_soe_div", name="港股央企红利", group="港股红利", kind="csi", index_code="931722",
         vehicle="ETF 520900 / 联接 022719", note="中证官网日线 / PE / 股息率"),
    dict(id="sp500", name="标普500", group="美股", kind="us", index_code="^GSPC", yahoo_symbol="%5EGSPC",
         vehicle="指数 ^GSPC", note="Yahoo 日线；无估值源"),
    dict(id="ndx", name="纳斯达克100", group="美股", kind="us", index_code="^NDX", yahoo_symbol="%5ENDX",
         vehicle="指数 ^NDX", note="Yahoo 日线；无估值源"),
    dict(id="sp100ew", name="标普100等权", group="美股", kind="fund_nav", index_code="SPOEXEUT",
         fund_code="519981", vehicle="519981（累计净值）", note="基金净值做技术面；无估值源"),
]

# 中证一级行业指数（A股行业估值代理）
A_SECTORS = [
    ("能源", "000928"), ("原材料", "000929"), ("工业", "000930"),
    ("可选消费", "000931"), ("主要消费", "000932"), ("医药卫生", "000933"),
    ("金融", "000934"), ("信息技术", "000935"), ("通信服务", "000936"),
    ("公用事业", "000937"),
]

# 中证港股通行业综合指数（港股行业估值代理；PB 缺，页面显示 —）
HK_SECTORS = [
    ("能源", "930960"), ("原材料", "930961"), ("工业", "930962"),
    ("主要消费", "930964"), ("医药卫生", "930965"), ("金融", "930966"),
    ("信息技术", "930967"), ("通信服务", "930968"), ("公用事业", "930969"),
]

# 恒生 HSICS -> 中证一级（近似映射）
HSICS_TO_CSI = {
    "Financials": "金融",
    "Utilities": "公用事业",
    "Properties & Construction": "工业",
    "Energy": "能源",
    "Industrials": "工业",
    "Telecommunications": "通信服务",
    "Consumer Discretionary": "可选消费",
    "Consumer Staples": "主要消费",
    "Healthcare": "医药卫生",
    "Information Technology": "信息技术",
    "Conglomerates": "工业",
}

SECTOR_NAMES = {"能源", "原材料", "工业", "可选消费", "主要消费", "医药卫生", "金融",
                "信息技术", "通信服务", "公用事业", "房地产"}


# ------------------------- 基础 HTTP -------------------------
def http_get(url, timeout=25, retry=3, headers=None, data=None):
    hdr = {"User-Agent": "Mozilla/5.0"}
    if headers:
        hdr.update(headers)
    last = None
    for i in range(retry):
        try:
            req = urllib.request.Request(url, data=data, headers=hdr)
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception as e:
            last = e
            time.sleep(1.2 * (i + 1))
    raise last


def _norm_date(s):
    s = str(s).strip()
    if re.fullmatch(r"\d{8}", s):
        return f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return s


def http_json(url, **kw):
    return json.loads(http_get(url, **kw))


# ------------------------- 中证官网 -------------------------
def csindex_perf(code, start="20050101", end=None):
    end = end or datetime.now().strftime("%Y%m%d")
    url = (f"https://www.csindex.com.cn/csindex-home/perf/index-perf?indexCode={code}"
           f"&startDate={start}&endDate={end}&frequency=daily")
    try:
        j = http_json(url, timeout=35, retry=2, headers=UA)
    except Exception as e:
        return {"ok": False, "note": "index-perf失败: " + str(e)[:80], "rows": []}
    rows = []
    for x in j.get("data") or []:
        if not isinstance(x, dict) or x.get("close") is None:
            continue
        rows.append({
            "date": _norm_date(str(x.get("tradeDate"))),
            "close": float(x["close"]),
            "amount": float(x["tradingValue"]) if x.get("tradingValue") is not None else None,
            "volume": float(x["tradingVol"]) if x.get("tradingVol") is not None else None,
            "pe": float(x["peg"]) if x.get("peg") is not None else None,
        })
    rows.sort(key=lambda r: r["date"])
    # dedupe by date
    seen = {}
    for r in rows:
        seen[r["date"]] = r
    rows = [seen[k] for k in sorted(seen)]
    return {"ok": bool(rows), "rows": rows, "note": "" if rows else "index-perf无数据"}


def csindex_indicator(code):
    url = ("https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/"
           f"autofile/indicator/{code}indicator.xls")
    try:
        raw = http_get(url, timeout=20, retry=2)
        import xlrd
        wb = xlrd.open_workbook(file_contents=raw)
        sh = wb.sheet_by_index(0)
        if sh.nrows < 2:
            return {"ok": False, "note": "indicator空表"}
        row = sh.row_values(1)
        def f(idx):
            try:
                v = row[idx]
                return float(v) if v not in ("", None) else None
            except Exception:
                return None
        return {
            "ok": True,
            "date": _norm_date(str(row[0])),
            "pe1": f(6), "pe2": f(7), "dp1": f(8), "dp2": f(9),
        }
    except Exception as e:
        return {"ok": False, "note": "indicator失败: " + str(e)[:80]}


def csindex_industry_weights(code):
    url = (f"https://www.csindex.com.cn/csindex-home/index/weight/"
           f"industry-weight-two-new/{code}?cicsType=1")
    try:
        j = http_json(url, timeout=25, retry=2, headers=UA)
        d = j.get("data") or {}
        out = []
        for x in d.get("industryWeightList") or []:
            name = x.get("csiType") or x.get("csiTypeL1")
            try:
                w = float(x.get("weightPct") or 0)
            except Exception:
                w = 0.0
            if name and w > 0:
                out.append({"name": name, "weight": round(w, 2)})
        out.sort(key=lambda r: -r["weight"])
        return {"ok": bool(out), "date": str(d.get("updateDate") or ""), "weights": out}
    except Exception as e:
        return {"ok": False, "note": "行业权重失败: " + str(e)[:80], "weights": []}


# ------------------------- 天天基金 ttskill -------------------------
def ttskill(skill, action, body, timeout=90, retry=3):
    last = ""
    for i in range(retry):
        try:
            r = subprocess.run(
                ["ttskill", "invoke", skill, "--action", action, "--body", json.dumps(body, ensure_ascii=False)],
                capture_output=True, text=True, timeout=timeout, env=TT_ENV)
            if r.returncode != 0 or not (r.stdout or "").strip():
                last = (r.stderr or "").strip()[:120] or "ttskill无输出"
            else:
                return json.loads(r.stdout)
        except Exception as e:
            last = str(e)[:120]
        if i < retry - 1:
            time.sleep(2.0 * (i + 1))
    return {"__error__": last or "ttskill失败"}


def tt_index_info(index_id):
    d = ttskill("TTFUND_INDEX_INFO", "query", {"index_id": index_id})
    if "__error__" in d:
        return {"ok": False, "note": d["__error__"]}
    try:
        body = d["data"]["raw_result"]["body"]["data"]
    except Exception as e:
        return {"ok": False, "note": "ttskill解析失败: " + str(e)[:80]}
    val = body.get("valuation") or {}
    comp = body.get("composition") or {}
    perf = body.get("performance") or {}
    prof = body.get("index_profile") or {}
    inds = []
    for x in comp.get("top_industries") or []:
        try:
            w = float(x.get("FREEMV_RATIO") or 0)
        except Exception:
            w = 0.0
        if x.get("INDUSTRY_NAME") and w > 0:
            inds.append({"name": x["INDUSTRY_NAME"], "weight": round(w, 2)})
    inds.sort(key=lambda r: -r["weight"])
    comps = []
    for x in comp.get("component_details") or []:
        nm = x.get("SECURITY_NAME_ABBR") or x.get("SECURITY_NAME")
        if nm:
            comps.append({"name": nm, "industry": x.get("INDUSTRY")})
    return {
        "ok": True,
        "name": prof.get("full_index_name") or prof.get("index_name"),
        "pe_ttm": val.get("pe_ttm"),
        "pe_pct_10y": val.get("pe_percentile_10y"),
        "pb": val.get("pb"),
        "pb_pct_10y": val.get("pb_percentile_10y"),
        "roe": val.get("roe"),
        "perf": {k: perf.get(k) for k in ["return_1m", "return_3m", "return_6m", "return_1y",
                                          "return_3y", "return_5y"]},
        "top_industries": inds,
        "components": comps,
        "industry_count": comp.get("industry_count"),
        "total_components": comp.get("total_components"),
    }


def tt_nav_history(fund_id):
    d = ttskill("TTFUND_NAV_INFO", "query", {"fund_id": fund_id, "range": "ln"}, timeout=120)
    if "__error__" in d:
        return {"ok": False, "note": d["__error__"], "rows": []}
    try:
        body = d["data"]["raw_result"]["body"]["data"]
        items = (body.get("nav_history") or {}).get("items") or []
    except Exception as e:
        return {"ok": False, "note": "nav解析失败: " + str(e)[:80], "rows": []}
    rows = []
    for x in items:
        try:
            v = float(x.get("LJJZ") or x.get("DWJZ"))
        except Exception:
            continue
        dt = str(x.get("FSRQ") or "")
        if dt and v > 0:
            rows.append({"date": dt, "close": v, "amount": None, "pe": None})
    rows.sort(key=lambda r: r["date"])
    return {"ok": bool(rows), "rows": rows, "note": "" if rows else "净值空"}


# ------------------------- 腾讯 / Yahoo / 中债 / 恒生 -------------------------
def tencent_etf_kline(symbol="sz159545", count=2000):
    try:
        if DSR is not None:
            data, _, _, _ = DSR.get("cn_stock_kline", symbol=symbol, count=count, force=True)
            rows = [{"date": str(x["date"]), "close": float(x["close"]),
                     "amount": float(x.get("volume") or 0) or None, "pe": None} for x in data]
            rows.sort(key=lambda r: r["date"])
            if rows:
                return {"ok": True, "rows": rows, "note": ""}
    except Exception as e:
        print("  DSR tencent kline failed:", str(e)[:80])
    # fallback direct
    try:
        url = f"https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param={symbol},day,,,{count},qfq"
        j = http_json(url, timeout=20, retry=2)
        data = j["data"][symbol]
        arr = data.get("qfqday") or data.get("day") or []
        rows = []
        for x in arr:
            rows.append({"date": x[0], "close": float(x[2]), "amount": float(x[5]) if len(x) > 5 else None, "pe": None})
        rows.sort(key=lambda r: r["date"])
        return {"ok": bool(rows), "rows": rows, "note": "" if rows else "腾讯K线空"}
    except Exception as e:
        return {"ok": False, "note": "腾讯K线失败: " + str(e)[:80], "rows": []}


def yahoo_kline(symbol="%5EGSPC", years=10):
    try:
        end = int(time.time()) + 86400
        start = end - int(365.25 * years * 86400)
        url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"
               f"?period1={start}&period2={end}&interval=1d")
        j = http_json(url, timeout=25, retry=3)
        res = (j.get("chart") or {}).get("result") or []
        if not res:
            return {"ok": False, "note": "yahoo空结果", "rows": []}
        r = res[0]
        ts = r.get("timestamp") or []
        q = (r.get("indicators") or {}).get("quote") or [{}]
        closes = q[0].get("close") or []
        vols = q[0].get("volume") or []
        rows = []
        for i, t in enumerate(ts):
            c = closes[i] if i < len(closes) else None
            if c is None:
                continue
            dt = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d")
            v = vols[i] if i < len(vols) and vols[i] is not None else None
            rows.append({"date": dt, "close": float(c), "amount": float(v) if v else None, "pe": None})
        rows.sort(key=lambda r: r["date"])
        return {"ok": bool(rows), "rows": rows, "note": "" if rows else "yahoo无有效行"}
    except Exception as e:
        return {"ok": False, "note": "yahoo失败: " + str(e)[:80], "rows": []}


def bond_10y():
    url = ("https://yield.chinabond.com.cn/cbweb-mn/yc/ycDetail?"
           "ycDefIds=2c9081e50a2f9606010a3068cae70001&zblx=txy&workTime=&dxbj=&qxlx="
           "&yqqxN=&yqqxK=&wrjxCBFlag=0&locale=zh_CN")
    try:
        raw = http_get(url, timeout=20, retry=2, headers={"Referer": "https://yield.chinabond.com.cn/"}, data=b"")
        txt = raw.decode("utf-8", "ignore")
        m = re.search(r"<td>\s*10\.0y\s*</td>\s*<td>\s*([0-9.]+)\s*</td>", txt)
        d = re.search(r"workTime=(\d{4}-\d{2}-\d{2})", txt)
        if not m:
            return {"ok": False, "note": "中债10Y未匹配到"}
        return {"ok": True, "value": float(m.group(1)), "date": d.group(1) if d else "",
                "source": "中债收益率曲线"}
    except Exception as e:
        return {"ok": False, "note": "中债10Y失败: " + str(e)[:80]}


def hshylv_factsheet():
    url = "https://www.hsi.com.hk/static/uploads/contents/en/dl_centre/factsheets/hshylve.pdf"
    pdf = os.path.join(CACHE, "hshylv_factsheet.pdf")
    try:
        raw = http_get(url, timeout=30, retry=2)
        with open(pdf, "wb") as f:
            f.write(raw)
        if not os.path.exists(PDF_PY) or not os.path.exists(PDF_HELPER):
            return {"ok": False, "note": "缺少 PDF 解析环境"}
        r = subprocess.run([PDF_PY, PDF_HELPER, pdf], capture_output=True, text=True, timeout=60)
        txt = r.stdout or ""
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        # 基本面：INDEX FUNDAMENTALS -> HSHYLV, 股息率, PE, 1Y/3Y/5Y 波动率（逐 token 一行）
        fund = None
        for i, ln in enumerate(lines):
            if ln == "HSHYLV" and i + 5 < len(lines):
                vals = []
                ok = True
                for t in lines[i + 1:i + 6]:
                    try:
                        vals.append(float(t))
                    except Exception:
                        ok = False
                        break
                if ok and vals[0] < 20 and vals[1] < 100:
                    fund = vals
                    break
        # 行业权重：CONSTITUENTS 表（逐 token 一行：code, isin, name, industry, share_type, weight）
        ind_w = {}
        toks = lines
        for i in range(len(toks) - 5):
            code = toks[i]
            if not re.fullmatch(r"\d{3,5}", code):
                continue
            isin = toks[i + 1]
            ind = toks[i + 3]
            if ind not in HSICS_TO_CSI:
                continue
            if not re.fullmatch(r"[A-Z0-9]{8,14}", isin):
                continue
            try:
                w = float(toks[i + 5])
            except Exception:
                continue
            if w <= 0:
                continue
            ind_w[ind] = round(ind_w.get(ind, 0.0) + w, 2)
        # as-of date
        asof = ""
        m = re.search(r"All data as at (\d{1,2} [A-Za-z]+ \d{4})", txt)
        if m:
            try:
                dt = datetime.strptime(m.group(1), "%d %B %Y")
                asof = dt.strftime("%Y-%m-%d")
            except Exception:
                parts = m.group(1).split()
                months = {mm: i + 1 for i, mm in enumerate(
                    ["January", "February", "March", "April", "May", "June", "July",
                     "August", "September", "October", "November", "December"])}
                asof = f"{parts[2]}-{months.get(parts[1], 1):02d}-{int(parts[0]):02d}"
        if not fund:
            return {"ok": False, "note": "恒生facts基本面未解析到"}
        return {
            "ok": True,
            "asof": asof,
            "dividend_yield": fund[0],
            "pe": fund[1],
            "vol_1y": fund[2], "vol_3y": fund[3], "vol_5y": fund[4],
            "industry_weights_hsics": [{"name": k, "weight": v} for k, v in sorted(ind_w.items(), key=lambda kv: -kv[1])],
        }
    except Exception as e:
        return {"ok": False, "note": "恒生facts失败: " + str(e)[:100]}


# ------------------------- 技术面计算 -------------------------
def _ret_at(dates, closes, end_date, days):
    target = (datetime.strptime(end_date, "%Y-%m-%d") - timedelta(days=days)).strftime("%Y-%m-%d")
    base = None
    for d, c in zip(dates, closes):
        if d <= target:
            base = c
        else:
            break
    if base is None:
        return None
    return (closes[-1] / base - 1.0)


def _cagr(dates, closes, years):
    target = (datetime.strptime(dates[-1], "%Y-%m-%d") - timedelta(days=int(365.25 * years))).strftime("%Y-%m-%d")
    base = None
    for d, c in zip(dates, closes):
        if d <= target:
            base = c
        else:
            break
    if not base or base <= 0:
        return None
    return (closes[-1] / base) ** (1.0 / years) - 1.0


def _vol(closes, n):
    arr = closes[-(n + 1):]
    if len(arr) < 3:
        return None
    rets = [arr[i] / arr[i - 1] - 1.0 for i in range(1, len(arr))]
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / max(1, len(rets) - 1)
    return math.sqrt(var) * math.sqrt(252) * 100.0


def _max_drawdown(dates, closes):
    if not closes:
        return None
    peak = closes[0]; peak_i = 0
    best = 0.0; best_peak_i = 0; best_trough_i = 0
    for i, c in enumerate(closes):
        if c > peak:
            peak = c; peak_i = i
        dd = c / peak - 1.0
        if dd < best:
            best = dd; best_peak_i = peak_i; best_trough_i = i
    # recovery
    peak_val = closes[best_peak_i]
    rec_i = None
    for j in range(best_trough_i + 1, len(closes)):
        if closes[j] >= peak_val:
            rec_i = j
            break
    return {
        "dd": round(best * 100, 2),
        "peak_date": dates[best_peak_i],
        "trough_date": dates[best_trough_i],
        "recovery_days": (rec_i - best_trough_i) if rec_i is not None else None,
        "recovered": rec_i is not None,
    }


def compute_tech(series, rf, bench_series):
    rows = [r for r in series if r.get("close") is not None]
    if len(rows) < 5:
        return {"ok": False}
    dates = [r["date"] for r in rows]
    closes = [float(r["close"]) for r in rows]
    amounts = [r.get("amount") for r in rows]
    last = closes[-1]
    last_date = dates[-1]

    # current drawdown from all-time high in series
    hi = max(closes)
    hi_i = closes.index(hi)
    cur_dd = (last / hi - 1.0) * 100.0

    # 5y window
    cutoff = (datetime.strptime(last_date, "%Y-%m-%d") - timedelta(days=365 * 5 + 3)).strftime("%Y-%m-%d")
    idx5 = next((i for i, d in enumerate(dates) if d >= cutoff), 0)
    md5 = _max_drawdown(dates[idx5:], closes[idx5:])
    md_all = _max_drawdown(dates, closes)

    # drawdown series
    dd_series = []
    peak = -1e18
    for c in closes:
        peak = max(peak, c)
        dd_series.append(round((c / peak - 1.0) * 100.0, 2))

    ret_1m = _ret_at(dates, closes, last_date, 30)
    ret_3m = _ret_at(dates, closes, last_date, 91)
    ret_6m = _ret_at(dates, closes, last_date, 182)
    ret_1y = _ret_at(dates, closes, last_date, 365)
    cagr_3y = _cagr(dates, closes, 3)
    cagr_5y = _cagr(dates, closes, 5)

    vol20 = _vol(closes, 20)
    vol60 = _vol(closes, 60)
    vol1y = _vol(closes, 252)
    vol3y = _vol(closes, 756)

    def sharpe(cagr, vol):
        if cagr is None or not vol:
            return None
        return round((cagr * 100.0 - rf) / vol, 2)

    def ma(n):
        return sum(closes[-n:]) / n if len(closes) >= n else None

    ma20, ma60, ma120 = ma(20), ma(60), ma(120)
    bias20 = (last / ma20 - 1.0) * 100.0 if ma20 else None
    win52 = closes[-252:] if len(closes) >= 252 else closes
    lo52, hi52 = min(win52), max(win52)
    pos52 = (last - lo52) / (hi52 - lo52) * 100.0 if hi52 > lo52 else None

    # RSI14
    rsi14 = None
    if len(closes) > 15:
        gains = 0.0; losses = 0.0
        for i in range(-14, 0):
            ch = closes[i] - closes[i - 1]
            if ch >= 0:
                gains += ch
            else:
                losses += -ch
        if losses == 0:
            rsi14 = 100.0
        else:
            rs = gains / losses
            rsi14 = 100.0 - 100.0 / (1.0 + rs)

    # amount stats
    amt20 = None; amt_ratio = None; amt_pct = None
    vals_amt = [a for a in amounts if a is not None]
    if amounts and amounts[-1] is not None and len(vals_amt) >= 20:
        last_amt = amounts[-1]
        amt20 = sum(amounts[-20:]) / 20.0
        amt_ratio = last_amt / amt20 if amt20 else None
        hist = [a for a in amounts[-252:] if a is not None]
        if hist:
            amt_pct = sum(1 for x in hist if x <= last_amt) / len(hist) * 100.0

    # relative strength vs benchmark
    rs20 = rs60 = None
    bench_map = {r["date"]: r["close"] for r in bench_series if r.get("close") is not None}
    bdates = sorted(bench_map)
    bcloses = [bench_map[d] for d in bdates]
    if len(bcloses) > 61:
        b1m = _ret_at(bdates, bcloses, bdates[-1], 30)
        b3m = _ret_at(bdates, bcloses, bdates[-1], 91)
        if ret_1m is not None and b1m is not None:
            rs20 = (ret_1m - b1m) * 100.0
        if ret_3m is not None and b3m is not None:
            rs60 = (ret_3m - b3m) * 100.0

    return {
        "ok": True,
        "last": round(last, 4),
        "last_date": last_date,
        "cur_dd": round(cur_dd, 2),
        "dd_peak_date": dates[hi_i],
        "dd_days": len(closes) - 1 - hi_i,
        "max_dd_5y": md5,
        "max_dd_all": md_all,
        "ret_1m": round(ret_1m * 100, 2) if ret_1m is not None else None,
        "ret_3m": round(ret_3m * 100, 2) if ret_3m is not None else None,
        "ret_6m": round(ret_6m * 100, 2) if ret_6m is not None else None,
        "ret_1y": round(ret_1y * 100, 2) if ret_1y is not None else None,
        "cagr_3y": round(cagr_3y * 100, 2) if cagr_3y is not None else None,
        "cagr_5y": round(cagr_5y * 100, 2) if cagr_5y is not None else None,
        "vol_20d": round(vol20, 2) if vol20 is not None else None,
        "vol_60d": round(vol60, 2) if vol60 is not None else None,
        "vol_1y": round(vol1y, 2) if vol1y is not None else None,
        "vol_3y": round(vol3y, 2) if vol3y is not None else None,
        "sharpe_1y": sharpe(cagr_1y := (ret_1y if ret_1y is not None else None), vol1y) if False else (
            round(((ret_1y * 100) - rf) / vol1y, 2) if (ret_1y is not None and vol1y) else None),
        "sharpe_3y": round(((cagr_3y * 100) - rf) / vol3y, 2) if (cagr_3y is not None and vol3y) else None,
        "ma20": round(ma20, 2) if ma20 else None,
        "ma60": round(ma60, 2) if ma60 else None,
        "ma120": round(ma120, 2) if ma120 else None,
        "bias20": round(bias20, 2) if bias20 is not None else None,
        "pos52": round(pos52, 1) if pos52 is not None else None,
        "rsi14": round(rsi14, 1) if rsi14 is not None else None,
        "amount20": round(amt20, 2) if amt20 is not None else None,
        "amount_ratio": round(amt_ratio, 2) if amt_ratio is not None else None,
        "amount_pct": round(amt_pct, 1) if amt_pct is not None else None,
        "rs20": round(rs20, 2) if rs20 is not None else None,
        "rs60": round(rs60, 2) if rs60 is not None else None,
        "dd_series": dd_series,
    }


def percentile(values, cur):
    vals = [v for v in values if v is not None]
    if not vals or cur is None:
        return None
    return round(sum(1 for v in vals if v <= cur) / len(vals) * 100.0, 1)


def trim_series(rows, years=10):
    if not rows:
        return []
    last = rows[-1]["date"]
    cutoff = (datetime.strptime(last, "%Y-%m-%d") - timedelta(days=int(365.25 * years))).strftime("%Y-%m-%d")
    return [r for r in rows if r["date"] >= cutoff]


def temp_label(pe_pct, pb_pct):
    vals = [v for v in (pe_pct, pb_pct) if v is not None]
    if not vals:
        return None, None
    temp = sum(vals) / len(vals)
    if temp >= 70:
        return round(temp, 1), "高估"
    if temp <= 30:
        return round(temp, 1), "低估"
    return round(temp, 1), "中性"


# ------------------------- 主流程 -------------------------
def fetch_sector_data():
    """方案A：行业指数整体估值（A股 + 港股）"""
    out = {"A": {}, "HK": {}}
    tasks = []
    for name, code in A_SECTORS:
        tasks.append(("A", name, code))
    for name, code in HK_SECTORS:
        tasks.append(("HK", name, code))

    def work(item):
        market, name, code = item
        perf = csindex_perf(code, start="20140101")
        ind = csindex_indicator(code)
        tt = tt_index_info(code) if market == "A" else {"ok": False}
        rows = perf.get("rows") or []
        pe = rows[-1]["pe"] if rows and rows[-1].get("pe") is not None else None
        if pe is None and ind.get("ok"):
            pe = ind.get("pe1")
        pe_hist = [r["pe"] for r in rows if r.get("pe") is not None]
        # 10y / available window percentile
        if pe_hist:
            cut = (datetime.now() - timedelta(days=365 * 10)).strftime("%Y-%m-%d")
            h10 = [r["pe"] for r in rows if r["date"] >= cut and r.get("pe") is not None]
            pe_pct = percentile(h10 or pe_hist, pe)
            win = "近10年" if h10 else "成立以来"
        else:
            pe_pct = None; win = ""
        dp = ind.get("dp1") if ind.get("ok") else None
        dp_date = ind.get("date") if ind.get("ok") else ""
        # stale check: indicator older than 90 days -> ignore
        stale = False
        if dp_date:
            try:
                if (datetime.now() - datetime.strptime(dp_date, "%Y-%m-%d")).days > 90:
                    stale = True
            except Exception:
                pass
        if stale:
            dp = None
        pb = tt.get("pb") if tt.get("ok") else None
        pb_pct = tt.get("pb_pct_10y") if tt.get("ok") else None
        temp, label = temp_label(pe_pct, pb_pct)
        return market, name, {
            "code": code, "pe": round(pe, 2) if pe is not None else None,
            "pe_pct": pe_pct, "pe_window": win,
            "pb": round(pb, 3) if pb is not None else None,
            "pb_pct": round(pb_pct, 1) if pb_pct is not None else None,
            "dp": round(dp, 2) if dp is not None else None,
            "dp_date": dp_date if not stale else "",
            "temp": temp, "label": label,
            "source": "中证官网+天天基金" if market == "A" else "中证官网(港股通行业指数)",
            "note": "PB缺失" if market == "HK" else "",
        }

    with ThreadPoolExecutor(max_workers=5) as ex:
        for market, name, val in ex.map(work, tasks):
            out[market][name] = val
    return out


def main():
    t0 = time.time()
    print("fetch 10Y bond ...")
    bond = bond_10y()
    rf = bond["value"] if bond.get("ok") else 0.0
    print("  bond:", bond)

    print("fetch benchmark 000300 ...")
    hs300 = csindex_perf("000300", start="20140101")

    # 先抓主标的的原始数据
    raw_assets = []
    for a in ASSETS:
        print("fetch asset:", a["name"])
        item = dict(a)
        if a["kind"] == "csi":
            perf = csindex_perf(a["index_code"], start="20050101")
            ind = csindex_indicator(a["index_code"])
            weights = csindex_industry_weights(a["index_code"])
            tt = tt_index_info(a["index_code"])
            item.update(perf=perf, indicator=ind, weights=weights, tt=tt)
        elif a["kind"] == "hsi":
            kl = tencent_etf_kline(a["etf_symbol"], count=2000)
            tt = tt_index_info(a["index_code"])
            fs = hshylv_factsheet()
            item.update(kl=kl, tt=tt, facts=fs)
        elif a["kind"] == "us":
            item.update(kl=yahoo_kline(a.get("yahoo_symbol", "%5EGSPC"), years=10))
        elif a["kind"] == "fund_nav":
            item.update(nav=tt_nav_history(a["fund_code"]))
        raw_assets.append(item)

    print("fetch industry sector valuations (A + HK) ...")
    sector_vals = fetch_sector_data()

    # 组装
    assets_out = []
    benchmarks = {}
    # benchmark 000922 for relative strength
    csi_div_raw = next((x for x in raw_assets if x["id"] == "csi_div"), None)
    if csi_div_raw:
        benchmarks["csi_div"] = [{"date": r["date"], "close": r["close"]} for r in trim_series(csi_div_raw["perf"]["rows"])]
    if hs300.get("rows"):
        benchmarks["hs300"] = [{"date": r["date"], "close": r["close"]} for r in trim_series(hs300["rows"])]

    for x in raw_assets:
        a = {k: x[k] for k in ["id", "name", "group", "kind", "index_code", "vehicle", "note"]}
        # series
        if x["kind"] == "csi":
            rows = x["perf"]["rows"]
            ind = x["indicator"]
            tt = x["tt"]
            series = rows
            data_note = "中证官网价格指数"
            amount_label = "成交额(亿元)"
        elif x["kind"] == "hsi":
            rows = x["kl"]["rows"]
            tt = x["tt"]
            fs = x["facts"]
            series = rows
            data_note = "ETF 159545 价格口径（2024-03 起）"
            amount_label = "成交量"
        elif x["kind"] == "us":
            rows = x["kl"]["rows"]
            tt = {"ok": False}; fs = {"ok": False}
            series = rows
            data_note = f"指数 {a['index_code']}（Yahoo）"
            amount_label = "成交量"
        else:
            rows = x["nav"]["rows"]
            tt = {"ok": False}; fs = {"ok": False}
            series = rows
            data_note = "519981 累计净值"
            amount_label = "成交量"

        series = trim_series(series)
        # technicals benchmark: 000922 itself -> 000300; others -> 000922
        bench_key = "hs300" if a["id"] == "csi_div" else "csi_div"
        bench_series = benchmarks.get(bench_key) or []
        tech = compute_tech(series, rf, bench_series)
        tech["bench"] = "沪深300" if bench_key == "hs300" else "中证红利"
        tech["data_note"] = data_note
        tech["amount_label"] = amount_label

        # valuation
        val = {"pe": None, "pe_pct": None, "pe_window": "", "pb": None, "pb_pct": None,
               "dp": None, "dp_date": "", "roe": None, "dp_source": "", "note": ""}
        if x["kind"] == "csi":
            rows_all = x["perf"]["rows"]
            pe_hist = [r["pe"] for r in rows_all if r.get("pe") is not None]
            pe = rows_all[-1]["pe"] if rows_all and rows_all[-1].get("pe") is not None else None
            if pe_hist:
                cut = (datetime.now() - timedelta(days=365 * 10)).strftime("%Y-%m-%d")
                h10 = [r["pe"] for r in rows_all if r["date"] >= cut and r.get("pe") is not None]
                val["pe_pct"] = percentile(h10 or pe_hist, pe)
                val["pe_window"] = "近10年" if h10 else "成立以来"
            val["pe"] = round(pe, 2) if pe is not None else None
            ind = x["indicator"]
            if ind.get("ok"):
                val["dp"] = ind.get("dp1")
                val["dp_date"] = ind.get("date")
                val["dp_source"] = "中证官网 indicator.xls"
            if tt.get("ok"):
                val["pb"] = round(tt["pb"], 3) if tt.get("pb") is not None else None
                val["pb_pct"] = round(tt["pb_pct_10y"], 1) if tt.get("pb_pct_10y") is not None else None
                val["roe"] = round(tt["roe"], 2) if tt.get("roe") is not None else None
        elif x["kind"] == "hsi":
            if tt.get("ok"):
                val["pe"] = round(tt["pe_ttm"], 2) if tt.get("pe_ttm") is not None else None
                val["pe_pct"] = round(tt["pe_pct_10y"], 1) if tt.get("pe_pct_10y") is not None else None
                val["pe_window"] = "天天基金10年"
                val["pb"] = round(tt["pb"], 3) if tt.get("pb") is not None else None
                val["pb_pct"] = round(tt["pb_pct_10y"], 1) if tt.get("pb_pct_10y") is not None else None
                val["roe"] = round(tt["roe"], 2) if tt.get("roe") is not None else None
            if fs.get("ok"):
                val["dp"] = fs["dividend_yield"]
                val["dp_date"] = fs.get("asof", "")
                val["dp_source"] = "恒生月报 factsheet"
                val["note"] = f"恒生月报 {fs.get('asof','')}"
        if val["dp"] is not None and bond.get("ok"):
            val["spread"] = round(val["dp"] - bond["value"], 2)
        else:
            val["spread"] = None

        # industry weights
        weights_l1, weights_detail, sector_source = [], [], None
        if x["kind"] == "csi":
            w = x["weights"]
            if w.get("ok"):
                weights_l1 = w["weights"]
            detail = tt.get("top_industries") if tt.get("ok") else []
            if detail and sum(i["weight"] for i in detail) >= 50:
                weights_detail = detail
            sector_source = "HK" if a["group"] == "港股红利" else "A"
        elif x["kind"] == "hsi":
            fs = x["facts"]
            if fs.get("ok"):
                # HSICS 明细
                weights_detail = [{"name": k, "weight": v} for k, v in
                                  sorted(((k, round(v, 2)) for k, v in
                                          {d["name"]: d["weight"] for d in fs["industry_weights_hsics"]}.items()),
                                         key=lambda kv: -kv[1])]
                # 映射到中证一级
                agg = {}
                for d in fs["industry_weights_hsics"]:
                    csi_name = HSICS_TO_CSI.get(d["name"])
                    if csi_name:
                        agg[csi_name] = round(agg.get(csi_name, 0.0) + d["weight"], 2)
                weights_l1 = [{"name": k, "weight": v} for k, v in sorted(agg.items(), key=lambda kv: -kv[1])]
                sector_source = "HK"
        if not weights_l1 and weights_detail:
            # fallback: use detail as l1 if no mapping
            weights_l1 = weights_detail
        a["weights_l1"] = weights_l1
        a["weights_detail"] = weights_detail
        a["sector_source"] = sector_source

        a["valuation"] = val
        a["tech"] = tech
        a["series"] = {
            "dates": [r["date"] for r in series],
            "close": [round(r["close"], 4) for r in series],
            "amount": [r.get("amount") for r in series],
            "pe": [r.get("pe") for r in series],
            "dd": tech.get("dd_series") if tech.get("ok") else [],
        }
        assets_out.append(a)

    data = {
        "meta": {
            "title": "红利资产看板",
            "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
            "data_date": max([a["tech"].get("last_date", "") for a in assets_out if a["tech"].get("ok")] or [""]),
            "bond_10y": bond,
            "rf": rf,
            "sector_vals": sector_vals,
            "benchmarks": benchmarks,
            "notes": [
                "PE 主口径：中证官网 index-perf 的 peg（TTM），分位由官网历史序列自算，窗口标注在指标旁。",
                "PB 与 PB 分位来自天天基金 TTFUND_INDEX_INFO（10 年分位）；港股行业 PB 缺失显示 —。",
                "股息率：中证系用中证官网 indicator.xls 的 D/P1（总股本）；HSHYLV 用恒生月报。",
                "HSHYLV 技术面用 ETF 159545 价格口径；519981 用累计净值口径；标普500 用 ^GSPC。",
                "行业估值为方案 A：行业指数整体估值（中证一级行业指数 / 中证港股通行业综合指数），不是该指数持仓加权。",
            ],
        },
        "assets": assets_out,
    }
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"done in {time.time()-t0:.1f}s -> {OUT}")


if __name__ == "__main__":
    main()
