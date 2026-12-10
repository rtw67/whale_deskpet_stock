# -*- coding: utf-8 -*-
"""用 DSA 自己的 Python 跑一次选股，把结果按 JSON 打到 stdout（最后一行）。

    <DSA 目录>/.venv/Scripts/python.exe screen_runner.py <dsa_dir> <策略> [<个数>] [--no-llm]

由股票扩展（stock.py）拉起：环境变量（模型、代理）它已经配好；这里只负责调 DSA 的选股服务。
不改 DSA 的代码。

环境变量 DSA_SCREEN_UNIVERSE 指向一个 JSON（{"codes": [六位代码...]}）时，只在这些股票里选：
把 DSA 选股流水线里的「硬条件过滤」包一层，过滤完再只留名单里的（比如 A500，不看小盘股）。

"""

import json
import os
import sys


def main():
    dsa_dir, strategy = sys.argv[1], sys.argv[2]
    n = int(sys.argv[3]) if len(sys.argv) > 3 and sys.argv[3].isdigit() else 10
    os.chdir(dsa_dir)
    sys.path.insert(0, dsa_dir)
    import logging
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname).1s %(name)s: %(message)s")
    os.environ["SCREENING_ENABLED"] = "true"
    if "--no-llm" in sys.argv:
        # DSA 的选股服务写死了 use_llm=True，只看有没有配模型：把模型配置拿掉就是纯因子排序
        for k in [k for k in os.environ if k.startswith(("LLM_", "LITELLM_"))]:
            del os.environ[k]
    from src.config import setup_env, get_config
    setup_env()
    from src.storage import DatabaseManager
    _limit_universe(os.environ.get("DSA_SCREEN_UNIVERSE"))
    from src.services.screening_service import ScreeningService
    svc = ScreeningService(config=get_config(), db_manager=DatabaseManager.get_instance())
    out = svc.screen(strategy=strategy, market="cn", max_results=n)
    sys.stdout.write("\n" + json.dumps(out, ensure_ascii=False, default=str) + "\n")


def _limit_universe(path):
    """只在名单里的股票中选：包一层 pipeline 里用的 apply_hard_filters。"""
    if not path or not os.path.exists(path):
        return
    with open(path, encoding="utf-8") as fh:
        keep = set(json.load(fh).get("codes") or [])
    if not keep:
        return
    from src.services.screening import pipeline
    original = pipeline.apply_hard_filters

    def limited(df, filters):
        out = original(df, filters)
        col = next((c for c in ("code", "代码", "股票代码", "symbol", "SECURITY_CODE") if c in out.columns), None)
        if col is None or out.empty:
            return out
        return out[out[col].astype(str).str[-6:].isin(keep)]

    pipeline.apply_hard_filters = limited
    sys.stderr.write("选股范围：只看名单里的 %d 只\n" % len(keep))


if __name__ == "__main__":
    main()
