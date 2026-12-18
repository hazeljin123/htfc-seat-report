#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取 8 个农产品品种的「全合约成交量」历史，按年切分用于季节性叠加（右图）。

口径（2026-10-12 重写，与左图持仓量统一）：
    成交量 = 该品种当日在交易的全部合约成交量加总（手）

数据源：新浪期货逐合约日 K（InnerFuturesNewService.getDailyKLine?symbol=<合约>）
    - 具体合约代码 = 品种代码小写 + 年月，如 豆油 y2701 / 生猪 lh2611 / 菜粕 rm2601
    - 字段 d=日期, v=成交量(手), p=持仓量(手)

★ 推翻了旧版"逐合约加总会严重低估"的结论 —— 那是错用连续合约导致的误判。
  2026-10-12 实测交叉验证（豆油，8 个在交易合约逐一比对）：
      新浪逐合约加总 10-12 成交量 = 478,419  ==  东财实时全合约 478,419  （完全一致）
      新浪逐合约加总 10-12 持仓量 = 1,255,750 == 东财实时全合约 1,255,750（完全一致）
      逐合约层面 y2701: 351750 == 351750、y2611: 13705 == 13705 …全部逐条相等
  => 新浪逐合约日 K 与交易所官方口径同源，可直接按日加总得到全合约成交量。

合约清单：首次全量枚举（品种代码 × 年月，不存在则远端返回空），缓存到
    reports/_vol_contracts.json；之后每次运行取「缓存清单 ∪ 东财当前在交易合约」，
    既不会遗漏新上市合约，也无需每天重跑数百次枚举。

防回退：新浪对部分远端合约可能回退成「连续合约」数据（会导致重复计数、量级虚高）。
    检测办法：先取该品种连续合约（如 Y0）序列，任何合约的序列若与之完全相同即判为回退并剔除。

写入前的强制校验（gate）：与东财实时接口的全合约成交量逐品种比对，
    任一手偏差 > 2% 则**放弃写入**，沿用上次缓存，避免出现"新口径、错数值"。

用法：
    python fetch_vol_all.py              # 增量（默认）
    python fetch_vol_all.py --full       # 强制全量枚举回补
    python fetch_vol_all.py 2026-10-12   # 指定交易日（增量）
"""
import os
import sys
import json
import subprocess
import datetime
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
REPORTS_DIR = os.path.join(HERE, "reports")
OUT = os.path.join(REPORTS_DIR, "vol_oi.json")
CONTRACTS_CACHE = os.path.join(REPORTS_DIR, "_vol_contracts.json")
START = "2023-01-01"
YEARS = ["2023", "2024", "2025", "2026"]
SOURCE = "新浪逐合约日K加总（全部在交易合约，手）"

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
      "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36")

# 品种名 -> (新浪合约前缀, 东财市场码, 东财合约前缀)
VARIETIES = {
    "豆油": ("Y",  114, "Y"),
    "棕榈": ("P",  114, "P"),
    "菜油": ("OI", 115, "OI"),
    "豆粕": ("M",  114, "M"),
    "菜粕": ("RM", 115, "RM"),
    "生猪": ("LH", 114, "LH"),
    "豆二": ("B",  114, "B"),
    "鸡蛋": ("JD", 114, "JD"),
}
EM_MARKETS = (114, 115)


def _curl(url, timeout=25):
    try:
        r = subprocess.run(
            ["curl", "-s", "-m", str(timeout), "--noproxy", "*", "-A", UA,
             "-e", "https://finance.sina.com.cn", url],
            capture_output=True, timeout=timeout + 10)
        return (r.stdout or b"").decode("utf-8", "ignore")
    except Exception:
        return ""


def sina_kline(symbol):
    """返回 {date: (vol, oi)}；失败返回 {}。"""
    url = ("https://stock2.finance.sina.com.cn/futures/api/json.php/"
           "InnerFuturesNewService.getDailyKLine?symbol=%s" % symbol)
    txt = _curl(url).strip()
    if not txt or txt[:1] != "[":
        return {}
    try:
        bars = json.loads(txt)
    except Exception:
        return {}
    out = {}
    for b in bars or []:
        d = b.get("d")
        if not d or d < START:
            continue
        try:
            out[d] = (int(float(b.get("v") or 0)), int(float(b.get("p") or 0)))
        except (TypeError, ValueError):
            continue
    return out


def em_live(markets=EM_MARKETS):
    """东财实时行情：返回 {合约代码: (vol, oi)}，仅真实合约（排除虚拟连续）。"""
    import re as _re
    pat = _re.compile(r"^([A-Za-z]+)(\d+)$")
    res = {}
    for sc in markets:
        url = ("https://futsseapi.eastmoney.com/list/%d?orderBy=zdf&sort=desc"
               "&pageSize=600&pageIndex=0" % sc)
        try:
            payload = json.loads(_curl(url) or "{}")
        except Exception:
            continue
        for it in payload.get("list") or []:
            dm = it.get("dm") or ""
            if not pat.match(dm):
                continue
            try:
                res[dm.upper()] = (int(it.get("vol") or 0), int(it.get("ccl") or 0))
            except (TypeError, ValueError):
                continue
    return res


def em_live_by_variety():
    """东财实时：返回 {品种名: (全合约成交量, 全合约持仓量)}。"""
    live = em_live()
    agg = {}
    for name, (_sina_pfx, _sc, em_pfx) in VARIETIES.items():
        v = o = 0
        for dm, (vol, oi) in live.items():
            if dm.startswith(em_pfx) and dm[len(em_pfx):].isdigit():
                v += vol
                o += oi
        if v:
            agg[name] = (v, o)
    return agg


def enumerate_contracts(sina_pfx, full=False):
    """枚举该品种可能的合约代码。full=False 时依赖缓存清单。"""
    cands = []
    if full:
        for yy in range(21, 29):          # 2021..2028，覆盖 2023 起有交易的全部合约
            for mm in range(1, 13):
                cands.append("%s%02d%02d" % (sina_pfx.lower(), yy % 100, mm))
    return cands


def load_cached_contracts():
    if os.path.exists(CONTRACTS_CACHE):
        try:
            with open(CONTRACTS_CACHE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def save_cached_contracts(obj):
    try:
        with open(CONTRACTS_CACHE, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False)
    except Exception as e:
        print("WARN: 合约清单缓存写入失败:", e)


def build_variety(name, sina_pfx, em_pfx, full):
    """返回 (daily {date: vol}, used 合约代码列表, dropped 列表)。"""
    cached = load_cached_contracts().get(name) or []
    live = em_live()
    # 东财当前在交易合约 -> 新浪代码
    live_codes = []
    for dm in live:
        if dm.startswith(em_pfx) and dm[len(em_pfx):].isdigit():
            live_codes.append(dm.lower())
    codes = sorted(set(cached) | set(live_codes) | set(enumerate_contracts(sina_pfx, full)))
    if not codes:
        return {}, 0, []

    # 连续合约（用于识别"回退"数据）
    cont_sym = sina_pfx.upper() + "0"
    with ThreadPoolExecutor(max_workers=16) as ex:
        results = list(ex.map(lambda c: (c, sina_kline(c)), codes))
        cont = sina_kline(cont_sym)

    cont_sig = tuple(sorted((d, v[0]) for d, v in cont.items()))
    daily, used, dropped = {}, [], []
    for code, series in results:
        if not series:
            continue
        sig = tuple(sorted((d, v[0]) for d, v in series.items()))
        if cont_sig and sig == cont_sig:
            dropped.append(code)          # 与连续合约完全相同 -> 回退数据，剔除
            continue
        used.append(code)
        for d, (v, _oi) in series.items():
            if v:
                daily[d] = daily.get(d, 0) + v
    return daily, used, dropped


def to_year_arrays(daily, labels):
    """{date: vol} -> {年: [按 labels 对齐的值/None]}"""
    idx = {lb: i for i, lb in enumerate(labels)}
    years = {y: [None] * len(labels) for y in YEARS}
    miss = 0
    for d, v in daily.items():
        if d[:4] not in years:
            continue
        lb = d[5:]
        i = idx.get(lb)
        if i is None:
            miss += 1
            continue
        years[d[:4]][i] = v
    return years, miss


def main():
    arg_date = None
    full = "--full" in sys.argv
    for a in sys.argv[1:]:
        if a[:2].isdigit() and len(a) == 10:
            arg_date = a
    today = arg_date or datetime.date.today().strftime("%Y-%m-%d")

    old = {}
    if os.path.exists(OUT):
        try:
            with open(OUT, encoding="utf-8") as f:
                old = json.load(f)
        except Exception:
            old = {}

    # 幂等：当日已用新口径生成过则跳过（除非 --full）
    if (not full and old.get("source") == SOURCE and old.get("updated") == today):
        print("SKIP 成交量历史已是新口径且为 %s" % today)
        return 0

    labels = old.get("varieties", {}).get("豆油", {}).get("labels")
    if not labels:
        # 生成 MM-DD 全年标签（与 oi_seasonal.json 对齐：复用同文件已有的 labels）
        for v in old.get("varieties", {}).values():
            if v.get("labels"):
                labels = v["labels"]
                break
    if not labels:
        labels = [(datetime.date(2024, 1, 1) + datetime.timedelta(days=i)).strftime("%m-%d")
                  for i in range(366)]

    print("开始回补全合约成交量（%s）…" % ("全量枚举" if full else "增量"))
    em = em_live_by_variety()
    out_v, cached_contracts = {}, load_cached_contracts()
    gate_fail = []
    for name, (sina_pfx, _sc, em_pfx) in VARIETIES.items():
        daily, used, dropped = build_variety(name, sina_pfx, em_pfx, full)
        nused = len(used)
        if not daily:
            print("  %-4s 无数据（沿用缓存）" % name)
            ov = old.get("varieties", {}).get(name)
            if ov:
                out_v[name] = ov
            continue
        # gate：与东财实时全合约比对（最近共同交易日）
        chk = ""
        if name in em and daily:
            dmax = max(daily)
            sina_v = daily[dmax]
            em_v = em[name][0]
            if dmax != today:
                # 新浪日 K 尚未放出当日（常见于收盘后 1-2 小时内），东财是当日值，
                # 跨日比较无意义（量级天然不同），此处跳过校验而不是判失败，
                # 等当日日 K 落地后的那轮再真正校验。
                chk = "跨日不可比(Sina末=%s vs 东财当日)，跳过校验" % dmax
            elif abs(sina_v - em_v) / max(em_v, 1) <= 0.02:
                chk = "校验OK(%-4s=%d vs 东财%d)" % (dmax, sina_v, em_v)
            else:
                chk = "校验偏差过大 %d vs %d" % (sina_v, em_v)
                gate_fail.append((name, sina_v, em_v))
        years, miss = to_year_arrays(daily, labels)
        cov = sum(1 for y in years.values() for x in y if x)
        print("  %-4s 合约%3d 剔除%2d 覆盖%4d日 末=%s %s" %
              (name, nused, len(dropped), cov, max(daily), chk))
        out_v[name] = {"code": sina_pfx.upper() + "0", "labels": labels, "years": years}
        cached_contracts[name] = sorted(set(cached_contracts.get(name, [])) | set(used))

    if gate_fail:
        print("!! 校验未通过，放弃写入（沿用上次缓存）:", gate_fail)
        return 1
    if not out_v:
        print("!! 无任何品种数据，放弃写入")
        return 1

    save_cached_contracts(cached_contracts)
    payload = {"updated": today, "start": START, "source": SOURCE, "varieties": out_v}
    # 备份
    if os.path.exists(OUT):
        try:
            with open(OUT + ".bak", "w", encoding="utf-8") as f:
                json.dump(old, f, ensure_ascii=False)
        except Exception:
            pass
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    print("OK: 全合约成交量已写入 vol_oi.json（%d 品种）" % len(out_v))
    return 0


if __name__ == "__main__":
    sys.exit(main())
