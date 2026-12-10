# whale_deskpet_stock

[whale_deskpet](https://github.com/rtw67/whale_deskpet) 桌宠的 A 股扩展：盘中帮你盯盘、盯自选，有异动让她冒气泡；
收盘后接 [daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis) 做自选股分析；
买卖点和选股条件可以自己写成 Python 策略。

> 所有提醒、信号、报告都只是参考，不是投资建议。

## 能做什么

右键桌宠 →「股票」：

| 菜单 | 作用 |
|---|---|
| 报告 | 看 DSA 推来的自选股分析、大盘复盘、选股和 ETF 份额报告 |
| 自选 | 搜索加自选；把股票拖进「每日 / 每周 / 每月」三格，决定多久分析一次、买卖点用哪种 K 线 |
| 选股 | 跑自定的全市场策略，或者 DSA 自带的选股策略，结果出一份报告 |
| 财报 | 财报季自动查业绩预告和正式财报，亮点自动分析 |
| 盯盘 | 盘中盯盘开关 |
| 盘面 | 指数、自选涨跌（拖动换顺序、直接移出自选）、量能、领涨领跌板块、全市涨跌分布、严重异动预警、最近的异动；点「布局」可以自己排：上下挪、换栏、隐藏 |
| 资讯 | 7×24 财经快讯，提到自选股的标出来 |

盘中会提醒的：

- **大盘**：指数跨过 ±1% / ±2% / ±3%、5 分钟急涨急跌；两市成交比昨天同一时刻放量 20% / 40% / 60%
- **板块**：行业板块大涨且主力净流入、5 分钟拉升跳水（成交额太小的细分行业不报）
- **国家队 ETF**：中央汇金持有的宽基 ETF 突然放量（5 分钟、全天），大盘下跌时提示可能是护盘
- **自选股**：急涨急跌、量比放大、涨停跌停；买卖点按策略定时检查
- **严重异动预警（全市场）**：交易所口径的严重异常波动——10 日偏离 +100%、30 日 +200%、
  10 日内 3 次上涨异常波动（次数用龙虎榜官方数据），今天有可能触发的提醒，已触发的在盘面列出
- **资讯**：重要快讯、提到自选股的快讯

收盘后：

- 自动跑 DSA 分析当天到期的自选股（按每日 / 每周 / 每月分级）
- 晚上整理国家队 ETF 份额变化（净申购 / 净赎回），出一份报告

## 安装

1. 先装好 [whale_deskpet](https://github.com/rtw67/whale_deskpet)。
2. 把这个仓库放到任意目录，在桌宠的 `config.json` 里加上：

```json
"extension_dirs": ["D:/path/to/whale_deskpet_stock"],
"stock": {
  "enabled": true
}
```

3. 想要收盘分析、DSA 选股、财报自动分析的话，再装
   [daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis)，并告诉扩展它在哪：

```json
"stock": {
  "enabled": true,
  "dsa_dir": "D:/path/to/daily_stock_analysis",
  "python": "D:/path/to/daily_stock_analysis/.venv/Scripts/python.exe"
}
```

   不装 DSA 也能用盯盘、盘面、资讯、ETF 份额和自定策略；自选列表读写的是 DSA `.env` 里的 `STOCK_LIST`，
   所以「自选」功能需要 `dsa_dir`。

4. 访问行情接口需要代理的话填 `"proxy": "socks5h://主机:端口"`（也支持 http 代理）。

所有配置项和默认值写在 [`stock.py`](stock.py) 开头。只用标准库，不需要额外 pip 安装。

## 自定策略

买卖点和选股都是「策略」：一个 `.py` 一个策略，内置的在 [`strategies/`](strategies/)，
自己写的放到另外的目录，在配置里加上 `"strategy_dirs": ["D:/my_strategies"]`。
改了文件下一次运行自动重新加载，不用重启。

```python
NAME = "rsi"                 # 唯一的名字；配置 "strategies": {"rsi": false} 可以关掉
TITLE = "RSI 超买超卖"
SCOPE = "watch"              # watch：盯自选；market：全市场选股；两个都要写 ("watch", "market")
PERIOD = "tier"              # K 线：30m / day / week；tier = 跟着自选分级
WEIGHT = 1                   # 综合打分时的分量（可选，默认 1）


def check(s):
    r = s.rsi(14)
    if r is not None and r < 30:
        return s.buy("RSI 超卖 %.0f" % r)
    if r is not None and r > 70:
        return s.sell("RSI 超买 %.0f" % r)
```

`check(s)` 里能用的：

- 行情：`s.code`、`s.name`、`s.price`、`s.pct`（今日涨跌幅 %）、`s.period`
- K 线：`s.bars`、`s.closes`、`s.highs`、`s.lows`（旧的在前，最后一根用实时价更新过）
- 指标：`s.ma(n)`、`s.ema(n)`、`s.ma_series(n)`、`s.macd()`、`s.rsi(n)`、`s.kdj(n)`、`s.highest(n)`、`s.lowest(n)`、
  `s.cross_up(a, b)`、`s.cross_down(a, b)`
- 结果：返回 `s.buy(文字)` / `s.sell(文字)` / `s.info(文字)`，或者它们的列表，没有信号返回 `None`

**盯自选**：`PERIOD = "tier"` 时，日标的用 30 分 K（每半小时检查，14:50 再一次）、周标的用日 K（每天 14:50）、
月标的用周 K（每周五 14:50）。同一只票的各个策略会**综合打分**：买点加 `WEIGHT`、卖点减 `WEIGHT`
（内置的均线、MACD 金叉死叉是 2，20 均线、RSI、KDJ 是 1），合计 ≥ 2 才提醒买点、≤ −2 才提醒卖点，
中间的算观望——不会出现「又买又卖」。门槛用 `watch_signal_min_score` 调。同一个信号每天只提醒一次。

**选股范围**：`"screen_universe": "A500"`（也可以 沪深300 / 中证500 / 中证800 / 中证1000 / 上证50 / 指数代码）
只在指数成分股里选，自定策略和 DSA 的选股都生效；成分股取自中证指数官网，一周更新一次。

**今日关注**：每个交易日 `screen_at`（默认 14:40）把所有全市场策略在选股范围里各跑一遍，合成一张单子，
被几个策略同时选中的排前面，跑完冒气泡（14:50 之前就能看到）。

**全市场选股**：`SCOPE` 含 `market` 的策略出现在「选股」菜单里。先写 `prefilter(row)` 用全市场快照粗筛
（`row` 有 `code`、`name`、`pct`、`change60`、`price`），通过的才拉 K 线跑 `check`；
写了 `SCHEDULE = "15:10"` 的每个交易日到点自动跑一次。例子见 [`strategies/breakout20.py`](strategies/breakout20.py)。

内置策略：均线金叉死叉、20 均线（日 K 叫 20 日线、30 分 K 叫 MA20）、MACD 金叉死叉、RSI 超买超卖、KDJ J 值（盯自选），
20 日新高突破（全市场选股示例）。

## 数据来源

行情都取自各家网站的公开网页接口，按 **东方财富 → 同花顺 → 腾讯 → 新浪** 的顺序，前一家连不上自动换下一家：

| 数据 | 来源 |
|---|---|
| 指数、个股实时行情 | 东方财富、同花顺、腾讯财经、新浪财经 |
| 分时、K 线（30 分 / 日 / 周） | 东方财富、同花顺、腾讯财经、新浪财经 |
| 行业板块、全市场行情 | 东方财富、新浪财经 |
| 龙虎榜（异常波动）、业绩预告、财报 | 东方财富数据中心 |
| 7×24 快讯 | 东方财富、新浪财经 |
| ETF 份额 | 上海证券交易所、深圳证券交易所 |
| 指数成分股（选股范围） | 中证指数有限公司官网（新浪财经备用） |

这些接口不是官方开放 API，可能随时改版或限流，请合理控制频率、遵守各网站的使用条款。

## 致谢

- [daily_stock_analysis](https://github.com/ZhuLinsen/daily_stock_analysis)（DSA）：自选股分析、大盘复盘、
  选股策略都由它完成，本扩展负责定时调用、接收报告和展示。
- [whale_deskpet](https://github.com/rtw67/whale_deskpet)：桌宠框架。
- 东方财富、同花顺、腾讯财经、新浪财经、上海证券交易所、深圳证券交易所、中证指数公司提供的公开数据。

## 许可

[MIT](LICENSE)
