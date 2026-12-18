#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【已弃用 · DEPRECATED】请勿再调用，保留仅作历史备份。

★ 本脚本口径错误：抓取的是新浪「连续/主力」单合约成交量，不是全合约加总，
  导致右图与左图（全合约持仓量）口径不一致。
★ 替代品：fetch_vol_all.py（逐合约日K按日加总 = 全部在交易合约，已与东财实时全合约校验一致）。
★ 旧脚本中"逐合约加总会严重低估"的结论已被 2026-10-12 实测推翻（详见 fetch_vol_all.py 文件头）。

-------------------------------- 以下为原文档 --------------------------------
抓取 8 个农产品品种的成交量(手)历史，按年切分用于季节性叠加（右图）。

数据来源：新浪期货「连续/主力」合约 K 线（InnerFuturesNewService.getDailyKLine）。
  - 代码规则：<品种代码> + "0"，例如 豆油=Y0 / 菜油=OI0 / 生猪=LH0。
  - 字段：d=日期, v=成交量(手)。连续合约即主力合约滚动，是市场最通用的「成交量」口径。

为什么不用逐合约加总：
  逐合约 K 线在远端合约上要么回退成连续合约、要么只保留极小流动性成交量，
  直接加总会严重低估（例如 豆油全合约真实日成交约 25 万手，逐合约加总只得到 ~1.5 万手）。
  因此统一采用「连续/主力合约成交量」，8 个品种口径一致、数据可靠、历史完整。

口径说明（与左图持仓量不同）：
  左图 持仓量 = 全合约加总（天玑 持仓季节走势）。
  右图 成交量 = 主力连续合约（新浪）。两者用于「季节性形态」对比。

结果缓存到 vol_oi.json，结构同 oi_seasonal.json：
  {updated, start, varieties: {名称: {code, labels:[MM-DD], years:{年:[...]}}}}
"""
import os, sys, json, time, subprocess

REPORTS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")
OUT = os.path.join(REPORTS_DIR, "vol_oi.json")
START = "2023-01-01"
YEARS = ["2023", "2024", "2025", "2026"]
# 名称 -> 新浪连续合约代码
VARIETIES = {
    "豆油": "Y0", "棕榈": "P0", "菜油": "OI0", "豆粕": "M0",
    "菜粕": "RM0", "生猪": "LH0", "豆二": "B0", "鸡蛋": "JD0",
}

def curl_json(url):
    try:
        r = subprocess.run(["curl", "-s", "-m", "25", url],
                           capture_output=True, text=True)
        out = r.stdout.strip()
        if not out or out[:1] != "[":
            return []
        return json.loads(out)
    except Exception:
        return []

def fetch_continuous_vol(sym):
    """返回 {date: volume}，仅含 START 之后的日期。"""
    url = ("https://stock2.finance.sina.com.cn/futures/api/json.php/"
           "InnerFuturesNewService.getDailyKLine?symbol=%s" % sym)
    bars = curl_json(url)
    daily = {}
    for b in bars:
        d = b.get("d")
        if not d or d < START:
            continue
        try:
            vol = int(float(b.get("v") or 0))
        except (TypeError, ValueError):
            vol = 0
        if vol:
            daily[d] = daily.get(d, 0) + vol
    return daily

def history_coverage(obj):
    """返回序列中数据实际覆盖到的最晚日期（YYYY-MM-DD）。

    不能用 `updated` 判断新鲜度：那是脚本运行日。若某次运行时源端只返回到 T-2，
    `updated` 仍会写成运行日，导致次日被误判为"已是最新"而永久跳过抓取。
    """
    best = ""
    years = (obj or {}).get("years") or {}
    labels = (obj or {}).get("labels") or []
    for yr, arr in years.items():
        if not isinstance(arr, list):
            continue
        for i in range(len(arr) - 1, -1, -1):
            if arr[i] is not None:
                if i < len(labels):
                    d = "%s-%s" % (yr, labels[i])
                    if d > best:
                        best = d
                break
    return best


def main():
    today = sys.argv[1] if len(sys.argv) > 1 else __import__("datetime").date.today().strftime("%Y-%m-%d")
    if os.path.exists(OUT):
        try:
            old = json.load(open(OUT, encoding="utf-8"))
            # 幂等：只有所有品种的数据都覆盖到 today 才跳过（2026-09-29 修正，原按 updated 判断有缺陷）
            fresh = old.get("varieties") and all(
                history_coverage(v) >= today for v in old["varieties"].values())
            if fresh:
                print("vol_oi.json 数据已覆盖至 %s，跳过 re-fetch。" % today)
                return
            covs = sorted({history_coverage(v) for v in (old.get("varieties") or {}).values()})
            print("vol_oi.json 数据滞后（覆盖至 %s，目标 %s），重新抓取 ..."
                  % (covs[-1] if covs else "—", today))
        except Exception:
            pass

    varieties = {}
    for name, sym in VARIETIES.items():
        daily = fetch_continuous_vol(sym)
        year_maps, all_mmdd = {}, set()
        for d, vol in daily.items():
            yr = d[:4]
            if yr not in YEARS:
                continue
            mmdd = d[5:10]
            year_maps.setdefault(yr, {})[mmdd] = year_maps.get(yr, {}).get(mmdd, 0) + vol
            all_mmdd.add(mmdd)
        labels = sorted(all_mmdd)
        years = {yr: [year_maps.get(yr, {}).get(lbl) for lbl in labels] for yr in YEARS}
        # 当年只保留到 today 为止（部分年）
        cur = today[5:10]
        if today[:4] in years:
            yrs = years[today[:4]]
            years[today[:4]] = [yrs[i] if labels[i] <= cur else None for i in range(len(labels))]
        varieties[name] = {"code": sym, "labels": labels, "years": years}
        nonempty = {yr: sum(1 for x in years[yr] if x is not None) for yr in YEARS}
        print("  VOL %s(%s): labels=%d 非空点数=%s" % (name, sym, len(labels), nonempty))
    out = {"updated": today, "start": START, "varieties": varieties,
           "source": "新浪期货连续/主力合约成交量(手)"}
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    print("vol_oi.json 写入完成：%d 个品种" % len(varieties))

if __name__ == "__main__":
    main()
