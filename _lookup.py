# -*- coding: utf-8 -*-
"""「自选」窗口：查代码 / 名称、管自选（DSA .env 的 STOCK_LIST），自选分 每日 / 每周 / 每月 三档。

查代码用的是 DSA 自带的离线索引（Web 端搜索补全用的那份）：
    [ts代码, 代码, 名称, 全拼, 首字母, [别名], 市场, 类型, 是否在市, 权重]
    市场：CN（沪深）、BSE（北交所）、HK、US、JP、KR；类型：stock / index
分级存在 data/stock_tiers.json：{代码: weekly/monthly}，每日的不记。
收盘后自动分析只跑到期的：每日的每个交易日都跑；每周的离上次分析满 7 天；每月的满 28 天。
"""

import json
import os
from datetime import datetime

import tkinter as tk

from deskpet.card import link, panel_alive, single_panel
from deskpet.theme import BG, DETAIL_FG, FONT, MSG_FG, TITLE_FG
from deskpet.util import data_path, load_json, save_json

import _dsa as dsa
from _common import EDIT_BG, FAINT_FG, LINK_FG, LOOK_W, MONO, NAME, ROW_H

INDEX_PATH = os.path.join("apps", "dsa-web", "public", "stocks.index.json")
MARKET_NAME = {"CN": "A股", "BSE": "北交所", "HK": "港股", "US": "美股", "JP": "日股", "KR": "韩股"}
TIERS = ("daily", "weekly", "monthly")
TIER_NAME = {"daily": "每日", "weekly": "每周", "monthly": "每月"}
TIER_GAP = {"daily": 0, "weekly": 7, "monthly": 28}    # 离上次分析满这么多天才再分析
TIERS_PATH = "stock_tiers.json"
KEY = "stock-lookup"
LOOK_ROWS = 12                     # 查询结果最多显示几行（区域固定高，打字时窗口不变大小、不挪）
ZONE_ROWS = 6                      # 每个格子显示几只，多了滚轮翻
ZONE_BG, ZONE_HOT = "#262c3a", "#3a4766"
ZONE_TIP = {"daily": "每个交易日", "weekly": "满 7 天一次", "monthly": "满 28 天一次"}

_idx = {"rows": None, "dir": None, "names": {}}
_w = {}                            # 窗口开着时：top、entry、zones、lst、scroll、拖动状态…


# ---------------------------------------------------------------------- 查代码 / 名称
def _index(c):
    d = c.get("dsa_dir") or ""
    if _idx["rows"] is None or _idx["dir"] != d:
        try:
            with open(os.path.join(d, INDEX_PATH), encoding="utf-8") as fh:
                _idx["rows"] = [r for r in json.load(fh) if isinstance(r, list) and len(r) >= 8]
        except (OSError, ValueError):
            _idx["rows"] = []
        _idx["dir"] = d
        names = _idx["names"] = {}                     # 代码 -> 名称（自选里的写法和 ts 代码都认，先到先得）
        for r in _idx["rows"]:
            names.setdefault(list_code(r).lower(), r[2])
            names.setdefault(r[0].lower(), r[2])
    return _idx["rows"]


def list_code(row):
    """索引里的一条 -> DSA 的 STOCK_LIST 写法：A 股 600519、港股 hk00700、美股 AAPL、日韩带后缀。"""
    market, code = row[6], row[1]
    return "hk" + code if market == "HK" else code


def name_of(c, code):
    """自选里的代码 -> 名称（查不到返回空）。"""
    _index(c)
    return _idx["names"].get(code.lower(), "")


def search(c, q, limit=40):
    """按代码、名称、别名、全拼、拼音首字母找。越像的越靠前；同样像的，A 股 / 港股在前、权重高的在前。"""
    q = q.strip().lower()
    if not q:
        return []
    qq = q[2:] if q.startswith(("hk", "sh", "sz", "bj")) and q[2:].isdigit() else q
    hits = []
    for r in _index(c):
        code, name = r[1].lower(), r[2].lower()
        aliases = [a.lower() for a in r[5] or []]
        py, ini = (r[3] or "").lower(), (r[4] or "").lower()
        if qq == code or q == list_code(r).lower():
            score = 0
        elif q == name or q in aliases:
            score = 1
        elif code.startswith(qq):
            score = 2
        elif name.startswith(q) or any(a.startswith(q) for a in aliases):
            score = 3
        elif ini.startswith(q):
            score = 4
        elif py.startswith(q):
            score = 5
        elif q in name or any(q in a for a in aliases):
            score = 6
        elif len(q) >= 3 and q in py:
            score = 7
        else:
            continue
        local = 0 if r[6] in ("CN", "BSE", "HK") else 1
        hits.append((score, local, -(r[9] if len(r) > 9 and isinstance(r[9], (int, float)) else 0), r[1], r))
    hits.sort(key=lambda h: h[:4])
    return [h[4] for h in hits[:limit]]


# ---------------------------------------------------------------------- 分级
def tiers():
    d = load_json(data_path(TIERS_PATH), {}) or {}
    return {k.lower(): v for k, v in d.items() if v in TIERS}


def tier_of(code, memo=None):
    """某个自选股的分级；没设过就是每日。"""
    return (tiers() if memo is None else memo).get(code.lower(), "daily")


def set_tier(code, tier):
    d = tiers()
    if tier == "daily":
        d.pop(code.lower(), None)
    else:
        d[code.lower()] = tier
    save_json(data_path(TIERS_PATH), d)


def _days_since(day):
    try:
        return (datetime.now() - datetime.strptime(day, "%Y-%m-%d")).days
    except (TypeError, ValueError):
        return None                                    # 没分析过


def is_due(code, memo=None):
    gap = TIER_GAP[tier_of(code, memo)]
    days = _days_since(dsa.analyzed().get(code.lower()))
    return gap == 0 or days is None or days >= gap


def due_codes(c):
    """今天收盘后该分析哪些自选（按各自上次分析成功的日期算）。"""
    memo = tiers()
    return [code for code in dsa.watchlist(c) if is_due(code, memo)]


def toggle(pet, code, add):
    """加 / 移出自选。"""
    c = pet.ext_cfg(NAME)
    mine = dsa.watchlist(c)
    if add and code.lower() not in {m.lower() for m in mine}:
        mine.append(code)
    elif not add:
        mine = [m for m in mine if m.lower() != code.lower()]
    try:
        dsa.set_watchlist(c, mine)
    except OSError as exc:
        pet.say("改不了自选：%s" % exc, 5)
        return
    if not add:
        set_tier(code, "daily")                                    # 移出自选：分级也清掉
    pet.log("股票：%s自选 %s（%s，现在 %d 只）" % ("加入" if add else "移出", code,
                                                TIER_NAME[tier_of(code)], len(mine)))
    _render_lookup(pet)


# ---------------------------------------------------------------------- 窗口
def _alive():
    return panel_alive(KEY)


def open_lookup(pet):
    c = pet.ext_cfg(NAME)
    if not _index(c):
        pet.say("找不到 DSA 的股票索引（stock.dsa_dir 对吗？）", 5)
        return

    def build(top, body, head):
        run = link(head, "分析", lambda: _analyze_click(pet))     # 整个自选马上分析一遍（不看分级）
        # 每块都定死大小（pack_propagate(False)）：内容变多变少都不撑窗口，窗口就不会跳
        zones = tk.Frame(body, bg=BG)
        zones.pack(padx=10, pady=(0, 4))
        boxes = {}
        for i, t in enumerate(TIERS):
            z = tk.Frame(zones, bg=ZONE_BG, width=LOOK_W // 3 - 4, height=24 + ZONE_ROWS * ROW_H + 6)
            z.pack_propagate(False)
            z.grid(row=0, column=i, padx=(0 if i == 0 else 6, 0))
            boxes[t] = z
        tk.Label(body, text="把股票拖到别的格子换分析频率；下面搜到的也能直接拖进格子里加自选",
                 bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w", padx=10, pady=(0, 6))
        row = tk.Frame(body, bg=BG)
        row.pack(fill="x", padx=10)
        entry = tk.Entry(row, bg=EDIT_BG, fg=MSG_FG, insertbackground=MSG_FG, relief="flat", font=(FONT, 10),
                         width=30)
        entry.pack(side="left", fill="x", expand=True, ipady=4)
        tk.Label(body, text="代码 / 名称 / 拼音 / 首字母都行，比如 600519、茅台、gzmt、腾讯、AAPL",
                 bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(anchor="w", padx=10, pady=(2, 4))
        lst = tk.Frame(body, bg=BG, width=LOOK_W, height=(LOOK_ROWS + 1) * ROW_H)
        lst.grid_propagate(False)
        lst.pack(padx=10, pady=(0, 10))
        _w.clear()
        _w.update(top=top, entry=entry, zones=boxes, scroll={t: 0 for t in TIERS}, lst=lst, after=None, drag=None)

        def typed(e=None):                 # 停手 0.15 秒再搜，不每个键都重画
            if _w["after"]:
                top.after_cancel(_w["after"])
            _w["after"] = top.after(150, lambda: _render_results(pet))

        entry.bind("<KeyRelease>", typed)
        _render_lookup(pet)

        def tick():                        # 「分析」按钮跟着状态变：分析中就灰掉
            if not top.winfo_exists():
                return
            busy = dsa.running()
            run.configure(text="分析中" if busy else "分析", fg=DETAIL_FG if busy else LINK_FG,
                          cursor="" if busy else "hand2")
            top.after(1000, tick)

        tick()

    top = single_panel(pet, KEY, "自选股", build)
    if top is None:                        # 已经开着：提到前面了，光标放回搜索框
        _w["entry"].focus_force()
    else:
        top.after(50, _w["entry"].focus_force)


def _analyze_click(pet):
    if dsa.running():
        pet.say("还在分析呢，好了叫你～", 2, fun=True)
    elif not dsa.watchlist(pet.ext_cfg(NAME)):
        pet.say("还没有自选，先搜几只拖进格子里～", 3, fun=True)
    else:
        dsa.run_now(pet)


def _render_lookup(pet):
    _render_watch(pet)
    _render_results(pet)


def _render_watch(pet):
    """三个格子：每日 / 每周 / 每月，各放各的自选。"""
    if not _alive():
        return
    c = pet.ext_cfg(NAME)
    memo = tiers()
    groups = {t: [] for t in TIERS}
    for code in dsa.watchlist(c):
        groups[tier_of(code, memo)].append(code)
    for t in TIERS:
        z = _w["zones"][t]
        z.configure(bg=ZONE_BG)
        for x in z.winfo_children():
            x.destroy()
        codes = groups[t]
        due = sum(1 for code in codes if is_due(code, memo))
        head = tk.Frame(z, bg=ZONE_BG)
        head.pack(fill="x", padx=6, pady=(4, 2))
        tk.Label(head, text="%s · %d 只" % (TIER_NAME[t], len(codes)), bg=ZONE_BG, fg=TITLE_FG,
                 font=(FONT, 9, "bold")).pack(side="left")
        tk.Label(head, text=ZONE_TIP[t] if t == "daily" or not codes else "今天到期 %d" % due, bg=ZONE_BG,
                 fg=DETAIL_FG, font=(FONT, 8)).pack(side="right")
        top = max(min(_w["scroll"][t], len(codes) - ZONE_ROWS), 0)
        _w["scroll"][t] = top
        for code in codes[top:top + ZONE_ROWS]:
            _chip(pet, z, code, t, memo, name_of(c, code))
        more = len(codes) - top - ZONE_ROWS
        if top or more > 0:
            tk.Label(z, text="滚轮翻 · %s" % ("下面还有 %d 只" % more if more > 0 else "已到底"),
                     bg=ZONE_BG, fg=DETAIL_FG, font=(FONT, 7)).pack(side="bottom", anchor="e", padx=6)
        if not codes:
            tk.Label(z, text="拖到这里", bg=ZONE_BG, fg=FAINT_FG, font=(FONT, 9)).pack(expand=True)
        for x in [z] + list(z.winfo_children()):                 # 格子里哪都能滚
            x.bind("<MouseWheel>", lambda e, t=t: _zone_scroll(pet, t, -1 if e.delta > 0 else 1))


def _chip(pet, zone, code, tier, memo, name):
    f = tk.Frame(zone, bg=EDIT_BG)
    f.pack(fill="x", padx=6, pady=1)
    days = _days_since(dsa.analyzed().get(code.lower()))
    lab = tk.Label(f, text="%s %s" % ((name or "?")[:5], code), bg=EDIT_BG,
                   fg=MSG_FG if is_due(code, memo) or tier == "daily" else DETAIL_FG,
                   font=(FONT, 9), padx=4, anchor="w", cursor="fleur")
    lab.pack(side="left", fill="x", expand=True)
    x = tk.Label(f, text="×", bg=EDIT_BG, fg=DETAIL_FG, font=(FONT, 9), cursor="hand2", padx=4)
    x.pack(side="right")
    x.bind("<Button-1>", lambda e: toggle(pet, code, False))
    if days is not None:
        tk.Label(f, text="今天" if days == 0 else "%d天前" % days, bg=EDIT_BG, fg=DETAIL_FG,
                 font=(FONT, 7)).pack(side="right")
    for w in (lab, f):
        _draggable(pet, w, code, tier, (name or code)[:6])


def _zone_scroll(pet, tier, d):
    if _alive():
        _w["scroll"][tier] = max(_w["scroll"][tier] + d, 0)
        _render_watch(pet)


# ---------------------------------------------------------------------- 拖动
def _draggable(pet, widget, code, src, text):
    """按住拖：src 是从哪个格子拖出来的（None = 从搜索结果拖的，放下就是加自选）。"""
    widget.bind("<ButtonPress-1>", lambda e: _drag_start(e, code, src, text))
    widget.bind("<B1-Motion>", _drag_move)
    widget.bind("<ButtonRelease-1>", lambda e: _drag_end(pet, e))


def _drag_start(e, code, src, text):
    if _alive():
        _w["drag"] = {"code": code, "src": src, "text": text, "x": e.x_root, "y": e.y_root, "ghost": None}


def _zone_at(x, y):
    for t, z in (_w["zones"] if _alive() else {}).items():
        zx, zy = z.winfo_rootx(), z.winfo_rooty()
        if zx <= x < zx + z.winfo_width() and zy <= y < zy + z.winfo_height():
            return t
    return None


def _drag_move(e):
    d = _w.get("drag")
    if not d:
        return
    if d["ghost"] is None:
        if abs(e.x_root - d["x"]) + abs(e.y_root - d["y"]) < 6:      # 手抖不算拖
            return
        g = tk.Toplevel(_w["top"])
        g.overrideredirect(True)
        g.attributes("-topmost", True)
        g.attributes("-alpha", 0.85)
        tk.Label(g, text=d["text"], bg=ZONE_HOT, fg=MSG_FG, font=(FONT, 9), padx=8, pady=2).pack()
        d["ghost"] = g
    d["ghost"].geometry("+%d+%d" % (e.x_root + 10, e.y_root + 6))
    hot = _zone_at(e.x_root, e.y_root)
    for t, z in _w["zones"].items():
        _tint(z, ZONE_HOT if t == hot else ZONE_BG)


def _tint(widget, bg):
    """格子连同里面的标题、空白处一起换底色（股票卡片自己的底色不动）。"""
    if widget.cget("bg") in (ZONE_BG, ZONE_HOT) and widget.cget("bg") != bg:
        widget.configure(bg=bg)
    for x in widget.winfo_children():
        if x.cget("bg") in (ZONE_BG, ZONE_HOT):
            _tint(x, bg)


def _drag_end(pet, e):
    d = _w.get("drag")
    if not d:
        return
    _w["drag"] = None
    if d["ghost"] is None:                                         # 没拖动，就是点了一下
        return
    d["ghost"].destroy()
    to = _zone_at(e.x_root, e.y_root)
    if to is None or to == d["src"]:
        _render_watch(pet)                                         # 把高亮还原
        return
    code = d["code"]
    set_tier(code, to)
    if d["src"] is None:
        toggle(pet, code, True)                                    # 从搜索结果拖进来：加自选
    else:
        pet.log("股票：%s 改为「%s」分析" % (code, TIER_NAME[to]))
    _render_lookup(pet)


# ---------------------------------------------------------------------- 搜索结果
def _render_results(pet):
    if not _alive():
        return
    w = _w
    w["after"] = None
    c = pet.ext_cfg(NAME)
    have = {m.lower() for m in dsa.watchlist(c)}
    for x in w["lst"].winfo_children():
        x.destroy()
    q = w["entry"].get()
    if q != w.get("q"):                    # 换了搜索词：回到第一页
        w["q"], w["page"] = q, 0
    rows = search(c, q, limit=500) if q.strip() else []
    pages = max((len(rows) + LOOK_ROWS - 1) // LOOK_ROWS, 1)
    w["page"] = min(max(w.get("page", 0), 0), pages - 1)
    start = w["page"] * LOOK_ROWS
    if q.strip() and not rows:
        tk.Label(w["lst"], text="没找到", bg=BG, fg=DETAIL_FG, font=(FONT, 9)).grid(row=0, column=0, sticky="w")
    for i, r in enumerate(rows[start:start + LOOK_ROWS]):
        lc = list_code(r)
        kind = MARKET_NAME.get(r[6], r[6]) + ("指数" if r[7] == "index" else "")
        cells = [(lc, MSG_FG, MONO), (r[2][:16], MSG_FG, FONT), (kind, DETAIL_FG, FONT),
                 ("、".join((r[5] or [])[:2])[:10], DETAIL_FG, FONT)]
        can_add = lc.lower() not in have and r[7] != "index"
        for j, (t, fg, font) in enumerate(cells):
            lab = tk.Label(w["lst"], text=t, bg=BG, fg=fg, font=(font, 9), anchor="w",
                           cursor="fleur" if can_add and j < 2 else "")
            lab.grid(row=i, column=j, sticky="w", padx=(0, 10))
            if can_add and j < 2:
                _draggable(pet, lab, lc, None, r[2][:6])
        if lc.lower() in have:
            tk.Label(w["lst"], text="已自选", bg=BG, fg=DETAIL_FG, font=(FONT, 8)).grid(row=i, column=4, sticky="w")
        elif can_add:
            b = tk.Label(w["lst"], text="+ 每日", bg=BG, fg=LINK_FG, font=(FONT, 8), cursor="hand2")
            b.grid(row=i, column=4, sticky="w")
            b.bind("<Button-1>", lambda e, lc=lc: toggle(pet, lc, True))
    if pages > 1:                          # 翻页：固定在最后一行，窗口大小不变
        nav = tk.Frame(w["lst"], bg=BG)
        nav.grid(row=LOOK_ROWS, column=0, columnspan=5, sticky="w")

        def turn(d):
            w["page"] += d
            _render_results(pet)

        for text, d, ok in (("上一页", -1, w["page"] > 0), ("下一页", 1, w["page"] < pages - 1)):
            if text == "下一页":
                tk.Label(nav, text="第 %d/%d 页（共 %s 条）" % (w["page"] + 1, pages,
                                                           "500+" if len(rows) >= 500 else len(rows)),
                         bg=BG, fg=DETAIL_FG, font=(FONT, 8)).pack(side="left", padx=8)
            b = tk.Label(nav, text=text, bg=BG, fg=LINK_FG if ok else FAINT_FG, font=(FONT, 8),
                         cursor="hand2" if ok else "")
            b.pack(side="left")
            if ok:
                b.bind("<Button-1>", lambda e, d=d: turn(d))
