# -*- coding: utf-8 -*-
"""财报季盯财报：只拉摘要字段，挑出有亮点的，才让大模型写分析。

数据：东方财富的数据中心接口（和网页「数据中心 > 业绩预告 / 业绩报表」同源，走 stock.proxy）
    业绩预告  RPT_PUBLIC_OP_NEWPREDICT：一家公司一个报告期有好几行，一行一个指标
              （004 归母净利润、002 净利润、005 扣非净利润、006 营业收入…），按指标挑
    业绩报表  RPT_LICO_FN_CPD（正式财报：营收、归母净利、同比、毛利率、EPS）

按「公告日期」查一段日期（不按更新日期查：旧报告改个数也会算更新，会把几个月前的财报当新的），
字段只取摘要，不拉财报全文，不花 token。

亮点规则（阈值在 config 的 stock 段里调）：
    业绩预告：「扭亏」，或「预增 / 续盈 / 略增」且归母净利同比下限 ≥ 50%
    业绩报表：归母净利同比 ≥ 50%，或营收同比 ≥ 50%
风险（只提醒、不自动分析）：预告「首亏 / 续亏 / 预减」，或财报净利同比 ≤ -30%

什么时候查：每天 report_at（默认 09:00）在后台查一次，查上次查到的那天 ~ 今天；那时桌宠没开，开了以后补查。
亮点股排队，DSA 空下来就分析下一只（每天最多 report_analyze_max 只）。
"""

import time
import urllib.parse
from datetime import datetime, timedelta

from deskpet import net

import _dsa as dsa
from _common import MONEY, NAME, fmt_amount, fmt_pct, save_state, state_part, url

API = "/api/data/v1/get"                        # 东财数据中心（_common.HOSTS 的 em_data）下的路径

FORECAST_COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,NOTICE_DATE,REPORT_DATE,PREDICT_FINANCE_CODE,"
                 "PREDICT_TYPE,PREDICT_AMT_LOWER,ADD_AMP_LOWER,PREDICT_CONTENT")
REPORT_COLS = ("SECURITY_CODE,SECURITY_NAME_ABBR,NOTICE_DATE,REPORTDATE,"
               "TOTAL_OPERATE_INCOME,PARENT_NETPROFIT,BASIC_EPS,YSTZ,SJLTZ,XSMLL")
PROFIT_CODES = ("004", "002", "005")      # 预告里代表「净利」的指标，按这个顺序挑
REVENUE_CODE = "006"
BAD_TYPES = ("首亏", "续亏", "预减")
GOOD_TYPES = ("预增", "续盈", "略增")
FIN_ARGS = ["--no-market-review", "--single-notify"]
FIN_MONTHS = [1, 2, 3, 4, 7, 8, 10]       # 年报预告/快报/年报 1~4 月（一季报 4 月），半年报 7~8 月，三季报 10 月


# ---------------------------------------------------------------------- 拉数据
def _query(proxy, report, cols, sort, flt, pages=5):
    out = []
    for page in range(1, pages + 1):
        q = urllib.parse.urlencode({"reportName": report, "columns": cols, "sortColumns": sort,
                                    "sortTypes": -1, "pageNumber": page, "pageSize": 100,
                                    "filter": flt, "source": "WEB", "client": "WEB"})
        res = (net.get_json(url("em_data", API) + "?" + q, proxy, timeout=15) or {}).get("result") or {}
        rows = res.get("data") or []
        out += rows
        if len(rows) < 100 or page >= (res.get("pages") or 1):
            break
    return out


def _day(v):
    return (v or "")[:10]


def _range(start, end):
    return "(NOTICE_DATE>='%s')(NOTICE_DATE<='%s')" % (start, end)


def fetch_forecasts(proxy, start, end):
    """这段日期里公告的业绩预告：同一家公司同一个报告期的几行（几个指标）合成一条。"""
    groups = {}
    for r in _query(proxy, "RPT_PUBLIC_OP_NEWPREDICT", FORECAST_COLS, "NOTICE_DATE",
                    _range(start, end)):
        key = (r.get("SECURITY_CODE"), _day(r.get("REPORT_DATE")))
        g = groups.setdefault(key, {"kind": "预告", "code": key[0], "name": r.get("SECURITY_NAME_ABBR"),
                                    "notice": _day(r.get("NOTICE_DATE")), "report": key[1], "by": {}})
        g["by"][r.get("PREDICT_FINANCE_CODE") or ""] = r
    out = []
    for g in groups.values():
        by = g.pop("by")
        p = next((by[c] for c in PROFIT_CODES if c in by), None) or next(iter(by.values()))
        rev = by.get(REVENUE_CODE) or {}
        g.update(type=p.get("PREDICT_TYPE") or "", profit=p.get("PREDICT_AMT_LOWER"),
                 profit_yoy=p.get("ADD_AMP_LOWER"), revenue=rev.get("PREDICT_AMT_LOWER"),
                 rev_yoy=rev.get("ADD_AMP_LOWER"), content=p.get("PREDICT_CONTENT") or "")
        out.append(g)
    return out


def fetch_reports(proxy, start, end):
    """这段日期里公告的正式财报。新上市的公司会把往年的也补公告一遍，一只只留最新报告期的。"""
    latest = {}
    for r in _query(proxy, "RPT_LICO_FN_CPD", REPORT_COLS, "NOTICE_DATE", _range(start, end)):
        code, rep = r.get("SECURITY_CODE"), _day(r.get("REPORTDATE"))
        if code not in latest or rep > latest[code]["report"]:
            latest[code] = {"kind": "财报", "code": code, "name": r.get("SECURITY_NAME_ABBR"),
                            "notice": _day(r.get("NOTICE_DATE")), "report": rep,
                            "revenue": r.get("TOTAL_OPERATE_INCOME"), "profit": r.get("PARENT_NETPROFIT"),
                            "eps": r.get("BASIC_EPS"), "rev_yoy": r.get("YSTZ"), "profit_yoy": r.get("SJLTZ"),
                            "margin": r.get("XSMLL")}
    return list(latest.values())


# ---------------------------------------------------------------------- 亮点判断
def _num(v):
    return isinstance(v, (int, float))


def _pct(v):
    return fmt_pct(v, 1, "?")


def _money(v):
    return fmt_amount(v, MONEY, "?")


def _period(report):
    """2026-12-31 -> 2026 年报，2026-09-30 -> 2026 三季报…"""
    name = {"03-31": "一季报", "06-30": "半年报", "09-30": "三季报", "12-31": "年报"}.get(report[5:])
    return "%s %s" % (report[:4], name) if name else report


def judge(item, cfg):
    """-> (等级, 一句话)。等级：good（亮点，值得分析）/ bad（风险）/ None（普通）。"""
    hi = float(cfg.get("report_profit_yoy", 50))
    hires = float(cfg.get("report_revenue_yoy", 50))
    lo = float(cfg.get("report_risk_yoy", -30))
    py, ry = item.get("profit_yoy"), item.get("rev_yoy")
    if item["kind"] == "预告":
        t = item["type"]
        head = "%s预告%s" % (_period(item["report"]), t)
        money = "，预计净利 %s" % _money(item.get("profit")) if _num(item.get("profit")) else ""
        if t == "扭亏":
            return "good", head + money
        if t in GOOD_TYPES and _num(py) and py >= hi:
            return "good", "%s %s%s" % (head, _pct(py), money)
        if t in BAD_TYPES:
            return "bad", "%s%s%s" % (head, " " + _pct(py) if _num(py) else "", money)
        return None, "%s%s" % (head, " " + _pct(py) if _num(py) else "")
    head = _period(item["report"])
    if _num(py) and py <= lo:
        return "bad", "%s净利 %s（%s）" % (head, _pct(py), _money(item.get("profit")))
    bits = []
    if _num(py) and py >= hi:
        bits.append("净利 %s" % _pct(py))
    if _num(ry) and ry >= hires:
        bits.append("营收 %s" % _pct(ry))
    if bits:
        return "good", "%s%s（净利 %s）" % (head, "、".join(bits), _money(item.get("profit")))
    return None, "%s净利 %s、营收 %s" % (head, _pct(py), _pct(ry))


def scan(proxy, start, end, cfg):
    """start ~ end 公告的预告 / 财报，一只股票一条（预告和财报都有就合在一起），亮点在前。"""
    merged = {}
    for it in fetch_forecasts(proxy, start, end) + fetch_reports(proxy, start, end):
        level, line = judge(it, cfg)
        it["level"], it["line"] = level, line
        m = merged.get(it["code"])
        if m is None:
            merged[it["code"]] = it
            continue
        if it["level"] == "good" or (it["level"] == "bad" and m["level"] is None):
            m["level"] = it["level"]
        m["line"] = m["line"] + "；" + it["line"]
    out = list(merged.values())
    for it in out:
        it["key"] = "%s|%s" % (it["code"], it["line"])      # 内容变了（比如又出了财报）算新的一条
    out.sort(key=lambda x: ({"good": 0, "bad": 1}.get(x["level"], 2), x["code"] or ""))
    return out


# ---------------------------------------------------------------------- 每天查一次
# 查到哪天了、提醒过哪些、今天分析过哪些；ver 每变一次加 1（财报窗口看它决定要不要重画）
st = {"day": "", "items": [], "todo": [], "note": "", "busy": False, "scanned": "", "range": (),
      "seen": set(), "done": set(), "retry_at": 0, "ver": 0}


def load(d):
    """从存档（stock_state.json 的 fin 段）恢复。"""
    fin = d.get("fin") or {}
    today = time.strftime("%Y-%m-%d")
    st.update(day=today, scanned=fin.get("scanned") or "", range=tuple(fin.get("range") or ()),
              seen=set(fin.get("seen") or []),
              done=set(fin.get("done") or []) if fin.get("done_day") == today else set())


state_part("fin", lambda: {"scanned": st["scanned"], "range": list(st["range"]),
                           "seen": sorted(st["seen"])[-3000:], "done_day": st["day"], "done": sorted(st["done"])})


def _changed():
    st["ver"] += 1


def _fin_range(today):
    """这次查哪几天：上次查到的那天到今天（晚上发的公告日期常记在第二天，周一要补上周末），最多回补 7 天。"""
    first = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=7)).strftime("%Y-%m-%d")
    start = st["scanned"] or (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    return max(start, first), today


def months(c):
    """哪几个月是财报季。"""
    return set(c.get("report_months") or FIN_MONTHS)


def _in_season(rng, c):
    """这次要查的日期里有没有财报月。5/1、9/1、11/1 早上那次范围里还带着上个月最后一天，照样查，
    4/30、8/31、10/31 晚上发的（公告日期常记到第二天）不会漏。"""
    d, end = datetime.strptime(rng[0], "%Y-%m-%d"), datetime.strptime(rng[1], "%Y-%m-%d")
    while d <= end:
        if d.month in months(c):
            return True
        d += timedelta(days=1)
    return False


def analyze(pet, it, said):
    """让 DSA 单独分析一只（亮点股）。"""
    return dsa.run_now(pet, "财报", extra=["--stocks", it["code"]] + FIN_ARGS, said=said % (it["name"] or it["code"]))


def check(pet, now, force=False):
    """每天 report_at（默认 09:00）在后台查一次业绩预告 / 财报摘要；
    桌宠那时没开的话，开了以后补查。force = 窗口里点「刷新」，再查一遍同样的日期。
    排队的亮点股，DSA 空下来就分析下一只。"""
    c = pet.ext_cfg(NAME)
    if not c.get("report_on", True):
        return
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    if st["day"] != today:                                         # 新的一天：自动分析名额重新算
        st.update(day=today, done=set(), todo=[])
        _changed()
    if st["todo"] and not dsa.busy():
        it = st["todo"].pop(0)
        st["done"].add(it["code"])
        save_state()
        _changed()
        pet.log("财报：自动分析 %s %s" % (it["code"], it["name"]))
        analyze(pet, it, "财报有亮点，我分析一下 %s～")
    daily = (st["scanned"] != today and now >= st["retry_at"]
             and time.strftime("%H:%M", time.localtime(now)) >= c.get("report_at", "09:00"))
    if st["busy"] or not (daily or force):
        return
    rng = _fin_range(today) if daily or not st["range"] else st["range"]
    if daily and not force and not _in_season(rng, c):          # 不是财报季：记作查过，不联网
        st["scanned"] = today
        save_state()
        pet.log("财报：%d 月不是财报季，今天不查" % int(today[5:7]))
        return
    st["busy"] = True
    _changed()
    proxy = c.get("proxy") or ""
    pet.run_bg(lambda: scan(proxy, rng[0], rng[1], c),
               lambda items, exc: _done(pet, rng, daily, items, str(exc)[:120] if exc else ""))


def _done(pet, rng, daily, items, note):
    c = pet.ext_cfg(NAME)
    st["busy"] = False
    st["note"] = note
    _changed()
    if items is None:
        pet.log("财报：拉取失败 %s" % note)
        if daily:                                                  # 每日那次失败了：10 分钟后再试
            st["retry_at"] = time.time() + 600
        return
    st["items"], st["range"] = items, rng
    if daily:
        st["scanned"] = rng[1]
    new = [it for it in items if it["key"] not in st["seen"]]
    st["seen"].update(it["key"] for it in new)
    save_state()
    shown = 0
    for it in new:
        if it["level"] is None or shown >= int(c.get("report_max_alerts", 3)):
            continue
        shown += 1
        if it["level"] == "good":
            pet.say("财报亮点｜%s %s\n%s" % (it["name"], it["code"], it["line"]), 12)
        else:
            pet.say("财报提醒｜%s %s\n%s" % (it["name"], it["code"], it["line"]), 8, fun=True)
    pet.log("财报：查了 %s ~ %s，共 %d 只，新的 %d 只（亮点 %d、风险 %d）" % (
        rng[0], rng[1], len(items), len(new), sum(1 for x in new if x["level"] == "good"),
        sum(1 for x in new if x["level"] == "bad")))
    limit = int(c.get("report_analyze_max", 3))                    # 亮点排队，每天最多分析这么多只
    queued = {x["code"] for x in st["todo"]}
    for it in new:
        if (it["level"] == "good" and it["code"] not in st["done"] and it["code"] not in queued
                and len(st["done"]) + len(st["todo"]) < limit):
            st["todo"].append(it)
            queued.add(it["code"])
