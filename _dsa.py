# -*- coding: utf-8 -*-
"""接 DSA（daily_stock_analysis）：拉起分析 / 选股进程、收它推回来的报告、存报告。

    分析  python main.py [args] [--stocks 代码,...]，日志追加到 data/stock_run.log
    选股  python screen_runner.py <dsa_dir> <策略> <个数>，结果是 stdout 最后一行 JSON，日志在 data/stock_screen.log
    两个不同时跑（都要拉行情，一起跑更慢、更容易被限流）。
    报告  DSA 用「自定义 Webhook」POST 到 127.0.0.1:port（只听本机），存成 data/stock_reports/*.md

自选列表就是 DSA .env 里的 STOCK_LIST，这里读写（只改那一行）。
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from deskpet.util import data_path

from _common import NAME, save_state, state_part

HERE = os.path.dirname(os.path.abspath(__file__))
RUNNER = os.path.join(HERE, "screen_runner.py")
REPORT_DIR = "stock_reports"
# 选股：DSA 自带的全部策略（src/services/screening/strategies/*.yaml）。名字 -> (泡泡名, 策略中文名)
STRATEGIES = {"volume_breakout": ("突破", "放量突破"), "capital_heat": ("资金", "资金热度"),
              "momentum_quality": ("趋势", "趋势质量"), "shrink_pullback": ("回踩", "缩量回踩"),
              "oversold_reversal": ("超跌", "超跌反转"), "balanced_alpha": ("均衡", "均衡多因子"),
              "dual_low": ("双低", "双低选股"), "quality_value": ("价值", "稳健价值"),
              "low_volatility_quality": ("低波", "低波质量"), "blue_chip_income": ("蓝筹", "蓝筹收益质量")}

# run / screen：正在跑的进程 {"proc", "files", "started", ...}；analyzed：{代码: 上次分析成功的日期}
_s = {"run": None, "screen": None, "last_run_day": "", "analyzed": {}, "server": None, "port": None}


def load(d):
    """从存档（stock_state.json）恢复：今天自动跑过没有、各自选上次分析的日期。"""
    _s["last_run_day"] = d.get("last_run_day", "")
    _s["analyzed"] = d.get("analyzed") or {}


state_part("last_run_day", lambda: _s["last_run_day"])
state_part("analyzed", lambda: _s["analyzed"])


def analyzed():
    return _s["analyzed"]


def last_run_day():
    return _s["last_run_day"]


def mark_run_day(day):
    _s["last_run_day"] = day
    save_state()


# ---------------------------------------------------------------------- 自选（DSA .env 的 STOCK_LIST）
def _env_path(c):
    return os.path.join(c.get("dsa_dir") or "", ".env")


def watchlist(c):
    """DSA .env 里的 STOCK_LIST -> 代码列表。"""
    try:
        with open(_env_path(c), encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"\s*STOCK_LIST\s*=\s*(.*)$", line)
                if m:
                    return [x.strip() for x in m.group(1).split("#")[0].split(",") if x.strip()]
    except OSError:
        pass
    return []


def set_watchlist(c, codes):
    """只改 .env 里 STOCK_LIST 那一行，其他原样不动（换行符也按原文件的来）。没有这行就加在最后。"""
    path = _env_path(c)
    with open(path, encoding="utf-8", newline="") as fh:
        lines = fh.read().splitlines(True)
    eol = "\r\n" if lines and lines[0].endswith("\r\n") else "\n"
    new = "STOCK_LIST=%s%s" % (",".join(codes), eol)
    for i, line in enumerate(lines):
        if re.match(r"\s*STOCK_LIST\s*=", line):
            lines[i] = new
            break
    else:
        lines.append((eol if lines and not lines[-1].endswith(("\n", "\r")) else "") + new)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.writelines(lines)
    os.replace(tmp, path)


# ---------------------------------------------------------------------- 拉起进程
def _dsa_env(c):
    """拉起 DSA 时额外给的环境变量（DSA 读 .env 时，已有的环境变量优先，所以这里的会生效）：

    - model 写了的话：从本机的 ANTHROPIC_BASE_URL / ANTHROPIC_API_KEY / ANTHROPIC_CUSTOM_HEADERS
      现拼一个叫 deskpet 的 anthropic 渠道给 DSA 用 —— key 不落盘，跟着环境变量走
    - proxy 写了的话：行情、新闻走这个代理（DSA 自带的 USE_PROXY 只认 http 代理）；
      本机（推报告回桌宠）和模型代理不走它
    - 推报告的地址：CUSTOM_WEBHOOK_URLS 指到本扩展
    """
    out = {}
    port = int(c.get("port", 47831))
    out["CUSTOM_WEBHOOK_URLS"] = "http://127.0.0.1:%d/report" % port
    out["CUSTOM_WEBHOOK_BODY_TEMPLATE"] = '{"title": $title_json, "content": $content_json}'
    no_proxy = ["127.0.0.1", "localhost"]
    model = c.get("model")
    base = os.environ.get("ANTHROPIC_BASE_URL", "")
    if model and os.environ.get("ANTHROPIC_API_KEY"):
        out.update({"LLM_CHANNELS": "deskpet", "LLM_DESKPET_PROTOCOL": "anthropic",
                    "LLM_DESKPET_API_KEY": os.environ["ANTHROPIC_API_KEY"],
                    "LLM_DESKPET_MODELS": model, "LITELLM_MODEL": "anthropic/" + model})
        if base:
            out["LLM_DESKPET_BASE_URL"] = base.rstrip("/")
            host = re.sub(r"^\w+://", "", base).split("/")[0].split(":")[0]
            no_proxy.append(host)
        headers = {}
        for line in (os.environ.get("ANTHROPIC_CUSTOM_HEADERS") or "").splitlines():
            k, _, v = line.partition(":")
            if k.strip() and v.strip():
                headers[k.strip()] = v.strip()
        if headers:
            out["LLM_DESKPET_EXTRA_HEADERS"] = json.dumps(headers)
    proxy = c.get("proxy")
    if proxy:
        for k in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy", "ALL_PROXY"):
            out[k] = proxy
        out["NO_PROXY"] = out["no_proxy"] = ",".join(no_proxy)
        out["USE_PROXY"] = "false"
        out["DSA_PROXY_DOMESTIC"] = "true"         # 本地补丁的开关：国内行情源也走代理（需要 DSA 打了对应补丁，没打的话这个变量没作用）
    return out


def _launch(c, args, log, header, cwd=None, out=None, env=None):
    """后台拉起一个进程（不弹黑框）：日志追加到 data/<log>，先写一行「===== 时间 header」。
    out 给了就把 stdout 写进 data/<out>（stderr 进日志），不给 stdout、stderr 都进日志。
    返回 {"proc", "files", "started"}；起不来抛 OSError（打开的文件都关掉）。"""
    full = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
    full.update(_dsa_env(c))
    full.update(env or {})
    files = [open(data_path(log), "a", encoding="utf-8")]
    files[0].write("\n===== %s %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), header))
    files[0].flush()
    try:
        if out:
            files.append(open(data_path(out), "w", encoding="utf-8"))
        proc = subprocess.Popen(args, cwd=cwd, stdout=files[-1], stderr=files[0] if out else subprocess.STDOUT,
                                env=full, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except OSError:
        for fh in files:
            fh.close()
        raise
    return {"proc": proc, "files": files, "started": time.time()}


def _finished(job, now, timeout):
    """进程跑完了返回退出码（顺手关掉文件）；还在跑返回 None。超过 timeout 秒 kill 掉，返回 "killed"
    （只返回一次；kill 之后下一轮就是跑完了）。"""
    code = job["proc"].poll()
    if code is None:
        if now - job["started"] > timeout and not job.get("killed"):
            job["proc"].kill()
            job["killed"] = True
            return "killed"
        return None
    for fh in job["files"]:
        try:
            fh.close()
        except OSError:
            pass
    return code


def _alive(key):
    job = _s[key]
    return job is not None and job["proc"].poll() is None


def running():
    """每日分析正在跑。"""
    return _alive("run")


def screening():
    """选股正在跑。"""
    return _alive("screen")


def busy():
    return running() or screening()


def _python(c):
    """跑 DSA 用的 python：没配就用和桌宠同一个（pythonw 没有控制台输出，换成 python）。"""
    return c.get("python") or sys.executable.replace("pythonw.exe", "python.exe")


def check(pet, now):
    """poll 里调：分析 / 选股跑完了没有、跑太久了没有。"""
    timeout = float(pet.ext_cfg(NAME).get("timeout", 2700))
    if _s["run"] is not None:
        _check_run(pet, now, timeout)
    if _s["screen"] is not None:
        _check_screen(pet, now, timeout)


# ---------------------------------------------------------------------- 每日分析
def run_now(pet, why="手动", extra=(), said=None):
    """拉起一次 DSA。extra 里带 --stocks 就只分析那几只，不带就是整个自选。"""
    c = pet.ext_cfg(NAME)
    if running():
        pet.say("还在分析呢，别急～", 3, fun=True)
        return False
    d = c.get("dsa_dir") or ""
    if not os.path.isfile(os.path.join(d, "main.py")):
        pet.say("找不到 DSA（config 里 stock.dsa_dir 不对）", 5)
        pet.log("股票：dsa_dir 不对：%r" % d)
        return False
    extra = [str(a) for a in extra]
    args = [_python(c), "main.py"] + [str(a) for a in (c.get("args") or [])] + extra
    try:
        job = _launch(c, args, "stock_run.log", "%s: %s" % (why, " ".join(args)), cwd=d)
    except OSError as exc:
        pet.say("DSA 没跑起来：%s" % exc, 6)
        pet.log("股票：启动失败 %s" % exc)
        return False
    i = extra.index("--stocks") if "--stocks" in extra else -1
    job["codes"] = extra[i + 1].split(",") if 0 <= i < len(extra) - 1 else watchlist(c)
    _s["run"] = job
    pet.log("股票：%s拉起 DSA 分析（pid %d）" % (why, job["proc"].pid))
    if said:
        pet.say(said, 3, fun=True)
    elif why == "手动":
        pet.say("好，开始分析！要几分钟，好了叫你～", 3, fun=True)
    return True


def _check_run(pet, now, timeout):
    job = _s["run"]
    code = _finished(job, now, timeout)
    if code == "killed":
        pet.log("股票：DSA 跑太久，停掉了")
        pet.say("股票分析跑太久了，先停掉了…（日志在 data/stock_run.log）", 6)
    if code is None or code == "killed":
        return
    _s["run"] = None
    pet.log("股票：DSA 跑完了，退出码 %s，用了 %.1f 分钟" % (code, (now - job["started"]) / 60))
    if code != 0:
        pet.say("股票分析出错了（退出码 %s），日志在 data/stock_run.log" % code, 8)
        return
    today = time.strftime("%Y-%m-%d")                 # 跑成功了才算分析过（分级到期按这个算）
    for x in job["codes"]:
        _s["analyzed"][x.lower()] = today
    save_state()


# ---------------------------------------------------------------------- 选股
def run_screen(pet, strategy):
    """后台跑一次 DSA 选股。和每日分析不同时跑（都要拉行情，一起跑更慢、更容易被限流）。"""
    c = pet.ext_cfg(NAME)
    if busy():
        pet.say("正在忙别的分析，等它跑完～", 3, fun=True)
        return
    label = STRATEGIES[strategy][1]
    env = {
        # 只给初筛后排前面的这么多只拉日 K（DSA 默认 100 只，经代理一只要 10 秒左右）
        "DAILY_ENRICH_MAX_CANDIDATES": str(int(c.get("screen_candidates", 30))),
        # 大模型复核要给每只写逻辑、催化、风险，DSA 默认 2048 个 token 不够，写一半被截断就解析不出来
        "LLM_MAX_TOKENS": str(int(c.get("screen_max_tokens", 8000))),
    }
    scope = c.get("screen_universe", "all")
    path = _universe_file(c, scope)
    if path:                                       # 只在指数成分股里选（screen_runner 包一层 DSA 的过滤）
        env["DSA_SCREEN_UNIVERSE"] = path
        label = "%s · %s" % (label, scope)
    args = [_python(c), RUNNER, c.get("dsa_dir") or "", strategy, str(int(c.get("screen_top", 8)))]
    if not c.get("screen_llm", True):
        args.append("--no-llm")
    try:
        job = _launch(c, args, "stock_screen.log", "选股 %s" % strategy, out="stock_screen_out.txt", env=env)
    except OSError as exc:
        pet.say("选股没跑起来：%s" % exc, 5)
        return
    job["strategy"] = strategy
    _s["screen"] = job
    pet.log("股票：开始选股「%s」（pid %d）" % (label, job["proc"].pid))
    pet.say("好，找找「%s」的股票，要几分钟～" % label, 3, fun=True)


def _universe_file(c, scope):
    """选股范围的成分股名单文件路径（market.universe 存的那个）；全市场 / 拉不到 -> None。"""
    import _market as market
    if not scope or str(scope).lower() == "all":
        return None
    if market.universe(c.get("proxy") or "", scope) is None:
        return None
    index = market.UNIVERSES.get(scope, scope)
    path = data_path("stock_universe_%s.json" % index)
    return path if os.path.exists(path) else None


def _check_screen(pet, now, timeout):
    job = _s["screen"]
    code = _finished(job, now, timeout)
    if code is None or code == "killed":
        return
    _s["screen"] = None
    label = STRATEGIES[job["strategy"]][1]
    try:
        with open(data_path("stock_screen_out.txt"), encoding="utf-8") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()]
        result = json.loads(lines[-1])
    except (OSError, ValueError, IndexError):
        pet.log("股票：选股「%s」没出结果（退出码 %s），日志在 data/stock_screen.log" % (label, code))
        pet.say("选股出错了…日志在 data/stock_screen.log", 6)
        return
    picks = result.get("candidates") or []
    store_report(pet, {"title": "选股 · %s" % label, "content": screen_report(result, label)},
                 bubble="选出 %d 只「%s」的股票～\n点我看" % (len(picks), label) if picks
                 else "今天没找到「%s」的股票\n点我看原因" % label)


def screen_report(r, label):
    """选股结果 -> Markdown。字段不全也不报错（不同策略、有没有大模型复核，带的东西不一样）。"""
    picks = r.get("candidates") or []
    out = ["# 🔎 %s 选股 · %s" % (datetime.now().strftime("%Y-%m-%d %H:%M"), label), ""]
    out.append("> 全市场 %s 只 → 初筛剩 %s 只 → 入选 %d 只（%s）" % (
        r.get("snapshot_count", "?"), r.get("after_filter_count", "?"), len(picks),
        "大模型复核排序" if r.get("llm_ranked") else "按因子打分排序"))
    for k, name in (("llm_market_view", "市场判断"), ("llm_selection_logic", "选股逻辑"),
                    ("llm_portfolio_risk", "组合风险")):
        if r.get(k):
            out += ["", "**%s**：%s" % (name, r[k])]
    for note in r.get("notes") or []:
        out += ["", note]
    out.append("")
    for i, c in enumerate(picks, 1):
        code = c.get("code") or c.get("stock_code") or c.get("symbol") or ""
        name = c.get("name") or c.get("stock_name") or ""
        score = c.get("final_score", c.get("score", c.get("total_score")))
        head = "## %d. %s %s" % (i, name, code)
        if isinstance(score, (int, float)):
            head += "  · 评分 %.0f" % score
        out.append(head)
        facts = []
        for k, fmt in (("price", "现价 %s"), ("change_pct", "涨跌 %s%%"), ("volume_ratio", "量比 %s"),
                       ("turnover_rate", "换手 %s%%"), ("industry", "%s")):
            v = c.get(k)
            if v not in (None, ""):
                facts.append(fmt % (round(v, 2) if isinstance(v, float) else v))
        if facts:
            out.append(" · ".join(facts))
        for k in ("reason", "llm_thesis", "why_selected"):
            if isinstance(c.get(k), str) and c[k].strip() and not c[k].startswith("本地后置评分"):
                out.append("- 理由：" + c[k].strip())
                break
        risk = c.get("risk_summary") or "；".join(x for x in c.get("llm_risks") or [] if isinstance(x, str))
        if risk:
            out.append("- 风险：" + risk.strip())
        if c.get("llm_catalysts"):
            out.append("- 催化：" + "；".join(str(x) for x in c["llm_catalysts"][:3]))
        out.append("")
    if not picks:
        out.append("这次没有股票通过全部条件。各层筛掉的情况：")
    notes = [w for w in r.get("warnings") or [] if "rejection" in w or "No candidates" in w or "hard-filter" in w]
    for w in notes:
        out.append("- " + w)
    if not picks and datetime.now().strftime("%H:%M") < "15:00" and datetime.now().weekday() < 5:
        out.append("\n（现在还在盘中，当天量价没走完，突破类条件很难满足，收盘后再选更准。）")
    return "\n".join(out)


# ---------------------------------------------------------------------- 收报告（DSA 的自定义 Webhook）
class _Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):          # pythonw 没有 stderr
        pass

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(min(n, 5 * 1024 * 1024)).decode("utf-8", "replace")
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"content": raw}
        pet = self.server.pet                  # 这是服务线程：经 run_bg 回主线程再存、冒气泡
        pet.run_bg(lambda: body, lambda res, exc: store_report(pet, res))
        data = b'{"ok": true}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def serve(pet):
    """在 127.0.0.1:port 等 DSA 推报告；端口改了就换一个。"""
    port = int(pet.ext_cfg(NAME).get("port", 47831))
    if _s["server"] is not None and _s["port"] == port:
        return
    if _s["server"] is not None:
        _s["server"].shutdown()
        _s["server"] = None
    try:
        srv = ThreadingHTTPServer(("127.0.0.1", port), _Handler)
    except OSError as exc:
        pet.log("股票：收报告的端口 %d 起不来（被占了？）: %s" % (port, exc))
        _s["port"] = port                      # 记住，别每 3 秒重试刷日志
        return
    srv.pet = pet
    threading.Thread(target=srv.serve_forever, daemon=True, name="stock-webhook").start()
    _s["server"], _s["port"] = srv, port
    pet.log("股票：在 127.0.0.1:%d 等 DSA 推报告" % port)


def _text_of(body):
    """DSA 推过来的 JSON -> (标题, 正文 markdown)。认几种常见写法，认不出就整个当正文。"""
    if not isinstance(body, dict):
        return "", str(body)
    title = body.get("title") or ""
    for k in ("content", "text", "markdown", "body", "message"):
        v = body.get(k)
        if isinstance(v, str) and v.strip():
            return title, v
        if isinstance(v, dict):                 # 钉钉 / 企业微信那种 {"markdown": {"content": ...}}
            for kk in ("content", "text"):
                if isinstance(v.get(kk), str):
                    return title or v.get("title", ""), v[kk]
    return title, json.dumps(body, ensure_ascii=False, indent=2)


def summary_of(text):
    """从报告里抠出「🟢买入:0 🟡观望:2 🔴卖出:1」那样的统计，抠不到返回 None。"""
    m = re.search(r"买入[:：]\s*(\d+).{0,12}?观望[:：]\s*(\d+).{0,12}?卖出[:：]\s*(\d+)", text)
    if m:
        return {"buy": int(m.group(1)), "hold": int(m.group(2)), "sell": int(m.group(3))}
    return None


# ---------------------------------------------------------------------- 存报告
def report_path(name):
    return os.path.join(data_path(REPORT_DIR), name)


def report_files():
    """存下的报告文件名，新的在前。"""
    try:
        return sorted((f for f in os.listdir(data_path(REPORT_DIR)) if f.endswith(".md")), reverse=True)
    except OSError:
        return []


def _cell(section, pattern):
    m = re.search(pattern, section)
    return re.sub(r"\s+", " ", m.group(1)).strip().replace("**", "") if m else ""


_views_cache = {}


def stock_views(days=10):
    """最近 days 天 DSA 报告里每只票最新的那次分析（聊天时给她看）。
    -> {代码小写（603893 / hk01171）: {"day", "name", "verdict"（观望 | 评分 64 | 看多）, "decision"（一句话决策）,
    "empty"（空仓者建议）, "hold"（持仓者建议）}}
    报告文件只增不改：文件列表没变就用上次解析的结果（聊天每一轮、行情窗口都会调）。"""
    cutoff = (datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")
    files = [n for n in report_files() if n[:10] >= cutoff]
    if _views_cache.get("key") == (cutoff, files):
        return _views_cache["data"]
    out = {}
    for name in files:
        try:
            with open(report_path(name), encoding="utf-8") as fh:
                text = fh.read()
        except OSError:
            continue
        verdicts = {code.lower(): (nm, rest.strip()) for nm, code, rest in
                    re.findall(r"\*\*([^*\n]+?)\((\w+)\)\*\*:\s*([^\n]+)", text)}
        for sec in re.split(r"\n## ", text)[1:]:
            m = re.match(r"[^\n]*?([^\s(（]+)\s*[(（](\w+)[)）]\s*\n", sec)
            if not m or m.group(2).lower() in out:
                continue
            code = m.group(2).lower()
            out[code] = {"day": name[:10], "name": m.group(1),
                         "verdict": verdicts.get(code, ("", ""))[1],
                         "decision": _cell(sec, r"一句话决策\**[:：]\s*([^\n]+)"),
                         "empty": _cell(sec, r"空仓者\**\s*\|\s*([^|\n]+)"),
                         "hold": _cell(sec, r"持仓者\**\s*\|\s*([^|\n]+)")}
    _views_cache.update(key=(cutoff, files), data=out)
    return out


def store_report(pet, body, bubble=None):
    """存一份报告、冒气泡（点开看这份）。bubble 不给就按 DSA 推来的日报写（「股票分析出来啦」+ 买卖统计）；
    给空字符串就只存不冒。"""
    title, text = _text_of(body)
    os.makedirs(data_path(REPORT_DIR), exist_ok=True)
    now = datetime.now()
    name = now.strftime("%Y-%m-%d_%H%M%S") + ".md"
    n = 2
    while os.path.exists(report_path(name)):          # DSA 常常同一秒推两份（个股 + 大盘复盘）
        name = now.strftime("%Y-%m-%d_%H%M%S") + "_%d.md" % n
        n += 1
    with open(report_path(name), "w", encoding="utf-8") as fh:
        if title and not text.lstrip().startswith("#"):
            fh.write("# %s\n\n" % title)
        fh.write(text)
    s = summary_of(text)
    pet.log("股票：收到报告「%s」%s" % (title or "股票分析", " 买%d 观%d 卖%d" % (s["buy"], s["hold"], s["sell"]) if s else ""))
    if bubble is None:
        head = "股票分析出来啦～" if "复盘" not in title else "大盘复盘出来啦～"
        line = "\n买入 %d · 观望 %d · 卖出 %d" % (s["buy"], s["hold"], s["sell"]) if s else ""
        bubble = head + line + "\n点我看报告"
    if bubble:
        pet.post(bubble, NAME, {"file": name})
    return name
