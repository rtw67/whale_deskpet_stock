# -*- coding: utf-8 -*-
"""资讯：财经 7×24 快讯。菜单「资讯」看列表；盘中有重要快讯、或提到自选股的，让她冒气泡。

数据（走 stock.proxy）：
    东财 7×24  np-weblist getFastNewsList，titleColor=3 是标红的重要快讯，stockList 是关联代码（1.601225）
    新浪 7×24  zhibo feed zhibo_id=152，tag 9（焦点）或 is_focus 算重要，ext.stocks 是关联代码（sh601899）
东财连不上就用新浪。

什么时候拉：盘中跟盯盘一样每隔一会儿拉一次；窗口开着时盘外也拉。
第一次拉到的只记下来不提醒（刚开桌宠不会一下冒一串）。
"""

import json
import re
import time

from deskpet import net

from _common import NAME, Poller, in_session, url

# 路径（主机见 _common.HOSTS：em_news / sina_zhibo）
EM_URL = "/comm/web/getFastNewsList?client=web&biz=web_724&fastColumn=102&sortEnd=&pageSize=%d&req_trace=%d"
SINA_URL = "/api/zhibo/feed?page=1&page_size=%d&zhibo_id=152"
KEEP = 100                                        # 列表最多留几条


# ---------------------------------------------------------------------- 拉取
def _code(s):
    """各家的代码写法 -> 自选里的写法：1.601225 -> 601225，116.00883 / hk 的 00883 -> hk00883。板块、美股不要。"""
    s = (s or "").strip()
    m = re.match(r"^(\d+)\.([0-9A-Za-z]+)$", s)               # 东财：市场.代码
    if m:
        mk, c = m.groups()
        if mk in ("0", "1") and c.isdigit() and len(c) == 6:
            return c
        if mk == "116" and c.isdigit():
            return "hk" + c
        return ""
    m = re.match(r"^(sh|sz|bj)(\d{6})$", s.lower())             # 新浪 A 股
    return m.group(2) if m else ""


def fetch_em(proxy, limit=50):
    d = net.get_json(url("em_news", EM_URL) % (limit, int(time.time() * 1000)), proxy, retry=False)
    out = []
    for r in ((d or {}).get("data") or {}).get("fastNewsList") or []:
        out.append({"id": "em:%s" % r.get("code"), "time": r.get("showTime") or "",
                    "title": (r.get("title") or "").strip(), "text": (r.get("summary") or "").strip(),
                    "important": bool(r.get("titleColor")),
                    "codes": [c for c in map(_code, r.get("stockList") or []) if c],
                    "url": "https://finance.eastmoney.com/a/%s.html" % r.get("code")})
    if not out:
        raise OSError("东财没返回快讯")
    return out


def fetch_sina(proxy, limit=50):
    d = net.get_json(url("sina_zhibo", SINA_URL) % limit, proxy)
    out = []
    for r in ((((d or {}).get("result") or {}).get("data") or {}).get("feed") or {}).get("list") or []:
        text = re.sub(r"<[^>]+>", "", r.get("rich_text") or "").strip()
        m = re.match(r"^【(.+?)】\s*(.*)$", text, re.S)          # 「【标题】正文」
        title, text = (m.group(1), m.group(2)) if m else (text[:40], text)
        try:
            ext = json.loads(r.get("ext") or "{}") or {}
        except ValueError:
            ext = {}
        stocks = ext.get("stocks") or []
        codes = []
        for s in stocks:
            if s.get("market") == "cn":
                codes.append(_code(s.get("symbol")))
            elif s.get("market") == "hk" and (s.get("symbol") or "").isdigit():
                codes.append("hk" + s["symbol"])
        out.append({"id": "sina:%s" % r.get("id"), "time": r.get("create_time") or "",
                    "title": title.strip(), "text": text.strip(),
                    "important": bool(r.get("is_focus")) or any(str(t.get("id")) == "9" for t in r.get("tag") or []),
                    "codes": [c for c in codes if c], "url": r.get("docurl") or ext.get("docurl") or ""})
    if not out:
        raise OSError("新浪没返回快讯")
    return out


def fetch_news(proxy, limit=50):
    """-> (快讯列表（新的在前）, 来源)。"""
    try:
        return fetch_em(proxy, limit), "东财"
    except net.ERRORS:
        return fetch_sina(proxy, limit), "新浪"


# ---------------------------------------------------------------------- 主体
class NewsFeed(Poller):
    THREAD = "stock-news"
    FAIL = "资讯：拉取失败 %s"

    def __init__(self, pet, related):
        Poller.__init__(self, pet)
        self.related = related                 # () -> {代码: 名称}，自选股（每轮现取，改了自选马上生效）
        self.items = []                        # 最近的快讯，新的在前
        self.seen = set()
        self.day = ""                          # seen 每天收一次，只留列表里还有的
        self.primed = False                    # 拉到过第一批（之前的不提醒）
        self.source = ""
        self.updated = ""
        self.window_open = False               # 资讯窗口开着时盘外也拉

    @property
    def enabled(self):
        return bool(self.cfg.get("news", True))

    def due(self, now):
        return self.enabled and (in_session() or self.window_open)

    def interval(self):
        return max(float(self.cfg.get("news_interval", 120)), 30)

    def _work(self, cfg):
        items, src = fetch_news(cfg.get("proxy") or "")
        return {"items": items, "source": src}

    # ------------------------------------------------------------------ 主线程
    def mine(self, it, mine=None):
        """这条快讯提到了哪些自选股 -> [名称或代码]。代码对得上，或者标题正文里出现了名称。"""
        mine = self.related() if mine is None else mine
        out = []
        for code, name in mine.items():
            if code in it["codes"] or (name and len(name) >= 2 and name in it["title"] + it["text"]):
                out.append(name or code)
        return out

    def _apply(self, res, now):
        self.source, self.updated = res["source"], time.strftime("%H:%M:%S")
        mine = self.related()
        fresh = [it for it in res["items"] if it["id"] not in self.seen]
        for it in res["items"]:
            it["mine"] = self.mine(it, mine)
        known = {it["id"] for it in res["items"]}
        self.items = (res["items"] + [it for it in self.items if it["id"] not in known])[:KEEP]
        self.items.sort(key=lambda it: it["time"], reverse=True)
        day = time.strftime("%Y-%m-%d")
        if day != self.day:                    # 早就滚出接口列表的不会再出现，不用一直记着
            self.day = day
            self.seen = {it["id"] for it in self.items}
        self.seen.update(known)
        if not self.primed:
            self.primed = True
            return
        if not in_session() or not self.enabled:
            return
        hot = [it for it in fresh if it["mine"] or (it["important"] and self.cfg.get("news_important", True))]
        for it in hot[:int(self.cfg.get("news_max_alerts", 2))]:
            head = "「%s」相关：" % "、".join(it["mine"]) if it["mine"] else "重要快讯："
            text = head + (it["title"] or it["text"])[:60]
            self.pet.log("资讯：%s" % text)
            self.pet.post(text + "\n点我看资讯", NAME, {"news": it["id"]}, persist=False, seconds=15)
            if it["mine"]:
                self.pet.cheer(1.5)
