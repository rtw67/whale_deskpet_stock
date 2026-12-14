# -*- coding: utf-8 -*-
"""本周大事：国内外重磅会议和经济数据（财经日历）。盘面「本周大事」模块、菜单「日历」看列表；到点让她冒气泡：

    每周第一次（周一 calendar_at 以后，周中才开桌宠就是那时）：本周大事一览
    每个工作日 calendar_at（默认 08:45）：今天有什么（美国的数据一般是北京时间晚上）
    周五 15:00 以后：下周大事预告
    有具体时间的（美国数据、美联储决议）提前 calendar_before 分钟（默认 15）再说一次

数据：东财数据中心财经日历 RPT_CPH_FECALENDAR（data.eastmoney.com/cjrl），一周两三百条：各国经济数据、会议、
发布会、行业展会……没有「重要程度」字段，这里按下面的白名单挑重磅的（calendar_keywords 可以再加）：
    会议：中央政治局会议、中央经济工作会议、国常会、两会、中央全会、金融工作会议、陆家嘴论坛、美联储议息会议，
          欧洲 / 日本 / 英国央行利率决议，中美元首会晤 / 通话、关税、指数样本调整、MSCI 调整
    数据：中国 CPI、PPI、GDP、PMI、社融 / 新增贷款 / M2、进出口、工业增加值、社零、固投、LPR；
          美国 非农、失业率、CPI、PPI、PCE、GDP、零售、ISM PMI
东财的日期只到天；美国数据的公布时间是按惯例补的（冬令时 21:30、夏令时 20:30；ISM 晚半小时到一小时；
美联储决议北京时间次日 03:00 / 02:00），以实际为准。
"""

import re
import time
import urllib.parse
from datetime import date, datetime, timedelta

from deskpet import net
from deskpet.util import data_path, load_json, save_json

from _common import NAME, Poller, url

URL = "/api/data/v1/get?"                       # 东财数据中心（_common.HOSTS 的 em_data）下的路径
FILE = "stock_calendar.json"           # 拉到的事件（开桌宠没网时也有得看）、提醒过哪些

# 会议 / 事件：(匹配类型或名称的正则, 地区, 显示的名字（None = 用原名）, 时间)
MEETINGS = (
    (r"中央政治局会议", "国内", "中央政治局会议", ""),
    (r"中央经济工作会议", "国内", "中央经济工作会议", ""),
    (r"国务院常务会议", "国内", "国务院常务会议", ""),
    (r"全国人民代表大会|全国人大.*开幕|全国政协.*开幕|两会", "国内", None, ""),
    (r"中央全会|[一二三四五六七]中全会", "国内", None, ""),
    (r"金融工作会议", "国内", None, ""),
    (r"陆家嘴论坛", "国内", "陆家嘴论坛", ""),
    (r"美联储议息会议|FOMC", "美国", "美联储议息会议", "fomc"),
    (r"欧洲央行.*(利率|议息)", "海外", "欧洲央行利率决议", ""),
    (r"日本央行.*(利率|议息)|日银.*利率", "海外", "日本央行利率决议", ""),
    (r"中美.*(元首|会晤|通话|会谈)|习近平.*特朗普|特朗普.*习近平", "全球", None, ""),
    (r"关税", "全球", None, ""),
    (r"MSCI.*(审议|调整|纳入)", "全球", "MSCI 指数调整", ""),
    (r"样本调整|更换.*样本|样本.*生效", "国内", "指数样本调整生效", ""),
)
# 经济数据：东财的名字是「国家:指标:口径(报告期:…)」，(国家, 指标正则, 显示的名字, 时间)
DATA = (
    ("中国", r"^CPI", "CPI", "09:30"), ("中国", r"^PPI", "PPI", "09:30"),
    ("中国", r"^GDP", "GDP", "10:00"), ("中国", r"制造业PMI|^PMI", "PMI", "09:30"),
    ("中国", r"社会融资|新增人民币贷款|^M2", "社融 / 信贷", ""),
    ("中国", r"^进出口金额|^出口金额", "进出口", ""),
    ("中国", r"^工业增加值", "工业增加值", "10:00"), ("中国", r"^社会消费品零售", "社零", "10:00"),
    ("中国", r"固定资产投资", "固投", "10:00"), ("中国", r"LPR|贷款市场报价利率", "LPR", "09:00"),
    ("美国", r"非农就业人数:当月值|新增非农就业", "非农", "us"), ("美国", r"^失业率", "失业率", "us"),
    ("美国", r"^核心CPI|^CPI", "CPI", "us"), ("美国", r"^PPI", "PPI", "us"),
    ("美国", r"PCE", "PCE", "us"), ("美国", r"^GDP|^实际GDP", "GDP", "us"),
    ("美国", r"^零售和食品服务销售额:总计:季调", "零售", "us"),
    ("美国", r"^ISM:PMI:制造业", "ISM 制造业", "us_ism"), ("美国", r"^ISM:服务业PMI:季调", "ISM 服务业", "us_ism"),
    ("欧元区", r"央行.*利率", "欧洲央行利率决议", ""), ("日本", r"央行.*利率", "日本央行利率决议", ""),
    ("英国", r"央行.*利率", "英国央行利率决议", ""),
)
REGION = {"中国": "国内", "美国": "美国"}


def _us_dst(d):
    """美国夏令时：3 月第二个周日 ~ 11 月第一个周日。"""
    mar = date(d.year, 3, 8 + (6 - date(d.year, 3, 8).weekday()) % 7)
    nov = date(d.year, 11, 1 + (6 - date(d.year, 11, 1).weekday()) % 7)
    return mar <= d < nov


def _time(kind, day):
    """惯例公布时间（北京时间）-> (显示文字, 用来排序 / 提前提醒的 HH:MM 或 "")。"""
    d = datetime.strptime(day, "%Y-%m-%d").date()
    dst = _us_dst(d)
    if kind == "us":
        t = "20:30" if dst else "21:30"
        return t, t
    if kind == "us_ism":
        t = "22:00" if dst else "23:00"
        return t, t
    if kind == "fomc":
        return "次日 %s 公布" % ("02:00" if dst else "03:00"), ""
    return kind, kind


def _short(name, n=30):
    """原文当名字的（元首会晤、关税……）：去掉「将于 X 月 X 日」这类废话，太长截断。"""
    name = re.sub(r"(将)?于\d+月\d+日(至\d+日)?", "", name).strip("，,。 ")
    return name if len(name) <= n else name[:n] + "…"


def classify(row, extra=()):
    """东财的一条 -> {"day", "end", "region", "label", "time", "at"} 或 None（不算重磅）。"""
    name = (row.get("FE_NAME") or "").strip()
    typ = (row.get("FE_TYPE") or "").strip()
    day = (row.get("START_DATE") or "")[:10]
    end = (row.get("END_DATE") or day)[:10]
    if not name or not day:
        return None
    if str(row.get("STD_TYPE_CODE")) == "2":                    # 经济数据
        m = re.match(r"^([^:：]+)[:：]\s*(.*)$", name)
        if not m:
            return None
        country, ind = m.group(1), re.sub(r"\(报告期.*$", "", m.group(2))
        for c, pat, label, kind in DATA:
            if c == country and re.search(pat, ind):
                text, at = _time(kind, day)
                return {"day": day, "end": end, "region": REGION.get(c, "海外"),
                        "label": label, "time": text, "at": at,
                        "data": c if c in REGION else ""}
        return None
    for pat, region, label, kind in MEETINGS:
        if re.search(pat, typ) or re.search(pat, name):
            text, at = _time(kind, day) if kind else ("", "")
            return {"day": day, "end": end, "region": region, "label": label or _short(name), "time": text, "at": at,
                    "data": ""}
    for kw in extra:
        if kw and kw in name:
            return {"day": day, "end": end, "region": "关注", "label": _short(name), "time": "", "at": "", "data": ""}
    return None


def merge(events):
    """同一天同一个国家的数据合成一条（CPI 一出就是同比、环比、核心好几行）：「美国 CPI、PPI」。"""
    out, data = [], {}
    for e in events:
        if e["data"]:
            key = (e["day"], e["data"], e["at"])
            if key in data:
                if e["label"] not in data[key]["parts"]:
                    data[key]["parts"].append(e["label"])
                continue
            e = dict(e, parts=[e["label"]])
            data[key] = e
        elif any(o["day"] == e["day"] and o["label"] == e["label"] for o in out):
            continue
        out.append(e)
    for e in out:
        if e["data"]:
            e["label"] = "%s %s" % (e["data"], "、".join(e.pop("parts")))
    out.sort(key=lambda e: (e["day"], e["at"] or "99", e["region"] != "国内"))
    return out


def fetch_events(proxy, start, end, extra=()):
    """[start, end) 这几天的重磅事件（start / end 是 YYYY-MM-DD）。"""
    rows, page = [], 1
    while page <= 5:
        q = urllib.parse.urlencode({"reportName": "RPT_CPH_FECALENDAR", "pageSize": 500, "pageNumber": page,
                                    "sortColumns": "START_DATE", "sortTypes": 1,
                                    "filter": "(END_DATE>='%s')(START_DATE<'%s')" % (start, end),
                                    "source": "WEB", "client": "WEB", "columns": "ALL"})
        res = (net.get_json(url("em_data", URL) + q, proxy) or {}).get("result") or {}
        rows += res.get("data") or []
        if page >= (res.get("pages") or 1):
            break
        page += 1
    if not rows:
        raise OSError("东财财经日历没返回数据")
    got = [classify(r, extra) for r in rows]
    return merge([e for e in got if e and e["day"] >= start])


def week_range(today=None):
    """这周一 ~ 下周日（周五以后看下周的也有用）-> (开始, 结束（不含）) YYYY-MM-DD。"""
    t = today or date.today()
    mon = t - timedelta(days=t.weekday())
    return mon.isoformat(), (mon + timedelta(days=14)).isoformat()


WEEKDAY = "一二三四五六日"


def day_name(day, today=None):
    t = today or date.today()
    d = datetime.strptime(day, "%Y-%m-%d").date()
    if d == t:
        return "今天"
    if d == t + timedelta(days=1):
        return "明天"
    prefix = "下" if d - timedelta(days=d.weekday()) > t - timedelta(days=t.weekday()) else ""
    return "%s周%s（%d/%d）" % (prefix, WEEKDAY[d.weekday()], d.month, d.day)


def line(e):
    return "%s%s" % (e["label"], "（%s）" % e["time"] if e["time"] else "")


# ---------------------------------------------------------------------- 主体
class Calendar(Poller):
    THREAD = "stock-calendar"
    FAIL = "日历：拉取失败 %s"

    def __init__(self, pet):
        Poller.__init__(self, pet)
        d = load_json(data_path(FILE), {}) or {}
        self.events = d.get("events") or []
        self.week = d.get("week", "")          # 这周的一览说过没有（ISO 周）
        self.day = d.get("day", "")            # 今天的说过没有
        self.week_next = d.get("week_next", "")    # 周五的下周预告说过没有（ISO 周）
        self.before = set(d.get("before") or [])   # 提前提醒过的（日期 + 名字）
        self.updated = d.get("updated", "")
        self.fetched_day = ""

    @property
    def enabled(self):
        return bool(self.cfg.get("calendar", True))

    def due(self, now):
        return self.enabled

    def interval(self):
        return 3 * 3600                        # 日历一天也变不了几次；新的一天会马上再拉

    def tick(self, now):
        if time.strftime("%Y-%m-%d") != self.fetched_day:
            self.next = 0                      # 新的一天：先拉一次再提醒
        Poller.tick(self, now)
        self._remind(now)

    def _work(self, cfg):
        start, end = week_range()
        return {"events": fetch_events(cfg.get("proxy") or "", start, end, cfg.get("calendar_keywords") or ())}

    def _apply(self, res, now):
        self.events = res["events"]
        self.updated = time.strftime("%m-%d %H:%M")
        self.fetched_day = time.strftime("%Y-%m-%d")
        self._save()

    def _save(self):
        save_json(data_path(FILE), {"events": self.events, "week": self.week, "day": self.day,
                                    "week_next": self.week_next,
                                    "before": sorted(self.before), "updated": self.updated})

    def this_week(self, today=None):
        """这周（周五以后连下周）还没过去的，和今天以前的（盘面里灰着显示）。"""
        t = today or date.today()
        mon = t - timedelta(days=t.weekday())
        last = mon + timedelta(days=13 if t.weekday() >= 4 else 6)
        return [e for e in self.events if mon.isoformat() <= e["day"] <= last.isoformat()]

    # ------------------------------------------------------------------ 提醒
    def _remind(self, now, t=None):
        """t：现在（datetime，测试时传）。"""
        t = t or datetime.now()
        if not self.enabled or not self.events or t.strftime("%Y-%m-%d") != self.fetched_day:
            return
        hm, today, d = t.strftime("%H:%M"), t.strftime("%Y-%m-%d"), t.date()
        at = self.cfg.get("calendar_at", "08:45")
        week = t.strftime("%G-%V")
        workday = t.weekday() < 5
        if workday and hm >= at and self.week != week:          # 这周第一次：本周一览（周五才开就连下周）
            self.week, self.day = week, today
            self._save()
            ahead = [e for e in self.this_week(d) if e["day"] >= today]
            if ahead:
                self._say("本周大事", ahead, 8, d)
            return
        if workday and hm >= at and self.day != today:          # 每天：今天有什么
            self.day = today
            self._save()
            todays = [e for e in self.events if e["day"] == today or (not e["data"] and e["day"] <= today <= e["end"])]
            if todays:
                self._say("今天的大事", todays, 6, d)
            return
        if t.weekday() == 4 and hm >= "15:00" and self.week_next != week:   # 周五收盘后：下周预告
            self.week_next = week
            self._save()
            nxt = [e for e in self.this_week(d) if e["day"] > self._sunday(d)]
            if nxt:
                self._say("下周大事", nxt, 8, d)
            return
        before = float(self.cfg.get("calendar_before", 15))
        if before <= 0:
            return
        for e in self.events:
            if e["day"] != today or not e["at"]:
                continue
            key = "%s %s" % (e["day"], e["label"])
            eh = datetime.strptime(today + " " + e["at"], "%Y-%m-%d %H:%M")
            if key not in self.before and timedelta(0) <= eh - t <= timedelta(minutes=before):
                self.before.add(key)
                self._save()
                text = "%s %s 公布：%s" % (e["region"], e["at"], e["label"])
                self.pet.log("日历：%s" % text)
                self.pet.post(text + "\n点我看本周大事", NAME, {"calendar": 1}, persist=False, seconds=20)

    @staticmethod
    def _sunday(d):
        return (d + timedelta(days=6 - d.weekday())).isoformat()

    def _say(self, head, events, most, today):
        lines = [("%s %s" % (day_name(e["day"], today), line(e))) if head != "今天的大事" else line(e)
                 for e in events[:most]]
        text = "%s：\n%s" % (head, "\n".join(lines))
        if len(events) > most:
            text += "\n…还有 %d 件" % (len(events) - most)
        self.pet.log("日历：%s" % text.replace("\n", " "))
        self.pet.post(text + "\n点我看本周大事", NAME, {"calendar": 1}, persist=False, seconds=25)
