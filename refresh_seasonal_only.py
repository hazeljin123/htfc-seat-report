#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""农产品持仓 / 成交量季节性页 —— 独立刷新入口（不依赖天玑 key）。

背景：generate_report.py 的 main() 第一步 fetch_current() 调天玑席位接口；当天玑 key
失效（403 "key已失效"）时整个进程退出，季节性页也随之停更。但这一页的数据源本身
并不需要天玑：
  - 左图历史：oi_seasonal.json 缓存（原由天玑 get_season_hold_trend 落盘，已存在）
  - 右图历史：vol_oi.json 缓存（新浪逐合约日K，已存在）
  - 当日 oi/vol：东财全合约实时行情（收盘后约 15:04 落地）
  - 顶部速查表：东财 + 郑商所 + 新浪，均非天玑
本脚本跳过 fetch_current()，只读缓存 + 东财补点，重生成 agri_oi_*.html。

用法：
  python refresh_seasonal_only.py                    # 刷新到今天（需 >=15:10 或休市日）
  python refresh_seasonal_only.py --date 2026-12-04  # 指定交易日
  python refresh_seasonal_only.py --dry-run          # 沙箱预览，不碰正式缓存与页面
  python refresh_seasonal_only.py --force            # 盘中强制写正式（数据未定型，慎用）

不产出：state_*.json / report_*.html / latest.html / index.html —— 席位报告不受影响。
"""

import argparse
import datetime
import json
import os
import shutil
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import generate_report as g  # noqa: E402

# 关键：fetch_daily_snapshot() 会把天玑持仓作为回退分支**无条件先调用一次**
# （_htfc_oi_for_date / _htfc_oi_series -> positionHistoryTrend），key 失效时抛 403，
# 导致整个速查表 render_daily_pv_table 塌成 0 行。但速查表的价/量/仓在东财可用时
# 全部走东财全合约（见 generate_report.py 1374 行分支），这两个天玑回退根本用不上。
# 独立脚本里直接 stub 掉，确保全程零天玑调用。
g._htfc_oi_for_date = lambda code, date_str, lookback=10: None
g._htfc_oi_series = lambda code, start_date, end_date: []


def _load_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _resolve_date(arg):
    """目标交易日：显式指定优先；否则用今天，并靠东财行情日期反向校验。"""
    today = datetime.date.today().isoformat()
    return arg or today, today


def _sandbox():
    """把缓存与输出目录重定向到临时副本，供盘中预览且不污染正式数据。"""
    tmp = tempfile.mkdtemp(prefix="seasonal_preview_")
    for attr in ("OI_HISTORY_FILE", "VOL_HISTORY_FILE", "DAILY_STATE_FILE"):
        src = getattr(g, attr)
        dst = os.path.join(tmp, os.path.basename(src))
        if os.path.exists(src):
            shutil.copy2(src, dst)
        setattr(g, attr, dst)
    g.REPORTS_DIR = tmp
    return tmp


def main():
    ap = argparse.ArgumentParser(description="独立刷新农产品季节性页（无需天玑 key）")
    ap.add_argument("--date", help="目标交易日 YYYY-MM-DD，默认今天")
    ap.add_argument("--dry-run", action="store_true", help="沙箱预览，不改正式文件")
    ap.add_argument("--force", action="store_true", help="盘中强制写正式文件")
    args = ap.parse_args()

    target, today = _resolve_date(args.date)
    now = datetime.datetime.now()
    minutes = now.hour * 60 + now.minute
    # 东财约 15:04 落地当日终值。盘中写正式缓存会把未定型数据落盘，默认拒绝。
    if not args.dry_run and not args.force and target == today and minutes < 15 * 60 + 10:
        print("REFUSE: 现在 %s 为盘中（东财当日数据未定型，约 15:04 才落地）。" % now.strftime("%H:%M"))
        print("        要看效果请用 --dry-run；确认要写正式文件请加 --force。")
        sys.exit(2)

    tmp = None
    out_dir = g.REPORTS_DIR
    if args.dry_run:
        tmp = _sandbox()
        out_dir = tmp
        print("[dry-run] 沙箱目录：%s" % tmp)

    # 东财当日全合约行情：内部按行情时间戳校验日期，行情日 != target 时返回 {}
    em = g._em_quote_snapshot(target)
    if not em:
        print("ERROR: 东财行情日期不是 %s（休市 / 当日数据尚未落地），拒绝生成避免假更新。" % target)
        sys.exit(1)
    print("东财当日行情就绪：%s，%d 个农产品" % (target, len(em)))

    oi = _load_json(g.OI_HISTORY_FILE)
    vol = _load_json(g.VOL_HISTORY_FILE)
    if not oi.get("varieties") or not vol.get("varieties"):
        print("ERROR: oi_seasonal.json / vol_oi.json 缓存缺失或为空，无法独立渲染。")
        sys.exit(1)
    print("缓存就绪：持仓覆盖至 %s，成交量覆盖至 %s" % (
        g.history_coverage(next(iter(oi["varieties"].values()))),
        g.history_coverage(next(iter(vol["varieties"].values())))))

    # 与 generate_report.main() 同序：先写盘补点（oi+vol），再渲染（内部补速查表）
    g.patch_seasonal_with_em_today(target)
    html = g.render_oi_seasonal(target, active="农")

    dated = os.path.join(out_dir, "agri_oi_%s.html" % target)
    with open(dated, "w", encoding="utf-8") as f:
        f.write(html)
    if args.dry_run:
        preview = os.path.join(HERE, "agri_oi_preview.html")
        with open(preview, "w", encoding="utf-8") as f:
            f.write(html)
        print("预览页面：%s（%d 字节，临时缓存已隔离）" % (preview, len(html)))
    else:
        with open(os.path.join(out_dir, "agri_oi_latest.html"), "w", encoding="utf-8") as f:
            f.write(html)
        print("OK: 已写入 %s 与 agri_oi_latest.html（%d 字节）" % (dated, len(html)))

    oi2 = _load_json(g.OI_HISTORY_FILE)
    vol2 = _load_json(g.VOL_HISTORY_FILE)
    print("补点后覆盖：持仓 %s / 成交量 %s" % (
        g.history_coverage(next(iter(oi2["varieties"].values()))),
        g.history_coverage(next(iter(vol2["varieties"].values())))))
    daily = _load_json(g.DAILY_STATE_FILE)
    snap = (daily.get("snapshots") or {}).get(target) or {}
    print("速查表快照：%s，%d 行" % (snap.get("asof", "—"), len(snap.get("rows") or [])))
    print("注意：本脚本不更新席位报告（latest/index/state），那部分仍需天玑 key。")


if __name__ == "__main__":
    main()
