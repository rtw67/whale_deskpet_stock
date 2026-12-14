# -*- coding: utf-8 -*-
"""桌宠扩展：股票日报。接的是 daily_stock_analysis（DSA，github.com/ZhuLinsen/daily_stock_analysis）：

    - 每个交易日收盘后（run_at，默认 15:40）在后台拉起一次 DSA 分析；右键「股票」→「自选」窗口里点「分析」也能手动跑
    - DSA 分析完用「自定义 Webhook」把报告 POST 给这个扩展（只听 127.0.0.1），
      她冒个气泡「今天的分析出来了：买入 0 观望 2 卖出 1」，点开看完整报告
    - 报告存在桌宠的 data/stock_reports/ 下，右键「股票」→「报告」看最近一份
    - 聊天时她看得到每只自选最近的分析结论、因子分（chat_context），买之前问她；她还能帮你查因子分、跑分析（chat_actions）

不是桌宠框架的一部分：放在桌宠项目外面，用 extension_dirs 加载——
desktop-pet 的 config.json 里：

    "extension_dirs": [..., "C:/Users/<你>/Desktop/pet-projects/deskpet-stock"],
    "stock": {"enabled": true, "dsa_dir": "C:/.../daily_stock_analysis", "python": "C:/.../python.exe"}

    enabled     false
    dsa_dir     ""         DSA 的目录（里面有 main.py 和 .env）
    python      ""         跑 DSA 用的 python.exe（DSA 自己的虚拟环境），空 = 和桌宠同一个
    args        []         额外的命令行参数，比如 ["--stocks", "600519"]
    model       ""         写了就用本机 Claude Code 那套代理（ANTHROPIC_* 环境变量）的这个模型，
                           比如 "deepseek-v4-flash"；不写就用 DSA 自己 .env 里配的模型
    proxy       ""         行情 / 新闻要走的代理，比如 socks5h://主机:端口（本机和模型代理不走）
    hosts       {}         接口搬家了在这里改地址，不用改代码：{"em_anomaly": "https://...", "qq_app": "https://..."}；
                           名字和默认地址见 _common.HOSTS（东财 em_*、同花顺 ths、腾讯 qq_*、新浪 sina_*、中证 csindex …）
    sources_off []         关掉某家数据源，备用链自动跳到下一家：["同花顺"]（东财 / 同花顺 / 腾讯 / 新浪）
    port        47831      收报告的本地端口（自动告诉 DSA，不用改它的 .env）
    auto        true       交易日自动跑
    run_at      "15:40"    几点之后跑（工作日；节假日 DSA 自己会跳过）
    timeout     2700       一次最多跑多久（秒；选股也按这个）

    自选分级（「自选」窗口上面的 每日 / 每周 / 每月 三个格子，把股票拖进去就换频率；存在 data/stock_tiers.json）：
    收盘后自动分析只跑到期的：每日的每个交易日都跑；每周的离上次分析满 7 天；每月的满 28 天。

    选股（菜单「选股」，DSA 自带的策略；和每日分析不同时跑，结果存成一份报告）：
    screen_candidates    30        初筛后只给排前面的这么多只拉日 K（DSA 默认 100 只，经代理一只要 10 秒左右）
    screen_max_tokens    8000      大模型复核的输出上限（DSA 默认 2048，写不完会被截断）
    screen_top           8         最多选出几只
    screen_llm           true      要不要大模型复核排序；false = 只按因子打分排序

    财报季（菜单「财报」：业绩预告 / 财报摘要，纯接口不花 token；只有亮点才自动跑一次分析）：
    report_on            true      要不要盯财报
    report_at            "09:00"   每天几点查一次：查上次查到的那天 ~ 今天（晚上发的、周末发的都能补上）；
                                   那时桌宠没开，开了以后补查
    report_months        [1,2,3,4,7,8,10]  哪几个月查（财报季）；其他月份不查，窗口里点「刷新」照样能手动查
    report_profit_yoy    50        归母净利同比到这么多算亮点
    report_revenue_yoy   50        营收同比到这么多算亮点（正式财报）
    report_risk_yoy      -30       净利同比低到这么多算风险（只提醒不分析）
    report_analyze_max   3         每天最多自动分析几只（亮点）；正在分析时排队，空了再跑
    report_max_alerts    3         每次最多冒几个气泡

    盯盘（盘中每 2 分钟看一次大盘和板块，异动冒气泡；菜单「盯盘」开/关，「盘面」看现状和量能）：
    watch                true      要不要盯盘
    watch_interval       120       多少秒看一次
    watch_levels         [1,2,3]   指数当天涨跌跨过这些百分比时报（一次跨过几个只报最高的）
    watch_5min_pct       0.5       指数 5 分钟涨跌超过这么多就报
    watch_sector_pct     4.0       行业板块当天涨到这么多、且主力净流入够大就报
    watch_sector_inflow  300000000 上面说的「够大」是多少（元；新浪数据没有净流入，只看涨幅）
    watch_sector_5min_pct 1.2      板块 5 分钟拉升/跳水超过这么多就报
    watch_sector_min_amount 5000000000 板块全天成交额不到这么多（元，默认 50 亿）的不报、盘面也不列，
                                   免得全是细分小行业（新浪数据没有成交额时不筛）
    watch_max_alerts     2         板块每轮最多报几个
    watch_market_seconds 300       全市场涨跌统计（家数、区间分布、涨停跌停）多久刷新一次，只在盘面看、不提醒；
                                   盘面开着（最近 10 分钟开过）才拉
                                   （和严重异动预警共用一份全市场快照，快照留 330 秒，见 _market.MARKET_TTL）
    盘面布局在窗口里点「布局」调（↑↓ 挪、⇄ 换栏、× 隐藏），存在 data/stock_board_layout.json

    自选股监控（盯盘时看自选列表，数据取自 DSA .env 的 STOCK_LIST；港股不统计）：
    watch_stocks         true      要不要盯自选股
    watch_stock_5min_pct 2.0       自选股 5 分钟涨跌超过这么多就提醒
    watch_stock_volume_ratio 3.0   量比到这么多就提醒（每天每只一次）
    watch_stock_seconds  300       买卖点、「严重异动预警」的候选多久重算一次

    严重异动预警（全市场，只看上涨；盘面看 + 提醒）：
        10 日偏离累计 +100%、30 日 +200%、10 日内多次上涨异常波动（主板 4 次、创业板科创板 3 次；
        3 日偏离 +20%，创业板科创板 +30%）。偏离值 = 区间涨幅 - 基准指数区间涨幅，基准是上证 A 指 / 深证 A 指 /
        创业板综指 / 科创 50（交易所规则原文的口径）
    watch_extremes       true      要不要盯（默认用东财 App「严重异动预测」算好的列表，一个请求）
    watch_extreme_calc   false     true = 不用东财的，自己算（全市场快照 + 候选逐只拉日 K，请求多；下面几项只对它有用）
    watch_extreme_margin （涨停幅度） 离 10 / 30 日标准还差几个百分点算「今天可能触发」；默认用这只票的单日涨停幅度
    watch_extreme_prefilter 60     候选池：60 日涨幅到这么多的票进池（东财有这一列时）；当天涨 7% 以上的也进池，
                                   池子存在 data/stock_extreme_pool.json，留 45 天，东财断了也不会漏
    watch_extreme_cap    150       每轮最多精算几只候选
    watch_extreme_max_alerts 3     每轮最多冒几条提醒

    自选股买卖点 = 自定策略（strategies/*.py，写法见 _strategy.py 开头；同一个信号每天只报一次）：
    watch_signals        true      要不要跑盯自选的策略
    watch_signal_at      "14:50"   日 K / 周 K 几点算（工作日；周 K 只在周五）
    watch_signal_periods {"daily": "30m", "weekly": "day", "monthly": "week"}
                                   PERIOD = "tier" 的策略按自选分级选 K 线：
                                   日标的用 30 分 K（每 30 分钟算一次，14:50 最后一次）
                                   周标的用日 K（每天 watch_signal_at）
                                   月标的用周 K（每周五 watch_signal_at）
    watch_t              true      盘中做 T 提示：自选股离分时均价线远了、开始掉头时提示高抛 / 低吸（9:45~14:55）
    watch_t_strict       true      只提示把握大的：大盘不同向、到关键位或分时 MACD 背离、顺着 5 日线、不是单边
                                   （回测约 71% 成功，一只票一个多月一次）；
                                   false = 候选都提示（回测只有 26% 成功，不建议）。条件和回测见 _tsignal.py
    watch_t_codes        []        只看这几只（代码列表）；空 = 所有自选
                                   提示过高抛 / 低吸后，价格回到提示时的分时均价会提示接回 / 卖出，没回到 14:50 提示尾盘做回来
    watch_t_dev          null      离均价线多远算远（%）；null = 按这只票最近 10 天平均振幅自动定（1%~4%）
    watch_t_gap_minutes  30        同一只同方向多久内不重复
    watch_t_max          2         同一只同方向每天最多提示几次（第二次要比第一次更远一个阈值）
    watch_signal_min_score 2       综合打分：同一只票各策略的买点加分、卖点减分（权重见策略的 WEIGHT，
                                   均线 / MACD 金叉死叉 2，20 均线、RSI、KDJ 1），合计 ≥2 才报买点、≤-2 才报卖点，
                                   中间的算观望不提醒——不会出现又买又卖
    screen_universe      "all"     选股范围：A500 / 沪深300 / 中证500 / 中证800 / 中证1000 / 上证50 / 指数代码 / all。
                                   自定的全市场策略和 DSA 的选股都只在这些成分股里选（不看小盘股就填 A500）；
                                   成分股从中证指数官网拉，存在 data/stock_universe_<指数>.json，一周更新一次
    screen_at            "14:40"   每个交易日这个点给自选股打因子分（在选股范围里排位，all 按 A500；8 个量价因子，
                                   1~10 档）：自选掉进避雷（最差 10%，回测之后两周平均跑输约 1%）才冒气泡，
                                   其他时候安静存一份报告；盘面自选后面显示因子分；聊天时她拿它给建议。
                                   不出全市场买入提示（回测里没有够强的买入信号）。空字符串 = 不自动跑。
                                   回测和因子说明见 _factor.py
    strategy_dirs        []        自己写的策略放哪些目录（内置的在扩展的 strategies/ 里）
    strategies           {}        开关某条策略：{"rsi": false}
                                   内置：均线金叉死叉、20 均线、MACD 金叉死叉、RSI 超买超卖、KDJ J 值（盯自选），
                                   20 日新高突破（全市场选股示例，在「选股」菜单里）
    watch_concepts       false     概念板块要不要一起盯（默认只看行业）
    watch_quiet_minutes  10        同一个对象多久内不重复提醒
    watch_volume_levels  [20,40,60] 两市成交额比昨天同一时刻多这么多百分比时报（每档每天一次）
    watch_etfs           （默认名单）国家队 ETF：{"510300": "显示名"} 或 ["510300", ...]；[] = 不盯。
                                   默认是中央汇金 2025 年报里持有的 18 只宽基 ETF（_market.py 的 ETFS）
    watch_etf_burst      3         ETF 最近 5 分钟成交额是平时同时段的几倍算急放量
    watch_etf_min_amount 300000000 而且 5 分钟成交额至少这么多（元），免得小 ETF 一点量就报
    watch_etf_day_levels [2,3]     ETF 今天到现在的成交额是平时同一时刻的几倍时报（每档每天一次）
    watch_etf_max_alerts 4         一个气泡里最多列几只 ETF
    数据来源：东财 -> 同花顺 -> 腾讯 -> 新浪（前几天的分时同花顺没有，东财 -> 腾讯 -> 新浪），见 _market.py 开头

    资讯（东财 7×24 快讯，连不上换新浪；菜单「资讯」看列表，点一条打开原文）：
    news                 true      要不要拉快讯（盘中定时拉；窗口开着时盘外也拉）
    calendar             true      本周大事（国内外重磅会议、经济数据，东财财经日历）：盘面模块 + 菜单「日历」 + 提醒
    calendar_at          "08:45"   工作日这个点以后说今天有什么（每周第一次说本周一览）
    calendar_before      15        有具体时间的（美国数据等）提前几分钟再提醒；0 = 不提前提醒
    calendar_keywords    []        白名单以外还想看的（名字里含这些词的事件也挑出来，比如 ["光伏", "英伟达"]）
    news_interval        120       多少秒拉一次
    news_important       true      标红 / 焦点的重要快讯要不要冒气泡（提到自选股的总会冒）
    news_max_alerts      2         每轮最多冒几条

    ETF 份额（收盘后看盯盘那份 ETF 名单的份额变化 = 净申购 / 净赎回，出一份报告；数据是上交所、深交所的）：
    shares               true      要不要看
    shares_at            "17:00"   几点以后开始查（每 30 分钟一次，拿到当天的就出报告；第二天开盘前再更新成准数）

同目录下（下划线开头的，框架不当扩展加载）：
    _common.py  后台轮询底子、金额写法、界面常量、存档     _market.py  行情数据源
    _watch.py   盯盘提醒        _news.py    资讯        _shares.py  ETF 份额      _fin.py  财报
    _calendar.py 本周大事（财经日历）   _factor.py  今日关注（量价因子打分）
    _dsa.py     拉起 DSA / 选股、收报告、存报告           _lookup.py  「自选」窗口   _views.py  其他窗口

股市有风险，DSA 的报告只是大模型写的参考，不是投资建议。
"""

import os
import sys
import time
from datetime import datetime, timedelta

from deskpet.util import data_path, load_json, save_json

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:                                   # 同目录的 _xxx.py（下划线开头，框架不当扩展加载）
    sys.path.insert(0, HERE)
import _dsa as dsa                                         # noqa: E402
import _factor as factor                                   # noqa: E402
import _fin as fin                                         # noqa: E402
import _lookup as lookup                                   # noqa: E402
import _market as market                                   # noqa: E402
import _news as news                                       # noqa: E402
import _calendar as calendar                               # noqa: E402
import _shares as shares                                   # noqa: E402
import _strategy as strategy                               # noqa: E402
import _views as views                                     # noqa: E402
import _watch as watch                                     # noqa: E402
import _common as common                                   # noqa: E402
from _common import BIG, NAME, SHORT, fmt_amount, load_state  # noqa: E402

# 选股策略的菜单图标：策略名 -> icons/menu_<名字>.png
ICONS = {"volume_breakout": "breakout", "capital_heat": "flow", "momentum_quality": "trend",
         "shrink_pullback": "pullback", "oversold_reversal": "oversold", "balanced_alpha": "balance",
         "dual_low": "dl", "quality_value": "value", "low_volatility_quality": "lowvol",
         "blue_chip_income": "chip"}

_s = {"watch": None, "news": None, "shares": None, "market": None, "calendar": None}   # 打开 enabled 以后才建（config 改了会热加载）


def setup(pet):
    d = load_state()
    dsa.load(d)
    fin.load(d)
    os.makedirs(data_path(dsa.REPORT_DIR), exist_ok=True)
    pet.add_icons(os.path.join(HERE, "icons"))


def _parts(pet):
    """盯盘 / 资讯 / ETF 份额：第一次用到时才建。"""
    if _s["watch"] is None:
        _s["watch"] = watch.Watcher(pet)
        _s["news"] = news.NewsFeed(pet, lambda: _mine(pet))
        _s["shares"] = shares.ShareTracker(
            pet, data_path("stock_etf_shares.json"), lambda p: load_json(p, {}), save_json,
            lambda title, md, bubble: dsa.store_report(pet, {"title": title, "content": md}, bubble))
        _s["market"] = strategy.MarketRunner(
            pet, lambda title, md, bubble: dsa.store_report(pet, {"title": title, "content": md}, bubble),
            lambda: dsa.watchlist(pet.ext_cfg(NAME)))
        _s["calendar"] = calendar.Calendar(pet)
        _s["watch"].calendar = _s["calendar"]          # 盘面「本周大事」模块从盯盘这里拿
    return _s


def _mine(pet):
    """自选股 {代码: 名称}，资讯里用来挑相关快讯。代码查不到名称就只按代码对。"""
    c = pet.ext_cfg(NAME)
    return {code.lower(): lookup.name_of(c, code) for code in dsa.watchlist(c)}


# ---------------------------------------------------------------------- 钩子
def poll(pet, now):
    c = pet.ext_cfg(NAME)
    if not c.get("enabled"):
        return
    common.configure(c)                              # 接口地址、关掉的数据源（config 改了马上生效）
    p = _parts(pet)
    dsa.serve(pet)
    dsa.check(pet, now)
    p["watch"].tick(now)
    p["news"].tick(now)
    p["calendar"].tick(now)
    p["shares"].tick(now)
    p["market"].tick(c, strategy.load(c, pet.log), p["watch"].quote_today())
    fin.check(pet, now)
    t = datetime.now()
    today = t.strftime("%Y-%m-%d")
    if (c.get("auto", True) and t.weekday() < 5 and t.strftime("%H:%M") >= c.get("run_at", "15:40")
            and dsa.last_run_day() != today and not dsa.busy()):
        dsa.mark_run_day(today)
        codes = lookup.due_codes(c)
        if not codes:
            pet.log("股票：今天没有到期的自选（每周 / 每月的还没到日子），不分析")
        elif len(codes) == len(dsa.watchlist(c)):
            dsa.run_now(pet, "收盘后自动")
        else:
            pet.log("股票：今天到期 %d 只：%s" % (len(codes), ",".join(codes)))
            dsa.run_now(pet, "收盘后自动", extra=["--stocks", ",".join(codes)])


def on_open(pet, msg):
    if msg.get("source") != NAME:
        return False
    if msg.get("news"):
        views.open_news(pet, _parts(pet)["news"])
        return True
    if msg.get("calendar"):
        views.open_calendar(pet, _parts(pet)["calendar"])
        return True
    views.open_report(pet, msg.get("file"))
    return True


def _toggle_watch(pet):
    """菜单里点「盯盘」：开着就关掉（今天不再提醒），关着就打开。"""
    w = _parts(pet)["watch"]
    w.forced_off = not w.forced_off
    pet.log("股票：%s盯盘" % ("停止" if w.forced_off else "开始"))
    pet.say("好，%s盯盘～" % ("不" if w.forced_off else "我帮你"), 3, fun=True)
    if not w.forced_off:
        w.next = 0                                   # 盘中的话马上看一眼


def _screen_entries(pet, p):
    """「选股」子菜单：「关注」（今日关注：给自选打因子分，_factor.py）、「技术」（自定策略里能全市场跑的，
    strategies/*.py，SCOPE 含 market，MENU = False 的不列）、DSA 自带的。都只在 screen_universe 的范围里选。"""
    c = pet.ext_cfg(NAME)
    mods = [m for m in strategy.load(c, pet.log) if "market" in strategy.scopes(m)]
    daily = [{"label": "关注", "tip": "今日关注", "icon": "pick", "cb": lambda: p["market"].run_daily(c)}]
    mine = [{"label": strategy.label(m), "tip": strategy.tip(m), "icon": getattr(m, "ICON", "screen"),
             "cb": lambda m=m: p["market"].run(m, c.get("proxy") or "")}
            for m in mods if getattr(m, "MENU", True)]
    tech = [{"label": "技术", "tip": "技术选股", "icon": "tech", "sub": True, "cb": lambda: mine}] if mine else []
    return daily + tech + [{"label": label, "tip": name[:4], "icon": ICONS.get(s),
                    "cb": lambda s=s: dsa.run_screen(pet, s)}
                   for s, (label, name) in dsa.STRATEGIES.items()]


def menu_items(pet):
    if not pet.ext_cfg(NAME).get("enabled"):
        return []
    p = _parts(pet)
    tip = "分析中" if dsa.running() else "金融"       # 悬停说明最多 4 个字
    return [{"label": "股票", "icon": "stock", "tip": tip, "sub": True, "cb": lambda: [
        # 子菜单一页放 6 个（还要留「返回」「下一页」）：常看的放第一页，选股、盯盘开关放第二页
        {"label": "报告", "icon": "report", "tip": "分析报告", "cb": lambda: views.open_report(pet)},
        {"label": "自选", "icon": "search", "tip": "自选股", "cb": lambda: lookup.open_lookup(pet)},
        {"label": "财报", "icon": "financials", "tip": "财务报表", "cb": lambda: views.open_financials(pet)},
        {"label": "盘面", "icon": "board", "tip": "大盘板块", "cb": lambda: views.open_board(pet, p["watch"])},
        {"label": "资讯", "icon": "news", "tip": "财经快讯", "cb": lambda: views.open_news(pet, p["news"])},
        {"label": "日历", "icon": "calendar", "tip": "本周大事", "cb": lambda: views.open_calendar(pet, p["calendar"])},
        {"label": "选股", "icon": "screen", "sub": True,
         "tip": "选股中" if dsa.screening() or p["market"].running else "策略选股",
         "cb": lambda: _screen_entries(pet, p)},
        {"label": "盯盘", "icon": "watch", "tip": p["watch"].status()[:4], "cb": lambda: _toggle_watch(pet)},
    ]}]


CHAT_GUIDE = (
    "- 股票：用户买卖之前会来问你。下面只是自选的简表；要给建议（能不能买、什么价位、怎么设止损）先用「行情」工具"
    "查这只的详细数据（价位、空仓 / 持仓建议），说清依据和风险；数据里没有的别编，分析太旧（3 天以上）或没分析过"
    "就提醒他、问他要不要现在跑一次。都是参考，不是投资建议。\n"
    "  怎么看：DSA = 大模型按技术面、消息面写的个股分析；因子分 = 在 A500 里按 8 个量价因子排的 1~10 档，"
    "1 档是避雷（近期过热，回测之后两周平均跑输同类约 1%，十年每年都成立，买前要劝他等等），"
    "2~10 档之间差别不大，高分不代表会涨。")


def _chat_stock_line(code, view, fac, quote):
    """自选简表的一行（每轮聊天都带，越短越省 token；细节她用「行情」工具查）：
    瑞芯微(603893) 今天 -0.02%｜DSA 12-11 观望 | 评分 42 | 震荡：弱势空头跌破MA20…｜因子 1 档（避雷）"""
    name = (view or {}).get("name") or (quote or {}).get("name") or code
    parts = ["%s(%s)" % (name, code)]
    if quote and quote.get("pct") is not None:
        parts[0] += " 今天 %+.2f%%" % quote["pct"]
    parts.append("DSA %s %s：%s" % (view["day"][5:], view["verdict"], view["decision"][:30]) if view else "没有 DSA 分析")
    if fac:
        parts.append("因子 %d 档%s" % (fac["d"], "（避雷）" if fac["p"] < factor.AVOID else ""))
    elif code.lower().startswith("hk"):
        parts.append("因子分港股不适用")
    return "  - " + "｜".join(parts)


def chat_context(pet):
    """聊天时给她看自选股的分析数据：每只最近一次 DSA 分析（结论、一句话决策、空仓 / 持仓建议）、因子分、今天涨跌；
    最近 3 天聊天时让她分析过的非自选股也带上。她照这些回答「能不能买」。"""
    c = pet.ext_cfg(NAME)
    if not c.get("enabled"):
        return None
    views = dsa.stock_views()
    w = _s["watch"]
    mine = [code.lower() for code in dsa.watchlist(c)]
    recent = (datetime.now() - timedelta(days=3)).strftime("%Y-%m-%d")
    others = [k for k, v in views.items() if k not in mine and v["day"] >= recent]
    scores = factor.latest().get("scores") or {}
    lines = [CHAT_GUIDE, "  自选："]
    for code in mine + others:
        if others and code == others[0]:
            lines.append("  最近问过的（不在自选里）：")
        q = (w.stocks.get(market.quote_code(code) or "") if w else None) or {}
        a = market.a_share(code)
        lines.append(_chat_stock_line(code, views.get(code), scores.get(a[2:]) if a else None, q))
    return "\n".join(lines)


def _resolve(pet, text):
    """聊天里写的代码或名称 -> (DSA 写法的代码, 名称)，找不到返回 (None, None)。"""
    rows = lookup.search(pet.ext_cfg(NAME), text.strip(), 1)
    return (lookup.list_code(rows[0]), rows[0][2]) if rows else (None, None)


def _chat_analyze(pet, text):
    code, name = _resolve(pet, text)
    if not code:
        return "没找到「%s」这只股票" % text
    if dsa.running():
        return "DSA 正在分析别的，等它跑完再来～"
    ok = dsa.run_now(pet, "聊天", extra=["--stocks", code], said="好，分析%s去了，几分钟后出报告～" % name)
    return "开始分析 %s(%s)，几分钟后出报告（出来了会冒气泡）" % (name, code) if ok else "没跑起来，看日志"


def _proxy(pet):
    return pet.ext_cfg(NAME).get("proxy") or ""


def _chat_quote(pet, text):
    """后台线程：一只票的现价、因子分、最近的 DSA 结论。"""
    code, name = _resolve(pet, text)
    if not code:
        return "没找到「%s」这只股票" % text
    mine = code.lower() in {m.lower() for m in dsa.watchlist(pet.ext_cfg(NAME))}
    out = ["%s(%s)%s" % (name, code, "（自选）" if mine else "（不在自选里）")]
    try:
        q = market.fetch_stock_quotes(_proxy(pet), [code]).get(market.quote_code(code)) or {}
    except OSError as exc:
        q = {}
        out.append("行情拉不到：%s" % exc)
    if q.get("price") is not None:
        out.append("现价 %s，今天 %+.2f%%，成交额 %s%s" % (
            q["price"], q.get("pct") or 0, fmt_amount(q.get("amount"), SHORT),
            "，量比 %.2f" % q["ratio"] if q.get("ratio") else ""))
    a = market.a_share(code)
    if a and not a.startswith("bj"):
        f = factor.describe(a[2:])
        if not f:
            try:
                f = factor.describe(a[2:], factor.score_one(_proxy(pet), a[2:]))
            except OSError as exc:
                f = "因子分算不出来：%s" % exc
        out.append(f)
    else:
        out.append("因子分：" + (factor.HK_NOTE if code.lower().startswith("hk") else "北交所没有"))
    v = dsa.stock_views().get(code.lower())
    out.append("DSA %s：%s；%s；空仓：%s；持仓：%s" % (v["day"], v["verdict"], v["decision"], v["empty"], v["hold"])
               if v else "最近 10 天没有 DSA 分析（可以用「股票分析」跑一次）")
    return "\n".join(out)


def _chat_minutes(pet, text):
    """后台线程：最近一个交易日分时的摘要（开盘、高低点、均价线、每半小时的价）。"""
    code, name = _resolve(pet, text)
    qc = market.quote_code(code or "")
    if not qc:
        return "没找到「%s」，或者不是 A 股 / 港股" % text
    d = market.stock_minutes(_proxy(pet), qc)
    mins, pre = d["mins"], d.get("pre") or d["mins"][0][1]
    prices = [p for _, p, _ in mins]
    amt = sum(a for _, _, a in mins)
    vwap = sum(p * a for _, p, a in mins) / amt if amt else prices[-1]
    hi = max(mins, key=lambda m: m[1])
    lo = min(mins, key=lambda m: m[1])

    def pct(p):
        return (p / pre - 1) * 100
    marks = [m for m in mins if m[0][2:] in ("00", "30")]
    return ("%s(%s) %s 分时（%s）：昨收 %.2f，开盘 %.2f（%+.2f%%），最高 %.2f（%s，%+.2f%%），最低 %.2f（%s，%+.2f%%），"
            "最新 %.2f（%+.2f%%），分时均价 %.2f（最新比均价 %+.2f%%），成交额 %s\n半点价格：%s" % (
                name, code, d.get("day", ""), d.get("src", ""), pre, prices[0], pct(prices[0]), hi[1], hi[0], pct(hi[1]),
                lo[1], lo[0], pct(lo[1]), prices[-1], pct(prices[-1]), vwap, (prices[-1] / vwap - 1) * 100,
                fmt_amount(amt, SHORT), "、".join("%s %.2f" % (m[0], m[1]) for m in marks)))


PERIOD_WORDS = (("月", "month"), ("周", "week"), ("日", "day"), ("分时", "min"))


def _period_of(text, default):
    """「瑞芯微 周K」-> ("瑞芯微", "week")。"""
    for word, key in PERIOD_WORDS:
        for w in (word + "K", word + "k", word + "线", word):
            if text.strip().endswith(w):
                return text.strip()[:-len(w)].strip(), key
    return text.strip(), default


def _chat_kline(pet, text):
    """后台线程：日 / 周 / 月 K 的摘要（均线位置、近期涨跌、区间高低）。"""
    q, period = _period_of(text, "day")
    period = "day" if period == "min" else period
    code, name = _resolve(pet, q)
    qc = market.quote_code(code or "")
    if not qc:
        return "没找到「%s」，或者不是 A 股 / 港股" % q
    bars = market.kline(_proxy(pet), qc, period, 120)
    closes = [b[2] for b in bars]
    unit = {"day": "日", "week": "周", "month": "月"}[period]
    out = ["%s(%s) %sK，最新 %s 收 %.2f" % (name, code, unit, bars[-1][0], closes[-1])]
    mas = ["MA%d %.2f（%s）" % (n, sum(closes[-n:]) / n, "价在上" if closes[-1] >= sum(closes[-n:]) / n else "价在下")
           for n in (5, 10, 20, 60) if len(closes) >= n]
    out.append("均线：" + "，".join(mas))
    out.append("涨跌：" + "，".join("近 %d %s %+.1f%%" % (n, unit, (closes[-1] / closes[-n - 1] - 1) * 100)
                                    for n in (5, 20, 60) if len(closes) > n))
    for n in (20, 60):
        if len(bars) >= n:
            seg = bars[-n:]
            hi, lo = max(seg, key=lambda b: b[3]), min(seg, key=lambda b: b[4])
            out.append("近 %d %s最高 %.2f（%s）、最低 %.2f（%s）" % (n, unit, hi[3], hi[0], lo[4], lo[0]))
    vols = [b[5] for b in bars[-6:] if b[5]]
    if len(vols) == 6:
        live = bars[-1][0] == time.strftime("%Y%m%d") and (period != "day" or time.strftime("%H%M") < "1500")
        out.append("最新一根量是前 5 根平均的 %.1f 倍%s" % (vols[-1] / (sum(vols[:5]) / 5),
                                                    "（这一根还没走完，量偏小）" if live else ""))
    return "\n".join(out)


def _chat_open_minutes(pet, text):
    q, view = _period_of(text, "min")
    code, name = _resolve(pet, q)
    qc = market.quote_code(code or "")
    if not qc:
        return "没找到「%s」，或者不是 A 股 / 港股" % q
    views.open_minutes(pet, qc, name, view)
    return "打开了 %s 的行情窗口（%s）" % (name, dict(views.VIEWS)[view])


def _chat_market(pet):
    """后台线程：大盘。盘中盯盘缓存够新就用缓存，不然现拉（指数、外盘、领涨领跌板块、涨跌家数）。"""
    w, proxy = _s["watch"], _proxy(pet)
    fresh = w is not None and w.idx and time.time() - max(i.get("at") or 0 for i in w.idx) < 600
    if fresh:
        idx, world, up, low, stats, vol = w.idx, w.world, w.boards, w.low_boards, w.market, w.volume
    else:
        idx, _ = market.fetch_indexes(proxy)
        got = {}
        for key, get in (("world", lambda: market.fetch_global(proxy)[0]),
                         ("up", lambda: market.fetch_boards(proxy, 5, True)[0]),
                         ("low", lambda: market.fetch_boards(proxy, 5, False)[0]),
                         ("stats", lambda: market.fetch_market_stats(proxy))):
            try:
                got[key] = get()
            except OSError:
                pass
        world, up, low, stats, vol = got.get("world"), got.get("up"), got.get("low"), got.get("stats"), None
    day = time.strftime("%m-%d %H:%M", time.localtime(max(i.get("at") or 0 for i in idx))) if idx else ""
    out = ["指数（%s）：" % day + "，".join("%s %s %+.2f%%" % (i.get("name"), i.get("price"), i.get("pct") or 0)
                                      for i in idx)]
    amt = sum(i.get("amount") or 0 for i in idx if i.get("code") in ("000001", "399001"))
    if vol and vol.get("now"):
        out.append("两市成交额 %s%s%s" % (fmt_amount(vol["now"], BIG),
                                      "，预计全天 %s" % fmt_amount(vol["pred"], BIG) if vol.get("pred") else "",
                                      "，比昨天同时 %+.0f%%" % vol["vs"] if isinstance(vol.get("vs"), (int, float)) else ""))
    elif amt:
        out.append("两市成交额 %s" % fmt_amount(amt, BIG))
    if world:
        out.append("外盘：" + "，".join("%s %+.2f%%" % (i["name"], i.get("pct") or 0) for i in world))
    if stats:
        out.append("涨 %s 家、跌 %s 家，涨停 %s、跌停 %s" % (stats.get("up"), stats.get("down"), stats.get("limit_up"),
                                                   stats.get("limit_down")))
    if up:
        out.append("领涨板块：" + "，".join("%s %+.2f%%" % (b["name"], b.get("pct") or 0) for b in up[:5]))
    if low:
        out.append("领跌板块：" + "，".join("%s %+.2f%%" % (b["name"], b.get("pct") or 0) for b in low[:5]))
    return "\n".join(out)


def _chat_news(pet, text):
    """后台线程：最近快讯里含关键词的（关键词空 / 「最新」= 最近的）。资讯没在拉（盘后刚启动）就现拉 100 条。"""
    feed = _s["news"]
    items = list(feed.items) if feed is not None else []
    if not items:
        items, _ = news.fetch_news(_proxy(pet), 100)
    key = text.strip()
    if key and key not in ("最新", "全部", "-"):
        items = [it for it in items if key in it["title"] + it["text"]]
    if not items:
        return "最近的快讯里没有「%s」相关的（快讯只留最近一两百条）" % key
    return "\n".join("%s %s" % (it["time"][5:16], (it["title"] or it["text"])[:80]) for it in items[:8])


def _chat_toggle(pet, text, add):
    code, name = _resolve(pet, text)
    if not code:
        return "没找到「%s」这只股票" % text
    lookup.toggle(pet, code, add)
    return "%s %s(%s)" % ("加进自选：" if add else "移出自选：", name, code)


def _chat_pool(pet):
    """主线程：稳健池现在拿着什么、上次调仓换了哪些。"""
    st = factor.pool_state()
    if not st.get("holdings"):
        return "稳健池还没建（每个交易日 14:40 打分时建，或者菜单「选股 → 关注」手动跑一次）"
    nm = st.get("names") or {}
    left = factor.POOL_EVERY - int(st.get("runs", 0))
    return ("稳健池（Qlib TopkDropout，防守综合打分：低波动 + 低贝塔 + 8 因子）持有 %d 只，%s 调的仓，"
            "再过约 %d 个交易日调下一次（每次最多换 %d 只）\n本次买入：%s\n本次卖出：%s\n持仓：%s\n"
            "回测：2017~2021 年化 +5.0%%、2022~2026 +4.7%%，最大回撤约 -18%%~-25%%，夏普约 0.23；偏防守，大盘跌的年份也亏" % (
                len(st["holdings"]), st.get("day", ""), max(left, 0), factor.POOL_DROP,
                "、".join(nm.get(c, c) for c in st.get("added") or []) or "无",
                "、".join(nm.get(c, c) for c in st.get("dropped") or []) or "无",
                "、".join("%s(%s)" % (nm.get(c, c), c) for c in st["holdings"])))


def chat_help(pet):
    if not pet.ext_cfg(NAME).get("enabled"):
        return None
    return (
        "- 股票（右键「股票」）：报告 = DSA 写的个股分析（每个交易日 15:40 自动跑到期的自选，「自选」窗口里点「分析」手动跑）；"
        "自选 = 搜股票、加减自选、拖到 每日 / 每周 / 每月 分级；财报 = 业绩预告和财报亮点；"
        "盘面 = 指数、外盘、自选涨跌、量能、板块（涨幅 / 资金切换）、全市涨跌、严重异动、最近异动、本周大事，"
        "带下划线的名称点一下打开行情窗口（分时 / 日K / 周K / 月K，详细报价、因子分、DSA 结论）；资讯 = 7×24 快讯；日历 = 本周国内外重磅会议和数据；选股 = 因子打分和技术形态筛选；盯盘 = 开关盘中提醒。\n"
        "- 盯盘提醒：指数跨过整数关口、5 分钟急涨急跌、板块异动、自选急涨急跌和放量、国家队 ETF 放量、严重异常波动预警、"
        "做 T 提示（9:45~14:55，自选离分时均价线远了（阈值按最近 10 天振幅定）又开始掉头，还要同时满足：大盘没有同向走"
        "（偏离是个股自己的）、到了关键位（昨天高低点、20 日高低点、20 日线）或分时 MACD 背离、高抛在 5 日线上方 / 低吸在下方、"
        "当天不是单边行情；"
        "回测约 71% 成功、一只票一个多月一次；提示后回到均价提示接回，没回来 14:50 提示尾盘做回来）。\n"
        "- 稳健池：A500 里按「防守综合」（低波动 + 低贝塔 + 8 因子）打分，照 Qlib 的 TopkDropout 拿 50 只，"
        "每 20 个交易日调一次、最多换 5 只。回测 2017~2021 年化 +5.0%、2022~2026 +4.7%，回撤约 -18%~-25%，"
        "夏普约 0.23，比大盘股等权稳得多，但不是高夏普、大盘跌的年份也亏。不主动推送，问的时候用「稳健池」工具看。\n"
        "- 港股没有因子分：港股通 550 只十年回测里，这套避雷不成立，按港股规律重选也太弱，所以不打分。\n"
        "- 因子分：每个交易日 14:40 给自选在 A500 里按 8 个量价因子排 1~10 档；1 档 = 避雷（近期过热，"
        "回测之后两周平均跑输约 1%，十年每年都成立），其他档位差别不大。研究结论：经典技术形态（突破、金叉、放量）"
        "回测跑不赢平均，择时（均线、量能、RSRS 等）不稳定，所以不出全市场买入提示。\n"
        "- 都是参考，不是投资建议。")


def chat_actions(pet):
    if not pet.ext_cfg(NAME).get("enabled"):
        return []
    return [
        {"tag": "行情", "bg": True, "run": lambda t: _chat_quote(pet, t),
         "desc": "查一只股票（代码或名称）：现价涨跌、因子分、最近的 DSA 结论和建议。用户问某只能不能买时先查它"},
        {"tag": "分时", "bg": True, "run": lambda t: _chat_minutes(pet, t),
         "desc": "一只股票最近一个交易日的分时摘要（开盘、高低点和时间、分时均价、半点价格），看日内走势用"},
        {"tag": "K线", "bg": True, "run": lambda t: _chat_kline(pet, t),
         "desc": "一只股票的日 / 周 / 月 K 摘要：均线位置、近 5/20/60 根涨跌、区间高低点、量能（写「名称 周K」，默认日 K）"},
        {"tag": "看行情", "run": lambda t: _chat_open_minutes(pet, t),
         "desc": "给用户打开一只股票的行情窗口（写「名称 日K / 周K / 月K」直接切到那页，默认分时）"},
        {"tag": "大盘", "bg": True, "run": lambda t: _chat_market(pet),
         "desc": "现在的大盘：指数、外盘、成交额、涨跌家数、领涨领跌板块（参数随便写）"},
        {"tag": "资讯", "bg": True, "run": lambda t: _chat_news(pet, t),
         "desc": "最近快讯里搜关键词（写「最新」看最近的）"},
        {"tag": "加自选", "run": lambda t: _chat_toggle(pet, t, True), "desc": "把一只股票加进自选"},
        {"tag": "删自选", "run": lambda t: _chat_toggle(pet, t, False), "desc": "把一只股票移出自选（先问用户）"},
        {"tag": "稳健池", "run": lambda t: _chat_pool(pet),
         "desc": "看稳健池（50 只防守型股票，每月最多换 5 只）现在的持仓和最近一次调仓（参数随便写）"},
        {"tag": "股票分析", "run": lambda t: _chat_analyze(pet, t),
         "desc": "让 DSA 分析一只股票（一次一只）：要几分钟、花模型调用，先问用户；报告出来后自选数据里就有了"},
    ]
