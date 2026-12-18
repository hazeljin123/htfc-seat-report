#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日外资席位（摩根大通 / 高盛期货）多空调仓总结生成器

数据来源：天玑持仓分析接口（华泰期货） -> get_seat_analysis
- 接口返回每个品种的 多单 / 空单 / 净持仓 以及它们"较上一交易日的增减"，
  因此"当日调仓方向与幅度"由接口给出，无需本地维护历史。
- 通过给 get_seat_analysis 传 date 参数，可回补过去交易日各品种净持仓，
  从而在 reports/net_history.json 中维护一份"过去约1个月净持仓时间序列"。

输出（多页面）：
  reports/report_YYYY-MM-DD.html       导航落地页（链接界面一 / 界面二）
  reports/board_overall_YYYY-MM-DD.html 界面一：板块整体净持仓走势 + 板块层面调仓动作定性
  reports/variety_hub_YYYY-MM-DD.html   界面二枢纽：各板块入口
  reports/variety_<板块>_YYYY-MM-DD.html 界面二详情：某板块内分品种走势 + 品种层面动作定性
  reports/agri_oi_YYYY-MM-DD.html       农产品持仓季节性：8品种全合约持仓量，按自然年叠加
  reports/latest.html                   最新导航落地页副本
  reports/index.html                    按日期索引（Github Pages 友好）
  reports/state_YYYY-MM-DD.json         原始聚合数据（便于二次分析）
  reports/net_history.json              各席位净持仓时间序列（跨日累积，自动回补）

运行：python generate_report.py
凭证：优先读环境变量 HTFC_BASE_URL / HTFC_API_KEY；缺失时回退到同目录 .htfc.env
"""

import os
import sys
import json
import datetime
import subprocess
import colorsys

HERE = os.path.dirname(os.path.abspath(__file__))
REPORTS_DIR = HERE
HISTORY_FILE = os.path.join(REPORTS_DIR, "net_history.json")
CHART_LIB = os.path.join(HERE, "chart.umd.min.js")

SEATS = ["摩根大通", "高盛期货"]
COMBINED_NAME = "摩根大通+高盛期货"
CHART_ORDER = ["摩根大通", "高盛期货", COMBINED_NAME]
MAX_TREND_DATES = 24  # 约1个月交易日数量

# 板块 -> 文件名 slug（避免中文文件名在部分服务器出问题）
BOARD_SLUG = {
    "股指期货": "stock_index", "国债期货": "bond", "贵金属": "precious",
    "有色金属": "nonferrous", "黑色金属": "ferrous", "能源化工": "chemi",
    "农产品": "agri", "软商品": "soft", "新能源": "newenergy", "其他": "other",
}

# ----------------------------------------------------------------------------
# 农产品持仓季节性（独立板块）：品种中文名 -> 期货合约代码
# 数据口径：get_season_hold_trend 返回的 totalPositionVol = 该品种全部现役合约持仓量加总
# 成交量(手)维度：天玑接口无全合约成交量字段；历史序列只能用新浪主力连续，
# 当日速查表则改用东财「全部在交易合约」加总（与持仓量同口径），页面上分别标注。
# ----------------------------------------------------------------------------
OI_VARIETIES = {
    "豆油": "Y", "棕榈": "P", "菜油": "OI", "豆粕": "M",
    "菜粕": "RM", "生猪": "LH", "豆二": "B", "鸡蛋": "JD",
}
# 郑商所品种（本环境可直连，收盘后当天可取逐合约持仓量，汇总=全合约加总）
CZCE_PREFIX = {"菜油": "OI", "菜粕": "RM"}
# 大商所品种对应的新浪连续合约代码（持仓量=主力合约，当天更新；非全合约加总）
SINA_MAIN_SYM = {"豆油": "Y0", "棕榈": "P0", "豆粕": "M0", "豆二": "B0", "鸡蛋": "JD0", "生猪": "LH0"}
# 东方财富期货实时行情：收盘后即刻给出当日「全合约持仓量」，是本项目最快且口径最统一的源
EM_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
         "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")
EM_MARKETS = (114, 115)   # 114=大商所 115=郑商所（农产品 7 品种全覆盖；113=上期所 112=能源 225=广期）
EM_PREFIX = {"Y": "豆油", "P": "棕榈", "OI": "菜油", "M": "豆粕",
             "RM": "菜粕", "JD": "鸡蛋", "LH": "生猪"}
_EM_CONTRACT_CACHE = {}   # report_date -> [(sc, dm, 品种名)]，供回补上一交易日全合约成交量
OI_START = "2023-01-01"   # 季节性参考起点（约3年，用于按年叠加对比）
OI_HISTORY_FILE = os.path.join(REPORTS_DIR, "oi_seasonal.json")
VOL_HISTORY_FILE = os.path.join(REPORTS_DIR, "vol_oi.json")
# 每日价量仓速查表（农产品持仓季节性页顶部）：(名称, 天玑品种代码[持仓量], 新浪连续代码[价格/成交量])
# 注：第三项新浪代码仅作回退；东财可用时价/量/仓全部改用东财当日数据（成交量=全合约加总）
DAILY_VARIETIES = [
    ("豆油", "Y", "Y0"),
    ("棕榈", "P", "P0"),
    ("菜油", "OI", "OI0"),
    ("豆粕", "M", "M0"),
    ("菜粕", "RM", "RM0"),
    ("鸡蛋", "JD", "JD0"),
    ("生猪", "LH", "LH0"),
]
DAILY_STATE_FILE = os.path.join(REPORTS_DIR, "agri_daily.json")
# 农产品持仓季节性图：年份线配色（2023→2026 由暗到亮，最新年最醒目）
OI_YEAR_COLORS = {
    "2023": "#64748b", "2024": "#38bdf8", "2025": "#fbbf24", "2026": "#a78bfa",
}


def history_coverage(obj):
    """返回历史序列（oi_seasonal / vol_oi 结构）中**数据实际覆盖到的最晚日期**。

    结构为 {labels:[MM-DD,...], years:{年: [值,...]}}，值对齐 labels。
    取所有年份中最后一个非空点，拼成 YYYY-MM-DD 后取最大值。

    用途（重要）：不能用文件里的 `updated` 字段判断数据新鲜度。
    `updated` 记录的是「脚本运行的日期」，若某日运行时源端只返回到 T-2，
    该字段仍会被写成运行日，导致次日因 `updated == today` 而跳过 re-fetch，
    数据永久停在 T-2 —— 这是「假更新」，页面标注的日期与实际数据不一致。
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

# ----------------------------------------------------------------------------
# 1. 凭证加载
# ----------------------------------------------------------------------------
def load_creds():
    base = os.getenv("HTFC_BASE_URL")
    key = os.getenv("HTFC_API_KEY")
    if not (base and key):
        envfile = os.path.join(HERE, ".htfc.env")
        if os.path.exists(envfile):
            for line in open(envfile, encoding="utf-8"):
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    return os.getenv("HTFC_BASE_URL"), os.getenv("HTFC_API_KEY")


# ----------------------------------------------------------------------------
# 2. 板块映射（期货市场标准分类）
# ----------------------------------------------------------------------------
BOARD_ORDER = [
    "股指期货", "国债期货", "贵金属", "有色金属", "黑色金属",
    "能源化工", "农产品", "软商品", "新能源", "其他",
]

BOARD_MAP = {
    # 金融期货 - 中金所
    "IF": "股指期货", "IC": "股指期货", "IM": "股指期货", "IH": "股指期货", "IN": "股指期货",
    "T": "国债期货", "TF": "国债期货", "TS": "国债期货", "TL": "国债期货",
    # 贵金属
    "AU": "贵金属", "AG": "贵金属",
    # 有色金属
    "CU": "有色金属", "AL": "有色金属", "ZN": "有色金属", "PB": "有色金属",
    "NI": "有色金属", "SN": "有色金属", "BC": "有色金属", "AO": "有色金属",
    # 黑色金属
    "RB": "黑色金属", "HC": "黑色金属", "SS": "黑色金属", "I": "黑色金属",
    "J": "黑色金属", "JM": "黑色金属", "SF": "黑色金属", "SM": "黑色金属", "WR": "黑色金属",
    # 能源化工
    "BU": "能源化工", "FU": "能源化工", "RU": "能源化工", "SP": "能源化工", "BR": "能源化工",
    "SC": "能源化工", "LU": "能源化工", "NR": "能源化工",
    "TA": "能源化工", "MA": "能源化工", "UR": "能源化工", "SA": "能源化工", "FG": "能源化工",
    "PF": "能源化工", "SH": "能源化工", "PX": "能源化工", "PR": "能源化工",
    "PP": "能源化工", "L": "能源化工", "V": "能源化工", "EG": "能源化工",
    "EB": "能源化工", "PG": "能源化工",
    # 农产品
    "A": "农产品", "B": "农产品", "C": "农产品", "M": "农产品", "Y": "农产品",
    "P": "农产品", "OI": "农产品", "RM": "农产品", "PK": "农产品", "RR": "农产品",
    "CS": "农产品", "JD": "农产品", "LH": "农产品", "AP": "农产品", "CJ": "农产品",
    "FB": "农产品", "BB": "农产品", "RS": "农产品",
    # 软商品
    "CF": "软商品", "SR": "软商品",
    # 新能源 / 广期所
    "LC": "新能源", "SI": "新能源", "PS": "新能源",
}

# 板块基础色 (H, S, L) —— 用于板块整体折线（高辨识度）
BOARD_HSL = {
    "股指期货": (212, 0.85, 0.55),
    "国债期货": (265, 0.70, 0.55),
    "贵金属":   (38, 0.90, 0.50),
    "有色金属": (186, 0.70, 0.45),
    "黑色金属": (0, 0.0, 0.42),
    "能源化工": (135, 0.65, 0.42),
    "农产品":   (330, 0.75, 0.55),
    "软商品":   (28, 0.90, 0.55),
    "新能源":   (225, 0.80, 0.55),
    "其他":     (0, 0.0, 0.50),
}


def board_of(code):
    return BOARD_MAP.get(code, "其他")


def color_for(board, idx):
    """品种线配色：黄金角旋转 hue + 高饱和，颜色鲜明且彼此区分度高。

    不沿用板块色系（用户要求更鲜明、易区分），统一用黄金角生成最大色相差。
    """
    hue = (idx * 137.508) % 360          # 黄金角，相邻线色相差最大
    sat = 0.88
    light = 0.46 + (idx % 4) * 0.07       # 轻微明暗变化，进一步区分
    r, g, b = colorsys.hls_to_rgb(hue / 360.0, light, sat)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


def board_color(board):
    """板块整体折线：用板块基础色（饱和度高），便于一眼区分板块。"""
    h, s, l = BOARD_HSL.get(board, (0, 0, 0.5))
    r, g, b = colorsys.hls_to_rgb(h / 360.0, l, s)
    return "#%02x%02x%02x" % (int(r * 255), int(g * 255), int(b * 255))


# ----------------------------------------------------------------------------
# 3. 调仓动作分类 + 动作着色
# ----------------------------------------------------------------------------
def action_label(long_chg, short_chg):
    lc, sc = long_chg, short_chg
    if lc > 0 and sc > 0:
        return "多空同加"
    if lc < 0 and sc < 0:
        return "多空同减"
    if lc > 0 and sc < 0:
        return "加多减空"
    if lc < 0 and sc > 0:
        return "减多加空"
    if lc > 0 and sc == 0:
        return "加多"
    if lc < 0 and sc == 0:
        return "减多"
    if lc == 0 and sc > 0:
        return "加空"
    if lc == 0 and sc < 0:
        return "减空"
    return "持平"


def action_cls(act, net_chg):
    """动作列着色：净增=红(偏多) / 净减=绿(偏空) / 持平=灰。"""
    if net_chg > 0:
        return "pos"
    if net_chg < 0:
        return "neg"
    return "zero"


# ----------------------------------------------------------------------------
# 4. 拉取当日数据
# ----------------------------------------------------------------------------
def fetch_current():
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
    import get_data as gd  # noqa: E402

    records = []
    report_dates = set()
    for seat in SEATS:
        resp = gd.get_seat_analysis(seat=seat)
        data = gd.data_of(resp)
        date = data.get("date")
        report_dates.add(date)
        for it in data.get("codePositionRanks", []):
            try:
                lchg = int(it.get("longPositionInDecrease", 0) or 0)
                schg = int(it.get("shortPositionInDecrease", 0) or 0)
                records.append({
                    "seat": seat,
                    "date": date,
                    "code": it["code"],
                    "name": it.get("codeName", it["code"]),
                    "board": board_of(it["code"]),
                    "long": int(it.get("longPosition", 0) or 0),
                    "short": int(it.get("shortPosition", 0) or 0),
                    "net": int(it.get("netPosition", 0) or 0),
                    "longChg": lchg,
                    "shortChg": schg,
                    # 接口自带 netPositionInDecrease 与多/空增减不自洽（部分品种符号相反），
                    # 故净增减改用 多增减 - 空增减 计算，保证三列逻辑一致。
                    "netChg": lchg - schg,
                })
            except (KeyError, ValueError) as e:
                print(f"  [warn] skip item for {seat}: {e} -> {it}")
    return sorted(report_dates), records


# ----------------------------------------------------------------------------
# 5. 历史净持仓时间序列（跨日累积 + 回补过去约1个月）
# ----------------------------------------------------------------------------
def trading_dates_upto(report_date, back_days=42):
    """返回 report_date 往前 back_days 个日历日内的所有工作日（周一~周五）。"""
    ed = datetime.date.fromisoformat(report_date)
    out = []
    for i in range(back_days, -1, -1):
        d = ed - datetime.timedelta(days=i)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return out


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {"updated_at": None, "seats": {}}


def update_history(report_date, records):
    """维护净持仓时间序列；首次运行回补过去约1个月，之后只补新交易日。"""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
    import get_data as gd  # noqa: E402

    hist = load_history()
    hist.setdefault("seats", {})

    # 用当日抓取结果给 report_date 打底，避免重复请求当天
    day_map = {seat: {} for seat in SEATS}
    for r in records:
        day_map[r["seat"]][r["code"]] = {"net": r["net"], "name": r["name"]}
    for seat in SEATS:
        hist["seats"].setdefault(seat, {})
        hist["seats"][seat][report_date] = day_map[seat]

    target_dates = trading_dates_upto(report_date, back_days=42)
    need = 0
    for seat in SEATS:
        seat_hist = hist["seats"][seat]
        for d in target_dates:
            if d in seat_hist:
                continue
            need += 1
            try:
                resp = gd.get_seat_analysis(seat=seat, date=d)
                data = gd.data_of(resp)
                ranks = data.get("codePositionRanks", [])
                day = {}
                for it in ranks:
                    code = it.get("code")
                    if not code:
                        continue
                    day[code] = {"net": int(it.get("netPosition", 0) or 0),
                                 "name": it.get("codeName", code)}
                seat_hist[d] = day  # 空 dict 也记录，避免周末重复请求
            except Exception as e:
                print(f"  [warn] history fetch {seat} {d}: {e}")

    # 修剪：仅保留最近 45 个日历日，控制文件体积
    cutoff = (datetime.date.fromisoformat(report_date) - datetime.timedelta(days=45)).isoformat()
    for seat in SEATS:
        hist["seats"][seat] = {d: v for d, v in hist["seats"][seat].items() if d >= cutoff}

    hist["updated_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(hist, f, ensure_ascii=False, indent=2)
    print(f"历史序列：本次补拉 {need} 个交易日；各席位保留交易日数="
          f"{ {s: len([d for d in hist['seats'][s] if hist['seats'][s][d]]) for s in SEATS} }")
    return hist


def build_chart_series(hist):
    """构造两个维度的折线数据：
     - board_level：每线 = 一个板块（板块内品种净持仓求和）
     - by_board：每个板块内，每线 = 一个品种（用中文名作图例）
     维度均含 摩根大通 / 高盛期货 / 两者合计 三张图。
    """
    sources = {
        "摩根大通": ["摩根大通"],
        "高盛期货": ["高盛期货"],
        COMBINED_NAME: SEATS,
    }
    name_lookup = {}
    all_codes = set()
    H = hist["seats"]
    for seat in SEATS:
        for d, day in H.get(seat, {}).items():
            for code, v in day.items():
                name_lookup.setdefault(code, v.get("name", code))
                all_codes.add(code)

    codes_by_board = {}
    for code in all_codes:
        codes_by_board.setdefault(board_of(code), []).append(code)

    date_set = set()
    for seat in SEATS:
        date_set |= set(H.get(seat, {}).keys())
    dates = sorted(date_set)[-MAX_TREND_DATES:]

    def variety_datasets(slist, codes):
        datasets = []
        for i, code in enumerate(sorted(codes, key=lambda c: (BOARD_ORDER.index(board_of(c)), c))):
            series = []
            for d in dates:
                vals = [H[s].get(d, {}).get(code, {}).get("net") for s in slist]
                vals = [v for v in vals if v is not None]
                series.append(sum(vals) if vals else None)
            datasets.append({
                "label": name_lookup.get(code, code),   # 图例用中文名
                "code": code,
                "name": name_lookup.get(code, code),
                "borderColor": color_for(board_of(code), i),
                "data": series,
            })
        return datasets

    def board_datasets(slist):
        datasets = []
        for board in [b for b in BOARD_ORDER if b in codes_by_board]:
            series = []
            for d in dates:
                tot = None
                for s in slist:
                    for code in codes_by_board[board]:
                        v = H[s].get(d, {}).get(code, {}).get("net")
                        if v is not None:
                            tot = (tot or 0) + v
                series.append(tot)
            datasets.append({
                "label": board,
                "borderColor": board_color(board),
                "data": series,
            })
        return datasets

    board_level = {}
    by_board = {}
    for sname, slist in sources.items():
        board_level[sname] = {"dates": dates, "datasets": board_datasets(slist)}
    for board, codes in codes_by_board.items():
        by_board[board] = {}
        for sname, slist in sources.items():
            ds = variety_datasets(slist, codes)
            if ds:
                by_board[board][sname] = {"dates": dates, "datasets": ds}
    return {"board_level": board_level, "by_board": by_board, "dates": dates}


# ----------------------------------------------------------------------------
# 6. 聚合（当日板块维度）
# ----------------------------------------------------------------------------
def aggregate(records):
    agg = {}
    for r in records:
        k = (r["seat"], r["board"])
        a = agg.setdefault(k, {
            "seat": r["seat"], "board": r["board"],
            "long": 0, "short": 0, "net": 0,
            "longChg": 0, "shortChg": 0, "netChg": 0,
            "varieties": [],
        })
        a["long"] += r["long"]
        a["short"] += r["short"]
        a["net"] += r["net"]
        a["longChg"] += r["longChg"]
        a["shortChg"] += r["shortChg"]
        a["netChg"] += r["netChg"]
        a["varieties"].append(r)
    return agg


# ----------------------------------------------------------------------------
# 7. 公共 HTML 片段：CSS / 图表库 / 图表初始化脚本
# ----------------------------------------------------------------------------
CSS = """
  :root { --bg:#0e1014; --panel:rgba(255,255,255,.03); --panel-solid:#16191f;
          --border:rgba(255,255,255,.08); --border-soft:rgba(255,255,255,.05);
          --fg:#e7e9ee; --muted:#9aa1ad; --accent:#8b9cf7; --accent2:#c4a7f5;
          --red:#f8718a; --green:#6ee7b7; --zero:#9aa1ad; }
  * { box-sizing: border-box; }
  body { font-family: -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",Segoe UI,Roboto,sans-serif;
         background:
           radial-gradient(1200px 600px at 82% -12%, rgba(139,156,247,.10), transparent 60%),
           radial-gradient(900px 520px at -10% 112%, rgba(196,167,245,.08), transparent 55%),
           #0e1014;
         color: var(--fg); margin:0; padding:32px 22px; line-height:1.65; min-height:100vh; }
  .wrap { max-width: 1060px; margin: 0 auto; }
  h1 { font-size: 25px; margin: 0 0 8px; font-weight:700; letter-spacing:-.02em; color:#f6f7f9; }
  h2 { font-size:17px; font-weight:650; color:#f0f1f4; margin:30px 0 14px;
       padding-bottom:9px; border-bottom:1px solid var(--border-soft); }
  h3.sub { font-size:14px; color:var(--muted); font-weight:600; margin:18px 0 8px; letter-spacing:.01em; }
  .meta { color: var(--muted); font-size: 13px; margin-bottom: 22px; }
  .nav-cards { display:flex; gap:18px; flex-wrap:wrap; margin:24px 0; }
  .nav-card { flex:1; min-width:240px; border:1px solid var(--border); border-radius:18px; padding:22px 24px;
              text-decoration:none; color:var(--fg); background:var(--panel);
              transition:.2s; box-shadow:0 1px 2px rgba(0,0,0,.25); }
  .nav-card:hover { border-color:rgba(139,156,247,.5); transform:translateY(-3px); box-shadow:0 12px 30px rgba(139,156,247,.12); }
  .nav-card .t { font-size:18px; font-weight:700; color:var(--accent); letter-spacing:-.01em; }
  .nav-card .d { font-size:13px; color:var(--muted); margin-top:8px; line-height:1.55; }
  .board-links { display:flex; gap:10px; flex-wrap:wrap; margin:20px 0; }
  .board-links a { padding:9px 16px; border:1px solid var(--border); border-radius:22px; text-decoration:none;
                   color:var(--fg); background:var(--panel); font-size:14px; transition:.16s; }
  .board-links a:hover { border-color:rgba(139,156,247,.5); color:#fff; background:rgba(139,156,247,.10); }
  .back { display:inline-block; margin:6px 0 16px; color:var(--accent); text-decoration:none; font-size:14px; }
  .back:hover { text-decoration:underline; }
  table { border-collapse: collapse; width:100%; font-size:13.5px; background:var(--panel);
          border-radius:14px; overflow:hidden; border:1px solid var(--border); }
  table.pv td:nth-child(2), table.pv td:nth-child(3), table.pv td:nth-child(4) {
          text-align:right; font-variant-numeric:tabular-nums; white-space:nowrap; }
  table.pv td:nth-child(5), table.pv td:nth-child(6) { text-align:left; font-size:12.5px; }
  table.pv td .sub { display:block; font-size:11.5px; opacity:.8; margin-top:2px; }
  table.pv tbody tr:hover td { background:rgba(255,255,255,.03); }
  th, td { border-bottom:1px solid var(--border-soft); border-right:1px solid var(--border-soft);
           padding:9px 12px; text-align:center; }
  th:last-child, td:last-child { border-right:none; }
  tbody tr:last-child td { border-bottom:none; }
  th { background:rgba(255,255,255,.04); font-weight:600; color:#dfe1e6; font-size:13px; }
  td.board { text-align:left; font-weight:600; color:#eef0f3; }
  tbody tr { transition:.12s; }
  tbody tr:hover { background:rgba(255,255,255,.03); }
  .pos { color: var(--red); }
  .neg { color: var(--green); }
  .zero { color: var(--zero); }
  .act { font-weight:700; }
  .foot { color: var(--muted); font-size:12px; margin-top:30px; border-top:1px solid var(--border-soft); padding-top:14px; }
  .legend { font-size:12.5px; color:var(--muted); margin:12px 0; }
  .chart-card { border:1px solid var(--border); border-radius:16px; padding:16px 18px; margin:16px 0;
                background:var(--panel); box-shadow:0 1px 2px rgba(0,0,0,.2); }
  .chart-card h3 { font-size:15px; margin:0 0 10px; color:#eef0f3; font-weight:650; }
  .chart-card .cnt { color:var(--muted); font-weight:400; font-size:13px; }
  .canvas-wrap { position:relative; height:380px; }
  .oi-pair { display:flex; gap:16px; flex-wrap:wrap; align-items:stretch; }
  .oi-pair > .chart-card { flex:1 1 360px; margin:16px 0; }
  .oi-pair .canvas-wrap { height:330px; }
  .legend-box { display:flex; flex-wrap:wrap; gap:8px 16px; margin-top:12px; padding-top:12px;
                border-top:1px solid var(--border-soft); }
  .lg-item { display:inline-flex; align-items:center; gap:7px; font-size:12.5px; line-height:1;
             cursor:pointer; color:#cbd5e1; user-select:none; transition:color .12s; }
  .lg-item:hover { color:#f1f3f7; }
  .lg-swatch { width:12px; height:12px; border-radius:3px; display:inline-block; flex:0 0 auto; }
  /* 被隐藏的图例项：变“虚”（虚线删除线 + 暗色）；显示时变“实” */
  .lg-off { color:#5b6470; text-decoration:line-through; text-decoration-style:dashed; text-decoration-color:#5b6470; }
  .topnav { position:sticky; top:0; z-index:50; display:flex; align-items:center; gap:14px;
            padding:13px 18px; margin:-32px -22px 24px; background:rgba(14,16,20,.78);
            backdrop-filter:blur(12px); -webkit-backdrop-filter:blur(12px); border-bottom:1px solid var(--border); }
  .topnav .brand { font-weight:700; font-size:15px; color:#f6f7f9; letter-spacing:-.01em; }
  .topnav .spacer { flex:1; }
  .topnav .tab { padding:8px 18px; border-radius:22px; text-decoration:none; color:var(--muted);
            font-size:14px; border:1px solid transparent; transition:.16s; }
  .topnav .tab:hover { color:var(--fg); border-color:var(--border); }
  .topnav .tab.active { color:#0e1014; background:var(--accent); font-weight:650; }
  .topnav .navdate { color:var(--muted); font-size:13px; }
"""

CHART_JS_TPL = """
function chartOptions(cfg){
  return {
    type: 'line',
    data: {
      labels: cfg.dates,
      datasets: cfg.datasets.map(function(d){
        return {
          label: d.label,
          data: d.data,
          borderColor: d.borderColor,
          backgroundColor: d.borderColor,
          borderWidth: 2,
          pointRadius: 0,
          pointHoverRadius: 4,
          tension: 0.25,
          spanGaps: true
        };
      })
    },
    options: {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: { display: false },  // 图例改用自定义 HTML 图例：点击隐藏/显示 + 实/虚切换
        tooltip: {
          callbacks: {
            title: function(items){ return cfg.dates[items[0].dataIndex]; },
            label: function(ctx){
              var v = ctx.parsed.y;
              var dd = cfg.datasets[ctx.datasetIndex];
              var sign = v > 0 ? '+' : '';
              var nm = (dd.code ? dd.code + ' ' : '') + (dd.label || '');
              return nm + ': ' + sign + (v == null ? '—' : v.toLocaleString());
            }
          }
        }
      },
      scales: {
        x: { ticks: { color:'#9aa1ad', font: { size: 10 }, maxRotation: 60, minRotation: 45, autoSkip: true, maxTicksLimit: 18 },
             grid: { color: 'rgba(255,255,255,.06)' },
             title: { display: true, text: cfg.xTitle || '交易日', color: '#9aa1ad' } },
        y: { ticks: { color:'#9aa1ad', callback: function(v){ return v.toLocaleString(); } },
             grid: { color: 'rgba(255,255,255,.06)' },
             title: { display: true, text: cfg.yTitle || '净持仓(手)', color: '#9aa1ad' } }
      }
    }
  };
}
function initChart(id){
  var cfg = CHARTS[id];
  var el = document.getElementById(id);
  if(!el || typeof Chart === 'undefined' || !cfg || el._chart) return;
  el._chart = new Chart(el, chartOptions(cfg));
  buildLegend(id, el._chart);
}
// 自定义 HTML 图例：点击隐藏/显示对应线条；隐藏时该行变“虚”（虚线删除线），显示时变“实”
function buildLegend(id, chart){
  var box = document.getElementById('legend_' + id);
  if(!box) return;
  box.innerHTML = '';
  // 显式记录每条线的隐藏状态，避免依赖图表内部可见性读写的边界情况（二次点击能稳定重现）
  var hidden = chart.data.datasets.map(function(){ return false; });
  chart.data.datasets.forEach(function(ds, i){
    var row = document.createElement('span');
    row.className = 'lg-item';
    row.innerHTML = '<i class="lg-swatch" style="background:' + (ds.borderColor || '#888') + '"></i>'
                    + (ds.label || ('系列' + i));
    row.addEventListener('click', function(){
      hidden[i] = !hidden[i];                       // 翻转本地状态（不依赖图表内部可读性）
      chart.setDatasetVisibility(i, !hidden[i]);     // 隐藏 -> 线消失；显示 -> 线重现
      row.classList.toggle('lg-off', hidden[i]);     // 隐藏 -> 变虚；显示 -> 变实
      chart.update();
    });
    box.appendChild(row);
  });
}
/*__CHARTS__*/
// 维度一（不在 details 内）立即渲染
Object.keys(CHARTS).forEach(function(id){
  var el = document.getElementById(id);
  if(el && !el.closest('details')) initChart(id);
});
// 维度二：板块展开时再渲染（懒加载）
document.querySelectorAll('details').forEach(function(d){
  var done = false;
  d.addEventListener('toggle', function(){
    if(d.open && !done){ done = true; d.querySelectorAll('canvas').forEach(function(cv){ initChart(cv.id); }); }
  });
});
"""


def lib_tag():
    if os.path.exists(CHART_LIB):
        with open(CHART_LIB, encoding="utf-8") as f:
            lib_js = f.read()
        return "<script>" + lib_js + "</script>"
    return '<script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.1/dist/chart.umd.min.js"></script>'


def chart_script(charts_json):
    return "<script>" + CHART_JS_TPL.replace("/*__CHARTS__*/", "const CHARTS = " + charts_json + ";") + "</script>"


def wrap_page(title, body_html, charts_json=None):
    lib = lib_tag()
    js = chart_script(charts_json) if charts_json else ""
    return ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">"
            "<title>" + title + "</title><style>" + CSS + "</style></head>"
            "<body><div class=\"wrap\">" + body_html + "</div>" + lib + js + "</body></html>")


def build_chart_cards(configs):
    """configs: list of (cfg, title). 返回 (html, defs_dict)。"""
    defs = {}
    cid = [0]
    html = ""
    for cfg, title in configs:
        c = "chart_" + str(cid[0]); cid[0] += 1
        defs[c] = cfg
        n = len(cfg["datasets"])
        html += ('<div class="chart-card"><h3>' + title + ' <span class="cnt">（' + str(n) + ' 线）</span></h3>'
                 '<div class="canvas-wrap"><canvas id="' + c + '"></canvas></div>'
                 '<div class="legend-box" id="legend_' + c + '"></div></div>')
    return html, defs


# ----------------------------------------------------------------------------
# 8. 各页面渲染
# ----------------------------------------------------------------------------
def fmt(n):
    return f"{n:,}" if isinstance(n, (int, float)) else str(n)


def signed(n, cls_prefix="chg"):
    sign = "+" if n > 0 else ("-" if n < 0 else "")
    color = "pos" if n > 0 else ("neg" if n < 0 else "zero")
    return f'<span class="{cls_prefix} {color}">{sign}{fmt(abs(n))}</span>'


def meta_block(report_date, generated_at):
    return ('<div class="meta">交易日：<b>' + report_date + '</b> ｜ 席位：摩根大通、高盛期货 ｜ 生成时间：' + generated_at + '<br>'
            '数据来源：天玑持仓分析接口（华泰期货）｜ 增减为较上一交易日变化</div>')


def top_nav(report_date, active):
    """顶部固定导航：界面一（板块整体）/ 界面二（板块内分品种）/ 农产品持仓季节性 切换。

    导航链接一律指向「固定名」入口（latest.html / variety_hub_latest.html / agri_oi_latest.html），
    而非带日期的文件名——这样无论从哪个页面点导航，看到的永远是**最新交易日**的内容，
    不会因为链接里写死了旧日期而被带到历史版本。
    带日期的文件仍然保留，供归档与历史查阅使用。
    """
    one = "latest.html"                    # 界面一固定入口（永远是最新交易日）
    two = "variety_hub_latest.html"        # 界面二固定入口
    agri = "agri_oi_latest.html"           # 农产品持仓季节性固定入口
    cls1 = "tab active" if active == "一" else "tab"
    cls2 = "tab active" if active == "二" else "tab"
    cls3 = "tab active" if active == "农" else "tab"
    return ('<div class="topnav">'
            '<span class="brand">外资席位多空调仓日报</span>'
            '<span class="spacer"></span>'
            '<a class="' + cls1 + '" href="' + one + '">界面一 · 板块整体</a>'
            '<a class="' + cls2 + '" href="' + two + '">界面二 · 板块内分品种</a>'
            '<a class="' + cls3 + '" href="' + agri + '">农产品持仓季节性</a>'
            '<span class="navdate">' + report_date + '</span>'
            '</div>')


def action_cell(a):
    """单个席位的动作单元格；无持仓则置灰显示 — 。"""
    if a is None:
        return '<td class="act zero">—</td>'
    act = action_label(a["longChg"], a["shortChg"])
    nc = action_cls(act, a["netChg"])
    return '<td class="act ' + nc + '">' + act + '</td>'


def board_action_table(agg):
    """合并动作表：板块 | 摩根大通动作 | 高盛期货动作（仅定性，无数值）。"""
    boards = sorted({a["board"] for a in agg.values()},
                    key=lambda b: (BOARD_ORDER.index(b) if b in BOARD_ORDER else 99, b))
    rows = ""
    for b in boards:
        mo = next((a for a in agg.values() if a["seat"] == "摩根大通" and a["board"] == b), None)
        gs = next((a for a in agg.values() if a["seat"] == "高盛期货" and a["board"] == b), None)
        rows += ("<tr><td class='board'>" + b + "</td>" + action_cell(mo) + action_cell(gs) + "</tr>")
    return ('<h2>板块层面调仓动作定性</h2>'
            '<table><thead><tr><th>板块</th><th>摩根大通</th><th>高盛期货</th></tr></thead>'
            '<tbody>' + rows + '</tbody></table>')


def variety_action_table(records, board):
    """合并动作表：品种 | 摩根大通动作 | 高盛期货动作（仅定性，无数值）。"""
    vrows = [r for r in records if r["board"] == board]
    codes = sorted({r["code"] for r in vrows})
    rows = ""
    for code in codes:
        mo = next((r for r in vrows if r["seat"] == "摩根大通" and r["code"] == code), None)
        gs = next((r for r in vrows if r["seat"] == "高盛期货" and r["code"] == code), None)
        name = (mo or gs)["name"]
        rows += ("<tr><td class='board'>" + code + " " + name + "</td>"
                 + action_cell(mo) + action_cell(gs) + "</tr>")
    return ('<h2>品种层面调仓动作定性</h2>'
            '<table><thead><tr><th>品种</th><th>摩根大通</th><th>高盛期货</th></tr></thead>'
            '<tbody>' + rows + '</tbody></table>')


def render_landing(report_date, generated_at):
    body = ('<h1>外资席位多空调仓日报</h1>' + meta_block(report_date, generated_at)
            + '<p>本报告拆为两个界面，请按需查看：</p>'
            + '<div class="nav-cards">'
            + '<a class="nav-card" href="latest.html">'
            + '<div class="t">界面一 · 板块整体</div>'
            + '<div class="d">各板块净持仓走势（每线=一个板块）+ 板块层面调仓动作定性</div></a>'
            + '<a class="nav-card" href="variety_hub_latest.html">'
            + '<div class="t">界面二 · 板块内分品种</div>'
            + '<div class="d">逐板块查看分品种净持仓走势 + 品种层面调仓动作定性</div></a>'
            + '<a class="nav-card" href="agri_oi_latest.html">'
            + '<div class="t">农产品持仓季节性</div>'
            + '<div class="d">豆油/棕榈/菜油/豆粕/菜粕/生猪/豆二/鸡蛋 持仓量(全合约) + 成交量(主力) 季节性走势（按自然年叠加，左右对照）</div></a>'
            + '</div>'
            + '<div class="legend">颜色：<span class="pos">红=增加（偏多）</span> ｜ <span class="neg">绿=减少（偏空）</span>。'
            + '点击图表图例可隐藏/显示对应线条。</div>')
    return wrap_page("外资席位多空调仓日报 " + report_date, body)


def partial_banner(n_records):
    """数据残缺告警：天玑当日持仓分部落库，早班跑常只拿到一部分。
    历史教训（2026-10-08/10-12/10-14）：残缺版不只是"少"，方向都可能相反
    （摩根能源化工残缺 +302 vs 真实 +13746，差 45 倍），因此必须在页面上显著标注。"""
    if n_records >= 65:
        return ""
    return ('<div style="margin:12px 0 16px;padding:12px 14px;border-radius:8px;'
            'background:rgba(220,80,80,.14);border:1px solid rgba(220,80,80,.45);'
            'color:#ff8f8f;font-size:13px;line-height:1.7;">'
            '<b>⚠ 本版为残缺数据，不可作为最终结论。</b><br>'
            '当日席位持仓仅落库 <b>' + str(n_records) + '</b> 条（正常量级 70-74 条），'
            '部分板块/品种尚未入库，<b>板块合计数与增减方向可能与实际相反</b>。'
            '完整版将在当日数据落库后自动重跑覆盖，请以页面日期相同且无此提示的版本为准。</div>')


def render_board_overall(report_date, seats, agg, generated_at, charts, active="一", n_records=None):
    """界面一：板块整体净持仓走势 + 板块层面调仓动作定性。"""
    span_days = len(charts["dates"])
    # 图：板块整体 3 张
    configs = [(charts["board_level"][s], s) for s in CHART_ORDER]
    dim1_html, defs = build_chart_cards(configs)
    charts_json = json.dumps(defs, ensure_ascii=False)

    # 板块层面动作表（合并：板块 | 摩根大通 | 高盛期货）
    action_html = board_action_table(agg)

    body = (top_nav(report_date, active)
            + (partial_banner(n_records) if n_records is not None else "")
            + '<h1>界面一 · 板块整体净持仓走势</h1>' + meta_block(report_date, generated_at)
            + '<div class="legend">纵轴=净持仓(手)，<b>向上=净增 / 向下=净减</b>；'
            + '点击图例可隐藏/显示板块；覆盖最近 ' + str(span_days) + ' 个交易日。三张图：摩根大通、高盛期货、两者合计。</div>'
            + dim1_html
            + action_html
            + '<div class="legend" style="margin-top:14px;">颜色：<span class="pos">红=净增偏多</span> ｜ '
            + '<span class="neg">绿=净减偏空</span> ｜ <span class="zero">灰=持平</span>。</div>')
    return wrap_page("界面一 板块整体 " + report_date, body, charts_json)


def render_variety_hub(report_date, charts, active="二"):
    """界面二枢纽：列出各板块入口。"""
    boards = [b for b in BOARD_ORDER if b in charts["by_board"]]
    links = ""
    for b in boards:
        slug = BOARD_SLUG.get(b, "other")
        nvar = sum(len(charts["by_board"][b][s]["datasets"]) for s in CHART_ORDER if charts["by_board"][b].get(s))
        links += ('<a href="variety_' + slug + '_' + report_date + '.html">' + b
                  + ' <span style="color:var(--muted);font-size:12px;">(' + str(nvar) + ' 品种)</span></a>')
    body = (top_nav(report_date, active)
            + '<h1>界面二 · 板块内分品种</h1>' + meta_block(report_date, "(枢纽页)")
            + '<p>下方每个板块独立成页，点击进入查看该板块内分品种净持仓走势与品种层面调仓动作定性：</p>'
            + '<div class="board-links">' + links + '</div>')
    return wrap_page("界面二 板块内分品种 " + report_date, body)


def render_variety_board(board, report_date, seats, agg, generated_at, charts, records, active="二"):
    """界面二详情：某板块内分品种走势（3 图）+ 品种层面动作表。"""
    slug = BOARD_SLUG.get(board, "other")
    # 该板块整体净（用于页头小计）
    board_net = 0
    board_chg = 0
    for a in agg.values():
        if a["board"] == board:
            board_net += a["net"]
            board_chg += a["netChg"]

    configs = []
    for s in CHART_ORDER:
        cfg = charts["by_board"].get(board, {}).get(s)
        if cfg and cfg["datasets"]:
            configs.append((cfg, s))
    charts_html, defs = build_chart_cards(configs)
    charts_json = json.dumps(defs, ensure_ascii=False)

    # 品种层面动作表（合并：品种 | 摩根大通 | 高盛期货）
    action_html = variety_action_table(records, board)

    body = (top_nav(report_date, active)
            + '<h1>界面二 · ' + board + '板块 · 分品种</h1>' + meta_block(report_date, generated_at)
            + '<a class="back" href="variety_hub_latest.html">← 返回板块列表</a>'
            + '<p>本板块整体：净持仓 <span class="net ' + ("pos" if board_net > 0 else ("neg" if board_net < 0 else "zero")) + '">'
            + fmt(board_net) + '</span> 手，当日净增减 <span class="net ' + ("pos" if board_chg > 0 else ("neg" if board_chg < 0 else "zero")) + '">'
            + signed(board_chg) + '</span>。</p>'
            + '<h2 class="purple">' + board + '板块 · 分品种净持仓走势</h2>'
            + '<div class="legend">纵轴=净持仓(手)；图例为<b>品种中文名</b>（悬浮可见代码）；'
            + '点击图例可隐藏/显示对应品种；颜色鲜明区分各线。三张图：摩根大通、高盛期货、两者合计。</div>'
            + charts_html
            + action_html
            + '<div class="legend" style="margin-top:14px;">颜色：<span class="pos">红=净增偏多</span> ｜ '
            + '<span class="neg">绿=净减偏空</span> ｜ <span class="zero">灰=持平</span>。</div>')
    return wrap_page(board + "板块分品种 " + report_date, body, charts_json)


def render_index(report_files):
    items = ""
    for f in sorted(report_files, reverse=True):
        d = f.replace("report_", "").replace(".html", "")
        items += '<li><a href="' + f + '">日报 ' + d + '</a>（含界面一/二）</li>'
    agri_files = sorted([fn for fn in os.listdir(REPORTS_DIR)
                         if fn.startswith("agri_oi_") and fn.endswith(".html")
                         and fn != "agri_oi_latest.html"], reverse=True)
    agri_items = ""
    for f in agri_files:
        d = f.replace("agri_oi_", "").replace(".html", "")
        agri_items += '<li><a href="' + f + '">农产品持仓季节性 ' + d + '</a></li>'
    agri_block = ('<h2 style="margin-top:24px;">农产品持仓季节性</h2><ul>' + agri_items + '</ul>') if agri_items else ""
    return ("<!DOCTYPE html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            "<title>外资席位多空调仓日报索引</title>"
            "<style>body{font-family:-apple-system,\"PingFang SC\",\"Microsoft YaHei\",sans-serif;"
            "padding:32px;background:linear-gradient(165deg,#0f172a,#15203a);color:#e2e8f0;}"
            "h1{font-size:20px;background:linear-gradient(90deg,#38bdf8,#a78bfa);"
            "-webkit-background-clip:text;background-clip:text;color:transparent;}"
            "ul{font-size:15px; line-height:1.9;} a{color:#38bdf8;text-decoration:none;} "
            "a:hover{text-decoration:underline;}</style></head>"
            "<body><h1>外资席位多空调仓日报 · 索引</h1><ul>" + items + "</ul>"
            + agri_block + "</body></html>")


# ----------------------------------------------------------------------------
# 8b. 农产品持仓季节性（独立板块）
# ----------------------------------------------------------------------------
def fetch_oi_seasonal(today_str):
    """抓取 8 个农产品品种的全合约持仓量（totalPositionVol）历史，按年切分用于季节性叠加。

    数据来源：天玑接口 get_season_hold_trend（持仓季节走势），其 totalPositionVol
    即该品种全部现役合约持仓量加总。结果缓存到 oi_seasonal.json。

    幂等判断（2026-09-29 修正）：**按数据实际覆盖日期**判断是否需要重新抓取，
    而不是按 `updated`（=脚本运行日）。只要缓存里每个品种的数据都已覆盖到
    report_date，才认为新鲜；否则必须 re-fetch（覆盖历史的"假更新"缺陷）。
    """
    if os.path.exists(OI_HISTORY_FILE):
        try:
            with open(OI_HISTORY_FILE, encoding="utf-8") as f:
                old = json.load(f)
            fresh = old.get("varieties") and all(
                history_coverage(v) >= today_str for v in old["varieties"].values())
            if fresh:
                return old
            print("OI 季节性缓存数据滞后（覆盖至 %s，目标 %s），重新抓取 ..."
                  % (history_coverage(next(iter(old.get("varieties", {}).values()), {})) or "—",
                     today_str))
        except Exception:
            pass
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
    import get_data as gd  # noqa: E402
    varieties = {}
    for name, code in OI_VARIETIES.items():
        try:
            resp = gd.get_season_hold_trend(code=code, start_date=OI_START, end_date=today_str)
            d = gd.data_of(resp)
            dl = d.get("dataList") if isinstance(d, dict) else None
            year_maps, all_mmdd = {}, set()
            if isinstance(dl, list):
                for item in dl:
                    yr = str(item.get("year"))
                    pvs = item.get("positionVols") or []
                    m = {}
                    for pv in pvs:
                        mmdd = (pv.get("date") or "")[5:10]
                        try:
                            m[mmdd] = int(pv.get("totalPositionVol"))
                        except (TypeError, ValueError):
                            pass
                    year_maps[yr] = m
                    all_mmdd |= set(m.keys())
            labels = sorted(all_mmdd)  # MM-DD 升序（即年内日历日，正确排序）
            years = {yr: [m.get(lbl) for lbl in labels] for yr, m in year_maps.items()}
            varieties[name] = {"code": code, "labels": labels, "years": years}
            print(f"  OI {name}({code}): years={list(years.keys())} points={len(labels)}")
        except Exception as e:
            print(f"  OI {name}({code}) ERR {e}")
    out = {"updated": today_str, "start": OI_START, "varieties": varieties}
    with open(OI_HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
    return out


def _sina_kline(sym):
    """新浪连续合约日K，返回 [{'d','c','v'}] 按日期升序。"""
    import subprocess
    url = ("https://stock2.finance.sina.com.cn/futures/api/json.php/"
           "InnerFuturesNewService.getDailyKLine?symbol=" + sym)
    try:
        r = subprocess.run(["curl", "-s", "-m", "25", url], capture_output=True, text=True)
        out = r.stdout.strip()
        if not out or out[:1] != "[":
            return []
        res = []
        for b in json.loads(out):
            d = b.get("d")
            try:
                c = float(b.get("c") or 0)
                v = float(b.get("v") or 0)
            except (TypeError, ValueError):
                continue
            if d:
                res.append({"d": d, "c": c, "v": v})
        res.sort(key=lambda x: x["d"])
        return res
    except Exception:
        return []


def _htfc_oi_series(code, start_date, end_date):
    """天玑持仓季节走势，返回 [(date, totalPositionVol)] 升序（全合约持仓量加总）。"""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "lib"))
    import get_data as gd  # noqa: E402
    resp = gd.get_season_hold_trend(code=code, start_date=start_date, end_date=end_date)
    d = gd.data_of(resp)
    dl = d.get("dataList") if isinstance(d, dict) else None
    out = []
    if isinstance(dl, list):
        for item in dl:
            for pv in (item.get("positionVols") or []):
                dt = pv.get("date")
                try:
                    val = int(pv.get("totalPositionVol"))
                except (TypeError, ValueError):
                    continue
                if dt:
                    out.append((dt, val))
    out.sort()
    return out


_HTFC_OI_DATE_CACHE = {}


def _htfc_oi_for_date(code, date_str, lookback=10):
    """查天玑某品种在 date_str 当日的全合约持仓量（口径与季节性图一致）。

    天玑持仓量落库晚于席位净持仓，常滞后 1 个交易日以上。这里只做探测：
    返回 (value, prev_value, actual_date)；若天玑尚未落库到当日则返回 None，
    由调用方回落其它源。结果按 (code, date_str) 缓存，一趟生成只问源端一次。
    """
    key = (code, date_str)
    if key in _HTFC_OI_DATE_CACHE:
        return _HTFC_OI_DATE_CACHE[key]
    rd = datetime.date.fromisoformat(date_str)
    start = (rd - datetime.timedelta(days=lookback)).strftime("%Y-%m-%d")
    try:
        s = [p for p in _htfc_oi_series(code, start, date_str) if p[0] <= date_str]
    except Exception:
        s = []
    res = None
    if s and s[-1][0] == date_str:
        res = (s[-1][1], (s[-2][1] if len(s) >= 2 else None), date_str)
    _HTFC_OI_DATE_CACHE[key] = res
    return res


def _curl_bytes(url, referer=None, timeout=25):
    """统一用 curl 抓取（与项目其余抓取一致），返回原始字节。"""
    cmd = ["curl", "-s", "-m", str(timeout), url]
    if referer:
        cmd += ["-e", referer]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout + 15)
        return r.stdout or b""
    except Exception:
        return b""


def _czce_oi_total(date_str):
    """郑商所每日行情 TXT：逐合约持仓量汇总 = 该品种全合约持仓量加总（手），当天可取。

    文件：https://www.czce.com.cn/cn/DFSStaticFiles/Future/YYYY/YYYYMMDD/FutureDataDaily.txt
    每行 = 一个合约，| 分隔；第 11 列（0 基 index 10）= 持仓量；合约代码前 2 位 = 品种。
    """
    ym = date_str.replace("-", "")
    url = ("https://www.czce.com.cn/cn/DFSStaticFiles/Future/%s/%s/FutureDataDaily.txt"
           % (date_str[:4], ym))
    try:
        raw = _curl_bytes(url)
        text = raw.decode("gbk", "ignore")
    except Exception:
        return {}
    totals = {}
    for ln in text.splitlines():
        c = [x.strip() for x in ln.split("|")]
        if len(c) < 11:
            continue
        code = c[0]
        for prod, pfx in CZCE_PREFIX.items():
            if code.startswith(pfx) and code[len(pfx):].isdigit():
                try:
                    totals[prod] = totals.get(prod, 0) + int(c[10].replace(",", ""))
                except (TypeError, ValueError):
                    pass
    return totals


def _em_prev_close(sc, dm, report_date):
    """东财日K：取该合约在 report_date 之前最近一个交易日的收盘价（供价格环比用）。

    价格只能取单个合约（不可加总），故用主力合约日K；push2his 与实时行情同源，
    实测生猪 lh2611 的 10-12 收盘/成交量与列表接口完全一致。
    """
    url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%d.%s"
           "&klt=101&fqt=0&lmt=8&end=20500101&fields1=f1,f2,f3"
           "&fields2=f51,f52,f53" % (sc, dm))
    cmd = ["curl", "-s", "-m", "15", "--noproxy", "*", "-A", EM_UA, url]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=30)
        payload = json.loads((r.stdout or b"").decode("utf-8", "ignore"))
    except Exception:
        return None, None
    prev_close, prev_date = None, None
    for ln in ((payload.get("data") or {}).get("klines") or []):
        c = ln.split(",")
        if len(c) < 3:
            continue
        if c[0] < report_date:
            try:
                prev_close = float(c[2])
            except ValueError:
                prev_close = None
            prev_date = c[0]
    return prev_close, prev_date


def _em_prev_day_vol(contracts, target_date):
    """回补某一交易日「全部在交易合约成交量」加总（东财实时接口只有当日 vol，无昨日 vol）。

    只在快照里缺少上一日东财成交量时调用（首次接入时一次，约 60 次请求，之后靠快照累积）。
    contracts: [(sc, dm, 品种名)]；返回 {品种名: 该日全合约成交量}。
    """
    out = {}
    for sc, dm, name in contracts:
        url = ("https://push2his.eastmoney.com/api/qt/stock/kline/get?secid=%d.%s"
               "&klt=101&fqt=0&lmt=6&end=20500101&fields1=f1,f2,f3"
               "&fields2=f51,f56" % (sc, dm))
        cmd = ["curl", "-s", "-m", "10", "--noproxy", "*", "-A", EM_UA, url]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=20)
            payload = json.loads((r.stdout or b"").decode("utf-8", "ignore"))
        except Exception:
            continue
        for ln in ((payload.get("data") or {}).get("klines") or []):
            c = ln.split(",")
            if len(c) >= 2 and c[0] == target_date:
                try:
                    out[name] = out.get(name, 0) + int(float(c[1]))
                except ValueError:
                    pass
                break
    return out


def _em_quote_snapshot(report_date):
    """东方财富期货行情：按品种加总「全部在交易合约」的持仓量与成交量，收盘后即刻可用。

    口径（用户确认）：**持仓量与成交量都必须是所有在交易合约的加总，不能只取主力**。
      - 持仓量 = Σ ccl   昨持仓 = Σ zccl（同源，可直接日环比）
      - 成交量 = Σ vol   （同批真实合约；实时接口无昨日成交量，靠快照累积/回补）
      - 价格   = 主力合约（当日成交量最大的合约）收盘价 —— 价格不可加总，只能取单合约
    只取 dm 形如「字母+数字」的真实合约：排除 lhm(主连)、pp2701F(月均)、RMM(菜粕主连) 等
    虚拟合约，否则重复计数（实测 lhm 与 lh2611 数值完全相同）。
    返回 {品种: {"oi","oiPrev","vol","sc","dm","close"}}；行情日期 != report_date 时返回 {}。

    接口 https://futsseapi.eastmoney.com/list/<sc>?...&pageSize=600
      sc: 113=上期所 114=大商所 115=郑商所 112=能源中心 225=广期所
      ccl=持仓量  zccl=昨持仓量  utime=行情时间戳(秒)  vol=成交量  j=收盘价

    口径校验（2026-10-12 实测，决定「敢不敢标当日」的依据）：
      菜油 ccl 合计 559,667  == 郑商所官网 559,667（差 0 手）
      菜粕 ccl 合计 1,193,047 vs 郑商所官网 1,192,985（差 62 手 = 0.005%）
      7 个品种 zccl 合计 与天玑全合约 / 郑商所官网前一交易日值 **100.000% 一致**
      -> 口径 = 交易所官方全合约加总，且自带同源前值，可直接做日环比，无需跨源拼接。
    行情日期（utime 众数）!= report_date 时返回 {}，杜绝「标新日期、显示旧值」的假更新。
    合约清单另存 _EM_CONTRACT_CACHE，供缺失时回补上一交易日全合约成交量。
    """
    import re as _re
    import collections as _c
    pat = _re.compile(r"^([A-Za-z]+)(\d+)$")
    agg, dates, contracts = {}, _c.Counter(), []
    for sc in EM_MARKETS:
        url = ("https://futsseapi.eastmoney.com/list/%d?orderBy=zdf&sort=desc"
               "&pageSize=600&pageIndex=0" % sc)
        cmd = ["curl", "-s", "-m", "25", "--noproxy", "*", "-A", EM_UA, url]
        try:
            r = subprocess.run(cmd, capture_output=True, timeout=45)
            payload = json.loads((r.stdout or b"").decode("utf-8", "ignore"))
        except Exception:
            continue
        for it in payload.get("list") or []:
            m = pat.match(it.get("dm") or "")
            if not m:
                continue
            name = EM_PREFIX.get(m.group(1).upper())
            if not name:
                continue
            try:
                oi = int(it.get("ccl") or 0)
                prev = int(it.get("zccl") or 0)
                vol = int(it.get("vol") or 0)
            except (TypeError, ValueError):
                continue
            dates[datetime.datetime.fromtimestamp(
                it.get("utime") or 0, datetime.timezone.utc)
                + datetime.timedelta(hours=8)] += 1
            a = agg.setdefault(name, [0, 0, 0, None])
            a[0] += oi
            a[1] += prev
            a[2] += vol
            contracts.append((sc, m.group(0), name))
            try:
                close = float(it.get("j") or 0)
            except (TypeError, ValueError):
                close = 0.0
            # 主力 = 当日成交量最大的真实合约（价格不可加总，只能取单合约）
            if a[3] is None or vol > a[3][3]:
                a[3] = (sc, m.group(0), close, vol)
    if not dates:
        return {}
    d = max(dates, key=dates.get)
    if d.strftime("%Y-%m-%d") != report_date:
        return {}
    _EM_CONTRACT_CACHE[report_date] = contracts
    out = {}
    for k, v in agg.items():
        if not v[0]:
            continue
        main = v[3] or (0, "", 0.0, 0)
        out[k] = {"oi": v[0], "oiPrev": v[1] or None, "vol": v[2],
                  "sc": main[0], "dm": main[1], "close": main[2]}
    return out


def _sina_main_oi():
    """新浪连续合约实时行情：持仓量 = 字段 13（主力合约持仓，当天更新）。

    注意：新浪连续持仓量 = 主力合约，并非全合约加总（豆油等品种主力 << 全合约），
    故仅作“当日主力持仓”口径，与郑商所全合约、天玑全合约口径不同，页面已标注。
    用 latin-1 无损解码：GBK 会吞掉非法字节导致字段错位（实测菜油/菜粕字段位置会因此偏移）。
    个别品种（如生猪）连续合约可能取不到 -> 返回中缺失，由调用方回退天玑。
    """
    syms = {v: s for v, s in SINA_MAIN_SYM.items()}
    url = "https://hq.sinajs.cn/list=" + ",".join(syms.values())
    try:
        raw = _curl_bytes(url, referer="https://finance.sina.com.cn", timeout=20)
        text = raw.decode("latin-1")
    except Exception:
        return {}
    out = {}
    for line in text.splitlines():
        if "hq_str_" in line and "=" in line:
            # 行形如 var hq_str_Y0="..." -> 取出合约代码 Y0
            sym = line.split("hq_str_", 1)[1].split("=", 1)[0].strip()
            val = line.split("=", 1)[1]
            p = val.strip('"').split(",")
            if len(p) < 14:
                continue
            var = [v for v, s in syms.items() if s == sym]
            if not var:
                continue
            try:
                out[var[0]] = int(p[13])
            except (TypeError, ValueError):
                pass
    return out


def _dir(cur, prev):
    if cur is None or prev is None:
        return "flat"
    if cur > prev:
        return "up"
    if cur < prev:
        return "down"
    return "flat"


def _pct(cur, prev):
    if prev in (None, 0) or cur is None:
        return None
    return (cur - prev) / prev * 100.0


def pv_oi_signal(pdir, vdir, odir):
    """价×量×仓 八种组合 → (解读, 信号, 色调)。涨=红(pos)、跌=绿(neg)。"""
    if pdir == "flat":
        return "价格持平，多空观望", "中性 · 观望", "zero"
    up, vi, oi = pdir == "up", vdir == "up", odir == "up"
    if up:
        if vi and oi:
            return "新多积极进场，多头主导", "最强 · 趋势延续", "pos"
        if vi and not oi:
            return "空头集中平仓（踩踏回补）", "强但短 · 反弹尾声", "pos"
        if not vi and oi:
            return "多头缓慢建仓，抛压轻", "偏强 · 慢牛", "pos"
        return "空头平仓收尾，买盘不继", "弱 · 涨势将尽", "pos"
    if vi and oi:
        return "新空积极进场，空头主导", "最强 · 趋势延续", "neg"
    if vi and not oi:
        return "多头集中平仓（止损踩踏）", "强但短 · 下跌尾声", "neg"
    if not vi and oi:
        return "空头缓慢建仓，承接弱", "偏弱 · 阴跌", "neg"
    return "多头平仓收尾，卖压衰竭", "弱 · 跌势将尽", "neg"


def fetch_daily_snapshot(report_date):
    """抓取截至 report_date 的各品种 价格/成交量/持仓量 及其较上一交易日变化，缓存到 agri_daily.json。"""
    cache = {}
    if os.path.exists(DAILY_STATE_FILE):
        try:
            with open(DAILY_STATE_FILE, encoding="utf-8") as f:
                cache = json.load(f)
        except Exception:
            cache = {}
    snaps = cache.get("snapshots") or {}
    if report_date in snaps and snaps[report_date].get("rows"):
        snap = snaps[report_date]
        # 复核：缓存行的 price/oi 实际日期是否已覆盖到 report_date。
        # 若某轮抓取时源端只返回到 T-2，快照 key 仍会被写成 report_date，
        # 于是速查表长期显示旧价格却标注新日期。数据日落后即视为失效，重新抓取。
        row_dates = [r.get("date") or "" for r in snap["rows"]] + \
                    [r.get("oiDate") or "" for r in snap["rows"]]
        oldest = min([d for d in row_dates if d] or [""])
        if oldest >= report_date:
            return snap
        print("  DAILY 快照数据滞后（数据日 %s，目标 %s），重新抓取 ..." % (oldest or "—", report_date))
    rd = datetime.date.fromisoformat(report_date)
    start = (rd - datetime.timedelta(days=25)).strftime("%Y-%m-%d")
    # 当日价量仓（东财：全合约加总，收盘后即刻）+ 备选：郑商所全合约 / 大商所新浪主力
    em = _em_quote_snapshot(report_date)          # {品种:{oi,oiPrev,vol,close,...}} 最快且口径=全合约
    czce = _czce_oi_total(report_date)            # {菜油:全合约, 菜粕:全合约}
    sina = _sina_main_oi()                        # {大商所品种:主力持仓}
    # 前一交易日持仓：郑商所用前一自然日 TXT；其余用上一快照缓存（同一口径做 day-over-day）
    czce_prev = _czce_oi_total((rd - datetime.timedelta(days=1)).strftime("%Y-%m-%d"))
    prior_oi = {}  # name -> (oi, src)，用于 day-over-day 时保证与当日同源，避免口径混合造成假信号
    prev_snap_date = None
    for d in sorted(snaps.keys(), reverse=True):
        if d < report_date and snaps[d].get("rows"):
            prev_snap_date = d
            for r in snaps[d]["rows"]:
                prior_oi.setdefault(r["name"], (r.get("oi"), r.get("oiSrc")))
            break

    def _prior(name, src):
        p = prior_oi.get(name)
        return p[0] if (p and p[1] == src) else None

    # 东财：主力合约前一交易日收盘价（价格环比基准）+ 上一交易日「全合约成交量」加总。
    # 必须让价/量/仓同日同源：若用新浪的旧价配东财的新量，八象限信号会用错误日期推导。
    em_prev_close, prev_date_em = {}, None
    for _nm, _v in em.items():
        _c, _d = _em_prev_close(_v["sc"], _v["dm"], report_date)
        em_prev_close[_nm] = _c
        prev_date_em = prev_date_em or _d
    em_prev_vol = {}
    for d in sorted(snaps.keys(), reverse=True):
        if d < report_date and snaps[d].get("rows"):
            for r in snaps[d]["rows"]:
                if r.get("volSrc") == "东财全合约" and r.get("vol"):
                    em_prev_vol.setdefault(r["name"], r["vol"])
            break
    _need = [n for n in em if n not in em_prev_vol]
    if _need and prev_date_em:
        _cs = [c for c in _EM_CONTRACT_CACHE.get(report_date, []) if c[2] in _need]
        if _cs:
            print("  东财回补 %s 全合约成交量（%d 个合约，仅首次）..." % (prev_date_em, len(_cs)))
            em_prev_vol.update(_em_prev_day_vol(_cs, prev_date_em))

    def _last_sina_oi(name):
        """跨快照回溯该品种最近一次「新浪主力」取值（date, value）。

        不能只比对上一份快照：上一份若来自天玑/郑商所（口径不同），同值检测必然漏判。
        实测 2026-10-09：新浪主力持仓自 09-30 起未刷新，4 个大商所品种数值与 09-30 一字不差，
        却因上一份快照是天玑全合约而未被识别，被标成当日 -> 假更新。
        """
        for d in sorted(snaps.keys(), reverse=True):
            if d >= report_date:
                continue
            for r in (snaps[d].get("rows") or []):
                if (r.get("name") == name and str(r.get("oiSrc", "")).startswith("Sina主力")
                        and r.get("oi")):
                    return d, r["oi"]
        return None, None

    rows = []
    for name, code, sym in DAILY_VARIETIES:
        bars = [b for b in _sina_kline(sym) if b["d"] <= report_date]
        row = {"name": name, "code": code}
        if len(bars) >= 2:
            cur, prev = bars[-1], bars[-2]
            row.update({"date": cur["d"], "price": cur["c"], "pricePrev": prev["c"],
                        "vol": cur["v"], "volPrev": prev["v"]})
        # 持仓量取数优先级（口径统一者优先，且必须真实覆盖到 report_date 才敢标当日）：
        #   1) 东财全合约当日 —— 收盘后即刻可用，口径=交易所官方全合约加总（2026-10-12 实测校验：
        #      菜油与郑商所官网差 0 手；7 品种 zccl 前值与天玑/郑商所官网 100% 一致），
        #      且自带同源前值，可直接日环比。天玑要滞后 1 日以上，故东财排在最前。
        #   2) 天玑全合约当日 —— 与季节性图同源，一旦落库当日自动采用（无需手工切换）
        #   3) 郑商所当日全合约（菜油/菜粕）
        #   4) 天玑最近一个交易日（回退）—— 口径与季节性图一致，优于陈旧的新浪主力，
        #      故排在 5) 之前（2026-10-09 实证：新浪主力可能连续多日不刷新，跨快照同值才算数）
        #   5) 新浪主力（大商所）—— 需通过「跨快照同值」检测，未刷新则按其实际日期标注
        ht = _htfc_oi_for_date(code, report_date)
        ois = [(d, v) for d, v in _htfc_oi_series(code, start, report_date) if d <= report_date]
        if name in em and em[name]["oi"]:
            q = em[name]
            # 价格前收：优先东财主力前收；缺失时回退新浪主力前收 / 上一快照价格，
            # 避免 pricePrev=None 被 _dir 误判为「价格持平」（2026-10-30 曾因此整页判平）。
            _pp = em_prev_close.get(name)
            if _pp is None and len(bars) >= 2:
                _pp = prev["c"]
            if _pp is None and prev_snap_date:
                _pp = next((r.get("price") for r in snaps[prev_snap_date]["rows"]
                            if r.get("name") == name and r.get("price") is not None), None)
            # 价/量/仓同日同源（东财当日）：
            #   成交量 = 全部在交易合约加总（非主力单合约）；价格 = 主力合约收盘价（价格不可加总）
            row.update({"date": report_date, "price": q["close"],
                        "pricePrev": _pp,
                        "vol": q["vol"], "volPrev": em_prev_vol.get(name),
                        "volSrc": "东财全合约"})
            oi, oiPrev = q["oi"], q["oiPrev"]
            oiDate, oiSrc = report_date, "东财全合约"
        elif ht:
            oi, oiPrev, oiDate, oiSrc = ht[0], ht[1], ht[2], "天玑全合约"
        elif name in czce and czce.get(name):
            oi = czce[name]
            oiPrev = czce_prev.get(name) or _prior(name, "CZCE全合约")
            oiDate, oiSrc = report_date, "CZCE全合约"
        elif len(ois) >= 2:
            oi, oiPrev, oiDate, oiSrc = ois[-1][1], ois[-2][1], ois[-1][0], "天玑全合约"
        elif name in sina and sina.get(name):
            oi = sina[name]
            sd, sv = _last_sina_oi(name)
            if sv is not None and sv == oi:
                # 源端未刷新（与最近一次新浪取值完全一致）→ 不标当日，避免「标注新日期、显示旧值」
                oiPrev = None
                oiDate, oiSrc = sd, "Sina主力·未刷新"
            else:
                oiPrev = _prior(name, "Sina主力")  # 仅当上一快照同为新浪主力才比对，否则留空避免跨口径假信号
                oiDate, oiSrc = report_date, "Sina主力"
        elif len(ois) == 1:
            oi, oiPrev, oiDate, oiSrc = ois[-1][1], None, ois[-1][0], "天玑全合约"
        else:
            oi = oiPrev = oiDate = None
            oiSrc = "无"
        row.update({"oiDate": oiDate, "oi": oi, "oiPrev": oiPrev, "oiSrc": oiSrc})
        rows.append(row)
        print("  DAILY %s(%s): oi=%s src=%s" % (name, code, oi, oiSrc))
    snap = {"asof": report_date, "rows": rows}
    snaps[report_date] = snap
    cache["snapshots"] = snaps
    cache["updated"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with open(DAILY_STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(cache, f, ensure_ascii=False, indent=2)
    return snap


def _num(x):
    if x is None:
        return "—"
    return "{:,.0f}".format(x) if abs(x) >= 100 else "{:,.2f}".format(x)


def _sp(x):
    return "" if x is None else " {:+.1f}%".format(x)


def render_daily_pv_table(report_date):
    """每日价量仓速查表：品种 | 价格 | 成交量 | 持仓量 | 解读 | 信号（红=涨/增/偏多，绿=跌/减/偏空）。"""
    try:
        snap = fetch_daily_snapshot(report_date)
    except Exception as e:
        print("  DAILY snapshot ERR", e)
        return ""
    rows_html = ""
    for r in snap.get("rows") or []:
        p, pp = r.get("price"), r.get("pricePrev")
        v, vp = r.get("vol"), r.get("volPrev")
        o, op = r.get("oi"), r.get("oiPrev")
        pdir, vdir, odir = _dir(p, pp), _dir(v, vp), _dir(o, op)
        desc, sig, tone = pv_oi_signal(pdir, vdir, odir)
        pc = "pos" if pdir == "up" else ("neg" if pdir == "down" else "zero")
        vc = "pos" if vdir == "up" else ("neg" if vdir == "down" else "zero")
        oc = "pos" if odir == "up" else ("neg" if odir == "down" else "zero")
        ppct, vpct, opct = _pct(p, pp), _pct(v, vp), _pct(o, op)
        rows_html += (
            "<tr>"
            "<td class='board'>" + r["name"]
            + " <span style='color:var(--muted);font-weight:400;font-size:12px'>" + r["code"] + "</span></td>"
            "<td class='" + pc + "'>" + _num(p) + "<span class='sub'>" + _sp(ppct) + "</span></td>"
            "<td class='" + vc + "'>" + _num(v) + "<span class='sub'>" + _sp(vpct) + "</span></td>"
            "<td class='" + oc + "'>" + _num(o) + "<span class='sub'>" + _sp(opct) + "</span></td>"
            "<td class='" + tone + "'>" + desc + "</td>"
            "<td class='" + tone + "'>" + sig + "</td>"
            "</tr>")
    if not rows_html:
        return ""
    asof = snap.get("asof", report_date)
    # 诚实标注：若各品种数据实际只到某日，就显示该日，不要沿用报告日误导读者。
    row_dates = [r.get("date") or "" for r in (snap.get("rows") or [])] + \
                [r.get("oiDate") or "" for r in (snap.get("rows") or [])]
    data_asof = min([d for d in row_dates if d] or [asof])
    stale = data_asof < asof
    stale_note = ("　<span class='neg'>（数据源尚未更新至 " + asof +
                  "，当前显示 " + data_asof + "）</span>") if stale else ""
    return ("<h2 class='purple' style='margin-top:18px'>每日价量仓速查</h2>"
            "<table class='pv'><thead><tr>"
            "<th>品种</th><th>价格</th><th>成交量</th><th>持仓量</th><th>解读</th><th>信号</th>"
            "</tr></thead><tbody>" + rows_html + "</tbody></table>"
            "<div class='legend'>口径：<b>成交量与持仓量=全部在交易合约加总（手）</b>；"
            "价格=主力合约收盘价（元/吨，价格不可加总，故取成交量最大的合约）。"
            "三者同为东财当日数据（收盘后更新，口径=交易所官方）；"
            "括号内为较上一交易日变化。数据截至 <b>" + data_asof + "</b>。"
            + stale_note + "<br>"
            "<span class='pos'>红=涨 / 增 / 偏多</span> ｜ <span class='neg'>绿=跌 / 减 / 偏空</span> ｜"
            " 判断依据价量仓八象限：价涨仓增=新多进场(真涨)，价涨仓减=空头平仓(尾声)，"
            "价跌仓增=新空进场(真跌)，价跌仓减=多头平仓(尾声)。</div>")


def render_oi_seasonal(report_date, active="农"):
    """渲染农产品持仓/成交量季节性页：每个品种左右两张图——左=持仓量(全合约)，右=成交量(主力)。"""
    with open(OI_HISTORY_FILE, encoding="utf-8") as f:
        oi = json.load(f)
    # 当日全合约持仓：优先东财（收盘后即刻、覆盖全部 7 品种），郑商所官网作兜底
    try:
        czte = dict(_czce_oi_total(report_date))
        czte.update({k: v["oi"] for k, v in (_em_quote_snapshot(report_date) or {}).items()})
        for name in set(list(CZCE_PREFIX) + list(czte)):
            tot = czte.get(name)
            if not tot:
                continue
            ov = oi.get("varieties", {}).get(name)
            if not ov:
                continue
            mmdd = report_date[5:10]
            labels = ov["labels"]
            years = ov["years"]
            if mmdd in labels:
                idxp = labels.index(mmdd)
            else:
                labels.append(mmdd)
                idxp = len(labels) - 1
                for yr in years:
                    years[yr].append(None)
            if "2026" in years:
                years["2026"][idxp] = tot
    except Exception as e:
        print("  CZCE 季节性补点失败（沿用天玑）:", e)
    vol = {}
    if os.path.exists(VOL_HISTORY_FILE):
        try:
            with open(VOL_HISTORY_FILE, encoding="utf-8") as f:
                vol = json.load(f)
        except Exception:
            vol = {}
    charts, cards_html = {}, ""
    for idx, name in enumerate(OI_VARIETIES):
        ov = oi["varieties"].get(name)
        if not ov:
            continue
        vv = vol.get("varieties", {}).get(name) if vol else None
        # 左：持仓量（全合约加总，天玑）
        labels = ov["labels"]
        oi_ds = [{"label": yr + "年", "data": ov["years"][yr],
                  "borderColor": OI_YEAR_COLORS.get(yr, "#8b9cf7")}
                 for yr in sorted(ov["years"].keys())]
        cid_o = "oi_%d" % idx
        charts[cid_o] = {"dates": labels, "datasets": oi_ds,
                         "yTitle": "持仓量(手)", "xTitle": "月-日（年内日历日，按年叠加）"}
        # 右：成交量（新浪逐合约日K按日加总 = 全部在交易合约，与左图同口径）
        vlabels = vv["labels"] if vv else []
        vol_ds = [{"label": yr + "年", "data": vv["years"][yr],
                   "borderColor": OI_YEAR_COLORS.get(yr, "#8b9cf7")}
                  for yr in sorted(vv["years"].keys())] if vv else []
        cid_v = "vol_%d" % idx
        charts[cid_v] = {"dates": vlabels, "datasets": vol_ds,
                         "yTitle": "成交量(手)", "xTitle": "月-日（年内日历日，按年叠加）"}
        has_vol = "（全合约·%d年）" % len(vol_ds) if vol_ds else "（成交量暂缺）"
        cards_html += ('<div class="oi-pair">'
            + '<div class="chart-card"><h3>' + name + ' 持仓量 <span class="cnt">（全合约·' + str(len(oi_ds)) + '年）</span></h3>'
            + '<div class="canvas-wrap"><canvas id="' + cid_o + '"></canvas></div>'
            + '<div class="legend-box" id="legend_' + cid_o + '"></div></div>'
            + '<div class="chart-card"><h3>' + name + ' 成交量 <span class="cnt">' + has_vol + '</span></h3>'
            + '<div class="canvas-wrap"><canvas id="' + cid_v + '"></canvas></div>'
            + '<div class="legend-box" id="legend_' + cid_v + '"></div></div>'
            + '</div>')
    maxyr = max(sorted(oi["varieties"][next(iter(oi["varieties"]))]["years"].keys())) if oi.get("varieties") else report_date[:4]
    volsrc = vol.get("source", "新浪逐合约日K加总（全部在交易合约，手）")
    # 诚实标注：图表实际覆盖到哪天就写哪天，避免"更新日"是运行日而曲线还停在几天前
    oi_cov = max([history_coverage(v) for v in oi.get("varieties", {}).values()] or [""])
    vol_cov = max([history_coverage(v) for v in vol.get("varieties", {}).values()] or [""])
    data_cov = min([d for d in (oi_cov, vol_cov) if d] or [report_date])
    cov_note = ('　<span class="neg">（曲线实际覆盖至 ' + data_cov + '）</span>'
                if data_cov < report_date else '')
    meta = ('<div class="meta">更新日：<b>' + report_date + '</b>' + cov_note + ' ｜ '
            '品种：豆油 / 棕榈 / 菜油 / 豆粕 / 菜粕 / 生猪 / 豆二 / 鸡蛋<br>'
            '<b>左·持仓量</b>：<b>全部品种=东财当日「全部在交易合约」加总（手，收盘后更新，口径=交易所官方）</b>；'
            '天玑持仓分析接口与郑商所官网作兜底。<br>'
            '<b>右·成交量</b>：' + volsrc + '（<b>与左图同为「全部在交易合约」加总</b>，'
            '历史序列由新浪逐合约日K按日回补重建，已与东财实时全合约逐品种校验一致）。<br>'
            '<b>口径提示</b>：上方“每日价量仓速查”表与本页左右两图的成交量、持仓量'
            '<b>口径一致（均为全部在交易合约加总），可直接比较</b>；'
            '成交量÷持仓量即为当日换手率，可反映交易活跃度。<br>'
            '说明：按自然年叠加对比季节性；当年（' + maxyr + '）曲线仅到最新交易日。</div>')
    daily_table = render_daily_pv_table(report_date)
    body = (top_nav(report_date, active)
            + '<h1>农产品持仓 / 成交量季节性</h1>'
            + daily_table
            + meta
            + '<p class="hint">提示：每个品种左为「持仓量」、右为「成交量」；点击图例可隐藏/显示对应年份曲线（再点恢复）。</p>'
            + cards_html)
    return wrap_page("农产品持仓成交量季节性 " + report_date, body, json.dumps(charts, ensure_ascii=False))


# ----------------------------------------------------------------------------
# 9. 主流程
# ----------------------------------------------------------------------------
def refresh_vol_history(report_date):
    """每日刷新成交量历史（vol_oi.json）。

    成交量 = 全部在交易合约加总（与左图持仓量口径统一），由独立脚本 fetch_vol_all.py
    负责抓取：新浪逐合约日 K 按日加总，写入前与东财实时全合约逐品种比对（偏差 >2% 则
    放弃写入沿用缓存）。脚本内部按 updated==report_date 做幂等判断，命中则几乎零开销。
    抓取失败不阻断主流程（右图沿用上次缓存）。
    """
    script = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fetch_vol_all.py")
    if not os.path.exists(script):   # 兼容旧文件名
        script = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "fetch_vol_sina.py")
    if not os.path.exists(script):
        return
    try:
        r = subprocess.run([sys.executable, script, report_date],
                           capture_output=True, text=True, timeout=300)
        print((r.stdout or "").strip() or "成交量历史：无输出")
        if r.returncode != 0:
            print("WARN: 成交量历史刷新失败（沿用缓存）:", (r.stderr or "")[:200])
    except Exception as e:
        print("WARN: 成交量历史刷新异常（沿用缓存）:", e)


def patch_seasonal_with_em_today(report_date):
    """将东财当日「全部在交易合约」持仓量/成交量补点到 oi_seasonal.json 与 vol_oi.json 的
    2026 年序列并写回文件，使季节性图左右两图都覆盖到 report_date，与上方速查表同源、同日。

    依据：_em_quote_snapshot(report_date) 返回每个农产品当日的全合约 oi/vol（东财实时，
    收盘后约 15:04 落地，口径=交易所官方全合约加总，与速查表同一数据源）。东财行情日期
    != report_date 时该函数返回 {}，此时跳过补点，避免「标新日期、显示旧值」的假更新。

    仅在值确实变化时才写盘（幂等）；mmdd 不在 labels 时按日历序插入，避免破坏季节性图 x 轴排序。
    左图（持仓量）原只在 render_oi_seasonal 内存里补点、不落盘、且不覆盖右图，本次一并修正为落盘。
    """
    import bisect as _bisect
    em = _em_quote_snapshot(report_date)
    if not em:
        print("  季节性补点跳过：东财当日行情未就绪（%s）" % report_date)
        return
    mmdd = report_date[5:10]

    def _patch(path, key):
        if not os.path.exists(path):
            return
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return
        varieties = data.get("varieties") or {}
        if not varieties:
            return
        changed = False
        for name, v in varieties.items():
            emv = em.get(name)
            if not emv:
                continue
            val = emv.get(key)
            if val is None:
                continue
            labels = v.get("labels")
            years = v.get("years")
            if not isinstance(labels, list) or not isinstance(years, dict):
                continue
            if mmdd in labels:
                idxp = labels.index(mmdd)
            else:
                idxp = _bisect.bisect_left(labels, mmdd)
                labels.insert(idxp, mmdd)
                for yr in years:
                    years[yr].insert(idxp, None)
            if "2026" in years and years["2026"][idxp] != val:
                years["2026"][idxp] = val
                changed = True
        if changed:
            data["updated"] = report_date
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            print("  季节性补点已写入 %s（%s，%s）" % (os.path.basename(path), key, report_date))

    _patch(OI_HISTORY_FILE, "oi")
    _patch(VOL_HISTORY_FILE, "vol")


def write_index_files():
    """生成 Pages 入口文件：
    index.html   = 界面一落地页（打开即见当日板块整体走势，作为 Pages 首页）
    archive.html = 历史日期索引（保留在后台，导航栏不再挂入口）
    说明：落地页内容来自 latest.html（永远是最新交易日的界面一），
    因此 URL 固定为 index.html / latest.html 即可，无需带日期，始终自动跟随最新交易日。
    """
    latest_path = os.path.join(REPORTS_DIR, "latest.html")
    if os.path.exists(latest_path):
        with open(latest_path, encoding="utf-8") as f:
            landing = f.read()
        if os.path.exists(os.path.join(REPORTS_DIR, "index.html")):
            with open(os.path.join(REPORTS_DIR, "index.html"), encoding="utf-8") as f:
                if f.read() == landing:
                    landing = None  # 内容无变化，跳过重写
        if landing is not None:
            with open(os.path.join(REPORTS_DIR, "index.html"), "w", encoding="utf-8") as f:
                f.write(landing)
    reports = sorted([fn for fn in os.listdir(REPORTS_DIR)
                      if fn.startswith("report_") and fn.endswith(".html")
                      and fn != "report_latest.html"], reverse=True)
    with open(os.path.join(REPORTS_DIR, "archive.html"), "w", encoding="utf-8") as f:
        f.write(render_index(reports))
    return len(reports)


def main():
    base, key = load_creds()
    if not (base and key):
        print("ERROR: 缺少 HTFC_BASE_URL / HTFC_API_KEY（环境变量或 .htfc.env）")
        sys.exit(1)

    os.makedirs(REPORTS_DIR, exist_ok=True)

    dates, records = fetch_current()
    if not records:
        print("ERROR: 未获取到任何席位持仓数据，请检查接口与席位名称。")
        sys.exit(1)

    report_date = max(dates) if dates else datetime.date.today().strftime("%Y-%m-%d")

    # 农产品持仓 / 成交量季节性（独立维度，与席位报告解耦；缓存命中则跳过 re-fetch）
    oi = fetch_oi_seasonal(report_date)
    # 成交量历史由独立脚本 fetch_vol_sina.py 维护（新浪连续合约），每日刷新一次
    refresh_vol_history(report_date)
    # 东财当日补点：把全合约 oi/vol 补进季节性序列并写回文件，使左右两图覆盖到 report_date
    # （右图此前无补点、左图只改内存不落盘，导致曲线滞后一天；与上方速查表同源同日）
    patch_seasonal_with_em_today(report_date)
    agri = render_oi_seasonal(report_date, active="农")
    with open(os.path.join(REPORTS_DIR, f"agri_oi_{report_date}.html"), "w", encoding="utf-8") as f:
        f.write(agri)
    with open(os.path.join(REPORTS_DIR, "agri_oi_latest.html"), "w", encoding="utf-8") as f:
        f.write(agri)

    out_html = os.path.join(REPORTS_DIR, f"report_{report_date}.html")
    if os.path.exists(out_html):
        # 数据完整性兜底：天玑当日持仓是分部落库的，早班跑常只拿到一部分（记录数明显偏少）。
        # 若本次拉到的记录数显著多于已生成版本，判定为「数据补齐」，必须覆盖重生成，
        # 否则会被幂等 SKIP 永久锁死在残缺版本上。
        state_path = os.path.join(REPORTS_DIR, f"state_{report_date}.json")
        prev_n = 0
        if os.path.exists(state_path):
            try:
                with open(state_path, encoding="utf-8") as f:
                    prev_n = len(json.load(f).get("records", []))
            except Exception:
                prev_n = 0
        if prev_n and len(records) > prev_n * 1.25:
            print(f"REDO: {report_date} 数据已补齐（{prev_n} -> {len(records)} 条），覆盖重生成")
        else:
            print(f"SKIP: {report_date} 报告已存在 -> {out_html}")
            return

    # 维护历史序列（首跑回补过去约1个月，之后只补新交易日）
    hist = update_history(report_date, records)
    charts = build_chart_series(hist)

    agg = aggregate(records)
    generated_at = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    # 落地导航页：直接打开即界面一（板块整体），顶部保留界面一/二切换
    landing = render_board_overall(report_date, SEATS, agg, generated_at, charts, active="一",
                                  n_records=len(records))
    with open(os.path.join(REPORTS_DIR, f"report_{report_date}.html"), "w", encoding="utf-8") as f:
        f.write(landing)
    with open(os.path.join(REPORTS_DIR, "latest.html"), "w", encoding="utf-8") as f:
        f.write(landing)

    # 界面一
    page1 = render_board_overall(report_date, SEATS, agg, generated_at, charts, n_records=len(records))
    with open(os.path.join(REPORTS_DIR, f"board_overall_{report_date}.html"), "w", encoding="utf-8") as f:
        f.write(page1)

    # 界面二枢纽
    hub = render_variety_hub(report_date, charts)
    with open(os.path.join(REPORTS_DIR, f"variety_hub_{report_date}.html"), "w", encoding="utf-8") as f:
        f.write(hub)
    with open(os.path.join(REPORTS_DIR, "variety_hub_latest.html"), "w", encoding="utf-8") as f:
        f.write(hub)

    # 界面二各板块详情
    for board in [b for b in BOARD_ORDER if b in charts["by_board"]]:
        slug = BOARD_SLUG.get(board, "other")
        p = render_variety_board(board, report_date, SEATS, agg, generated_at, charts, records)
        with open(os.path.join(REPORTS_DIR, f"variety_{slug}_{report_date}.html"), "w", encoding="utf-8") as f:
            f.write(p)

    # 原始数据
    with open(os.path.join(REPORTS_DIR, f"state_{report_date}.json"), "w", encoding="utf-8") as f:
        json.dump({
            "report_date": report_date,
            "generated_at": generated_at,
            "seats": SEATS,
            "aggregate": [a for a in agg.values()],
            "records": records,
            "charts": charts,
        }, f, ensure_ascii=False, indent=2)

    # Pages 入口：index.html（界面一）/ archive.html（历史日期索引）
    write_index_files()

    print(f"OK: 报告已生成 -> {out_html}")
    print(f"交易日: {report_date} | 记录数: {len(records)} | 趋势覆盖交易日: {len(charts['dates'])}")
    # 完整性告警：正常量级约 70+ 条（两席位 × 8 板块 × 多合约）。早班跑常只落库一部分，
    # 此时方向都可能相反，必须显式告警，让下游（自动化/用户）知道这版不可当最终结论。
    # 阈值取 65：2026-10-12/10-14 实测 46-47 条时两席位合计已漏掉豆系/棕榈/玉米/铁矿石/股指等
    # 十余个品种（完整版 73-74 条），旧的 45 阈值判不出来，导致 17:30 补跑误判"已完成"而跳过。
    if len(records) < 65:
        print(f"PARTIAL: 记录数 {len(records)} 明显低于正常量级（约 70-74），"
              f"当日持仓尚未完全落库，本版为残缺数据，需晚些重跑校准")
    print(f"产物：落地页 report_{report_date}.html | 界面一 board_overall_{report_date}.html | "
          f"界面二枢纽 variety_hub_{report_date}.html | 板块详情页 {len(charts['by_board'])} 个")
    for seat in SEATS:
        movers = sorted([a for a in agg.values() if a["seat"] == seat and a["netChg"] != 0],
                        key=lambda b: abs(b["netChg"]), reverse=True)
        top = "、".join(f'{b["board"]}(净{"+" if b["netChg"]>0 else ""}{b["netChg"]})' for b in movers[:5])
        print(f"  {seat}: 调仓板块 {top or '无'}")


if __name__ == "__main__":
    main()
