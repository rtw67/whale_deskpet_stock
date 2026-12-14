# -*- coding: utf-8 -*-
"""行情数据：大盘指数、行业板块和成分股、分时（今天 / 前几天）、两市量能、国家队 ETF、收盘价。

都走 stock.proxy；按 同花顺 -> 东财 -> 新浪 的顺序，前一家连不上才换下一家：
    指数      东财 push2 ulist（带涨跌家数）-> 同花顺 realhead -> 腾讯 qt.gtimg.cn -> 新浪 hq.sinajs.cn
    分时      今天：东财 push2his trends2 -> 同花顺 v6/time（每分钟成交额）-> 腾讯 5 日分时 -> 新浪 5 分钟 K 线
              前几天：同花顺没有多日分时，东财 trends2 -> 腾讯 5 日分时 -> 新浪 5 分钟 K 线；一天只拉一次
    量能      两市（上证 + 深证成指）前几天的分时，用来推算全天成交额、和昨天同一时刻比
    ETF       各自的分时，和前几天同一时刻 / 同一时段比
    行业板块  东财 push2 clist fs=m:90+t:2（带主力净流入，概念板块是 t:3）；连不上换新浪行业
              （同花顺的板块要抓网页、有反爬 cookie，不用）
    收盘价    东财 ulist -> 同花顺 realhead -> 腾讯 qt.gtimg.cn -> 新浪 hq.sinajs.cn
    全市统计  东财 clist 全 A 股（每页 100，并发翻页）-> 新浪 hs_a 全列表；两家都没有现成的「涨跌分布」接口
东财断了以后 10 分钟内都用新浪，不来回切：两边的板块分类不一样，来回切会让 5 分钟对比乱掉。
同花顺断了以后 THS_PAUSE 秒内直接用后面的。

这里的函数都会联网、会慢，只在后台线程里调。
"""

import json
import re
import struct
import time
import urllib.parse

from deskpet import net
from deskpet.util import data_path, load_json, save_json

import _xls as xls
from _common import Pause, pmap

INDEXES = ["1.000001", "0.399001", "0.399006", "1.000688", "1.000300"]
EM_PAUSE = 600                                    # 东财断了以后多久不再试（秒）
THS_PAUSE = 300                                   # 同花顺断了以后多久不再试（秒）
VOL_CODES = ("sh000001", "sz399001")              # 两市成交额 = 上证 + 深证成指（深市全部）
THS_IDX = {"sh000001": "zs_1A0001", "sz399001": "zs_399001", "sz399006": "zs_399006",
           "sh000688": "zs_1B0688", "sh000300": "zs_1B0300"}


def _ths_ok(code):
    """同花顺能不能查这个代码：指数（sh000xxx / sz399xxx）只认 THS_IDX 里有的，其他的会被当成同号的个股。"""
    return code in THS_IDX or not (code.startswith("sh000") or code.startswith("sz399"))
THS_REF = {"Referer": "https://stockpage.10jqka.com.cn/"}
SINA_REF = {"Referer": "https://finance.sina.com.cn"}
# 国家队（中央汇金，2025 年报前十大持有人）持有的宽基 ETF。config 的 watch_etfs 可改：{"sh510300": "显示名", ...}
ETFS = {
    "sh510300": "沪深300ETF华泰柏瑞", "sh510310": "沪深300ETF易方达", "sh510330": "沪深300ETF华夏",
    "sz159919": "沪深300ETF嘉实",
    "sh510050": "上证50ETF华夏", "sh510100": "上证50ETF易方达",
    "sh510500": "中证500ETF南方", "sh512500": "中证500ETF华夏", "sz159922": "中证500ETF嘉实",
    "sh512100": "中证1000ETF南方", "sz159845": "中证1000ETF华夏", "sh560010": "中证1000ETF广发",
    "sz159629": "中证1000ETF富国",
    "sz159915": "创业板ETF易方达", "sz159977": "创业板ETF天弘",
    "sh588000": "科创50ETF华夏", "sh588080": "科创50ETF易方达",
    "sz159901": "深证100ETF易方达", "sh515800": "中证800ETF汇添富",
}

_em = Pause("东财", EM_PAUSE)
_ths_pause = Pause("同花顺", THS_PAUSE)
_cache = {"sina_boards": (0.0, []), "hist": {}}  # hist: 代码 -> (哪天拉的, 前几天的分时)


# ---------------------------------------------------------------------- 各家接口
def _eastmoney(url, proxy):
    """东财 push2 列表接口 -> data.diff。断了 EM_PAUSE 秒内直接跳过（抛 OSError），调用方换新浪。"""
    d = _em.call(lambda: net.get_json(url, proxy, retry=False))
    rows = ((d or {}).get("data") or {}).get("diff") or []
    if not rows:
        raise OSError("东财没返回数据")
    return rows


def _ths(path, proxy):
    """同花顺 d.10jqka.com.cn 的 JSONP -> dict。断了 THS_PAUSE 秒内直接跳过（抛 OSError），调用方换东财。"""
    def get():
        t = net.get_bytes("https://d.10jqka.com.cn/v6/" + path, proxy, headers=THS_REF, retry=False)
        t = t.decode("utf-8", "replace")
        return json.loads(t[t.find("(") + 1:t.rfind(")")])
    return _ths_pause.call(get)


def _ths_code(code):
    """sh510300 -> hs_510300；指数用同花顺自己的代码（上证 zs_1A0001 …）。"""
    return THS_IDX.get(code) or "hs_" + code[2:]


def ths_realhead(proxy, code):
    """同花顺 realhead（sh510300 这种代码）：10 现价、199112 涨跌幅、19 成交额、time 行情时间。"""
    return _ths("realhead/%s/last.js" % _ths_code(code), proxy)["items"]


def sina_quotes(proxy, codes):
    """新浪 hq.sinajs.cn，GBK -> [(sh000001, 字段列表)]，按返回的顺序。
    字段：名称,今开,昨收,现价,最高,最低,买一,卖一,成交量,成交额,…,日期,时间。"""
    raw = net.get_bytes("https://hq.sinajs.cn/list=" + ",".join(codes), proxy, headers=SINA_REF)
    out = []
    for line in raw.decode("gb18030", "replace").splitlines():
        if '="' in line:
            out.append((line.split("=")[0][-8:], line.split('"')[1].split(",")))
    return out


def _secid_code(secid):
    """东财的 1.000001 -> sh000001。"""
    return ("sh" if secid.startswith("1.") else "sz") + secid.split(".")[1]


# ---------------------------------------------------------------------- 指数
def fetch_indexes(proxy):
    """几个主要指数 -> (列表, 来源)。东财 -> 同花顺 -> 腾讯 -> 新浪。amount 是当天累计成交额（元）。"""
    try:
        return _em_indexes(proxy), "东财"
    except net.ERRORS:
        pass
    try:
        return pmap(lambda s: _ths_index(proxy, _secid_code(s)), INDEXES), "同花顺"
    except net.ERRORS:
        pass
    try:
        return _qq_indexes(proxy), "腾讯"
    except net.ERRORS:
        return _sina_indexes(proxy), "新浪"


# 外盘：(显示名, 东财 secid, 新浪代码)。纳指期货是 CME 小型纳指（NQ）当月连续，亚洲时段也在交易，看美股情绪用
GLOBAL = (("恒生指数", "100.HSI", "rt_hkHSI"), ("恒生科技", "124.HSTECH", "rt_hkHSTECH"),
          ("日经225", "100.N225", "b_NKY"), ("韩国KOSPI", "100.KS11", "b_KOSPI"),
          ("纳指期货", "103.NQ00Y", "hf_NQ"))


def fetch_global(proxy):
    """港股、日韩指数、纳指期货 -> ([{name, price, pct, at}], 来源)。东财 -> 新浪。at 是行情时间（时间戳）。"""
    try:
        q = urllib.parse.urlencode({"fltt": 2, "invt": 2, "fields": "f2,f3,f12,f13,f124",
                                    "secids": ",".join(s for _, s, _ in GLOBAL)})
        rows = _eastmoney("https://push2.eastmoney.com/api/qt/ulist.np/get?" + q, proxy)
        got = {"%s.%s" % (r.get("f13"), r.get("f12")): r for r in rows}
        out = [{"name": n, "price": got[s].get("f2"), "pct": got[s].get("f3"), "at": got[s].get("f124")}
               for n, s, _ in GLOBAL if s in got and isinstance(got[s].get("f2"), (int, float))]
        if out:
            return out, "东财"
    except net.ERRORS:
        pass
    return _sina_global(proxy), "新浪"


def _sina_global(proxy):
    """新浪：港股 rt_hk（开盘 2、昨收 3、最新价 6、涨跌幅 8、日期 17、时间 18），日韩 b_（价 1、涨跌幅 3、日期 6、时间 7），
    期货 hf_（价 0、昨结算 7、日期 12、时间 6）。时间都是北京时间。"""
    raw = net.get_bytes("https://hq.sinajs.cn/list=" + ",".join(c for _, _, c in GLOBAL), proxy, headers=SINA_REF)
    text = raw.decode("gb18030", "replace")
    out = []
    for name, _, code in GLOBAL:
        m = re.search(r'hq_str_%s="([^"]*)"' % code, text)
        f = m.group(1).split(",") if m else []
        try:
            if code.startswith("rt_hk"):
                price, pct, when = float(f[6]), float(f[8]), f[17] + " " + f[18]
            elif code.startswith("b_"):
                price, pct, when = float(f[1]), float(f[3]), f[6] + " " + f[7]
            else:
                price, when = float(f[0]), f[12] + " " + f[6]
                pct = (price / float(f[7]) - 1) * 100 if float(f[7]) else None
            at = time.mktime(time.strptime(when.replace("/", "-")[:19], "%Y-%m-%d %H:%M:%S"
                                           if when.count(":") == 2 else "%Y-%m-%d %H:%M"))
        except (ValueError, IndexError, ZeroDivisionError):
            continue
        out.append({"name": name, "price": price, "pct": round(pct, 2) if pct is not None else None, "at": int(at)})
    if not out:
        raise OSError("新浪没返回外盘")
    return out


def _ths_index(proxy, code):
    d = ths_realhead(proxy, code)
    at = time.mktime(time.strptime(d["time"][:19], "%Y-%m-%d %H:%M:%S"))
    return {"code": code[2:], "name": d.get("name") or "", "pct": float(d["199112"]), "price": float(d["10"]),
            "amount": float(d["19"]), "up": None, "down": None, "at": int(at)}


def _em_indexes(proxy):
    q = urllib.parse.urlencode({"fltt": 2, "invt": 2, "fields": "f2,f3,f6,f12,f14,f104,f105,f124",
                                "secids": ",".join(INDEXES)})
    rows = _eastmoney("https://push2.eastmoney.com/api/qt/ulist.np/get?" + q, proxy)
    return [{"code": r.get("f12"), "name": r.get("f14"), "pct": r.get("f3"), "price": r.get("f2"),
             "amount": r.get("f6"), "up": r.get("f104"), "down": r.get("f105"), "at": r.get("f124")}
            for r in rows]


def _sina_indexes(proxy):
    out = []
    for code, f in sina_quotes(proxy, [_secid_code(c) for c in INDEXES]):
        try:
            price, prev = float(f[3]), float(f[2])
            at = time.mktime(time.strptime(f[30] + " " + f[31], "%Y-%m-%d %H:%M:%S"))
            amount = float(f[9])
        except (ValueError, IndexError):
            continue
        pct = round((price / prev - 1) * 100, 2) if prev else None
        out.append({"code": code[2:], "name": f[0], "pct": pct, "price": price, "amount": amount,
                    "up": None, "down": None, "at": int(at)})
    return out


# ---------------------------------------------------------------------- 板块
BOARD_TTL = 20                    # 行业板块全表留多久（秒）：一轮盯盘里领涨、领跌各要一次，共用一份


def fetch_boards(proxy, limit=50, desc=True, concept=False, by="pct"):
    """行业（或概念）板块按涨跌幅（by="pct"）或主力净流入（by="inflow"）排 -> (列表, 来源)。
    东财带主力净流入和成交额；新浪只有行业：按涨幅排时没有资金，按资金排时用新浪的板块资金流
    （那是全部成交的净流入，不分主力；成交额用流入 + 流出近似）。
    行业只有 90 个左右：一次拉全表（BOARD_TTL 秒内复用），领涨从头取、领跌从尾取，不用各拉一次。
    概念有好几百个，一页装不下，还是按方向各拉。"""
    if concept:
        return _fetch_boards(proxy, limit, desc, concept, by)
    key = "boards_" + by
    hit = _cache.get(key)
    if not hit or time.time() - hit[0] > BOARD_TTL:
        full, src = _fetch_boards(proxy, MARKET_PAGE, True, False, by)
        hit = _cache[key] = (time.time(), full, src)
    _, full, src = hit
    if len(full) >= MARKET_PAGE and not desc:          # 满一页说明可能没拉全，尾巴不可信：反向单独拉
        return _fetch_boards(proxy, limit, desc, concept, by)
    return (full if desc else full[::-1])[:limit], src


def _fetch_boards(proxy, limit, desc, concept, by):
    q = urllib.parse.urlencode({"pn": 1, "pz": limit, "po": 1 if desc else 0, "np": 1, "fltt": 2,
                                "invt": 2, "fid": "f62" if by == "inflow" else "f3",
                                "fs": "m:90+t:%d" % (3 if concept else 2),
                                "fields": "f3,f12,f14,f6,f62"})
    try:
        rows = _eastmoney("https://push2.eastmoney.com/api/qt/clist/get?" + q, proxy)
        return [{"code": r.get("f12"), "name": r.get("f14"), "pct": r.get("f3"), "inflow": r.get("f62"),
                 "amount": r.get("f6")}
                for r in rows], "东财"
    except net.ERRORS:
        if by == "inflow":
            return _sina_flow(proxy, limit, desc), "新浪"
        if concept:                                                # 新浪没有概念板块
            return [], "新浪"
        out = sorted(_sina_boards(proxy), key=lambda b: b["pct"], reverse=desc)
        return out[:limit], "新浪"


def _sina_flow(proxy, limit, desc):
    """新浪行业板块资金流（MoneyFlow.ssl_bkzj_bk，fenlei=0 是新浪行业，和 newSinaHy 的板块对得上）。"""
    q = urllib.parse.urlencode({"page": 1, "num": limit, "sort": "netamount", "asc": 0 if desc else 1, "fenlei": 0})
    rows = net.get_json("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                        "MoneyFlow.ssl_bkzj_bk?" + q, proxy, headers=SINA_REF)
    out = []
    for r in rows or []:
        try:
            out.append({"code": r["category"], "name": r["name"], "pct": round(float(r["avg_changeratio"]) * 100, 2),
                        "inflow": float(r["netamount"]),
                        "amount": float(r["inamount"]) + float(r["outamount"])})
        except (KeyError, TypeError, ValueError):
            continue
    if not out:
        raise OSError("新浪没返回板块资金流")
    return out


def _sina_boards(proxy):
    """新浪行业板块 newSinaHy.php，GBK。字段：代码,名称,家数,均价,涨跌额,涨跌幅,成交量,成交额,领涨股…
    涨、跌两个榜各要一次，20 秒内用缓存。"""
    at, data = _cache["sina_boards"]
    if time.time() - at < 20:
        return data
    raw = net.get_bytes("https://vip.stock.finance.sina.com.cn/q/view/newSinaHy.php", proxy, headers=SINA_REF)
    text = raw.decode("gb18030", "replace")
    try:
        d = json.loads(text[text.find("{"):text.rfind("}") + 1])
    except ValueError:
        return []
    out = []
    for v in d.values():
        f = str(v).split(",")
        try:
            amt = float(f[7]) if len(f) > 7 else None        # 成交额（元）
            out.append({"code": f[0], "name": f[1], "pct": round(float(f[5]), 2), "inflow": None,
                        "amount": amt})
        except (ValueError, IndexError):
            continue
    _cache["sina_boards"] = (time.time(), out)
    return out


# ---------------------------------------------------------------------- 全市场
MARKET_FS = "m:0+t:6,m:0+t:80,m:1+t:2,m:1+t:23,m:0+t:81+s:2048"     # 沪深京全部 A 股
MARKET_PAGE = 100                                                  # 东财 clist 每页最多 100 条
MARKET_TTL = 330                                                   # 全市场快照留多久（秒），见 fetch_market_rows
# 涨跌区间（不含涨跌停的股票）：跌 7% 以下、-7~-5、-5~-3、-3~0、平、0~3、3~5、5~7、涨 7% 以上
BUCKETS = (("≤-7", "down"), ("-7~-5", "down"), ("-5~-3", "down"), ("-3~0", "down"),
           ("0", "flat"), ("0~3", "up"), ("3~5", "up"), ("5~7", "up"), (">7", "up"))


def _limit_pct(code, name):
    """这个股票今天的涨跌停幅度：创业板 / 科创板 20%，北交所 30%，主板 ST 5%，其余 10%。"""
    code = str(code or "")
    if code.startswith(("688", "300", "301")):
        return 20.0
    if code.startswith(("4", "8", "92")):
        return 30.0
    if "ST" in (name or "").upper():
        return 5.0
    return 10.0


def _market_url(pn):
    return "https://push2.eastmoney.com/api/qt/clist/get?" + urllib.parse.urlencode(
        {"pn": pn, "pz": MARKET_PAGE, "po": 1, "np": 1, "fltt": 2, "invt": 2, "fid": "f3",
         "fs": MARKET_FS, "fields": "f2,f3,f12,f14,f24"})


SINA_MKT = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            "Market_Center.getHQNodeData")
SINA_CNT = ("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
            "Market_Center.getHQNodeStockCount?node=hs_a")


def fetch_market_rows(proxy):
    """全市场快照 [(六位代码, 名称, 今日涨跌幅, 60 日涨跌幅, 现价)]，东财 -> 新浪（新浪没有 60 日涨幅）。
    MARKET_TTL 秒内用缓存：涨跌统计（默认 300 秒一次）和严重异动预警（300 秒）共用这一份，
    东财一页最多 100 条，全市场要翻 50 多页，各拉一遍太费。
    """
    hit = _cache.get("market_rows")
    if hit and time.time() - hit[0] < MARKET_TTL:
        return hit[1]
    try:
        rows = _em_market_rows(proxy)
    except net.ERRORS:
        rows = _sina_market_rows(proxy)
    _cache["market_rows"] = (time.time(), rows)
    return rows


def fetch_market_stats(proxy):
    """全市场涨跌家数、涨跌区间分布、涨停 / 跌停数。东财 -> 新浪。

    涨停 / 跌停按「涨跌幅到了这只票的涨跌停幅度」判断（创业板科创板 20%、北交所 30%、主板 ST 5%）。
    分布里不含涨跌停的票（它们单独计数）。
    """
    return _tally(fetch_market_rows(proxy))


def _em_market_rows(proxy):
    """东财：首页要拿 total，剩下并发翻页。每页最多 100 条。-> [(代码, 名称, 涨跌幅, 60 日涨跌幅, 现价)]"""
    d = _em.call(lambda: net.get_json(_market_url(1), proxy, retry=False))
    data = (d or {}).get("data") or {}
    total = int(data.get("total") or 0)
    rows = list(data.get("diff") or [])
    if not total or not rows:
        raise OSError("东财没返回全市场数据")
    pages = (total + MARKET_PAGE - 1) // MARKET_PAGE
    if pages > 1:
        rows += [r for chunk in pmap(lambda n: _eastmoney(_market_url(n), proxy), range(2, pages + 1), workers=8)
                 for r in chunk]
    return [(r.get("f12"), r.get("f14"), r.get("f3"), r.get("f24"), r.get("f2")) for r in rows]


def _sina_market_rows(proxy):
    """新浪：hs_a 全部 A 股，每页也是 100 条，并发翻页。-> [(代码, 名称, 涨跌幅, None, None)]"""
    total = int(net.get_bytes(SINA_CNT, proxy).decode("gb18030", "replace").strip().strip('"') or 0)
    pages = (total + MARKET_PAGE - 1) // MARKET_PAGE
    if not pages:
        raise OSError("新浪没返回股票总数")

    def page(n):
        q = urllib.parse.urlencode({"page": n, "num": MARKET_PAGE, "sort": "symbol", "asc": 1, "node": "hs_a"})
        raw = net.get_bytes(SINA_MKT + "?" + q, proxy, headers=SINA_REF).decode("gb18030", "replace")
        return json.loads(raw)
    rows = [r for chunk in pmap(page, range(1, pages + 1), workers=8) for r in chunk if r]
    if not rows:
        raise OSError("新浪没返回全市场数据")
    return [(str(r.get("symbol") or "")[2:], r.get("name") or "", r.get("changepercent"),
             None, None) for r in rows]


def _tally(rows):
    """[(代码, 名称, 涨跌幅, ...)] -> 家数、区间分布、涨跌停数。"""
    up = down = flat = limit_up = limit_down = total = 0
    counts = [0] * len(BUCKETS)
    for code, name, x, *_ in rows:
        try:
            x = float(x)
        except (TypeError, ValueError):
            continue
        total += 1
        lim = _limit_pct(code, name)
        if x >= lim - 0.3:
            limit_up += 1
            continue
        if x <= -(lim - 0.3):
            limit_down += 1
            continue
        if x > 0:
            up += 1
        elif x < 0:
            down += 1
        else:
            flat += 1
        i = 0 if x <= -7 else 1 if x <= -5 else 2 if x <= -3 else 3 if x < 0 else 4 if x == 0             else 5 if x <= 3 else 6 if x <= 5 else 7 if x <= 7 else 8
        counts[i] += 1
    return {"up": up, "down": down, "flat": flat, "limit_up": limit_up, "limit_down": limit_down,
            "buckets": [{"label": lab, "count": n, "kind": kind} for (lab, kind), n in zip(BUCKETS, counts)],
            "total": total, "at": time.time()}


# ---------------------------------------------------------------------- 选股范围（指数成分股）
UNIVERSES = {"A500": "000510", "沪深300": "000300", "中证500": "000905", "中证1000": "000852",
             "中证800": "000906", "上证50": "000016"}
UNIVERSE_DAYS = 7                                  # 成分股多久重新拉一次（指数半年调一次样，一周足够新）


CSI_CONS = "https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/file/autofile/cons/%scons.xls"


def fetch_index_members(proxy, index_code):
    """指数成分股 -> 六位代码集合。中证指数官网的成分股名单（.xls，用 _xls 读字符串表）；
    拉不到再用新浪「最新成分」页（新浪的翻页会重复，凑不齐时宁可不用）。"""
    try:
        raw = net.get_bytes(CSI_CONS % index_code, proxy, headers={"Referer": "https://www.csindex.com.cn/"},
                            timeout=25)
        codes = {s for s in xls.xls_strings(raw) if re.fullmatch(r"\d{6}", s)} - {index_code}
        if len(codes) >= 30:
            return codes
    except (net.ERRORS + (struct.error,)):
        pass
    out = set()
    for page in range(1, 60):
        url = ("https://vip.stock.finance.sina.com.cn/corp/view/vII_NewestComponent.php?page=%d&indexid=%s"
               % (page, index_code))
        text = net.get_bytes(url, proxy, headers=SINA_REF, timeout=20).decode("gb18030", "replace")
        codes = re.findall(r'<td><div align="center">(\d{6})</div></td>', text)
        if not codes or set(codes) <= out:
            break
        out |= set(codes)
    if not out:
        raise OSError("拉不到 %s 的成分股" % index_code)
    return out


def universe(proxy, name):
    """选股范围 -> 六位代码集合；"all" / 空 / 不认识的名字 -> None（全市场）。
    名字可以是 UNIVERSES 里的（A500、沪深300…），也可以直接写指数代码（000510）。
    成分股存在 data/stock_universe_<指数>.json，UNIVERSE_DAYS 天拉一次；拉不到就用上次存的。"""
    if not name or str(name).lower() == "all":
        return None
    index = UNIVERSES.get(name) or (name if str(name).isdigit() and len(str(name)) == 6 else None)
    if not index:
        return None
    path = data_path("stock_universe_%s.json" % index)
    hit = load_json(path, {}) or {}
    fresh = hit.get("at", 0) > time.time() - UNIVERSE_DAYS * 86400
    if hit.get("codes") and fresh:
        return set(hit["codes"])
    try:
        codes = fetch_index_members(proxy, index)
        save_json(path, {"at": time.time(), "index": index, "codes": sorted(codes)})
        return codes
    except net.ERRORS:
        return set(hit["codes"]) if hit.get("codes") else None


# ---------------------------------------------------------------------- 自选股
def a_share(code):
    """自选里的写法 -> 带市场的代码（sh603893 / sz000938）；港股、看不懂的返回 None。北交所用 bj 前缀。"""
    c = str(code).strip().lower()
    if c.startswith("hk"):
        return None
    if c[:2] in ("sh", "sz", "bj") and c[2:].isdigit() and len(c) == 8:
        return c
    if c.isdigit() and len(c) == 6:
        if c.startswith(("5", "6", "9")):
            return "sh" + c
        if c.startswith(("4", "8")):
            return "bj" + c
        return "sz" + c
    return None


def hk_share(code):
    """港股的写法 -> hk00883（五位）；不是港股返回 None。"""
    c = str(code).strip().lower()
    if c.startswith("hk") and c[2:].isdigit() and len(c[2:]) <= 5:
        return "hk" + c[2:].zfill(5)
    return None


def quote_code(code):
    """自选里的写法 -> 行情里用的键：A 股 sh603893 / sz000938，港股 hk00883；看不懂的 None。"""
    return a_share(code) or hk_share(code)


def _secid(code):
    return ("1." if code.startswith("sh") else "0.") + code[2:]


def _stock_limit(code, name):
    """涨跌停幅度。和全市场统计用的是同一套规则。"""
    return _limit_pct(code[2:], name)


def fetch_stock_quotes(proxy, codes):
    """自选股实时行情 -> {sh603893 / hk00883: {name, price, pct, amount, ratio}}。东财 -> 腾讯。
    ratio 是量比（今天的每分钟成交量 / 过去几天平均），A 股东财腾讯都有；港股没有（None）。
    港股成交额是港元；腾讯用 r_hk 实时行情（不带 r_ 的是延时 15 分钟）。"""
    want = {}
    for c in codes:
        a = quote_code(c)
        if a:
            want[a[2:]] = a
    if not want:
        return {}
    out = {}
    try:
        q = urllib.parse.urlencode({"fltt": 2, "invt": 2, "fields": "f2,f3,f6,f10,f12,f14,f15,f16,f124",
                                    "secids": ",".join("116." + c[2:] if c.startswith("hk") else _secid(c)
                                                       for c in want.values())})
        rows = _eastmoney("https://push2.eastmoney.com/api/qt/ulist.np/get?" + q, proxy)
        for r in rows:
            code = want.get(str(r.get("f12")))
            if not code:
                continue
            ratio = r.get("f10")
            out[code] = {"name": r.get("f14") or code, "price": r.get("f2"), "pct": r.get("f3"),
                         "amount": r.get("f6"), "high": r.get("f15"), "low": r.get("f16"),
                         "ratio": ratio if isinstance(ratio, (int, float)) else None,
                         "at": r.get("f124") if isinstance(r.get("f124"), (int, float)) else None}
    except net.ERRORS:
        pass
    miss = [c for c in want.values() if c not in out or not isinstance(out[c].get("price"), (int, float))]
    if not miss:
        return out
    try:                                            # 东财断了、或者有几只没给（港股有时不给）：腾讯补
        for code, d in qq_quotes(proxy, ["r_" + c if c.startswith("hk") else c for c in miss]).items():
            out[code] = {"name": d["name"], "price": d["price"], "pct": d["pct"], "amount": d["amount"],
                         "high": d.get("high"), "low": d.get("low"), "ratio": d.get("ratio"), "at": d.get("at")}
    except net.ERRORS:
        pass
    return out


PERIOD_KLT = {"30m": 30, "day": 101, "week": 102}
TIER_PERIOD = {"daily": "30m", "weekly": "day", "monthly": "week"}
PERIOD_NAME = {"30m": "30 分 K", "day": "日 K", "week": "周 K"}


def signal_period_for(code, periods=None):
    """这只股票按自选分级用哪种 K 线算买卖点：日标的 30 分 K、周标的日 K、月标的周 K。
    分级存在 data/stock_tiers.json（没有记录就是日标的）。那里的代码和自选列表一样是 002714 这种，
    调用方可能传 sz002714：带不带市场前缀都认。"""
    d = load_json(data_path("stock_tiers.json"), {}) or {}
    c = str(code).lower()
    keys = [c, c[2:]] if c[:2] in ("sh", "sz", "bj") and c[2:].isdigit() else [c]
    tier = next((d[k] for k in keys if k in d), "daily")
    mapping = dict(TIER_PERIOD, **(periods or {}))
    return mapping.get(tier, "30m"), tier


def _bar_key(s):
    """各种源的日期写法 -> 统一键：日/周 YYYYMMDD，30 分钟 YYYYMMDDHHMM。"""
    return str(s).replace("-", "").replace(" ", "").replace(":", "")


def _daily_bars(proxy, code, n=8):
    """日 K -> [(键, 收盘, 最高, 最低, 成交量)]。等价于 _bars(..., "day")。"""
    return _bars(proxy, code, "day", n)


def _bars(proxy, code, period="day", n=70):
    """K 线 -> [(键, 收盘, 最高, 最低, 成交量)]，新的在后。period：30m / day / week。
    成交量各家单位不一样（手 / 股），同一只票同一个来源里前后可比，算量比够用。

    30 分钟：东财 klt=30 -> 腾讯 m30 -> 新浪 scale=30；
    日 K：东财 -> 同花顺 -> 腾讯 -> 新浪；周 K：东财 -> 腾讯 -> 新浪（同花顺这个接口没有周线）。
    """
    def em():
        q = urllib.parse.urlencode({"secid": _secid(code), "klt": PERIOD_KLT[period], "fqt": 1, "lmt": n,
                                    "end": "20500101", "fields1": "f1,f2,f3",
                                    "fields2": "f51,f53,f54,f55,f56"})
        d = _em.call(lambda: net.get_json("https://push2his.eastmoney.com/api/qt/stock/kline/get?" + q,
                                          proxy, retry=False))
        rows = ((d or {}).get("data") or {}).get("klines") or []
        return [(_bar_key(f[0]), float(f[1]), float(f[2]), float(f[3]), _num(f[4]) if len(f) > 4 else None)
                for f in (r.split(",") for r in rows) if len(f) >= 4]

    def ths():
        if period != "day" or not _ths_ok(code):
            raise OSError("同花顺这个接口只有日线，也不认这个指数")
        d = _ths("line/%s/01/last.js" % _ths_code(code), proxy)
        bars = [(_bar_key(f[0]), float(f[4]), float(f[2]), float(f[3]), _num(f[5]) if len(f) > 5 else None)
                for f in (p.split(",") for p in (d.get("data") or "").split(";")) if len(f) >= 5]
        try:                                      # last.js 不含今天；today.js 是今天这一根（带成交量）
            t = _ths("line/%s/01/today.js" % _ths_code(code), proxy).get(_ths_code(code)) or {}
            if t.get("1") and t.get("11") and (not bars or bars[-1][0] < t["1"]):
                bars.append((t["1"], float(t["11"]), float(t["8"]), float(t["9"]), _num(t.get("13"))))
        except (net.ERRORS + (ValueError, KeyError)):
            pass
        return bars

    def qq():
        if period == "30m":
            d = net.get_json("https://ifzq.gtimg.cn/appstock/app/kline/mkline?param=%s,m30,,%d" % (code, n), proxy)
            rows = ((d.get("data") or {}).get(code) or {}).get("m30") or []
        else:
            kind = "week" if period == "week" else "day"
            d = net.get_json("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,%s,,,%d,qfq"
                             % (code, kind, n), proxy)
            data = (d.get("data") or {}).get(code) or {}
            rows = data.get("qfq" + kind) or data.get(kind) or []
        return [(_bar_key(b[0]), float(b[2]), float(b[3]), float(b[4]), _num(b[5]) if len(b) > 5 else None)
                for b in rows if len(b) >= 5]

    def sina():
        scale = {"30m": 30, "day": 240, "week": 1200}[period]
        q = urllib.parse.urlencode({"symbol": code, "scale": scale, "ma": "no", "datalen": n})
        rows = net.get_json("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?" + q,
                            proxy)
        return [(_bar_key(r["day"]), float(r["close"]), float(r["high"]), float(r["low"]), _num(r.get("volume")))
                for r in rows or []]

    for get in (em, ths, qq, sina):
        try:
            bars = get()
        except net.ERRORS:
            continue
        if len(bars) >= 4:
            return bars
    raise OSError("%s 的 %s 拉不到" % (code, PERIOD_NAME.get(period, period)))


def day_ohlc(proxy, code, n=90):
    """日 K 带开盘价 -> [(YYYYMMDD, 开, 收, 高, 低, 成交量)]，新的在后（盘中最后一根是今天正在走的）。因子打分用：
    要拉够 n 的八成才算数。"""
    return kline(proxy, code, "day", n, min_bars=int(n * 0.8))


QQ_PERIOD = {"day": "day", "week": "week", "month": "month"}
SINA_SCALE = {"day": 240, "week": 1200, "month": 7200}
KLT = {"day": 101, "week": 102, "month": 103}


def kline(proxy, code, period="day", n=120, min_bars=2):
    """日 / 周 / 月 K 带开盘价 -> [(YYYYMMDD, 开, 收, 高, 低, 成交量)]，新的在后，前复权。A 股 sh603893、港股 hk00883。
    东财 -> 同花顺（只有 A 股日 K）-> 腾讯（两个域名）-> 新浪（只有 A 股，不复权，只作最后的备用）。
    腾讯的前复权是「减分红」算的，高分红股的老 K 线会算出负数；碰到就改拿后复权，按最新一根收盘价整体换算回前复权。"""
    hk = code.startswith("hk")

    def em():
        secid = HK_INDEX_SECID.get(code) or ("116." + code[2:] if hk else _secid(code))
        q = urllib.parse.urlencode({"secid": secid, "klt": KLT[period], "fqt": 1, "lmt": n, "end": "20500101",
                                    "fields1": "f1,f2,f3", "fields2": "f51,f52,f53,f54,f55,f56"})
        d = _em.call(lambda: net.get_json("https://push2his.eastmoney.com/api/qt/stock/kline/get?" + q,
                                          proxy, retry=False))
        rows = ((d or {}).get("data") or {}).get("klines") or []
        return [(_bar_key(f[0]), float(f[1]), float(f[2]), float(f[3]), float(f[4]), _num(f[5]))
                for f in (r.split(",") for r in rows) if len(f) >= 6]

    def ths():
        if hk or period != "day" or not _ths_ok(code):
            raise OSError("同花顺这个接口只有 A 股日线，也不认这个指数")
        d = _ths("line/%s/01/last.js" % _ths_code(code), proxy)
        bars = [(_bar_key(f[0]), float(f[1]), float(f[4]), float(f[2]), float(f[3]), _num(f[5]))
                for f in (p.split(",") for p in (d.get("data") or "").split(";")) if len(f) >= 6]
        try:
            t = _ths("line/%s/01/today.js" % _ths_code(code), proxy).get(_ths_code(code)) or {}
            if t.get("1") and t.get("11") and (not bars or bars[-1][0] < t["1"]):
                bars.append((t["1"], float(t["7"]), float(t["11"]), float(t["8"]), float(t["9"]), _num(t.get("13"))))
        except (net.ERRORS + (ValueError, KeyError)):
            pass
        return bars[-n:]

    def qq(host):
        kind = QQ_PERIOD[period]

        def rows_of(fq):
            d = net.get_json("https://%s/appstock/app/fqkline/get?param=%s,%s,,,%d,%s" % (host, code, kind, n, fq),
                             proxy)
            data = (d.get("data") or {}).get(code) or {}
            return [(_bar_key(b[0]), float(b[1]), float(b[2]), float(b[3]), float(b[4]), _num(b[5]))
                    for b in (data.get(fq + kind) or data.get(kind) or []) if len(b) >= 6]

        def get():
            bars = rows_of("qfq")
            if bars and min(b[4] for b in bars) <= 0:            # 前复权算出负数：后复权 × 常数
                h = rows_of("hfq")
                if h and h[-1][2]:
                    k = bars[-1][2] / h[-1][2]
                    bars = [(b[0], b[1] * k, b[2] * k, b[3] * k, b[4] * k, b[5]) for b in h]
            return bars
        return get

    def sina():
        if hk:
            raise OSError("新浪这个接口没有港股")
        q = urllib.parse.urlencode({"symbol": code, "scale": SINA_SCALE[period], "ma": "no", "datalen": n})
        rows = net.get_json("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?" + q,
                            proxy)
        return [(_bar_key(r["day"]), float(r["open"]), float(r["close"]), float(r["high"]), float(r["low"]),
                 _num(r.get("volume"))) for r in rows or []]

    for get in (em, ths, qq("web.ifzq.gtimg.cn"), qq("proxy.finance.qq.com/ifzqgtimg"), sina):
        try:
            bars = get()
        except (net.ERRORS + (ValueError, KeyError, IndexError)):
            continue
        if len(bars) >= max(min_bars, 1) and all(b[1] > 0 and b[2] > 0 for b in bars):
            return bars
    raise OSError("%s 的%s拉不到" % (code, {"day": "日 K", "week": "周 K", "month": "月 K"}[period]))


def quote_detail(proxy, code):
    """一只股票的详细报价 -> {name, price, pct, pre, open, high, low, amount（元）, turnover（%）, ratio（量比）,
    pe（市盈率，东财动态 / 腾讯 TTM）, pb, mcap（总市值，元；港股是港元）, src}。拿不到的字段是 None。东财 -> 腾讯。"""
    hk = code.startswith("hk")
    try:
        secid = HK_INDEX_SECID.get(code) or ("116." + code[2:] if hk else _secid(code))
        q = urllib.parse.urlencode({"fltt": 2, "invt": 2, "secid": secid,
                                    "fields": "f43,f44,f45,f46,f48,f50,f58,f60,f116,f162,f167,f168,f170"})
        d = _em.call(lambda: net.get_json("https://push2.eastmoney.com/api/qt/stock/get?" + q, proxy,
                                          timeout=8, retry=False))
        r = (d or {}).get("data") or {}
        if isinstance(r.get("f43"), (int, float)):
            return {"name": r.get("f58"), "price": r["f43"], "pct": _num(r.get("f170")), "pre": _num(r.get("f60")),
                    "open": _num(r.get("f46")), "high": _num(r.get("f44")), "low": _num(r.get("f45")),
                    "amount": _num(r.get("f48")), "turnover": _num(r.get("f168")), "ratio": _num(r.get("f50")),
                    "pe": _num(r.get("f162")), "pb": _num(r.get("f167")), "mcap": _num(r.get("f116")), "src": "东财"}
    except net.ERRORS:
        pass
    raw = net.get_bytes("https://qt.gtimg.cn/q=" + ("r_" + code if hk else code), proxy)
    f = raw.decode("gb18030", "replace").split('"')[1].split("~") if '"' in raw.decode("gb18030", "replace") else []
    if len(f) < 50:
        raise OSError("%s 的报价拉不到" % code)
    # A 股：38 换手、39 市盈率(TTM)、45 总市值(亿)、46 市净率、49 量比；港股：39 市盈率、45 总市值(亿港元)、58 市净率、59 换手
    return {"name": f[1], "price": _num(f[3]), "pct": _num(f[32]), "pre": _num(f[4]), "open": _num(f[5]),
            "high": _num(f[33]), "low": _num(f[34]), "amount": (_num(f[37]) or 0) * (1 if hk else 1e4),
            "turnover": _num(f[59] if hk else f[38]), "ratio": None if hk else _num(f[49]), "pe": _num(f[39]),
            "pb": _num(f[58] if hk else f[46]), "mcap": (_num(f[45]) or 0) * 1e8 or None, "src": "腾讯"}


# ---------------------------------------------------------------------- K 线最后一根
def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _vol(bar):
    return bar[4] if len(bar) > 4 else None


def _update_live_bar(bars, period, today, price, high, low):
    """用实时价更新正在走的这一根 K 线（没有就补上一根），免得信号用的是上一根的收盘价。
    成交量沿用这一根原来的（行情源给的当天累计量）；补出来的新一根没有量（None）。"""
    if not price:
        return bars
    if period == "30m":
        slot = today + time.strftime("%H%M")
        slot = slot[:10] + ("00" if slot[10:12] < "30" else "30")      # 当前这根 30 分钟 K 的开始时间
        if bars and bars[-1][0][:8] == today:
            b = bars[-1]
            return bars[:-1] + [(b[0], price, max(b[2], price), min(b[3], price), _vol(b))]
        return bars + [(slot, price, price, price, None)]
    if period == "day":
        if bars and bars[-1][0] == today:
            b = bars[-1]
            return bars[:-1] + [(today, price, max(high or price, price, b[2]), min(low or price, price, b[3]), _vol(b))]
        return bars + [(today, price, max(high or price, price), min(low or price, price), None)]
    # 周 K：最后一根是本周的话直接更新它，否则补一根（键用今天，排序仍在最后）
    monday = time.strftime("%Y%m%d", time.localtime(time.time() - time.localtime().tm_wday * 86400))
    if bars and bars[-1][0] >= monday:
        b = bars[-1]
        return bars[:-1] + [(b[0], price, max(b[2], price), min(b[3], price), _vol(b))]
    return bars + [(today, price, price, price, None)]


# 算偏离值的基准指数（交易所规则里的「对应分类指数」）：沪市主板上证 A 股指数、深市主板深证 A 股指数、
# 创业板创业板综合指数、科创板科创 50。注意不是上证指数 / 深证成指 / 创业板指。
BENCHES = ("sh000002", "sz399107", "sz399102", "sh000688")


def _benchmark(code):
    """这只票对应的基准指数（见 BENCHES）。"""
    c = code[2:]
    if c.startswith(("688", "689")):
        return "sh000688"
    if c.startswith(("300", "301", "302")):
        return "sz399102"
    if code.startswith("sh"):
        return "sh000002"
    return "sz399107"


# 交易所「严重异常波动」（只看上涨；沪深交易规则 2023 修订版、创业板交易特别规定）：
#   10 个交易日内收盘价涨跌幅偏离值累计 +100%；30 个交易日内 +200%；
#   10 个交易日内多次同向（上涨）异常波动：主板 4 次，创业板、科创板 3 次。
#   异常波动 = 连续 3 个交易日偏离值累计 +20%（创业板、科创板 +30%，ST 主板 +12%），触发后从下一个交易日重新数。
#   累计偏离值 = 区间涨幅 - 基准指数区间涨幅（不是每天的偏离值相加），基准指数见 BENCHES。
EXTREMES = ((10, 100.0, "10 日"), (30, 200.0, "30 日"))


def _aligned(stock_bars, bench_bars, days=31):
    """个股和基准指数都有的最近 days + 1 个交易日的收盘 [(日期, 个股收盘, 指数收盘)]，旧的在前（第一天是前收）。
    bars 是 _bars() 的 [(键, 收盘, 最高, 最低, 成交量)]。"""
    smap = {b[0]: b[1] for b in stock_bars}
    bmap = {b[0]: b[1] for b in bench_bars}
    return [(d, smap[d], bmap[d]) for d in sorted(set(smap) & set(bmap))[-(days + 1):]]


def _span_dev(rows, i, j):
    """rows[i] 收盘（前收）到 rows[j] 收盘这段的累计偏离值（%）。交易所口径（深交所交易规则 2023）：
    （个股期末收盘 / 期初前收盘 - 1）-（指数期末收盘 / 期初前收盘 - 1），是区间涨幅相减，不是每天的偏离值相加。"""
    return ((rows[j][1] / rows[i][1] - 1) - (rows[j][2] / rows[i][2] - 1)) * 100


def _cum_dev(rows, days):
    """最近 days 个交易日的累计偏离值。数据不够 days 天返回 None。"""
    return _span_dev(rows, -days - 1, -1) if len(rows) > days else None


def _abnormal_threshold(code, name=""):
    """一次（上涨）异常波动的 3 日累计偏离标准：创业板、科创板 30%，ST 主板 12%，其余 20%。"""
    if code[2:].startswith(("300", "301", "302", "688", "689")):
        return 30.0
    return 12.0 if "ST" in (name or "").upper() else 20.0


def _abnormal_times(code):
    """10 个交易日内几次同向异常波动算严重异常波动：主板 4 次，创业板、科创板 3 次。"""
    return 3 if code[2:].startswith(("300", "301", "302", "688", "689")) else 4


def _abnormal_count(rows, th, days=10):
    """最近 days 个交易日里触发了几次上涨异常波动，和现在攒着的窗口（最近至多 2 天）已经偏离了多少。

    按交易所的数法：连续 3 个交易日累计偏离达到 th 就算一次，触发后从下一个交易日重新数。
    rows 见 _aligned。返回 (触发日期列表（在最近 days 天里的）, 当前窗口的累计偏离值)。
    """
    trig, start = [], 0                               # start：现在这轮从哪天的收盘（前收）开始数
    for k in range(1, len(rows)):
        if k - start >= 3:
            start = k - 3
        if k - start == 3 and _span_dev(rows, start, k) >= th:
            trig.append(rows[k][0])
            start = k
    recent = [d for d, _, _ in rows[-days:]]
    first = max(start, len(rows) - 3)                 # 窗口最多 2 天：明天再走一天就满 3 天
    win = _span_dev(rows, first, len(rows) - 1) if first < len(rows) - 1 else 0.0
    return [t for t in trig if t in recent], win


def _hist_daily(proxy, code, n):
    """今天之前的日 K（不含今天），一天只拉一次：严重异动每 5 分钟要把上百只候选算一遍，前几天的 K 线又不会变，
    今天那根由调用方用实时价补（_with_today）。"""
    today = time.strftime("%Y%m%d")
    box = _cache.get("hist_daily")
    if not box or box["day"] != today:
        box = _cache["hist_daily"] = {"day": today, "bars": {}}
    key = (code, n)
    if key not in box["bars"]:
        box["bars"][key] = [b for b in _daily_bars(proxy, code, n=n) if b[0] < today]
    return box["bars"][key]


def _with_today(bars, price):
    """日 K 里没有今天（同花顺这类）就用实时价补一根，让累计偏离算上今天的涨跌。"""
    today = time.strftime("%Y%m%d")
    if price and (not bars or bars[-1][0] < today):
        bars = bars + [(today, price, price, price, None)]
    return bars


def _code6(code):
    """六位代码 -> 带市场的代码；北交所（4/8/92 开头）暂时不算。"""
    c = str(code or "")
    if not c.isdigit() or len(c) != 6 or c.startswith(("4", "8", "92")):
        return None
    return ("sh" if c.startswith(("5", "6", "9")) else "sz") + c


ABNORMAL_RE = re.compile(r"涨幅偏离值累计达到\d+%")


def fetch_abnormal_triggers(proxy, days=45):
    """龙虎榜里的「上涨异常波动」（连续 3 个交易日涨幅偏离值累计达到 20% / 30%）——交易所官方口径。
    -> {六位代码: {"name": 名称, "dates": [YYYYMMDD, ...]}}。东财 datacenter（和 push2 不是一台服务器）。
    半小时内用缓存。"""
    hit = _cache.get("abnormal")
    if hit and time.time() - hit[0] < 1800:
        return hit[1]
    since = time.strftime("%Y-%m-%d", time.localtime(time.time() - days * 86400))
    out, page = {}, 1
    while True:
        q = urllib.parse.urlencode({"reportName": "RPT_DAILYBILLBOARD_DETAILSNEW",
                                    "columns": "SECURITY_CODE,SECURITY_NAME_ABBR,TRADE_DATE,EXPLANATION",
                                    "filter": "(TRADE_DATE>='%s')" % since, "pageNumber": page,
                                    "pageSize": 500, "sortColumns": "TRADE_DATE", "sortTypes": -1,
                                    "source": "WEB", "client": "WEB"})
        d = net.get_json("https://datacenter-web.eastmoney.com/api/data/v1/get?" + q, proxy, timeout=20)
        res = (d or {}).get("result") or {}
        for r in res.get("data") or []:
            if not ABNORMAL_RE.search(r.get("EXPLANATION") or ""):
                continue
            e = out.setdefault(str(r.get("SECURITY_CODE")), {"name": r.get("SECURITY_NAME_ABBR"), "dates": []})
            day = str(r.get("TRADE_DATE") or "")[:10].replace("-", "")
            if day and day not in e["dates"]:
                e["dates"].append(day)
        if page >= int(res.get("pages") or 1) or page >= 10:
            break
        page += 1
    for e in out.values():
        e["dates"].sort()
    _cache["abnormal"] = (time.time(), out)
    return out


EXTREME_POOL = "stock_extreme_pool.json"     # 严重异动的候选池：{六位代码: 最后一次够格的日期}
POOL_DAYS = 45                                # 候选在池子里留多少天（30 个交易日的规则要回看这么久）


def _extreme_pool(rows, prefilter, today, abnormal=None):
    """更新并返回候选池。进池：60 日涨幅 ≥ prefilter（东财有这一列时）、今天涨幅 ≥ 7%（快涨停的票）、
    近 45 天上过「上涨异常波动」龙虎榜的。东财 push2 断了只有新浪快照（没有 60 日涨幅）也不怕漏。"""
    pool = load_json(data_path(EXTREME_POOL), {}) or {}
    for c, _, pct, m60, _ in rows:
        if (isinstance(m60, (int, float)) and m60 >= prefilter) or (isinstance(pct, (int, float)) and pct >= 7):
            pool[c] = today
    for c, e in (abnormal or {}).items():
        pool[c] = max(pool.get(c, ""), e["dates"][-1])
    cutoff = time.strftime("%Y%m%d", time.localtime(time.time() - POOL_DAYS * 86400))
    pool = {c: d for c, d in pool.items() if d >= cutoff and _code6(c)}
    save_json(data_path(EXTREME_POOL), pool)
    return pool


def _today_price(bars, px, pct):
    """今天的价格：快照里有现价就用；只有涨跌幅（新浪）就用昨收推一个。"""
    if px:
        return px
    today = time.strftime("%Y%m%d")
    prev = [b for b in bars if b[0] < today]
    if prev and isinstance(pct, (int, float)):
        return prev[-1][1] * (1 + pct / 100.0)
    return None


# 东财「严重异动预测」（App 里的异动追踪中心）：东财按交易所规则算好的，盘中实时，一个请求拿全市场。
# 规则码 e -> (说明, 类型)。只要上涨的；加严档（40/60）是科创板 *ST 之类。
EM_ANOMALY = {1: ("10 日 4 次异动", "times"), 2: ("10 日 3 次异动", "times"), 3: ("10 日 3 次异动", "times"),
              4: ("10 日", "dev"), 40: ("10 日", "dev"), 6: ("30 日", "dev"), 60: ("30 日", "dev")}
EM_H5 = {"Referer": "https://vipmoney.eastmoney.com/",
         "User-Agent": "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 Chrome/120.0 Mobile Safari/537.36"}
EM_DC = {"Referer": "https://data.eastmoney.com/"}


def fetch_anomalies(proxy):
    """全市场接近 / 已经触发严重异常波动（只看上涨）的票，格式同 fetch_market_extremes。
    东财盘中实时的预测列表（一个请求）-> 东财数据中心的盘后日报（前一个交易日算的「次日还差多少」）。
    北交所不算。"""
    try:
        d = json.loads(net.get_bytes(
            "https://dycalchis.eastmoney.com/price-anomaly/list?team=h5&product=EastMoney&client=WAP&version=9001"
            "&name=WAP&user=123&pageSize=500&pageNo=1", proxy, headers=EM_H5))
        if d.get("result") != 0:
            raise OSError(d.get("msg") or "东财异动预测没返回")
        rows = [(r.get("m"), r.get("c"), r.get("n"), r.get("s"), r.get("e"), r.get("x"), r.get("t"), r.get("a"),
                 r.get("o")) for r in d.get("data") or []]
    except (net.ERRORS + (ValueError,)):
        rows = _anomaly_report(proxy)
    out = []
    for m, c, name, board, rule, dev, need, today, state in rows:
        if board == 8 or rule not in EM_ANOMALY or state == 2 or not isinstance(dev, (int, float)) or dev <= 0:
            continue
        code = ("sh" if m == 1 else "sz") + str(c)
        label, kind = EM_ANOMALY[rule]
        need = 0.0 if state == 1 else float(need or 0)
        out.append({"code": code, "name": name or c, "today": today, "limit": _limit_pct(str(c), name or ""),
                    "dev10": dev if kind == "dev" and label.startswith("10") else None,
                    "dev30": dev if kind == "dev" and label.startswith("30") else None, "abnormal": [],
                    "rules": [{"rule": kind, "label": label, "dev": float(dev), "need": need}], "over": need <= 0})
    out.sort(key=lambda r: r["rules"][0]["need"])
    return out


def _anomaly_report(proxy):
    """东财数据中心 RPT_WATCH_UNUSUAL_FLUCTUATE：最近一个交易日收盘后算的，换成和盘中列表一样的元组。"""
    q = urllib.parse.urlencode({"reportName": "RPT_WATCH_UNUSUAL_FLUCTUATE", "columns": "ALL", "pageSize": 200,
                                "pageNumber": 1, "sortColumns": "TRADE_DATE", "sortTypes": -1,
                                "source": "WEB", "client": "WEB"})
    d = net.get_json("https://datacenter-web.eastmoney.com/api/data/v1/get?" + q, proxy, headers=EM_DC)
    data = ((d or {}).get("result") or {}).get("data") or []
    last = max((r.get("TRADE_DATE") or "" for r in data), default="")
    out = []
    for r in data:
        if r.get("TRADE_DATE") != last or str(r.get("IS_POSITIVE")) != "1":
            continue
        text, days = r.get("UNUSUAL_TYPE") or "", r.get("MAX_DAYS")
        code = str(r.get("SECURITY_CODE") or "")
        rule = (1 if "4次" in text or "四次" in text else 2 if "次" in text else
                6 if "30" in text or "三十" in text or days == 30 else 4)
        out.append((1 if str(r.get("MARKET_CODE")) == "1" else 0, code, r.get("SECURITY_NAME_ABBR"),
                    8 if code.startswith(("4", "8", "92")) else 1, rule, r.get("DEVUATION_VALUE"),
                    r.get("CHANGE_RATE_TARGET"), r.get("CHANGE_RATE"), 1 if str(r.get("IS_HAPPEN")) == "1" else 0))
    return out


def fetch_market_extremes(proxy, margin=None, prefilter=60.0, cap=150):
    """全市场里「今天可能触发严重异常波动（上涨）」的标的，以及已经卡在最后一次异常波动门口的。

    三条（交易所口径，只看上涨）：
        10 个交易日偏离值累计 +100%、30 个交易日 +200%：差的幅度在 margin 以内算「今天可能触发」，
            margin 默认用这只票的单日涨停幅度（今天理论上能涨到的极限）
        10 个交易日内多次上涨异常波动（主板 4 次、创业板科创板 3 次）：只差一次的就列出来（它会卡着不敢再触发），
            附带「当前窗口还差多少」
    候选：候选池（见 _extreme_pool）+ 今天涨幅最大的一批，最多 cap 只，逐只拉日 K 精算。
    返回 [{code, name, today, dev10, dev30, abnormal, rules, over}]，按离触发最近的排。港股、北交所不算。
    """
    rows = fetch_market_rows(proxy)
    today = time.strftime("%Y%m%d")

    def num(v):
        return float(v) if isinstance(v, (int, float)) else None

    snap = {c: (n, num(p), num(px)) for c, n, p, _, px in rows if _code6(c)}
    try:
        abnormal = fetch_abnormal_triggers(proxy)
    except net.ERRORS:
        abnormal = None                                   # 龙虎榜拿不到：多次异动这条自己推算
    pool = _extreme_pool(rows, prefilter, today, abnormal)
    movers = sorted((c for c in snap if snap[c][1] is not None), key=lambda c: -snap[c][1])[:40]
    cand = list(dict.fromkeys(list(pool) + movers))
    cand = [c for c in cand if c in snap][:cap]
    bench_q = {}
    try:
        bench_q = {c: d["price"] for c, d in qq_quotes(proxy, list(BENCHES)).items()}
    except net.ERRORS:
        pass
    bench = {}
    for b in BENCHES:
        try:
            bench[b] = _with_today(_hist_daily(proxy, b, 45), bench_q.get(b))
        except net.ERRORS:
            pass

    def one(code6):
        name, pct, px = snap[code6]
        code = _code6(code6)
        b = _benchmark(code)
        if b not in bench:
            return None
        try:
            bars = _hist_daily(proxy, code, 45)
        except net.ERRORS:
            return None
        bars = _with_today(bars, _today_price(bars, px, pct))
        rows = _aligned(bars, bench[b], 31)
        lim = _stock_limit(code, name)
        room = lim if margin is None else float(margin)
        rules = []
        for days, up, label in EXTREMES:
            dv = _cum_dev(rows, days)
            if dv is not None and dv >= up - room:
                rules.append({"rule": "dev", "label": label, "dev": dv, "threshold": up, "need": up - dv})
        th, times = _abnormal_threshold(code, name), _abnormal_times(code)
        if abnormal is not None:                          # 官方口径：龙虎榜里最近 10 个交易日的上涨异常波动
            recent = [d for d, _, _ in rows[-10:]]
            trig = [d for d in (abnormal.get(code6) or {}).get("dates", []) if d in recent]
            after = [i for i, r in enumerate(rows) if trig and r[0] == trig[-1]]
            first = max(after[0] if after else 0, len(rows) - 3)
            win = _span_dev(rows, first, len(rows) - 1) if first < len(rows) - 1 else 0.0
        else:
            trig, win = _abnormal_count(rows, th)
        if len(trig) >= times - 1:
            need = 0.0 if len(trig) >= times else th - win
            rules.append({"rule": "triple", "label": "10 日 %d 次异动" % times, "dev": float(len(trig)),
                          "threshold": float(times), "need": need, "dates": trig, "window": win, "th": th})
        if not rules:
            return None
        rules.sort(key=lambda r: r["need"])
        dv10, dv30 = _cum_dev(rows, 10), _cum_dev(rows, 30)
        return {"code": code, "name": name or code[2:], "today": pct, "dev10": dv10, "dev30": dv30,
                "abnormal": trig, "limit": lim, "rules": rules, "over": rules[0]["need"] <= 0}

    out = [x for x in pmap(one, cand, workers=8) if x]
    out.sort(key=lambda r: r["rules"][0]["need"])
    return out


def norm_name(n):
    """「IT服务Ⅲ」「IT服务Ⅱ」去掉末尾的罗马数字，当同一个板块。"""
    return re.sub(r"[ⅠⅡⅢⅣⅤ]+$", "", n or "")


def dedupe_boards(boards):
    """「IT服务Ⅲ」「IT服务Ⅱ」只留一个（显示用）。"""
    seen, out = set(), []
    for b in boards:
        base = norm_name(b.get("name"))
        if base not in seen:
            seen.add(base)
            out.append(b)
    return out


def fetch_members(proxy, board, limit=30):
    """板块里的个股，按涨幅排 -> (列表, 来源)。
    东财的板块（代码 BK 开头）查东财；东财断了，按板块名去新浪找同名行业。新浪的板块直接查新浪。"""
    code = board.get("code") or ""
    if code.startswith("BK"):
        q = urllib.parse.urlencode({"pn": 1, "pz": limit, "po": 1, "np": 1, "fltt": 2, "invt": 2,
                                    "fid": "f3", "fs": "b:" + code, "fields": "f2,f3,f6,f8,f12,f14,f62"})
        try:
            rows = _eastmoney("https://push2.eastmoney.com/api/qt/clist/get?" + q, proxy)
            return [{"code": r.get("f12"), "name": r.get("f14"), "price": r.get("f2"), "pct": r.get("f3"),
                     "amount": r.get("f6"), "turnover": r.get("f8"), "inflow": r.get("f62")}
                    for r in rows], "东财"
        except net.ERRORS:
            base = norm_name(board.get("name"))
            same = [b for b in _sina_boards(proxy) if norm_name(b["name"]) == base]
            if not same:
                raise OSError("东财暂时连不上，新浪也没有「%s」这个板块" % base)
            code = same[0]["code"]
    q = urllib.parse.urlencode({"page": 1, "num": limit, "sort": "changepercent", "asc": 0, "node": code})
    raw = net.get_bytes("https://vip.stock.finance.sina.com.cn/quotes_service/api/json_v2.php/"
                        "Market_Center.getHQNodeData?" + q, proxy, headers=SINA_REF)
    out = []
    for r in json.loads(raw.decode("gb18030", "replace") or "[]"):
        def num(k):
            try:
                return float(r.get(k))
            except (TypeError, ValueError):
                return None
        out.append({"code": r.get("code"), "name": r.get("name"), "price": num("trade"),
                    "pct": num("changepercent"), "amount": num("amount"), "turnover": num("turnoverratio"),
                    "inflow": None})
    return out, "新浪"


# ---------------------------------------------------------------------- 分时
# 一天的分时统一成 [(HHMM, 价格, 这段时间的成交额)]：同花顺 / 东财 / 腾讯是每分钟，新浪是 5 分钟 K 线（HHMM 是这根的结束时刻）
def _em_trends(proxy, code, ndays):
    """东财 push2his 分时 -> (昨收, {YYYYMMDD: 分时})。"""
    q = urllib.parse.urlencode({"secid": ("1." if code.startswith("sh") else "0.") + code[2:], "ndays": ndays,
                                "fields1": "f1,f2,f8", "fields2": "f51,f53,f57", "iscr": 0})
    d = _em.call(lambda: net.get_json("https://push2his.eastmoney.com/api/qt/stock/trends2/get?" + q, proxy,
                                      timeout=15, retry=False))
    data = d.get("data") or {}
    days = {}
    for row in data.get("trends") or []:
        t, price, amt = row.split(",")[:3]
        day, hm = t.split()
        hm = hm.replace(":", "")
        if hm <= "1500":
            days.setdefault(day.replace("-", ""), []).append((hm, float(price), float(amt)))
    if not days:
        raise OSError("东财没返回分时")
    return data.get("preClose"), days


def _sina_bars(proxy, code, n):
    """新浪 5 分钟 K 线（最近 n 根）-> {YYYYMMDD: 分时}。"""
    q = urllib.parse.urlencode({"symbol": code, "scale": 5, "ma": "no", "datalen": n})
    rows = net.get_json("https://quotes.sina.cn/cn/api/json_v2.php/CN_MarketDataService.getKLineData?" + q,
                        proxy, timeout=15)
    days = {}
    for r in rows or []:
        day, hm = r["day"].split()
        days.setdefault(day.replace("-", ""), []).append(
            (hm[:5].replace(":", ""), float(r["close"]), float(r["amount"])))
    if not days:
        raise OSError("新浪没返回 K 线")
    return days


def _qq_days(proxy, code):
    """腾讯 5 日分时（给的是累计成交额，这里拆回每分钟）-> {YYYYMMDD: 分时}。前几天分时的最后兜底。"""
    d = net.get_json("https://web.ifzq.gtimg.cn/appstock/app/day/query?code=" + code, proxy, timeout=15)
    days = {}
    for day in ((d.get("data") or {}).get(code) or {}).get("data") or []:
        last, mins = 0.0, []
        for p in day.get("data") or []:
            f = p.split()
            if len(f) >= 4 and f[0] <= "1500":
                cum = float(f[3])
                mins.append((f[0], float(f[1]), cum - last))
                last = cum
        if mins:
            days[day["date"]] = mins
    if not days:
        raise OSError("腾讯没返回分时")
    return days


def qq_quotes(proxy, codes):
    """腾讯实时行情 -> {sh000001: {...}}。GBK；字段 1 名称、3 现价、30 时间、32 涨跌幅、37 成交额（万元）。
    港股（hk00883 / 实时的 r_hk00883，键都是 hk00883）：时间写成 2026/12/11 13:13:37，成交额就是港元，49 不是量比。"""
    raw = net.get_bytes("https://qt.gtimg.cn/q=" + ",".join(codes), proxy)
    out = {}
    for line in raw.decode("gb18030", "replace").splitlines():
        if '="' not in line:
            continue
        code = line.split("=")[0].split("_")[-1]
        f = line.split('"')[1].split("~")
        if len(f) < 38:
            continue
        hk = code.startswith("hk")
        try:
            at = time.mktime(time.strptime(f[30], "%Y/%m/%d %H:%M:%S" if hk else "%Y%m%d%H%M%S"))
            ratio = float(f[49]) if not hk and len(f) > 49 and f[49] else None      # 量比
            out[code] = {"name": f[1], "price": float(f[3]), "pct": float(f[32]),
                         "amount": float(f[37]) * (1 if hk else 1e4), "at": int(at),
                         "high": float(f[33]) if f[33] else None,
                         "low": float(f[34]) if f[34] else None,
                         "ratio": ratio if ratio and 0 < ratio < 1000 else None}
        except (ValueError, IndexError):
            continue
    if not out:
        raise OSError("腾讯没返回行情")
    return out


def _qq_indexes(proxy):
    q = qq_quotes(proxy, [_secid_code(s) for s in INDEXES])
    out = []
    for secid in INDEXES:
        code = _secid_code(secid)
        if code not in q:
            raise OSError("腾讯没返回指数")
        d = q[code]
        out.append({"code": code[2:], "name": d["name"], "pct": d["pct"], "price": d["price"],
                    "amount": d["amount"], "up": None, "down": None, "at": d["at"]})
    return out


def today_minutes(proxy, code):
    """今天的分时 -> (昨收, 分时, 来源)。东财 -> 同花顺 -> 腾讯 -> 新浪。今天没开盘时分时是空的。"""
    today = time.strftime("%Y%m%d")
    try:
        pre, days = _em_trends(proxy, code, 1)
        return pre, days.get(today, []), "东财"
    except net.ERRORS:
        pass
    try:
        c = _ths_code(code)
        d = _ths("time/%s/last.js" % c, proxy)[c]
        mins = []
        if d.get("date") == today:
            for p in (d.get("data") or "").split(";"):
                f = p.split(",")
                if len(f) >= 3 and f[0] <= "1500":                # 1505~1530 是盘后固定价格交易，不算
                    mins.append((f[0], float(f[1]), float(f[2])))
        return float(d.get("pre") or 0) or None, mins, "同花顺"
    except net.ERRORS:
        pass
    try:
        days = _qq_days(proxy, code)
        past = [d for d in sorted(days) if d < today]
        return (days[past[-1]][-1][1] if past else None), days.get(today, []), "腾讯"
    except net.ERRORS:
        pass
    days = _sina_bars(proxy, code, 60)
    past = [d for d in sorted(days) if d < today]
    return (days[past[-1]][-1][1] if past else None), days.get(today, []), "新浪"


# 交易时段（HHMM）：A 股 9:30-11:30、13:00-15:00；港股 9:30-12:00、13:00-16:00（看分时画横轴用）
SESSIONS_A = (("0930", "1130"), ("1300", "1500"))
SESSIONS_HK = (("0930", "1200"), ("1300", "1600"))


# 港股指数的东财 secid（hkHSI -> 100.HSI），从 GLOBAL 里新浪代码是 rt_hk 的那几个来
HK_INDEX_SECID = {"hk" + sina[5:]: s for _, s, sina in GLOBAL if sina.startswith("rt_hk")}


def is_index(code):
    """sh000001 / hkHSI 这种指数代码（上证和平安银行都是 000001，按六位查个股数据前要先排除）。"""
    return code in HK_INDEX_SECID or code in {_secid_code(s) for s in INDEXES}


def minutes_code(code="", name=""):
    """盘面上的指数 -> 能看分时的代码：A 股指数（000001 -> sh000001）、港股指数（恒生指数 -> hkHSI）；
    日经、KOSPI、纳指期货东财和腾讯都不给分时，返回空。"""
    for s in INDEXES:
        if code and s.endswith("." + code):
            return _secid_code(s)
    for n, s, sina in GLOBAL:
        if n == name and sina.startswith("rt_hk"):
            return "hk" + sina[5:]
    return ""


def stock_minutes(proxy, code):
    """一只股票 / 指数（A 股 sh603893 / sh000001，港股 hk00883 / hkHSI）最近一个交易日的分时 -> {"pre", "day", "mins", "src"}。
    盘中就是今天；休市时是上一个交易日（两家接口都这样给）。mins: [(HHMM, 价格, 这一分钟的成交额)]。
    东财 trends2（港股市场代码 116）-> 腾讯 minute/query（给的是累计成交额，拆回每分钟）。"""
    hk = code.startswith("hk")
    end = "1600" if hk else "1500"
    try:
        q = urllib.parse.urlencode({"secid": HK_INDEX_SECID.get(code) or
                                    ("116." if hk else "1." if code.startswith("sh") else "0.") + code[2:],
                                    "ndays": 1, "fields1": "f1,f2,f8", "fields2": "f51,f53,f57", "iscr": 0})
        d = _em.call(lambda: net.get_json("https://push2his.eastmoney.com/api/qt/stock/trends2/get?" + q, proxy,
                                          timeout=10, retry=False))
        data = d.get("data") or {}
        mins, day = [], ""
        for row in data.get("trends") or []:
            t, price, amt = row.split(",")[:3]
            day, hm = t.split()
            hm = hm.replace(":", "")
            if hm <= end:
                mins.append((hm, float(price), float(amt)))
        if mins:
            return {"pre": data.get("preClose"), "day": day.replace("-", ""), "mins": mins, "src": "东财"}
    except net.ERRORS:
        pass
    d = net.get_json("https://web.ifzq.gtimg.cn/appstock/app/minute/query?code=" + code, proxy, timeout=10)
    x = (d.get("data") or {}).get(code) or {}
    raw = (x.get("data") or {}).get("data") or []
    qt = (x.get("qt") or {}).get(code) or []
    mins, last = [], 0.0
    for p in raw:
        f = p.split()
        if len(f) >= 4 and f[0] <= end:
            cum = float(f[3])
            mins.append((f[0], float(f[1]), max(cum - last, 0.0)))
            last = cum
    if not mins:
        raise OSError("%s 的分时拉不到" % code)
    try:
        pre = float(qt[4])
    except (IndexError, ValueError):
        pre = None
    return {"pre": pre, "day": (x.get("data") or {}).get("date") or "", "mins": mins, "src": "腾讯"}


def history_days(proxy, code, n=4):
    """今天之前最近 n 个交易日的分时 -> [(YYYYMMDD, 分时)]，新的在前。一天只拉一次（缓存）。
    顺序：东财 -> 腾讯 -> 新浪（同花顺没有多日分时）。"""
    today = time.strftime("%Y%m%d")
    hit = _cache["hist"].get(code)
    if hit and hit[0] == today:
        return hit[1]
    days = None
    for get in (lambda: _em_trends(proxy, code, n + 1)[1], lambda: _qq_days(proxy, code),
                lambda: _sina_bars(proxy, code, 48 * (n + 1))):
        try:
            days = get()
            break
        except net.ERRORS:
            continue
    if days is None:
        raise OSError("前几天的分时拉不到")
    out = [(d, days[d]) for d in sorted(days, reverse=True) if d < today][:n]
    _cache["hist"][code] = (today, out)
    return out


def _tmin(hhmm):
    """HHMM -> 开盘后第几个交易分钟（午休不算）：0930 -> 0，1130 / 1300 -> 120，1500 -> 240。"""
    m = int(hhmm[:2]) * 60 + int(hhmm[2:])
    return m - 570 if m <= 690 else 120 if m < 780 else m - 660


def _cum(mins, hhmm):
    """到 hhmm 为止的累计成交额。"""
    return sum(a for t, _, a in mins if t <= hhmm)


def _last5(mins, hhmm):
    """到 hhmm 为止最近 5 个交易分钟的成交额（跨午休也对）。"""
    end = _tmin(hhmm)
    return sum(a for t, _, a in mins if end - 5 < _tmin(t) <= end)


# ---------------------------------------------------------------------- 量能
def fetch_volume_profile(proxy):
    """前几天两市（上证 + 深证成指）的分时 -> {"days": [(日期, {"HHMM": 两市累计成交额})...]}，新的在前。"""
    merged = {}
    for code in VOL_CODES:
        for day, mins in history_days(proxy, code):
            cum, run = merged.setdefault(day, {}), 0.0
            for t, _, a in mins:
                run += a
                cum[t] = cum.get(t, 0.0) + run
    return {"days": sorted(merged.items(), reverse=True)}


def _at_or_before(cum, hhmm):
    keys = [k for k in cum if k <= hhmm]
    return cum[max(keys)] if keys else None


def volume_view(idx, profile, now=None):
    """当前两市成交额、推算的全天成交额、和昨天同一时刻比。

    推算：前几个交易日里，到这一分钟时成交额占全天的比例取平均，现在的累计额除以它。
    开盘 15 分钟内比例太小、误差大，不推算。"""
    amt = {i["code"]: i.get("amount") for i in idx}
    if not all(isinstance(amt.get(c[2:]), (int, float)) for c in VOL_CODES):
        return None
    now_amt = sum(amt[c[2:]] for c in VOL_CODES)
    t = time.localtime(now or time.time())
    hhmm = "%02d%02d" % (t.tm_hour, t.tm_min)
    hhmm = min(max(hhmm, "0930"), "1500")
    if "1130" < hhmm < "1300":
        hhmm = "1130"
    today = time.strftime("%Y%m%d", t)
    past = [(d, cum) for d, cum in (profile or {}).get("days", []) if d != today and cum.get("1500")]
    out = {"now": now_amt, "pred": None, "yday": None, "yday_same": None, "vs": None}
    if not past:
        return out
    yd = past[0][1]
    out["yday"] = yd["1500"]
    out["yday_same"] = _at_or_before(yd, hhmm)
    if out["yday_same"]:
        out["vs"] = (now_amt / out["yday_same"] - 1) * 100
    fracs = [_at_or_before(cum, hhmm) / cum["1500"] for _, cum in past[:4] if _at_or_before(cum, hhmm)]
    if hhmm >= "1500":
        out["pred"] = now_amt
    elif fracs and hhmm >= "0945":
        out["pred"] = now_amt / (sum(fracs) / len(fracs))
    return out


# ---------------------------------------------------------------------- 国家队 ETF
def etf_list(cfg):
    """config 的 watch_etfs -> {sh510300: 显示名}。可以写字典 {代码: 名} 或者代码列表；代码带不带 sh/sz 都行
    （5 开头沪市、1 开头深市）。名字没写就用默认名单里的，再没有就用代码。没配用默认名单，配成空的就不盯。"""
    conf = cfg.get("watch_etfs")
    if conf is None:
        return dict(ETFS)
    items = conf.items() if isinstance(conf, dict) else ((c, "") for c in conf or [])
    out = {}
    for code, name in items:
        code = str(code).strip().lower()
        if code.isdigit():
            code = ("sh" if code.startswith("5") else "sz") + code
        out[code] = name or ETFS.get(code) or code[2:]
    return out


_etf_snaps = []                    # [(时间戳, {代码: 当天累计成交额})]，最近 15 分钟的 ETF 报价，算 5 分钟成交额用


def _session_hhmm(t):
    """时间戳 -> HHMM，午休算 11:30、收盘后算 15:00（和分时对齐）。"""
    hhmm = time.strftime("%H%M", time.localtime(t))
    hhmm = min(max(hhmm, "0930"), "1500")
    return "1130" if "1130" < hhmm < "1300" else hhmm


def fetch_etf(code, name, quote, past, snaps):
    """一只 ETF 现在的价格、涨跌、成交额，以及和前几天同一时刻比：
        ratio  到现在的累计成交额 / 前几天到同一分钟的平均
        burst  最近 5 分钟成交额 / 前几天同一时段 5 分钟的平均；burst_amt 是最近 5 分钟成交了多少
    quote 是这一轮的批量报价；最近 5 分钟的成交额 = 现在的累计成交额 - 5 分钟前那次报价的累计（刚启动的前 5 分钟没有）。
    past 是前几天的分时（history_days，一天拉一次）。"""
    out = {"code": code, "name": name}
    at = (quote or {}).get("at")
    if not quote or not at or time.strftime("%Y%m%d", time.localtime(at)) != time.strftime("%Y%m%d"):
        return out                                                 # 今天没开盘
    hhmm, amount = _session_hhmm(at), quote.get("amount") or 0.0
    out.update(price=quote.get("price"), pct=quote.get("pct"), amount=amount, ratio=None, burst=None,
               burst_amt=None)
    old = [(t, a[code]) for t, a in snaps if a.get(code) is not None
           and _tmin(hhmm) - _tmin(_session_hhmm(t)) >= 4]
    if old:                                          # 离现在最近、又隔了至少 4 个交易分钟的那次，折成 5 分钟
        t, amt = old[-1]
        out["burst_amt"] = max(amount - amt, 0.0) * 5 / (_tmin(hhmm) - _tmin(_session_hhmm(t)))
    same = [x for x in (_cum(m, hhmm) for m in past) if x]
    if same:
        out["ratio"] = amount / (sum(same) / len(same))
    base = [x for x in (_last5(m, hhmm) for m in past) if x]
    if base and out["burst_amt"] is not None:
        out["burst"] = out["burst_amt"] / (sum(base) / len(base))
    return out


def fetch_etfs(proxy, etfs):
    """国家队 ETF：一次批量报价（东财 -> 腾讯），前几天的分时一天一拉（缓存在 history_days 里）。
    以前每只每轮拉一次分时，19 只每 2 分钟 19 个请求；现在每轮 1 个。"""
    quotes = fetch_stock_quotes(proxy, list(etfs))
    at = max([q.get("at") or 0 for q in quotes.values()] or [time.time()])
    _etf_snaps.append((at, {c: q.get("amount") for c, q in quotes.items()}))
    del _etf_snaps[:-10]                                           # 盯盘 2 分钟一轮，10 次够 15 分钟以上

    def one(item):
        code, name = item
        try:
            past = [m for _, m in history_days(proxy, code)]
        except net.ERRORS:
            past = []
        try:
            return fetch_etf(code, name, quotes.get(code), past, _etf_snaps[:-1])
        except net.ERRORS:
            return {"code": code, "name": name, "error": True}
    return pmap(one, list(etfs.items()))


# ---------------------------------------------------------------------- 收盘价
def _em_prices(proxy, codes):
    q = urllib.parse.urlencode({"fltt": 2, "invt": 2, "fields": "f2,f12",
                                "secids": ",".join(("1." if c.startswith("sh") else "0.") + c[2:]
                                                   for c in codes)})
    rows = _eastmoney("https://push2.eastmoney.com/api/qt/ulist.np/get?" + q, proxy)
    by6 = {str(r.get("f12")): r.get("f2") for r in rows
           if isinstance(r.get("f2"), (int, float)) and r["f2"] > 0}
    return {c: by6[c[2:]] for c in codes if c[2:] in by6}


def fetch_prices(proxy, codes):
    """收盘价 {sh510300: 价}。东财 -> 同花顺 -> 腾讯 -> 新浪。"""
    try:
        out = _em_prices(proxy, codes)
    except net.ERRORS:
        out = {}

    def ths(code):
        try:
            return code, float(ths_realhead(proxy, code)["10"])
        except net.ERRORS:
            return code, None
    miss = [c for c in codes if c not in out]
    if miss:
        out.update({c: p for c, p in pmap(ths, miss) if p})
    miss = [c for c in codes if c not in out]
    if miss:
        try:
            out.update({c: d["price"] for c, d in qq_quotes(proxy, miss).items() if d["price"] > 0})
        except net.ERRORS:
            pass
        miss = [c for c in miss if c not in out]
    if miss:
        try:
            for code, f in sina_quotes(proxy, miss):
                try:
                    if float(f[3]) > 0:
                        out[code] = float(f[3])
                except (ValueError, IndexError):
                    continue
        except net.ERRORS:
            pass
    return out
