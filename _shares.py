# -*- coding: utf-8 -*-
"""ETF 份额：每天收盘后看国家队常买的宽基 ETF 份额变了多少（净申购 / 净赎回），出一份报告。

二级市场的成交额分不出买卖方向；份额变多才是真有钱进来（大额净买入会被套利盘申购成新份额，
大资金也可能直接拿股票申购）。所以「是不是国家队在买」最终要看份额。

数据（交易所官方，带日期）：
    沪市  上交所 query.sse.com.cn ETF 规模（万份），能按日期查，一次拿全部沪市 ETF
    深市  深交所 szse.cn ETF 列表的「当前规模（万份）」，只有最新一天，日期写在表头
    价格  同花顺 realhead -> 新浪 hq.sinajs.cn（份额变化 × 收盘价 ≈ 金额，见 _market.fetch_prices）
同花顺行情里也有份额（407 字段）但不带日期，分不清是哪天的，不用。

什么时候查：工作日 SHARES_FROM 以后、以及第二天开盘前，每 SHARES_EVERY 秒查一次，拿到新日期就出报告。
交易所 T 日晚间先出 T 日的初步规模，T+1 早上再更新成准的 —— 早上那次只更新存档，不重复报。
深交所查不了历史，所以深市的 ETF 要存过一天以后才有变化可比；沪市第一次会往前补一天。
"""

import re
import time
from datetime import datetime, timedelta

from deskpet import net

import _market as market
from _common import SIGNED_YI, YI, Poller, fmt_amount, url

SHARES_FROM = "17:00"            # 收盘后几点开始查
SHARES_EVERY = 1800              # 多久查一次（秒）
KEEP_DAYS = 60                   # 每只存多少天
# 路径（主机见 _common.HOSTS：sse / szse）
SSE_URL = ("/commonQuery.do?isPagination=true&pageHelp.pageSize=500&pageHelp.pageNo=%d"
           "&sqlId=COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L&STAT_DATE=%s&jsonCallBack=")
SZSE_URL = "/report/ShowReport/data?SHOWTYPE=JSON&CATALOGID=1945&TABKEY=tab1&txtQueryKeyAndJC=%s"


# ---------------------------------------------------------------------- 拉取
def fetch_sse(proxy, date=""):
    """上交所 ETF 规模 -> (日期, {六位代码: 份})。date 空 = 最新一天；那天没数据返回 ("", {})。"""
    out, day, page = {}, "", 1
    while True:
        d = net.get_json(url("sse", SSE_URL) % (page, date), proxy, headers={"Referer": "https://www.sse.com.cn/"},
                         timeout=20)                                # 不带 Referer 会 400
        ph = d.get("pageHelp") or {}
        rows = ph.get("data") or []
        for r in rows:
            try:
                out[r["SEC_CODE"]] = float(str(r["TOT_VOL"]).replace(",", "")) * 1e4
                day = r.get("STAT_DATE") or day
            except (KeyError, ValueError):
                continue
        if not rows or len(out) >= int(ph.get("total") or 0) or page >= 5:
            break
        page += 1
    return day, out


def fetch_szse(proxy, codes):
    """深交所 ETF 列表 -> (日期, {六位代码: 份})。只能一只只查（全表 55 页）。"""
    out, day = {}, ""
    for c in codes:
        tab = net.get_json(url("szse", SZSE_URL) % c, proxy, headers={"Referer": "https://www.szse.cn/"}, timeout=20)[0]
        m = re.search(r"（(\d{4}-\d{2}-\d{2})）", str((tab["metadata"].get("cols") or {}).get("dqgm")))
        day = m.group(1) if m else day
        for r in tab.get("data") or []:
            if re.search(r">%s<" % c, r.get("sys_key", "")) and r.get("dqgm"):
                out[c] = float(r["dqgm"].replace(",", "")) * 1e4
    return day, out


def _retry(fn):
    """交易所接口偶尔抽风，隔两秒再来一次。"""
    try:
        return fn()
    except net.ERRORS:
        time.sleep(2)
        return fn()


def _prev_weekdays(day, n=6):
    d = datetime.strptime(day, "%Y-%m-%d")
    for _ in range(n):
        d -= timedelta(days=1)
        if d.weekday() < 5:
            yield d.strftime("%Y-%m-%d")


# ---------------------------------------------------------------------- 报告
def group_of(name):
    """「沪深300ETF华泰柏瑞」-> 「沪深300」。"""
    m = re.match(r"(.+?)ETF", name or "")
    return m.group(1) if m else name


def build_report(day, rows):
    """rows: [{code, name, prev_day, prev, now, price}] -> (标题, markdown, 气泡文字)。"""
    for r in rows:
        r["d"] = r["now"] - r["prev"]
        r["amt"] = r["d"] * r["price"] if r.get("price") else None
        r["pct"] = r["d"] / r["prev"] * 100 if r["prev"] else 0
    rows.sort(key=lambda r: -(r["amt"] if r["amt"] is not None else r["d"]))
    total = sum(r["amt"] or 0 for r in rows)
    groups = {}
    for r in rows:
        groups.setdefault(group_of(r["name"]), []).append(r)

    def yi(v):
        return fmt_amount(v, SIGNED_YI)

    title = "ETF 份额变化 %s" % day
    md = ["# %s" % title, "",
          "> 份额变多 = 净申购（真金白银进来），变少 = 净赎回。金额 ≈ 份额变化 × 收盘价。",
          "> 数据来自上交所、深交所；T 日晚间是初步数，T+1 早上会更新成准的。", "",
          "**合计：%s元**（%d 只）" % (yi(total), len(rows)), "",
          "## 按指数", "", "| 指数 | 份额变化 | 金额 |", "|---|---|---|"]
    for g, rs in sorted(groups.items(), key=lambda kv: -sum(r["amt"] or 0 for r in kv[1])):
        md.append("| %s | %s份 | %s元 |" % (g, yi(sum(r["d"] for r in rs)), yi(sum(r["amt"] or 0 for r in rs))))
    md += ["", "## 每只", "", "| ETF | 代码 | 份额（亿份） | 变化 | 变化% | 金额 |", "|---|---|---|---|---|---|"]
    for r in rows:
        md.append("| %s | %s | %.2f | %s份 | %+.2f%% | %s |" % (
            r["name"], r["code"][2:], r["now"] / 1e8, yi(r["d"]), r["pct"],
            yi(r["amt"]) + "元" if r["amt"] is not None else "-"))
    md += ["", "对比的是各自上一个有数据的交易日（%s）。" % "、".join(sorted({r["prev_day"] for r in rows}))]
    top = [r for r in rows if r["amt"] is not None][:1]
    bubble = "ETF 份额（%s）：%d 只合计%s %s元" % (
        day[5:], len(rows), "净申购" if total >= 0 else "净赎回", fmt_amount(abs(total), YI))
    if top and abs(top[0]["amt"]) >= 1e8:
        bubble += "\n最多：%s %s份（≈%s元）" % (top[0]["name"], yi(top[0]["d"]), yi(top[0]["amt"]))
    return title, "\n".join(md), bubble + "\n点我看明细"


# ---------------------------------------------------------------------- 主体
class ShareTracker(Poller):
    THREAD = "stock-shares"
    FAIL = "ETF 份额：拉取失败 %s"

    def __init__(self, pet, store_path, load, save, report):
        """load(path) / save(path, data) 读写存档；report(标题, markdown, 气泡) 出报告（存文件 + 冒气泡）。"""
        Poller.__init__(self, pet)
        self.path, self.load, self.save, self.report = store_path, load, save, report
        self.data = load(store_path) or {}         # {"shares": {code: {日期: 份}}, "reported": 日期}
        self.data.setdefault("shares", {})

    def due(self, now):
        """收盘后（SHARES_FROM 以后）和开盘前才查；周末不查（周一早上会补上周五的）。"""
        t = time.localtime(now)
        hm = time.strftime("%H:%M", t)
        return (self.cfg.get("shares", True) and t.tm_wday < 5
                and (hm >= self.cfg.get("shares_at", SHARES_FROM) or hm < "09:15"))

    def interval(self):
        return SHARES_EVERY

    def _args(self):
        return dict(self.cfg), dict(self.data["shares"])

    def _work(self, cfg, have):
        proxy = cfg.get("proxy") or ""
        etfs = market.etf_list(cfg)
        res = {"etfs": etfs, "days": {}, "shares": {}}
        sh = [c for c in etfs if c.startswith("sh")]
        sz = [c[2:] for c in etfs if c.startswith("sz")]
        if sh:
            day, got = _retry(lambda: fetch_sse(proxy))
            res["days"]["sh"] = day
            for c in sh:
                if c[2:] in got:
                    res["shares"].setdefault(c, {})[day] = got[c[2:]]
            # 沪市第一次：往前补一个交易日，今天就有变化可比
            if day and not any(len(have.get(c) or {}) for c in sh):
                for prev in _prev_weekdays(day):
                    pday, pgot = fetch_sse(proxy, prev)
                    if pgot:
                        for c in sh:
                            if c[2:] in pgot:
                                res["shares"].setdefault(c, {})[pday] = pgot[c[2:]]
                        break
        if sz:
            day, got = _retry(lambda: fetch_szse(proxy, sz))
            res["days"]["sz"] = day
            for c in sz:
                if c in got:
                    res["shares"].setdefault("sz" + c, {})[day] = got[c]
        res["prices"] = market.fetch_prices(proxy, list(etfs))
        return res

    def _apply(self, res, now):
        store = self.data["shares"]
        for code, days in res["shares"].items():
            s = store.setdefault(code, {})
            s.update(days)                                          # 同一天再拉到（T+1 早上的准数）直接覆盖
            for old in sorted(s)[:-KEEP_DAYS]:
                del s[old]
        self.save(self.path, self.data)
        days = [d for d in res["days"].values() if d]
        if not days:
            return
        day = min(days)                                             # 两个市场都出了才算这天齐了
        if day <= (self.data.get("reported") or "") or len(set(days)) > 1:
            return
        rows = []
        for code, name in res["etfs"].items():
            s = store.get(code) or {}
            prev = [d for d in sorted(s) if d < day]
            if day in s and prev:
                rows.append({"code": code, "name": name, "prev_day": prev[-1], "prev": s[prev[-1]], "now": s[day],
                             "price": (res.get("prices") or {}).get(code)})
        if not rows:
            self.pet.log("ETF 份额：%s 的份额存下了，还没有前一天可比（深交所查不了历史，明天起就有）" % day)
            return
        self.data["reported"] = day
        self.save(self.path, self.data)
        title, md, bubble = build_report(day, rows)
        self.pet.log("ETF 份额：%s" % bubble.splitlines()[0])
        self.report(title, md, bubble)
