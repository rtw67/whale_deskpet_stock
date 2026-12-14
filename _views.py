# -*- coding: utf-8 -*-
"""股票扩展的几个窗口：报告、财报、盘面（指数 / 量能 / 国家队 ETF / 板块）、板块个股、资讯。
「自选」窗口在 _lookup.py。窗口都是同一个只开一个（card.single_panel），× 和 Esc 关。"""

import os
import time
import webbrowser
from datetime import datetime

import tkinter as tk

from deskpet.card import link, panel_alive, single_panel
from deskpet.theme import BG, DETAIL_FG, FONT, MSG_FG, TITLE_FG
from deskpet.util import data_path, load_json, save_json

import _calendar as calendar
import _dsa as dsa
import _factor as factor
import _fin as fin
import _lookup as lookup
import _market as market
from _common import (BIG, DOWN_FG, EDIT_BG, FAINT_FG, LINK_FG, LOOK_W, MINE_FG, MONO, NAME, ROW_H, SHORT, UP_FG,
                     fmt_amount, fmt_inflow, fmt_pct)

MEM_ROWS = 20                      # 板块个股窗口显示几只（涨幅前 20）
_w = {}                            # 各窗口里要重画的部件：{窗口 key: {...}}


def _every_second(top, fn):
    """窗口开着时每秒调一次 fn()（fn 自己判断数据变了没有）。"""
    def tick():
        if top.winfo_exists():
            fn()
            top.after(1000, tick)
    top.after(1000, tick)


def _text_box(body, cursor="xterm"):
    """深色底的只读大文本框 + 滚动条（报告、资讯用）。"""
    box = tk.Frame(body, bg=BG)
    box.pack(fill="both", expand=True, padx=10, pady=(4, 10))
    txt = tk.Text(box, width=64, height=26, bg=EDIT_BG, fg=MSG_FG, font=(FONT, 9), relief="flat",
                  bd=0, wrap="char", padx=8, pady=6, cursor=cursor)
    sb = tk.Scrollbar(box, command=txt.yview)
    txt.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    txt.pack(side="left", fill="both", expand=True)
    return txt


def _clear(frame):
    for x in frame.winfo_children():
        x.destroy()


# ---------------------------------------------------------------------- 看报告
REPORT = "stock-report"


def open_report(pet, name=None):
    """报告窗口：name 给了看这份，不给看最新的。新报告来了窗口跟着多出「下一份」。"""
    pet.clear_posts(NAME)
    files = dsa.report_files()
    if not files:
        pet.say("还没有股票报告～右键「股票」→「自选」，点「分析」跑一次", 4, fun=True)
        return

    def build(top, body, head):
        link(head, "文件夹", lambda: os.startfile(data_path(dsa.REPORT_DIR)))
        nav = tk.Frame(body, bg=BG)
        nav.pack(fill="x", padx=10)
        txt = _text_box(body)
        txt.tag_configure("h", foreground=TITLE_FG, font=(FONT, 11, "bold"), spacing1=6)
        txt.tag_configure("buy", foreground=UP_FG)
        txt.tag_configure("sell", foreground=DOWN_FG)
        txt.tag_configure("dim", foreground=DETAIL_FG)
        _w[REPORT] = {"txt": txt, "nav": nav, "files": None}
        _every_second(top, lambda: _w[REPORT]["files"] != dsa.report_files() and _render_report())

    single_panel(pet, REPORT, "股票报告", build)
    _w[REPORT]["name"] = name if name in files else files[0]
    _render_report()


def _render_report():
    if not panel_alive(REPORT):
        return
    w = _w[REPORT]
    files = w["files"] = dsa.report_files()
    name = w["name"] if w["name"] in files else (files[0] if files else None)
    _clear(w["nav"])
    if name:
        i = files.index(name)
        tk.Label(w["nav"], text=name[:-3].replace("_", " "), bg=BG, fg=DETAIL_FG, font=(FONT, 9)).pack(side="left")
        for label, j in (("下一份", i - 1), ("上一份", i + 1)):
            if 0 <= j < len(files):
                b = link(w["nav"], label, lambda j=j: _go(files[j]))
                b.pack_configure(side="right")
    txt = w["txt"]
    txt.configure(state="normal")
    txt.delete("1.0", "end")
    try:
        with open(dsa.report_path(name), encoding="utf-8") as fh:
            text = fh.read()
    except (OSError, TypeError):
        text = "（读不到报告）"
    for line in text.splitlines():
        line = line.replace("**", "")                 # Markdown 加粗，窗口里显示不了
        s = line.strip()
        tag = ()
        if s.startswith("#") or s.startswith("🎯"):
            tag, line = ("h",), s.lstrip("# ")
        elif "买入" in s and "卖出" not in s:
            tag = ("buy",)
        elif "卖出" in s and "买入" not in s:
            tag = ("sell",)
        elif s.startswith(">") or s.startswith("---"):
            tag = ("dim",)
        txt.insert("end", line + "\n", tag)
    txt.insert("end", "\n（报告由大模型生成，仅供参考，不构成投资建议）\n", ("dim",))
    txt.configure(state="disabled")
    txt.see("1.0")


def _go(name):
    if panel_alive(REPORT):
        _w[REPORT]["name"] = name
        _render_report()


# ---------------------------------------------------------------------- 财报
FIN = "stock-fin"


def open_financials(pet):
    """财报窗口：最近一次查到的预告 / 财报，亮点标出来，可以点「分析」。"""
    def build(top, body, head):
        link(head, "刷新", lambda: fin.check(pet, time.time(), force=True))
        box = tk.Frame(body, bg=BG, width=LOOK_W + 80)
        box.pack(padx=10, pady=(0, 10))
        _w[FIN] = {"box": box, "shown": None}
        _every_second(top, lambda: _w[FIN]["shown"] != fin.st["ver"] and _render_fin(pet))

    if single_panel(pet, FIN, "财报", build) is not None and not fin.st["items"]:
        fin.check(pet, time.time(), force=True)
    _render_fin(pet)


def _render_fin(pet):
    if not panel_alive(FIN):
        return
    st, box = fin.st, _w[FIN]["box"]
    _w[FIN]["shown"] = st["ver"]
    _clear(box)
    items = st["items"]
    good = sum(1 for it in items if it["level"] == "good")
    rng = st["range"]
    head = "%s · 共 %d 只，亮点 %d" % ("公告日期 %s ~ %s" % (rng[0][5:], rng[1][5:]) if rng else "还没查过",
                                     len(items), good)
    if st["todo"]:
        head += " · 排队分析：" + "、".join(x["name"] or x["code"] for x in st["todo"])
    tk.Label(box, text=head, bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
    if st["note"]:
        tk.Label(box, text="（%s）" % st["note"], bg=BG, fg=UP_FG, font=(FONT, 8)).pack(anchor="w")
    if not items:
        tk.Label(box, text="拉取中…" if st["busy"] else "这几天没有新的财报 / 预告"
                 if datetime.now().month in fin.months(pet.ext_cfg(NAME))
                 else "现在不是财报季，每天早上不自动查；要看可以点「刷新」", bg=BG,
                 fg=DETAIL_FG, font=(FONT, 9)).pack(anchor="w", pady=6)
        return
    for it in items[:14]:
        row = tk.Frame(box, bg=BG)
        row.pack(fill="x", pady=1)
        mark = {"good": "★", "bad": "!"}.get(it["level"], "·")
        color = UP_FG if it["level"] == "good" else DOWN_FG if it["level"] == "bad" else DETAIL_FG
        tk.Label(row, text=mark, bg=BG, fg=color, font=(FONT, 10), width=2).pack(side="left")
        tk.Label(row, text=(it["name"] or "")[:6], bg=BG, fg=MSG_FG, font=(FONT, 9), width=8,
                 anchor="w").pack(side="left")
        tk.Label(row, text=it["code"] or "", bg=BG, fg=DETAIL_FG, font=(MONO, 9), width=8,
                 anchor="w").pack(side="left")
        tk.Label(row, text=it["line"], bg=BG, fg=MSG_FG, font=(FONT, 8), anchor="w", justify="left",
                 wraplength=LOOK_W - 120).pack(side="left", fill="x", expand=True)
        if it["level"] == "good":
            b = tk.Label(row, text="分析", bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
            b.pack(side="right")
            b.bind("<Button-1>", lambda e, it=it: fin.analyze(pet, it, "好，分析一下 %s～"))
    if len(items) > 14:
        tk.Label(box, text="…还有 %d 只普通的没列出来" % (len(items) - 14), bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8)).pack(anchor="w")


# ---------------------------------------------------------------------- 盘面
BOARD = "stock-board"
COL_W, BOARD_GAP = 380, 16          # 每一栏的宽度、两栏中间的空隙
LAYOUT_FILE = "stock_board_layout.json"
DEFAULT_LAYOUT = {"left": ["index", "world", "mine", "volume", "boards"], "right": ["market", "extremes", "alerts", "calendar"]}


def open_board(pet, w):
    """盘面窗口：几个固定模块分左右两栏摆。点标题栏的「布局」能调：↑↓ 上下挪、⇄ 换栏、× 隐藏，
    隐藏的在最下面点一下加回来。布局存在 data/stock_board_layout.json。数据来自盯盘（w）的最近一次快照。"""
    def build(top, body, head):
        link(head, "刷新", lambda: w.refresh())
        _w[BOARD] = {"shown": None, "edit": False}
        _w[BOARD]["edit_link"] = link(head, "布局", lambda: _toggle_layout_edit(pet, w))
        box = tk.Frame(body, bg=BG)
        box.pack(padx=10, pady=(0, 10), anchor="w")
        _w[BOARD]["box"] = box
        # 开着的时候跟着盯盘的数据刷新（数据变了才重画）
        _every_second(top, lambda: _w[BOARD]["shown"] != (w.updated, w.busy, w.error) and _render_board(pet, w))

    w.board_seen = time.time()
    if single_panel(pet, BOARD, "盘面", build) is not None and (not w.idx or not w.market):
        w.refresh()                                  # 休市时也拉一次看收盘的样子；全市场统计只在盘面开着时拉
    _render_board(pet, w)


# ------------------------------------------------------------ 布局
def _layout():
    """{"left": [...], "right": [...], "hidden": [...]}。没存过用默认；以后新加的模块自动放进默认的那一栏。"""
    d = load_json(data_path(LAYOUT_FILE), {}) or {}
    out = {"left": [], "right": [], "hidden": []}
    for k in ("left", "right", "hidden"):
        for m in d.get(k) or []:
            if m in MODULES and not any(m in v for v in out.values()):
                out[k].append(m)
    if not d:
        return {"left": list(DEFAULT_LAYOUT["left"]), "right": list(DEFAULT_LAYOUT["right"]), "hidden": []}
    for col in ("left", "right"):
        for m in DEFAULT_LAYOUT[col]:
            if not any(m in v for v in out.values()):
                out[col].append(m)
    return out


def _save_layout(lay):
    d = load_json(data_path(LAYOUT_FILE), {}) or {}
    d.update(lay)                                  # 同一个文件里还存着板块的排序方式，别冲掉
    save_json(data_path(LAYOUT_FILE), d)


def _board_sort():
    """板块模块按什么排：pct（涨幅）/ inflow（资金）。"""
    return (load_json(data_path(LAYOUT_FILE), {}) or {}).get("boards_sort", "pct")


def _set_board_sort(pet, w, how):
    d = load_json(data_path(LAYOUT_FILE), {}) or {}
    d["boards_sort"] = how
    save_json(data_path(LAYOUT_FILE), d)
    _render_board(pet, w)


def _toggle_layout_edit(pet, w):
    st = _w[BOARD]
    st["edit"] = not st["edit"]
    st["edit_link"].configure(text="完成" if st["edit"] else "布局")
    _render_board(pet, w)


def _move(pet, w, key, how):
    """调布局：up / down 在本栏里挪，swap 换到另一栏的末尾，hide 隐藏，show 加回较短的那一栏。"""
    lay = _layout()
    col = next((c for c in ("left", "right") if key in lay[c]), None)
    if how == "show":
        lay["hidden"] = [m for m in lay["hidden"] if m != key]
        lay["left" if len(lay["left"]) <= len(lay["right"]) else "right"].append(key)
    elif col and how == "hide":
        lay[col].remove(key)
        lay["hidden"].append(key)
    elif col and how == "swap":
        lay[col].remove(key)
        lay["right" if col == "left" else "left"].append(key)
    elif col and how in ("up", "down"):
        i = lay[col].index(key)
        j = i - 1 if how == "up" else i + 1
        if 0 <= j < len(lay[col]):
            lay[col][i], lay[col][j] = lay[col][j], lay[col][i]
    _save_layout(lay)
    _render_board(pet, w)


def _reset_layout(pet, w):
    _save_layout({"left": list(DEFAULT_LAYOUT["left"]), "right": list(DEFAULT_LAYOUT["right"]), "hidden": []})
    _render_board(pet, w)


# ------------------------------------------------------------ 画
def _render_board(pet, w):
    if not panel_alive(BOARD):
        return
    w.board_seen = time.time()                       # 盘面开着：盯盘接着拉全市场涨跌统计
    st = _w[BOARD]
    st["shown"] = (w.updated, w.busy, w.error)
    box = st["box"]
    _clear(box)
    state = w.status()
    if w.updated:
        state += " · %s 更新 · 指数：%s · 板块：%s" % (w.updated, w.idx_source, w.source)
    if w.busy:
        state += " · 拉取中…"
    if w.error:
        state += " · 出错：%s" % w.error
    tk.Label(box, text=state, bg=BG, fg=DETAIL_FG, font=(FONT, 8), wraplength=COL_W * 2 + BOARD_GAP,
             justify="left").pack(anchor="w")
    lay = _layout()
    cols = tk.Frame(box, bg=BG)
    cols.pack(fill="x", pady=(2, 0))
    for i, col in enumerate(("left", "right")):
        frame = tk.Frame(cols, bg=BG, width=COL_W)
        frame.pack(side="left", anchor="n", padx=(BOARD_GAP if i else 0, 0))
        if not lay[col]:
            tk.Frame(frame, bg=BG, width=COL_W, height=1).pack()     # 空栏也占住宽度，换栏时窗口不跳
        for key in lay[col]:
            _render_module(pet, w, frame, key, col, lay[col], st["edit"])
    if st["edit"]:
        _render_layout_bar(pet, w, box, lay)


def _render_module(pet, w, parent, key, col, order, edit):
    title, render = MODULES[key]
    head = tk.Frame(parent, bg=BG)
    head.pack(fill="x", pady=(6, 0))
    lbl = tk.Label(head, text=title, bg=BG, fg=TITLE_FG, font=(FONT, 9, "bold"))
    lbl.pack(side="left")
    if edit:
        i = order.index(key)
        for text, how, ok in (("↑", "up", i > 0), ("↓", "down", i < len(order) - 1),
                              ("⇄", "swap", True), ("×", "hide", True)):
            b = tk.Label(head, text=text, bg=BG, fg=LINK_FG if ok else FAINT_FG, font=(FONT, 9),
                         cursor="hand2" if ok else "")
            b.pack(side="left", padx=(8 if text == "↑" else 4, 0))
            if ok:
                b.bind("<Button-1>", lambda e, how=how: _move(pet, w, key, how))
    body = tk.Frame(parent, bg=BG)
    body.pack(fill="x")
    render(pet, body, w, head, lbl)


def _render_layout_bar(pet, w, box, lay):
    """编辑布局时最下面一行：隐藏的模块（点了加回来）、恢复默认。"""
    bar = tk.Frame(box, bg=BG)
    bar.pack(fill="x", pady=(10, 0))
    tk.Label(bar, text="隐藏的模块：" if lay["hidden"] else "没有隐藏的模块", bg=BG, fg=DETAIL_FG,
             font=(FONT, 8)).pack(side="left")
    for key in lay["hidden"]:
        b = tk.Label(bar, text="+ " + MODULES[key][0], bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
        b.pack(side="left", padx=(6, 0))
        b.bind("<Button-1>", lambda e, key=key: _move(pet, w, key, "show"))
    r = tk.Label(bar, text="恢复默认", bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
    r.pack(side="right")
    r.bind("<Button-1>", lambda e: _reset_layout(pet, w))


# ------------------------------------------------------------ 各个模块：render(pet, body, w, head, 标题)
def _hover(widget, text):
    """鼠标停在 widget 上时在旁边显示 text（小黄条），移开消失。压缩掉的说明、全文放这里。"""
    tip = {}

    def show(e):
        t = tk.Toplevel(widget)
        t.overrideredirect(True)
        t.attributes("-topmost", True)
        tk.Label(t, text=text, bg="#2a3040", fg=MSG_FG, font=(FONT, 8), wraplength=360, justify="left",
                 padx=6, pady=4).pack()
        t.geometry("+%d+%d" % (e.x_root + 12, e.y_root + 14))
        tip["t"] = t

    def hide(e):
        t = tip.pop("t", None)
        if t is not None:
            t.destroy()
    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")


IDX_SHORT = {"上证指数": "上证", "深证成指": "深成", "创业板指": "创业板", "恒生指数": "恒指", "日经225": "日经",
             "韩国KOSPI": "KOSPI"}


def _quote_grid(pet, body, items):
    """一行两个的行情格子：[(名称, 现价, 涨跌幅, 灰着, 分时代码)]。指数、外盘用；有分时代码的名称带下划线，点开看分时。"""
    for k, (name, price, pct, faint, code) in enumerate(items):
        r, c = divmod(k, 2)
        color = FAINT_FG if faint else UP_FG if (pct or 0) >= 0 else DOWN_FG
        x = tk.Label(body, text=IDX_SHORT.get(name, name), bg=BG, fg=FAINT_FG if faint else MSG_FG,
                     font=(FONT, 9, "underline") if code else (FONT, 9), width=7, anchor="w")
        x.grid(row=r, column=c * 3, sticky="w", padx=(10 if c else 0, 0))
        if code:
            x.configure(cursor="hand2")
            x.bind("<Button-1>", lambda e, code=code, name=name: open_minutes(pet, code, name))
        tk.Label(body, text="%.2f" % price if isinstance(price, (int, float)) else "-", bg=BG, fg=color,
                 font=(FONT, 9), width=8, anchor="w").grid(row=r, column=c * 3 + 1, sticky="w")
        tk.Label(body, text=fmt_pct(pct), bg=BG, fg=color, font=(FONT, 9), width=7,
                 anchor="w").grid(row=r, column=c * 3 + 2, sticky="w")


def _m_index(pet, body, w, head, title):
    """指数：点位、涨跌幅，一行两个（涨跌家数不按指数看，有全市涨跌模块）。点名称看分时。"""
    if not w.idx:
        tk.Label(body, text="还没有数据：开盘后会自动盯，也可以点「刷新」", bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8), wraplength=COL_W, justify="left").pack(anchor="w")
        return
    _quote_grid(pet, body, [(i.get("name", ""), i.get("price"), i.get("pct"), False,
                             market.minutes_code(code=i.get("code") or "")) for i in w.idx])


def _m_world(pet, body, w, head, title):
    """外盘：恒生、恒生科技、日经、KOSPI、纳指期货，一行两个。不是今天的行情（休市 / 还没开）灰着显示。
    恒生、恒生科技点名称看分时（另外三个没有分时数据）。"""
    if not w.world:
        tk.Label(body, text="还没有数据，点「刷新」拉一次", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
        return
    today = time.strftime("%Y-%m-%d")
    _quote_grid(pet, body, [(i["name"], i.get("price"), i.get("pct"),
                             not i.get("at") or time.strftime("%Y-%m-%d", time.localtime(i["at"])) != today,
                             market.minutes_code(name=i["name"])) for i in w.world])


def _m_mine(pet, body, w, head, title):
    """自选股的涨跌：名称、现价、涨跌幅、分级（日 / 周 / 月）。单击一行看分时，按住上下拖换顺序，× 移出自选，
    「管理」打开自选窗口加股票、调分级。"""
    manage = tk.Label(head, text="管理", bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
    manage.pack(side="right")
    manage.bind("<Button-1>", lambda e: lookup.open_lookup(pet))
    c = pet.ext_cfg(NAME)
    codes = dsa.watchlist(c)
    if not codes:
        tk.Label(body, text="还没有自选，点「管理」加", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
        return
    tiers = lookup.tiers()
    last = factor.latest()                       # 今日关注的因子分（最近 4 天内打的才显示）
    fac = last.get("scores") or {} if time.time() - last.get("at", 0) < 4 * 86400 else {}
    rows = []
    for code in codes:
        q = w.stocks.get(market.quote_code(code) or "") or {}
        name = q.get("name") or lookup.name_of(c, code) or code
        pct, price = q.get("pct"), q.get("price")
        row = tk.Frame(body, bg=BG, cursor="sb_v_double_arrow")
        row.pack(fill="x")
        rows.append(row)
        color = UP_FG if (pct or 0) > 0 else DOWN_FG if (pct or 0) < 0 else MSG_FG
        tk.Label(row, text=name[:6], bg=BG, fg=MSG_FG, font=(FONT, 9, "underline"), width=8, anchor="w",
                 cursor="hand2").pack(side="left")
        tk.Label(row, text="%.2f" % price if isinstance(price, (int, float)) else "-", bg=BG, fg=color,
                 font=(FONT, 9), width=8, anchor="w").pack(side="left")
        tk.Label(row, text=fmt_pct(pct), bg=BG, fg=color, font=(FONT, 9), width=8, anchor="w").pack(side="left")
        tk.Label(row, text=lookup.TIER_NAME[tiers.get(code.lower(), "daily")][1:], bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8), width=2, anchor="w").pack(side="left")
        a = market.a_share(code)
        f = fac.get(a[2:]) if a else None
        hk = str(code).lower().startswith("hk")
        lab = tk.Label(row, text="%d" % f["d"] if f else "-" if hk else "", bg=BG,
                       fg=AVOID_FG if f and f["p"] < factor.AVOID else DETAIL_FG, font=(FONT, 8), width=2, anchor="e")
        lab.pack(side="left")
        if hk:
            _hover(lab, "因子分：" + factor.HK_NOTE)
        if f:
            _hover(lab, "因子分 %d/10%s" % (f["d"], "（避雷：%s）" % "、".join(f["bad"][:3]) if f["p"] < factor.AVOID
                                           else "（%s）" % "、".join(f["bad"][:2]) if f["bad"] else ""))
        x = tk.Label(row, text="×", bg=BG, fg=DETAIL_FG, font=(FONT, 9), cursor="hand2")
        x.pack(side="left", padx=(6, 0))
        x.bind("<Button-1>", lambda e, code=code: _remove_mine(pet, w, code))
    _drag_rows(pet, w, rows, codes)


DRAG_HOT = "#3a4766"
AVOID_FG = "#ffa94d"                 # 因子分掉进避雷区的自选（橙色，红绿留给涨跌）


def _drag_rows(pet, w, rows, codes):
    """自选那几行能拖着换顺序：按住一行上下拖，松手放到高亮的位置。新顺序写回自选列表（DSA 的 STOCK_LIST）。
    单击（没拖动）打开这只的分时。"""
    st = {}

    def paint(i, bg):
        rows[i].configure(bg=bg)
        for x in rows[i].winfo_children():
            if x.cget("text") != "×":
                x.configure(bg=bg)

    def target(y):
        for i, r in enumerate(rows):
            if y < r.winfo_rooty() + r.winfo_height() / 2:
                return i
        return len(rows) - 1

    def press(e, i):
        st.update(src=i, to=i, moved=False)

    def motion(e):
        if "src" not in st:
            return
        to = target(e.y_root)
        st["moved"] = True
        if to != st["to"]:
            paint(st["to"], BG)
            st["to"] = to
        paint(to, DRAG_HOT)

    def release(e):
        if "src" not in st:
            return
        src, to, moved = st.pop("src"), st.pop("to"), st.pop("moved")
        paint(to, BG)
        if not moved or src == to:
            if not moved:                                # 单击（没拖）：看分时
                c = market.quote_code(codes[src])
                if c:
                    q = w.stocks.get(c) or {}
                    open_minutes(pet, c, q.get("name") or lookup.name_of(pet.ext_cfg(NAME), codes[src]) or c)
            return
        new = list(codes)
        new.insert(to, new.pop(src))
        try:
            dsa.set_watchlist(pet.ext_cfg(NAME), new)
        except OSError as exc:
            pet.say("改不了自选顺序：%s" % exc, 5)
            return
        pet.log("股票：自选顺序改成 %s" % ",".join(new))
        _render_board(pet, w)

    for i, r in enumerate(rows):
        for x in [r] + [c for c in r.winfo_children() if c.cget("text") != "×"]:
            x.bind("<ButtonPress-1>", lambda e, i=i: press(e, i))
            x.bind("<B1-Motion>", motion)
            x.bind("<ButtonRelease-1>", release)


def _remove_mine(pet, w, code):
    lookup.toggle(pet, code, False)
    w.stocks.pop(market.quote_code(code) or "", None)
    _render_board(pet, w)


def _m_volume(pet, body, w, head, title):
    """量能：两市成交额（上证 + 深证）现在多少、推算全天多少、和昨天同一时刻比，一行。悬停看昨天全天。"""
    title.configure(text="量能（两市成交额）")
    v = w.volume
    if not v:
        tk.Label(body, text="还没有数据", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
        return
    bits = ["现在 %s" % fmt_amount(v["now"], BIG)]
    if v.get("pred"):
        bits.append("预计全天 %s" % fmt_amount(v["pred"], BIG))
    if isinstance(v.get("vs"), (int, float)):
        bits.append("较昨天同时 %+.0f%%" % v["vs"])
    d = v.get("vs") or 0
    lbl = tk.Label(body, text=" · ".join(bits), bg=BG, fg=UP_FG if d >= 10 else DOWN_FG if d <= -10 else MSG_FG,
                   font=(FONT, 9))
    lbl.pack(anchor="w")
    tip = []
    if v.get("yday"):
        tip.append("昨天全天 %s" % fmt_amount(v["yday"], BIG))
    if v.get("pred") and v.get("yday"):
        tip.append("预计%s %.0f%%" % ("放量" if v["pred"] >= v["yday"] else "缩量", abs(v["pred"] / v["yday"] - 1) * 100))
    if not v.get("pred"):
        tip.append("开盘 15 分钟后再推算全天")
    if tip:
        _hover(lbl, " · ".join(tip))


def _m_boards(pet, body, w, head, title):
    """板块：标题栏「涨幅 / 资金」切换。涨幅看领涨 / 领跌，资金看主力净流入 / 净流出最多的，左右并排各 5 个
    （成交额太小的细分行业不列）；点一个看这个板块的个股。排序方式记在布局文件里。"""
    sort = _board_sort()
    for text, how in (("资金", "inflow"), ("涨幅", "pct")):          # side="right"：显示出来是 涨幅 资金
        on = how == sort
        b = tk.Label(head, text=text, bg=BG, fg=TITLE_FG if on else LINK_FG,
                     font=(FONT, 8, "bold" if on else "normal"), cursor="" if on else "hand2")
        b.pack(side="right", padx=(6, 0))
        if not on:
            b.bind("<Button-1>", lambda e, how=how: _set_board_sort(pet, w, how))
    title.configure(text="板块资金" if sort == "inflow" else "板块涨幅")
    min_amt = float(w.cfg.get("watch_sector_min_amount", 5e9))
    if sort == "inflow":
        if not w.flow_in:
            tk.Label(body, text="资金流向暂时拉不到" if w.boards else "还没有数据",
                     bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
            return
        who = "主力" if w.flow_source == "东财" else ""             # 新浪的是全部成交的净流入
        groups = ((who + "净流入", [b for b in w.flow_in if (b.get("inflow") or 0) > 0]),
                  (who + "净流出", [b for b in w.flow_out if (b.get("inflow") or 0) < 0]))
    else:
        if not w.boards:
            tk.Label(body, text="还没有数据", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
            return
        groups = (("领涨", w.boards), ("领跌", w.low_boards or w.boards[-4:]))
    grid = tk.Frame(body, bg=BG)
    grid.pack(anchor="w")
    for c, (name, boards) in enumerate(groups):
        tk.Label(grid, text=name, bg=BG, fg=DETAIL_FG, font=(FONT, 8)).grid(
            row=0, column=c * 2, sticky="w", padx=(14 if c else 0, 0))
        for r, b in enumerate(_big_boards(market.dedupe_boards(boards), min_amt)[:5]):
            _board_cell(pet, grid, b, r + 1, c, UP_FG if c == 0 else DOWN_FG, sort == "inflow")


def _big_boards(boards, min_amt):
    """成交额太小的细分行业不列（数据源没给成交额时不过滤）。"""
    return [b for b in boards
            if not isinstance(b.get("amount"), (int, float)) or b["amount"] >= min_amt]


def _board_cell(pet, grid, b, r, c, color, flow=False):
    """板块格子：名称 + 涨跌幅（按资金排时是净流入多少亿）；点了看这个板块的个股，悬停看另一个数。"""
    pct, inflow = b.get("pct"), b.get("inflow")
    if flow:
        num = "%+.1f亿" % (inflow / 1e8) if isinstance(inflow, (int, float)) else "-"
        other = "涨跌 %s" % fmt_pct(pct)
    else:
        num = fmt_pct(pct)
        other = fmt_inflow(inflow, "主力") or "没有资金数据"
    name = tk.Label(grid, text=b.get("name", "")[:6], bg=BG, fg=MSG_FG, font=(FONT, 9, "underline"),
                    width=9, anchor="w", cursor="hand2")
    val = tk.Label(grid, text=num, bg=BG, fg=color, font=(FONT, 9), width=8, anchor="w", cursor="hand2")
    name.grid(row=r, column=c * 2, sticky="w", padx=(14 if c else 0, 0))
    val.grid(row=r, column=c * 2 + 1, sticky="w")
    for x in (name, val):
        x.bind("<Button-1>", lambda e: open_members(pet, b))
    _hover(name, "%s · %s" % (b.get("name", ""), other))


def _m_market(pet, body, w, head, title):
    """全市场涨跌：家数、涨跌区间柱状图（不含涨跌停的票）、涨停跌停数。"""
    m = w.market
    if not m:
        tk.Label(body, text="行情源暂时连不上，拉到数据后自动显示", bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8)).pack(anchor="w")
        return
    title.configure(text="全市涨跌（%s）" % time.strftime("%H:%M", time.localtime(m.get("at") or time.time())))
    _hover(title, "柱状图按涨跌幅分组，不含涨停 / 跌停")
    tk.Label(body, text="涨 %d · 跌 %d · 平 %d · 涨停 %d · 跌停 %d" % (
        m.get("up", 0), m.get("down", 0), m.get("flat", 0), m.get("limit_up", 0), m.get("limit_down", 0)),
        bg=BG, fg=MSG_FG, font=(FONT, 9)).pack(anchor="w")
    bars = m.get("buckets") or []
    if not bars:
        return
    c = tk.Canvas(body, width=COL_W - 10, height=76, bg=BG, highlightthickness=0)
    c.pack(anchor="w", pady=(2, 0))
    base, top, gap = 62, 44, 6
    bw = (COL_W - 14 - gap * (len(bars) - 1)) / len(bars)
    mx = max(b["count"] for b in bars) or 1
    for i, b in enumerate(bars):
        x = i * (bw + gap)
        h = top * b["count"] / mx
        color = DOWN_FG if b["kind"] == "down" else DETAIL_FG if b["kind"] == "flat" else UP_FG
        if h >= 1:
            c.create_rectangle(x, base - h, x + bw, base, fill=color, outline="")
        c.create_text(x + bw / 2, base - h - 6, text=str(b["count"]), fill=MSG_FG, font=(FONT, 7))
        c.create_text(x + bw / 2, base + 9, text=b["label"], fill=DETAIL_FG, font=(FONT, 7))


def _m_extremes(pet, body, w, head, title):
    """全市场严重异常波动（只看上涨）：接近 10 日 +100% / 30 日 +200% 的，和 10 日内已 2 次上涨异常波动的。
    口径说明放在标题的悬停提示里。"""
    _hover(title, "交易所口径：10 日偏离累计 +100%、30 日 +200%、10 日内多次上涨异常波动"
                  "（主板 4 次、创业板科创板 3 次；3 日偏离 +20%，创业板科创板 +30%）为严重异常波动；"
                  "偏离值按区间涨幅减基准指数（上证 A 指 / 深证 A 指 / 创业板综指 / 科创 50）区间涨幅算")
    rows = w.extremes
    if not rows:
        tk.Label(body, text="全市场没有接近严重异常波动标准的", bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8)).pack(anchor="w")
        return
    for e in rows[:5]:
        r = e["rules"][0]
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x")
        tk.Label(row, text=(e.get("name") or "")[:6], bg=BG, fg=MSG_FG, font=(FONT, 9), width=8,
                 anchor="w").pack(side="left")
        label = "已 %d 次异动" % int(r["dev"]) if r["rule"] == "triple" else r["label"] if r["rule"] == "times" \
            else "%s %+.1f%%" % (r["label"], r["dev"])
        tk.Label(row, text=label, bg=BG, fg=UP_FG, font=(FONT, 9, "bold"), width=12,
                 anchor="w").pack(side="left")
        if r["need"] > 0:
            text, fg = "差 %.1f%%" % r["need"], DETAIL_FG
        else:
            text, fg = "已触发", TITLE_FG
        tk.Label(row, text=text, bg=BG, fg=fg, font=(FONT, 8)).pack(side="left")
    if len(rows) > 5:
        tk.Label(body, text="…还有 %d 只" % (len(rows) - 5), bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")


def _m_alerts(pet, body, w, head, title):
    """最近的异动提醒（错过的气泡在这里回看）：一条一行，太长的截断，悬停看全文。"""
    if not w.alerts:
        tk.Label(body, text="今天还没有", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
        return
    for t, text in list(w.alerts)[:4]:
        one = text.split("\n")[0]
        lbl = tk.Label(body, text="%s  %s" % (t, one if len(one) <= 30 else one[:30] + "…"), bg=BG, fg=DETAIL_FG,
                       font=(FONT, 8), anchor="w")
        lbl.pack(anchor="w")
        if one != text or len(one) > 30:
            _hover(lbl, text)


REGION_FG = {"国内": MSG_FG, "美国": LINK_FG, "海外": DETAIL_FG, "全球": MINE_FG, "关注": MINE_FG}


def _calendar_rows(box, cal, width, most=None):
    """本周大事：一件一行，前面是哪天（同一天的只写一次），过去的灰掉，今天的高亮。cal 是 _calendar.Calendar。
    most：只列今天以后的前这么几件（盘面里地方小），其余提示去「日历」窗口看。"""
    events = cal.this_week() if cal else []
    more = 0
    today = time.strftime("%Y-%m-%d")
    if most:
        events = [e for e in events if e["end"] >= today]
        events, more = events[:most], max(len(events) - most, 0)
    if not events:
        tk.Label(box, text="还没有数据" if cal and not cal.updated else "这周没有挑出来的大事",
                 bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w")
        return
    grid = tk.Frame(box, bg=BG)
    grid.pack(anchor="w")
    day = None
    for r, e in enumerate(events):
        past = e["end"] < today
        if e["day"] != day:
            day = e["day"]
            tk.Label(grid, text=_short_day(day), bg=BG,
                     fg=TITLE_FG if day == today else FAINT_FG if past else DETAIL_FG,
                     font=(FONT, 8, "bold" if day == today else "normal"), width=6, anchor="w").grid(
                row=r, column=0, sticky="w")
        tk.Label(grid, text=calendar.line(e), bg=BG,
                 fg=FAINT_FG if past else REGION_FG.get(e["region"], MSG_FG), font=(FONT, 9),
                 wraplength=width - 60, justify="left", anchor="w").grid(row=r, column=1, sticky="w")
    if more:
        tk.Label(box, text="…还有 %d 件，菜单「股票 → 日历」看全部" % more, bg=BG, fg=DETAIL_FG,
                 font=(FONT, 8)).pack(anchor="w")


def _short_day(day):
    """今天 / 明天 / 周二 / 下周二 / 12-07（上周的）。"""
    name = calendar.day_name(day)
    return name.split("（")[0]


def _m_calendar(pet, body, w, head, title):
    """本周大事（周五以后连下周）：国内外重磅会议、经济数据。数据和提醒见 _calendar.py。"""
    _calendar_rows(body, getattr(w, "calendar", None), COL_W, most=6)


# 盘面的模块：名字 -> (标题, 画法)。加新模块 = 写一个 _m_xxx 再登记到这里
MODULES = {
    "index": ("指数", _m_index),
    "world": ("外盘", _m_world),
    "mine": ("自选", _m_mine),
    "volume": ("量能", _m_volume),
    "boards": ("板块", _m_boards),
    "market": ("全市涨跌", _m_market),
    "extremes": ("严重异动预警（上涨）", _m_extremes),
    "alerts": ("最近的异动", _m_alerts),
    "calendar": ("本周大事", _m_calendar),
}


# ---------------------------------------------------------------------- 板块个股
MEMBERS = "stock-members"


def open_members(pet, board):
    """点盘面里的板块：开一个窗口列这个板块的个股（后台拉，拉完回主线程画）。已经开着就换成这个板块。"""
    def build(top, body, head):
        link(head, "刷新", lambda: open_members(pet, _w[MEMBERS]["board"]))
        title = tk.Label(body, bg=BG, fg=TITLE_FG, font=(FONT, 10, "bold"), anchor="w")
        title.pack(fill="x", padx=10)
        box = tk.Frame(body, bg=BG, width=LOOK_W, height=(MEM_ROWS + 2) * ROW_H)   # 定死大小，换板块不跳
        box.grid_propagate(False)
        box.pack(padx=10, pady=(2, 10))
        _w[MEMBERS] = {"title": title, "box": box}

    single_panel(pet, MEMBERS, "板块个股", build)
    win = _w[MEMBERS]
    token = time.time()
    win.update(board=board, rows=None, src="", err="", token=token)
    _render_members(pet)
    proxy = pet.ext_cfg(NAME).get("proxy") or ""

    def done(res, exc):
        if not panel_alive(MEMBERS) or _w[MEMBERS].get("token") != token:   # 已经点了别的板块 / 关了，这份作废
            return
        rows, src = res if exc is None else (None, "")
        win.update(rows=rows, src=src, err=str(exc)[:120] if exc else "")
        _render_members(pet)

    pet.run_bg(lambda: market.fetch_members(proxy, board), done)


def _render_members(pet):
    if not panel_alive(MEMBERS):
        return
    win = _w[MEMBERS]
    b = win["board"]
    pct = b.get("pct")
    win["title"].configure(text="%s  %s%s" % (
        b.get("name", ""), fmt_pct(pct, none=""), "  · 数据：%s" % win["src"] if win["src"] else ""))
    box = win["box"]
    _clear(box)
    if win["err"] or not win["rows"]:
        msg = "出错了：%s" % win["err"] if win["err"] else "拉取中…" if win["rows"] is None else "这个板块没有个股数据"
        tk.Label(box, text=msg, bg=BG, fg=UP_FG if win["err"] else DETAIL_FG, font=(FONT, 9),
                 wraplength=LOOK_W - 20, justify="left").grid(row=0, column=0, columnspan=7, sticky="w")
        return
    for j, h in enumerate(("名称", "代码", "涨跌", "现价", "成交额", "换手", "")):
        tk.Label(box, text=h, bg=BG, fg=DETAIL_FG, font=(FONT, 8)).grid(row=0, column=j, sticky="w", padx=(0, 12))
    have = {m.lower() for m in dsa.watchlist(pet.ext_cfg(NAME))}
    for i, r in enumerate(win["rows"][:MEM_ROWS], 1):
        p = r.get("pct")
        color = UP_FG if (p or 0) > 0 else DOWN_FG if (p or 0) < 0 else MSG_FG
        cells = [((r.get("name") or "")[:6], MSG_FG, FONT), (r.get("code") or "", DETAIL_FG, MONO),
                 (fmt_pct(p), color, FONT),
                 ("%.2f" % r["price"] if isinstance(r.get("price"), (int, float)) else "-", MSG_FG, FONT),
                 (fmt_amount(r.get("amount"), SHORT), DETAIL_FG, FONT),
                 ("%.1f%%" % r["turnover"] if isinstance(r.get("turnover"), (int, float)) else "-", DETAIL_FG, FONT)]
        code = r.get("code") or ""
        for j, (t, fg, font) in enumerate(cells):
            x = tk.Label(box, text=t, bg=BG, fg=fg, font=(font, 9, "underline") if j == 0 else (font, 9), anchor="w")
            x.grid(row=i, column=j, sticky="w", padx=(0, 12))
            if j == 0 and market.quote_code(code):
                x.configure(cursor="hand2")
                x.bind("<Button-1>", lambda e, c=market.quote_code(code), n=r.get("name") or code:
                       open_minutes(pet, c, n))
        if code.lower() in have:
            tk.Label(box, text="已自选", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).grid(row=i, column=6, sticky="w")
        elif code:
            a = tk.Label(box, text="+ 自选", bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
            a.grid(row=i, column=6, sticky="w")
            a.bind("<Button-1>", lambda e, code=code: (lookup.toggle(pet, code, True), _render_members(pet)))


# ---------------------------------------------------------------------- 分时 / K 线
MINUTES = "stock-minutes"
CH_W, CH_PRICE, CH_VOL, CH_PAD = LOOK_W, 210, 56, 46      # 画布宽、价格区高、成交额区高、左右留给刻度的宽
PRICE_FG, AVG_FG = "#e6e6e6", MINE_FG                      # 价格线白、均价线黄（和行情软件一样）
VIEWS = (("min", "分时"), ("day", "日K"), ("week", "周K"), ("month", "月K"))
K_BARS = {"day": (180, 120), "week": (160, 100), "month": (120, 80)}   # 拉多少根（前面的给均线热身）、画多少根
MA_LINES = ((5, "#e6e6e6"), (10, MINE_FG), (20, "#c792ea"), (60, "#8ec5ff"))


def open_minutes(pet, code, name, view="min"):
    """一只股票的行情窗口（自选、板块个股、指数里点名称打开）：上面是现价和详细报价（今开、高低、换手、量比、
    市盈率、市净率、总市值）、因子分和最近的 DSA 结论；下面切「分时 / 日K / 周K / 月K」，切到哪个才拉哪个，拉过的留着。
    分时：价格线、均价线、昨收、每分钟成交额，盘中每分钟自己刷新；K 线：蜡烛、MA5/10/20/60、成交量。
    鼠标移上去看那一分钟 / 那一根。已经开着就换成这只。"""
    def build(top, body, head):
        link(head, "刷新", lambda: _load_view(pet, force=True))
        tabs = tk.Frame(body, bg=BG)
        tabs.pack(fill="x", padx=10, pady=(0, 2))
        tab_labels = {}
        for key, text in VIEWS:
            lab = tk.Label(tabs, text=text, bg=BG, font=(FONT, 9), cursor="hand2", padx=6)
            lab.pack(side="left")
            lab.bind("<Button-1>", lambda e, k=key: _switch_view(pet, k))
            tab_labels[key] = lab
        title = tk.Label(body, bg=BG, fg=TITLE_FG, font=(FONT, 10, "bold"), anchor="w")
        title.pack(fill="x", padx=10)
        detail = tk.Label(body, bg=BG, fg=MSG_FG, font=(FONT, 8), anchor="w", justify="left", wraplength=CH_W)
        detail.pack(fill="x", padx=10)
        extra = tk.Label(body, bg=BG, fg=DETAIL_FG, font=(FONT, 8), anchor="w", justify="left", wraplength=CH_W)
        extra.pack(fill="x", padx=10)
        info = tk.Label(body, bg=BG, fg=DETAIL_FG, font=(FONT, 8), anchor="w")
        info.pack(fill="x", padx=10)
        cv = tk.Canvas(body, width=CH_W, height=CH_PRICE + CH_VOL + 30, bg=BG, highlightthickness=0)
        cv.pack(padx=10, pady=(2, 10))
        cv.bind("<Motion>", lambda e: _chart_cross(e.x))
        cv.bind("<Leave>", lambda e: _chart_cross(None))
        _w[MINUTES] = {"title": title, "detail": detail, "extra": extra, "info": info, "cv": cv, "tabs": tab_labels}

        def tick():                                  # 分时：这只票的交易时间里每分钟拉一次（港股开到 16:00）
            win = _w.get(MINUTES) or {}
            if win.get("view") != "min":
                return
            sessions = market.SESSIONS_HK if win.get("code", "").startswith("hk") else market.SESSIONS_A
            hm = time.strftime("%H%M")
            trading = time.localtime().tm_wday < 5 and any(a <= hm <= b for a, b in sessions)
            if trading and time.time() - win.get("at", 0) >= 60 and not win.get("busy"):
                _load_view(pet, force=True)

        _every_second(top, tick)

    single_panel(pet, MINUTES, "行情", build)
    _w[MINUTES].update(code=code, name=name, view=view, cache={}, quote=None, err="", at=0, busy=False)
    _render_view()
    _load_quote(pet)
    _load_view(pet)


def _switch_view(pet, view):
    if not panel_alive(MINUTES) or _w[MINUTES]["view"] == view:
        return
    _w[MINUTES].update(view=view, err="")
    _render_view()
    _load_view(pet)                                  # 拉过的不再拉（刷新才重拉）


def _load_view(pet, force=False):
    """拉当前这一页（分时 / 日 K / 周 K / 月 K）的数据；缓存里有、又不是刷新就不拉。"""
    if not panel_alive(MINUTES):
        return
    win = _w[MINUTES]
    code, view, token = win["code"], win["view"], time.time()
    if view in win["cache"] and not force:
        return
    if force:
        _load_quote(pet)
    win.update(busy=True, token=token, at=time.time())
    proxy = pet.ext_cfg(NAME).get("proxy") or ""
    if view == "min":
        fetch = lambda: market.stock_minutes(proxy, code)               # noqa: E731
    else:
        fetch = lambda: market.kline(proxy, code, view, K_BARS[view][0])  # noqa: E731

    def done(res, exc):
        if not panel_alive(MINUTES) or _w[MINUTES].get("token") != token:      # 换了股票 / 页 / 关了：这份作废
            return
        win["busy"] = False
        if exc is None:
            win["cache"][view] = res
        win["err"] = str(exc)[:100] if exc else ""
        _render_view()

    _render_view()
    pet.run_bg(fetch, done)


def _load_quote(pet):
    """详细报价 + 因子分 + 最近的 DSA 结论（窗口上面那两行）。"""
    win = _w[MINUTES]
    code = win["code"]
    proxy = pet.ext_cfg(NAME).get("proxy") or ""

    def fetch():
        q = market.quote_detail(proxy, code)
        if market.is_index(code):                    # 指数没有因子分和 DSA 分析
            return q
        a = market.a_share(code) if not code.startswith("hk") else None
        if a and not a.startswith("bj") and a[2:] in (factor.latest().get("scores") or {}):
            q["factor"] = factor.describe(a[2:])
        q["dsa"] = dsa.stock_views().get((code[2:] if a else code).lower())
        return q

    def done(res, exc):
        if panel_alive(MINUTES) and _w[MINUTES]["code"] == code and exc is None:
            _w[MINUTES]["quote"] = res
            _render_view()
    pet.run_bg(fetch, done)


def _render_view():
    if not panel_alive(MINUTES):
        return
    win = _w[MINUTES]
    for key, lab in win["tabs"].items():
        on = key == win["view"]
        lab.configure(fg=TITLE_FG if on else LINK_FG, font=(FONT, 9, "bold") if on else (FONT, 9))
    q = win.get("quote") or {}
    if q.get("price") is not None:
        pct = q.get("pct") or 0
        win["title"].configure(text="%s  %s  %.2f  %s" % (win["name"], win["code"][2:], q["price"], fmt_pct(pct)),
                               fg=UP_FG if pct > 0 else DOWN_FG if pct < 0 else MSG_FG)
        bits = [("今开", q.get("open"), "%.2f"), ("最高", q.get("high"), "%.2f"), ("最低", q.get("low"), "%.2f"),
                ("昨收", q.get("pre"), "%.2f")]
        line = [" %s %s" % (k, f % v) for k, v, f in bits if v]
        line.append(" 成交额 %s" % fmt_amount(q.get("amount"), SHORT))
        if q.get("turnover") is not None:
            line.append(" 换手 %.2f%%" % q["turnover"])
        if q.get("ratio"):
            line.append(" 量比 %.2f" % q["ratio"])
        if q.get("pe"):
            line.append(" 市盈率 %.1f" % q["pe"])
        if q.get("pb"):
            line.append(" 市净率 %.2f" % q["pb"])
        if q.get("mcap"):
            line.append(" 总市值 %s" % fmt_amount(q["mcap"], BIG))
        win["detail"].configure(text=" ·".join(line).strip())
        v = q.get("dsa")
        extra = [q.get("factor") or ""]
        if v:
            extra.append("DSA %s：%s · %s" % (v["day"][5:], v["verdict"], v["decision"]))
        win["extra"].configure(text="\n".join(t for t in extra if t))
    else:
        win["title"].configure(text=win["name"], fg=TITLE_FG)
    if win["view"] == "min":
        _render_minutes()
    else:
        _render_kline()


def _chart_cross(mx):
    if panel_alive(MINUTES):
        (_minutes_cross if _w[MINUTES]["view"] == "min" else _kline_cross)(mx)


def _minute_x(hm, sessions):
    """HHMM -> 横轴上的位置（0~1），午休不占地方。"""
    total = sum(_span(a, b) for a, b in sessions)
    pos = 0
    for a, b in sessions:
        if hm <= b:
            return (pos + max(_span(a, hm), 0)) / total
        pos += _span(a, b)
    return 1.0


def _span(a, b):
    return (int(b[:2]) * 60 + int(b[2:])) - (int(a[:2]) * 60 + int(a[2:]))


def _render_minutes():
    win = _w[MINUTES]
    cv, d = win["cv"], win["cache"].get("min")
    cv.delete("all")
    win["points"] = []
    if not d or not d.get("mins"):
        win["info"].configure(text="出错了：%s" % win["err"] if win.get("err") else "拉取中…")
        return
    mins, pre = d["mins"], d.get("pre")
    sessions = market.SESSIONS_HK if win["code"].startswith("hk") else market.SESSIONS_A
    price = mins[-1][1]
    pre = pre or mins[0][1]
    pct = (price / pre - 1) * 100
    color = UP_FG if pct > 0 else DOWN_FG if pct < 0 else MSG_FG
    day = d.get("day") or ""
    today = time.strftime("%Y%m%d")
    if not (win.get("quote") or {}).get("price"):
        win["title"].configure(text="%s  %s  %.2f  %s" % (win["name"], win["code"][2:], price, fmt_pct(pct)), fg=color)
    amount = sum(a for _, _, a in mins)
    win["info"].configure(text="分时 · %s · 昨收 %.2f · 成交额 %s · %s%s" % (
        "今天" if day == today else "%s-%s 收盘" % (day[4:6], day[6:8]) if len(day) == 8 else "",
        pre, fmt_amount(amount, SHORT), d.get("src", ""), " · 出错：%s" % win["err"] if win.get("err") else ""))
    # 纵轴：以昨收为中线上下对称，至少 ±0.5%
    hi, lo = max(p for _, p, _ in mins), min(p for _, p, _ in mins)
    span = max(hi - pre, pre - lo, pre * 0.005) * 1.08
    top, bottom = 8, CH_PRICE
    left, right = CH_PAD, CH_W - CH_PAD
    y = lambda p: top + (pre + span - p) / (2 * span) * (bottom - top)
    x = lambda hm: left + _minute_x(hm, sessions) * (right - left)
    for p, anchor_txt in ((pre + span, "top"), (pre, "mid"), (pre - span, "bottom")):
        yy = y(p)
        fg = UP_FG if p > pre else DOWN_FG if p < pre else DETAIL_FG
        cv.create_text(left - 4, yy, text="%.2f" % p, fill=fg, font=(FONT, 7), anchor="e")
        cv.create_text(right + 4, yy, text="%+.2f%%" % ((p / pre - 1) * 100), fill=fg, font=(FONT, 7), anchor="w")
    cv.create_line(left, y(pre), right, y(pre), fill=DETAIL_FG, dash=(3, 3))
    cv.create_rectangle(left, top, right, bottom, outline=FAINT_FG)
    # 横轴刻度：开盘、午休、收盘
    marks = [sessions[0][0], sessions[0][1], sessions[1][1]]
    labels = ["%s:%s" % (sessions[0][0][:2], sessions[0][0][2:]),
              "%s:%s/%s:%s" % (sessions[0][1][:2], sessions[0][1][2:], sessions[1][0][:2], sessions[1][0][2:]),
              "%s:%s" % (sessions[1][1][:2], sessions[1][1][2:])]
    for hm, text, anchor in zip(marks, labels, ("w", "center", "e")):
        cv.create_text(x(hm), bottom + 10, text=text, fill=DETAIL_FG, font=(FONT, 7), anchor=anchor)
    mid = x(sessions[0][1])
    cv.create_line(mid, top, mid, bottom, fill=FAINT_FG, dash=(2, 4))
    # 价格线、均价线
    pts, avg_pts, w_sum, pw_sum = [], [], 0.0, 0.0
    for hm, p, a in mins:
        w_sum, pw_sum = w_sum + a, pw_sum + p * a
        avg = pw_sum / w_sum if w_sum else p
        pts += [x(hm), y(p)]
        avg_pts += [x(hm), y(avg)]
        win["points"].append((x(hm), hm, p, avg, a))
    if len(pts) >= 4:
        cv.create_line(*avg_pts, fill=AVG_FG, width=1)
        cv.create_line(*pts, fill=PRICE_FG, width=1)
    # 成交额柱子：比上一分钟涨了红、跌了绿
    vtop, vbottom = bottom + 22, bottom + 22 + CH_VOL
    mx = max(a for _, _, a in mins) or 1
    bw = max((right - left) / sum(_span(a, b) for a, b in sessions) - 0.3, 1)
    last = pre
    for hm, p, a in mins:
        xx = x(hm)
        h = (vbottom - vtop) * a / mx
        cv.create_rectangle(xx - bw / 2, vbottom - h, xx + bw / 2, vbottom, outline="",
                            fill=UP_FG if p >= last else DOWN_FG)
        last = p
    cv.create_text(left - 4, vtop, text=fmt_amount(mx, SHORT), fill=DETAIL_FG, font=(FONT, 7), anchor="ne")


def _minutes_cross(mx):
    """十字线：鼠标所在的那一分钟的时间、价格、涨跌、均价、成交额。"""
    if not panel_alive(MINUTES):
        return
    win = _w[MINUTES]
    cv = win["cv"]
    cv.delete("cross")
    pts = win.get("points") or []
    if mx is None or not pts:
        return
    px, hm, p, avg, a = min(pts, key=lambda t: abs(t[0] - mx))
    pre = (win["cache"].get("min") or {}).get("pre") or pts[0][2]
    cv.create_line(px, 8, px, CH_PRICE + 22 + CH_VOL, fill=DETAIL_FG, tags="cross")
    text = "%s:%s  %.2f  %s  均 %.2f  %s" % (hm[:2], hm[2:], p, fmt_pct((p / pre - 1) * 100), avg,
                                            fmt_amount(a, SHORT))
    on_left = px > CH_W / 2                          # 说明贴在图的另一边，不挡住鼠标那根、也不出界
    cv.create_text(CH_PAD + 4 if on_left else CH_W - CH_PAD - 4, 10, text=text, fill=MSG_FG, font=(FONT, 8),
                   anchor="nw" if on_left else "ne", justify="left" if on_left else "right", tags="cross")


def _ma(closes, n):
    """简单均线，前 n-1 根是 None。"""
    out, s = [], 0.0
    for i, c in enumerate(closes):
        s += c
        if i >= n:
            s -= closes[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def _render_kline():
    """K 线：蜡烛（红涨绿跌，按收盘比开盘）、MA5/10/20/60、成交量；横轴首中尾的日期。"""
    win = _w[MINUTES]
    cv, view = win["cv"], win["view"]
    bars = win["cache"].get(view)
    cv.delete("all")
    win["points"] = []
    name = dict(VIEWS)[view]
    if not bars:
        win["info"].configure(text="出错了：%s" % win["err"] if win.get("err") else "%s 拉取中…" % name)
        return
    closes = [b[2] for b in bars]
    mas = {n: _ma(closes, n) for n, _ in MA_LINES}
    show = K_BARS[view][1]
    start = max(len(bars) - show, 0)
    seg = bars[start:]
    hi, lo = max(b[3] for b in seg), min(b[4] for b in seg)
    first = bars[start - 1][2] if start else seg[0][1]
    chg = (seg[-1][2] / first - 1) * 100
    win["info"].configure(text="%s · %s~%s 共 %d 根 · 区间 %s · 最高 %.2f · 最低 %.2f%s" % (
        name, _kday(seg[0][0]), _kday(seg[-1][0]), len(seg), fmt_pct(chg), hi, lo,
        " · 出错：%s" % win["err"] if win.get("err") else ""))
    pad = (hi - lo) * 0.06 or hi * 0.01
    hi, lo = hi + pad, lo - pad
    top, bottom = 8, CH_PRICE
    left, right = CH_PAD, CH_W - CH_PAD
    step = (right - left) / show
    bw = max(step * 0.7, 1)
    y = lambda p: top + (hi - p) / (hi - lo) * (bottom - top)       # noqa: E731
    x = lambda i: left + (i + 0.5) * step                            # noqa: E731
    cv.create_rectangle(left, top, right, bottom, outline=FAINT_FG)
    for p, anchor in ((hi, "n"), ((hi + lo) / 2, None), (lo, "s")):
        cv.create_text(left - 4, y(p), text="%.2f" % p, fill=DETAIL_FG, font=(FONT, 7), anchor="e")
    vtop, vbottom = bottom + 22, bottom + 22 + CH_VOL
    vols = [b[5] or 0 for b in seg]
    vmax = max(vols) or 1
    for i, b in enumerate(seg):
        _, o, c, h, low, v = b
        color = UP_FG if c >= o else DOWN_FG
        xx = x(i)
        cv.create_line(xx, y(h), xx, y(low), fill=color)
        y1, y2 = sorted((y(o), y(c)))
        cv.create_rectangle(xx - bw / 2, y1, xx + bw / 2, max(y2, y1 + 1), outline=color, fill=color)
        hgt = (vbottom - vtop) * (v or 0) / vmax
        cv.create_rectangle(xx - bw / 2, vbottom - hgt, xx + bw / 2, vbottom, outline="", fill=color)
        prev = bars[start + i - 1][2] if start + i else o
        win["points"].append((xx, b, prev, {n: mas[n][start + i] for n, _ in MA_LINES}))
    for n, color in MA_LINES:
        pts = []
        for i in range(len(seg)):
            m = mas[n][start + i]
            if m is not None:
                pts += [x(i), y(min(max(m, lo), hi))]
        if len(pts) >= 4:
            cv.create_line(*pts, fill=color, width=1)
    legend = "  ".join("MA%d %.2f" % (n, mas[n][-1]) for n, _ in MA_LINES if mas[n][-1] is not None)
    cv.create_text(left + 4, top + 2, text=legend, fill=DETAIL_FG, font=(FONT, 7), anchor="nw", tags="legend")
    for i, anchor in ((0, "w"), (len(seg) // 2, "center"), (len(seg) - 1, "e")):
        cv.create_text(x(i), bottom + 10, text=_kday(seg[i][0]), fill=DETAIL_FG, font=(FONT, 7), anchor=anchor)


def _kday(key):
    return "%s-%s-%s" % (key[:4], key[4:6], key[6:8]) if len(key) >= 8 else key


def _kline_cross(mx):
    """十字线：鼠标所在那一根的日期、开高低收、涨跌幅、振幅、均线。"""
    win = _w[MINUTES]
    cv = win["cv"]
    cv.delete("cross")
    pts = win.get("points") or []
    if mx is None or not pts:
        cv.itemconfigure("legend", state="normal")
        return
    px, b, prev, mas = min(pts, key=lambda t: abs(t[0] - mx))
    key, o, c, h, low, _ = b
    cv.itemconfigure("legend", state="hidden")
    cv.create_line(px, 8, px, CH_PRICE + 22 + CH_VOL, fill=DETAIL_FG, tags="cross")
    text = "%s  开 %.2f 高 %.2f 低 %.2f 收 %.2f  %s  振幅 %.1f%%\n%s" % (
        _kday(key), o, h, low, c, fmt_pct((c / prev - 1) * 100) if prev else "", (h - low) / prev * 100 if prev else 0,
        "  ".join("MA%d %.2f" % (n, m) for n, m in mas.items() if m is not None))
    on_left = px > CH_W / 2
    cv.create_text(CH_PAD + 4 if on_left else CH_W - CH_PAD - 4, 10, text=text, fill=MSG_FG, font=(FONT, 8),
                   anchor="nw" if on_left else "ne", justify="left" if on_left else "right", tags="cross")


# ---------------------------------------------------------------------- 资讯
NEWS = "stock-news"


CAL = "stock-calendar"


def open_calendar(pet, cal):
    """本周大事窗口（点日历气泡、菜单「日历」打开）。"""
    def build(top, body, head):
        link(head, "刷新", lambda: cal.refresh())
        state = tk.Label(body, text="", bg=BG, fg=DETAIL_FG, font=(FONT, 8), anchor="w")
        state.pack(fill="x", padx=10)
        box = tk.Frame(body, bg=BG)
        box.pack(fill="x", padx=10, pady=(0, 10))
        win = _w[CAL] = {"box": box, "state": state, "shown": None}

        def tick():
            if win["shown"] != (cal.updated, cal.busy, cal.error):
                _render_calendar(cal)

        _every_second(top, tick)

    single_panel(pet, CAL, "本周大事", build)
    _render_calendar(cal)


def _render_calendar(cal):
    if not panel_alive(CAL):
        return
    win = _w[CAL]
    win["shown"] = (cal.updated, cal.busy, cal.error)
    win["state"].configure(text="东财财经日历 · %s 更新%s%s · 美国数据的时间是按惯例补的" % (
        cal.updated or "-", " · 拉取中…" if cal.busy else "", " · 出错：%s" % cal.error if cal.error else ""))
    _clear(win["box"])
    tk.Frame(win["box"], bg=BG, width=LOOK_W, height=1).pack()
    _calendar_rows(win["box"], cal, LOOK_W)


def open_news(pet, f):
    """资讯窗口：最近的 7×24 快讯（f 是 NewsFeed）。重要的标红，提到自选股的标 ★，点一条打开原文。"""
    def build(top, body, head):
        link(head, "刷新", lambda: f.refresh())
        link(head, "只看相关", lambda: (win.update(only=not win["only"]), _render_news(f)))
        state = tk.Label(body, text="", bg=BG, fg=DETAIL_FG, font=(FONT, 8), anchor="w")
        state.pack(fill="x", padx=10)
        txt = _text_box(body, cursor="arrow")
        txt.tag_configure("t", foreground=DETAIL_FG, font=(MONO, 8))
        txt.tag_configure("title", foreground=TITLE_FG, font=(FONT, 9, "bold"))
        txt.tag_configure("hot", foreground=UP_FG, font=(FONT, 9, "bold"))
        txt.tag_configure("mine", foreground=MINE_FG)
        txt.tag_configure("body", foreground=MSG_FG, spacing3=8)
        win = _w[NEWS] = {"txt": txt, "state": state, "only": False, "shown": None}
        f.window_open = True

        def tick():                                  # 开着的时候跟着新数据刷新
            if win["shown"] != (f.updated, f.busy, f.error, win["only"]):
                _render_news(f)

        _every_second(top, tick)

    def closed():
        f.window_open = False

    if single_panel(pet, NEWS, "资讯", build, on_close=closed) is not None and not f.items:
        f.refresh()
    _render_news(f)


def _render_news(f):
    if not panel_alive(NEWS):
        return
    win = _w[NEWS]
    win["shown"] = (f.updated, f.busy, f.error, win["only"])
    state = "%s 更新 · 来源：%s" % (f.updated, f.source) if f.updated else "还没拉过"
    if win["only"]:
        state += " · 只看重要 / 自选相关"
    if f.busy:
        state += " · 拉取中…"
    if f.error:
        state += " · 出错：%s" % f.error
    win["state"].configure(text=state)
    txt = win["txt"]
    y = txt.yview()[0]
    txt.configure(state="normal")
    txt.delete("1.0", "end")
    items = [it for it in f.items if not win["only"] or it["important"] or it.get("mine")]
    if not items:
        txt.insert("end", "拉取中…" if f.busy else "没有快讯" if f.updated else "点「刷新」拉一次", "t")
    for n, it in enumerate(items):
        link_tag = "u%d" % n
        txt.insert("end", (it["time"][5:16] or "") + "  ", "t")
        if it.get("mine"):
            txt.insert("end", "★ %s  " % "、".join(it["mine"]), ("mine", link_tag))
        txt.insert("end", (it["title"] or it["text"][:40]) + "\n", ("hot" if it["important"] else "title", link_tag))
        if it["text"] and it["text"] != it["title"]:
            txt.insert("end", it["text"][:200] + "\n", ("body", link_tag))
        else:
            txt.insert("end", "\n", "body")
        if it.get("url"):
            txt.tag_bind(link_tag, "<Button-1>", lambda e, u=it["url"]: webbrowser.open(u))
            txt.tag_bind(link_tag, "<Enter>", lambda e: txt.configure(cursor="hand2"))
            txt.tag_bind(link_tag, "<Leave>", lambda e: txt.configure(cursor="arrow"))
    txt.configure(state="disabled")
    txt.yview_moveto(y)
