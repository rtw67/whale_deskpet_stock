# -*- coding: utf-8 -*-
"""股票扩展里几个模块都要用的：后台轮询的底子、并发小工具、数据源暂停、金额 / 涨跌的写法、界面常量、
存档（data/stock_state.json）。"""

import http.client
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from deskpet.util import data_path, load_json, save_json

NAME = "stock"
SESSIONS = ((9 * 60 + 30, 11 * 60 + 30), (13 * 60, 15 * 60))

# ---------------------------------------------------------------------- 界面
LOOK_W = 540                       # 各窗口内容区的固定宽度
ROW_H = 22                         # 一行多高（9 号雅黑）
MONO = "Consolas"
EDIT_BG = "#2a3040"
UP_FG, DOWN_FG = "#f28b82", "#8fd694"      # A 股习惯：红涨绿跌（买入标红、卖出标绿）
LINK_FG = "#8ec5ff"                # 能点的小字（分析、+ 自选、翻页）
FAINT_FG = "#4a5163"               # 点不了的翻页、空格子的提示
MINE_FG = "#ffd166"                # 资讯里提到自选股的


# ---------------------------------------------------------------------- 存档
STATE = "stock_state.json"         # 今天跑过没有、各自选上次分析的日期、财报查到哪天
_parts = {}                        # 存档里的一段 -> 取当前值的函数（各模块自己登记）


def load_state():
    return load_json(data_path(STATE), {}) or {}


def state_part(key, dump):
    """登记存档里的一段：save_state 时调 dump() 取值。"""
    _parts[key] = dump


def save_state():
    try:
        save_json(data_path(STATE), {k: f() for k, f in _parts.items()})
    except OSError:
        pass


# ---------------------------------------------------------------------- 接口地址
# 各数据源的地址前缀（名字 -> 地址），代码里一律 url("名字", "路径") 取；接口搬家了在 config 的 stock.hosts 里改：
#     "hosts": {"em_anomaly": "https://新地址/price-anomaly/list?...", "qq_app": "https://..."}
# 关掉某家数据源（备用链会跳到下一家）：stock.sources_off: ["同花顺"]。先后顺序固定：东财 -> 同花顺 -> 腾讯 -> 新浪。
HOSTS = {
    "em_push2": "https://push2.eastmoney.com",              # 东财实时行情、列表
    "em_his": "https://push2his.eastmoney.com",             # 东财 K 线、分时
    "em_data": "https://datacenter-web.eastmoney.com",      # 东财数据中心（日历、财报、龙虎榜、异动日报）
    "em_news": "https://np-weblist.eastmoney.com",          # 东财 7×24 快讯
    # 东财 App「严重异动预测」（非公开接口，最可能变）：整条地址
    "em_anomaly": "https://dycalchis.eastmoney.com/price-anomaly/list?team=h5&product=EastMoney&client=WAP"
                  "&version=9001&name=WAP&user=123&pageSize=500&pageNo=1",
    "ths": "https://d.10jqka.com.cn",                       # 同花顺
    "qq_quote": "https://qt.gtimg.cn",                      # 腾讯实时行情
    "qq_app": "https://web.ifzq.gtimg.cn",                  # 腾讯 K 线、分时
    "qq_app2": "https://proxy.finance.qq.com/ifzqgtimg",    # 腾讯 K 线的另一个入口（qq_app 不通时）
    "qq_mkline": "https://ifzq.gtimg.cn",                   # 腾讯 30 分 K
    "sina_hq": "https://hq.sinajs.cn",                      # 新浪实时行情
    "sina_vip": "https://vip.stock.finance.sina.com.cn",    # 新浪板块、资金流、全市场、成分股
    "sina_quotes": "https://quotes.sina.cn",                # 新浪 K 线
    "sina_zhibo": "https://zhibo.sina.com.cn",              # 新浪快讯
    "csindex": "https://oss-ch.csindex.com.cn",             # 中证指数成分股
    "sse": "https://query.sse.com.cn",                      # 上交所（ETF 份额）
    "szse": "https://www.szse.cn/api",                      # 深交所（ETF 份额）
}
SOURCE_OF = {"em": "东财", "ths": "同花顺", "qq": "腾讯", "sina": "新浪"}     # 名字前缀 -> 数据源
_hosts = dict(HOSTS)
_off = set()


def configure(cfg):
    """按 config 换地址、关数据源。poll 里每次都调（便宜），config 改了热生效。"""
    _hosts.clear()
    _hosts.update(HOSTS, **{k: v for k, v in (cfg.get("hosts") or {}).items() if v})
    _off.clear()
    _off.update(cfg.get("sources_off") or [])


def url(name, path=""):
    """接口地址 = 地址前缀 + 路径。这家数据源被关掉了就抛 OSError（调用方的备用链会换下一家）。"""
    if SOURCE_OF.get(name.split("_")[0]) in _off:
        raise OSError("%s 在 config 里关掉了" % SOURCE_OF[name.split("_")[0]])
    return _hosts[name].rstrip("/") + path if path else _hosts[name]


# ---------------------------------------------------------------------- 小工具
def pmap(fn, items, workers=6):
    """并发跑 fn(item)，保持顺序。"""
    with ThreadPoolExecutor(max_workers=workers) as ex:
        return list(ex.map(fn, items))


def in_session(now=None):
    """工作日 9:30~11:30、13:00~15:00。"""
    t = now or time.localtime()
    if t.tm_wday >= 5:
        return False
    m = t.tm_hour * 60 + t.tm_min
    return any(a <= m <= b for a, b in SESSIONS)


class Pause:
    """一个数据源（同花顺 / 东财）断了以后 seconds 秒内不再试，直接抛 OSError，调用方换下一家。"""

    def __init__(self, name, seconds):
        self.name, self.seconds, self.until = name, seconds, 0.0

    def call(self, fn):
        """调 fn() 联网；连不上、返回的不是 JSON 就暂停这一家。"""
        if time.time() < self.until:
            raise OSError("%s暂停中" % self.name)
        try:
            return fn()
        except (OSError, ValueError, http.client.HTTPException):
            self.until = time.time() + self.seconds
            raise


# ---------------------------------------------------------------------- 写法
# 金额按档位写：[(绝对值到多少, 除以多少, 格式)]，从上往下第一个够得着的
AMOUNT = ((1e12, 1e12, "%.2f 万亿"), (1e10, 1e8, "%.0f 亿"), (1e8, 1e8, "%.1f 亿"), (0, 1e4, "%.0f 万"))
BIG = ((1e12, 1e12, "%.2f 万亿"), (0, 1e8, "%.0f 亿"))          # 两市成交额
SHORT = ((1e8, 1e8, "%.1f 亿"), (0, 1e4, "%.0f 万"))             # 个股成交额
MONEY = ((1e8, 1e8, "%.2f 亿"), (0, 1e4, "%.0f 万"))             # 财报的营收、净利
INFLOW = ((1e7, 1e8, "%.1f 亿"), (0, 1e4, "%.0f 万"))            # 主力净流入（取绝对值）
YI = ((0, 1e8, "%.2f 亿"),)                                       # ETF 份额报告
SIGNED_YI = ((0, 1e8, "%+.2f 亿"),)


def _num(v):
    return isinstance(v, (int, float))


def fmt_amount(v, steps=AMOUNT, none="-"):
    """元 -> 「1.48 万亿」「6774 亿」「3.2 亿」「8500 万」（默认档位）；不是数字就是 none。"""
    if not _num(v):
        return none
    for least, unit, fmt in steps:
        if abs(v) >= least:
            return fmt % (v / unit)
    return none


def fmt_pct(v, digits=2, none="-"):
    """涨跌幅：+1.23%；不是数字就是 none。"""
    return "%+.*f%%" % (digits, v) if _num(v) else none


def fmt_inflow(v, prefix=""):
    """主力净流入：「主力净流入 3.2 亿」「净流出 800 万」；没有就空字符串。"""
    if not _num(v):
        return ""
    return "%s净流%s %s" % (prefix, "入" if v >= 0 else "出", fmt_amount(abs(v), INFLOW))


def fmt_points(v):
    """指数点位：3412.35 点；没有就空字符串。"""
    return "%.2f 点" % v if _num(v) else ""


# ---------------------------------------------------------------------- 后台轮询
class Poller:
    """隔一会儿在后台线程拉一次数据、主线程处理结果的东西（盯盘、资讯、ETF 份额）。

    子类写：
        due(now)        现在该不该拉（tick 里问）
        interval()      拉完一次多久以后再拉（秒）
        _work(cfg)      后台线程里联网，返回结果 dict；出错直接抛，记成 {"error": ...}
        _apply(res, now) 主线程处理结果（出错的结果不会到这里）
    """
    THREAD = "stock-poll"
    FAIL = "拉取失败 %s"                     # 出错时记日志的写法

    def __init__(self, pet):
        self.pet = pet
        self.next = 0.0
        self.busy = False                      # 后台线程在拉数据
        self.result = None                     # 后台线程拉完放这里，主线程下一次 tick 取走
        self.error = ""

    @property
    def cfg(self):
        """配置每次都读最新的。"""
        return self.pet.ext_cfg(NAME)

    def due(self, now):
        return False

    def interval(self):
        return 120

    def tick(self, now):
        """桌宠 poll 钩子里调（主线程）：取后台的结果、到点了再开一轮后台拉取。"""
        if self.result is not None:
            res, self.result = self.result, None
            self.error = res.get("error") or ""
            if self.error:
                self.pet.log(self.FAIL % self.error)
            else:
                self._apply(res, now)
        if not self.busy and now >= self.next and self.due(now):
            self.refresh(now)

    def refresh(self, now=None):
        """马上拉一轮（窗口里的「刷新」也走这里）。正在拉就不重复开。"""
        if self.busy:
            return
        self.busy = True
        self.next = (now or time.time()) + self.interval()
        threading.Thread(target=self._run, args=self._args(), daemon=True, name=self.THREAD).start()

    def _args(self):
        """交给后台线程的东西（在主线程里取一份）。"""
        return (dict(self.cfg),)

    def _run(self, *args):
        try:
            res = self._work(*args)
        except Exception as exc:                                   # noqa: BLE001
            res = {"error": str(exc)[:120]}
        self.result = res
        self.busy = False

    def _work(self, cfg):
        raise NotImplementedError

    def _apply(self, res, now):
        raise NotImplementedError
