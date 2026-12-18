#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Htfc position analysis API helpers."""

import json
import os
from typing import Any, Dict, Iterable, List, Optional, Sequence
from urllib.parse import urljoin

try:
    from . import _compat_requests as requests
except ImportError:
    import _compat_requests as requests

API_BASE_URL = os.getenv("HTFC_BASE_URL", "").rstrip("/")
TIMEOUT_SECONDS = 60
SUCCESS_CODES = {"0", "1", "200"}

os.environ["no_proxy"] = "*"

AUTH_PERMISSION_DENIED_MESSAGE = "当前用户没有该模块的只读权限，请确认账户模块权限或联系管理员。"

def _http_error_message(exc: Exception) -> str:
    response = getattr(exc, "response", None)
    status = getattr(response, "status_code", None)
    if status == 401: return "接口认证失败，请确认 HTFC_API_KEY 是否有效。"
    if status == 403: return AUTH_PERMISSION_DENIED_MESSAGE
    detail = getattr(response, "text", "") or str(exc)
    return f"HTTP 错误：{status} - {detail}"

ENDPOINTS: Dict[str, Dict[str, Any]] = {
    "query_exchange_futures": {"method": "GET", "path": "/bus/queryExchangeFutures"},
    "get_record_options": {"method": "GET", "path": "/hrms/queryRecordOptoins"},
    "save_operate_record": {"method": "POST", "path": "/hrms/saveOperateRecord", "write": True},
    "code_capital_trend": {"method": "POST", "path": "/hrms/analysis/codeCapitalTrend"},
    "get_contract_list": {"method": "GET", "path": "/hrms/analysis/futrCont"},
    "query_seat_list": {"method": "GET", "path": "/hrms/analysis/seat"},
    "get_trd_day": {"method": "GET", "path": "/hrms/analysis/getTrdDay"},
    "get_total_position": {"method": "POST", "path": "/hrms/analysis/totalPositionDetail"},
    "get_position_detail": {"method": "POST", "path": "/hrms/analysis/positionDetail"},
    "query_net_position": {"method": "POST", "path": "/hrms/analysis/netPosition"},
    "query_total_net_position": {"method": "POST", "path": "/hrms/analysis/totalNetPosition"},
    "query_position_analysis": {"method": "POST", "path": "/hrms/analysis/positionAnalysis"},
    "query_total_position_analysis": {"method": "POST", "path": "/hrms/analysis/totalPositionAnalysis"},
    "query_goods_profit_loss": {"method": "POST", "path": "/hrms/analysis/codeProfitLoss"},
    "query_transaction_detail": {"method": "POST", "path": "/hrms/analysis/transactionDetail"},
    "get_total_transaction_detail": {"method": "POST", "path": "/hrms/analysis/totalTransactionDetail"},
    "query_season_market_value": {"method": "POST", "path": "/hrms/analysis/positionHistoryMarketValue"},
    "query_market_value": {"method": "POST", "path": "/hrms/analysis/positionMarketValue"},
    "get_season_hold_trend": {"method": "POST", "path": "/hrms/analysis/positionHistoryTrend"},
    "get_hold_trend": {"method": "POST", "path": "/hrms/analysis/positionTrend"},
    "get_seat_net_position_rank": {"method": "POST", "path": "/hrms/analysis/seatNetPositionRank"},
    "get_position_list": {"method": "POST", "path": "/hrms/analysis/positionList"},
    "query_month_pact_codes": {"method": "GET", "path": "/hrms/queryMonthPactCodes"},
    "history_position_volume": {"method": "POST", "path": "/hrms/analysis/historyPositionVolume"},
    "get_seat_profit_loss": {"method": "POST", "path": "/hrms/analysis/seatProfitLoss"},
    "get_position_structure": {"method": "POST", "path": "/hrms/analysis/positionStructure"},
    "get_main_cont_trend": {"method": "POST", "path": "/hrms/analysis/mainContTrend"},
    "get_seat_analysis": {"method": "POST", "path": "/hrms/analysis/seatAnalysis"},
    "code_seat_rank": {"method": "POST", "path": "/hrms/analysis/codeSeatRank"},
    "get_code_trader_net_position": {"method": "POST", "path": "/hrms/analysis/codeTraderNetPosition"},
    "get_history_code_trader_net_position": {"method": "POST", "path": "/hrms/analysis/historyCodeTraderNetPosition"},
    "get_cftc_module": {"method": "GET", "path": "/hrms/analysis/getCftcModule"},
    "query_trader_user_info": {"method": "GET", "path": "/hrms/analysis/getTraderUserInfo"},
    "update_cfct_code_trader_user": {"method": "POST", "path": "/hrms/analysis/saveCfctCodeTraderUser", "write": True},
    "delete_trader_user": {"method": "POST", "path": "/hrms/analysis/deleteCfctCodeTraderUser", "write": True},
    "query_user_config_variety": {"method": "GET", "path": "/hrms/analysis/getTraderFutureInfo"},
    "query_cftc_future_info": {"method": "GET", "path": "/hrms/analysis/getCftcFutureInfo"},
}


def _get_base_url(base_url: Optional[str] = None) -> str:
    value = (base_url or API_BASE_URL or os.getenv("HTFC_BASE_URL") or "").strip().rstrip("/")
    if not value:
        raise ValueError("未识别到天玑接口根地址，请配置环境变量 HTFC_BASE_URL。")
    return value


def _headers(
    token: Optional[str] = None,
    user_id: Optional[str] = None,
    api_key: Optional[str] = None,
) -> Dict[str, str]:
    api_key_value = (api_key or os.getenv("HTFC_API_KEY") or "").strip()
    if not api_key_value:
        raise ValueError("未识别到您的 API KEY，请配置环境变量 HTFC_API_KEY。")
    headers = {"Content-Type": "application/json", "apikey": api_key_value}
    token_value = (token or "").strip()
    user_id_value = (user_id or "").strip()
    if token_value:
        headers["token"] = token_value
    if user_id_value:
        headers["userId"] = user_id_value
    return headers


def _normalize_response(payload: Any) -> Dict[str, Any]:
    if isinstance(payload, str):
        try:
            payload = json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError("响应是字符串，但不是合法 JSON。") from exc
    if not isinstance(payload, dict):
        raise RuntimeError(f"响应格式异常：期望 dict，实际为 {type(payload)}。")
    return payload


def _check_business_code(payload: Dict[str, Any]) -> Dict[str, Any]:
    code = payload.get("errorCode", payload.get("code"))
    if code is not None and str(code) not in SUCCESS_CODES:
        message = payload.get("errorMessage") or payload.get("message") or payload.get("msg") or "未知错误"
        sub_msg = payload.get("subMsg")
        if sub_msg:
            message = f"{message}: {sub_msg}"
        raise RuntimeError(f"接口返回错误：[{code}] {message}")
    return payload


def _clean_params(params: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not params:
        return {}
    return {key: value for key, value in params.items() if value is not None}


def _require(params: Dict[str, Any], names: Sequence[str], context: str) -> None:
    missing = [name for name in names if params.get(name) in (None, "", [])]
    if missing:
        raise ValueError(f"{context}缺少必要参数：{', '.join(missing)}。")


def _join_csv(value: Any) -> Any:
    if isinstance(value, (list, tuple, set)):
        return ",".join(str(item).strip() for item in value if str(item).strip())
    return value


def request_api(
    method: str,
    path: str,
    params: Optional[Dict[str, Any]] = None,
    json_body: Optional[Dict[str, Any]] = None,
    token: Optional[str] = None,
    user_id: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Call a position-analysis API endpoint."""
    url = urljoin(_get_base_url(base_url) + "/", path.lstrip("/"))
    try:
        response = requests.request(
            method.upper(),
            url,
            headers=_headers(token=token, user_id=user_id, api_key=api_key),
            params=_clean_params(params),
            json=_clean_params(json_body),
            timeout=TIMEOUT_SECONDS,
        )
        response.raise_for_status()
        return _check_business_code(_normalize_response(response.json()))
    except requests.exceptions.Timeout as exc:
        raise RuntimeError(f"请求超时（{TIMEOUT_SECONDS}秒）。") from exc
    except requests.exceptions.ConnectionError as exc:
        raise RuntimeError(f"连接失败：{exc}") from exc
    except requests.exceptions.HTTPError as exc:
        raise RuntimeError(_http_error_message(exc)) from exc
    except requests.exceptions.RequestException as exc:
        raise RuntimeError(f"请求异常：{exc}") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeError("响应不是合法 JSON。") from exc


def data_of(response_data: Dict[str, Any]) -> Any:
    return response_data.get("data") if isinstance(response_data, dict) and "data" in response_data else response_data


def call_endpoint(
    endpoint_name: str,
    params: Optional[Dict[str, Any]] = None,
    allow_write: bool = False,
    token: Optional[str] = None,
    user_id: Optional[str] = None,
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Call any endpoint defined in ENDPOINTS."""
    endpoint = ENDPOINTS.get(endpoint_name)
    if not endpoint:
        choices = ", ".join(sorted(ENDPOINTS))
        raise ValueError(f"未知接口 {endpoint_name}。可选接口：{choices}")
    if endpoint.get("write") and not allow_write:
        raise PermissionError(f"{endpoint_name} 是写操作接口，必须由用户明确要求后传 allow_write=True。")
    method = endpoint["method"].upper()
    payload = _clean_params(params)
    return request_api(
        method,
        endpoint["path"],
        params=payload if method == "GET" else None,
        json_body=payload if method != "GET" else None,
        token=token,
        user_id=user_id,
        api_key=api_key,
        base_url=base_url,
    )


def get_record_options(module: str = "持仓分析", **kwargs: Any) -> Dict[str, Any]:
    params = {"module": module}
    _require(params, ["module"], "查询用户操作记录")
    return call_endpoint("get_record_options", params, **kwargs)


def save_operate_record(record_options: Any, module: str = "持仓分析", **kwargs: Any) -> Dict[str, Any]:
    """Save user operation records. Requires explicit allow_write=True."""
    if isinstance(record_options, (dict, list)):
        record_options = json.dumps(record_options, ensure_ascii=False)
    params = {"module": module, "recordOptions": record_options}
    _require(params, ["module", "recordOptions"], "保存用户操作记录")
    return call_endpoint("save_operate_record", params, **kwargs)


def query_exchange_futures(
    module_type: Any = "1",
    main_cont: Optional[Any] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"moduleType": module_type, "mainCont": main_cont}
    return call_endpoint("query_exchange_futures", params, **kwargs)


def _walk_items(value: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from _walk_items(child)
    elif isinstance(value, list):
        for item in value:
            yield from _walk_items(item)


def find_futures(keyword: str, module_type: Any = "1", **kwargs: Any) -> List[Dict[str, Any]]:
    """Search futures tree by code/name-like fields."""
    if not keyword:
        raise ValueError("查询品种候选必须提供 keyword。")
    response = query_exchange_futures(module_type=module_type, **kwargs)
    data = data_of(response)
    keyword_text = str(keyword).strip().lower()
    # Current /bus/queryExchangeFutures品种 nodes use labelCode/labelName
    # (for example ZN/锌). Keep legacy aliases for older response shapes.
    code_fields = {
        "code", "futureCode", "varietyCode", "futrCode",
        "childCode", "parentCode", "labelCode",
    }
    name_fields = {
        "name", "label", "codeName", "futureName", "varietyName",
        "futrName", "exchangeName", "labelName",
    }
    results: List[Dict[str, Any]] = []
    seen: set = set()
    for item in _walk_items(data):
        text_parts = []
        for key in code_fields | name_fields:
            value = item.get(key)
            if value is not None:
                text_parts.append(str(value))
        haystack = " ".join(text_parts).lower()
        if keyword_text in haystack:
            identity = tuple((key, str(item.get(key))) for key in sorted(code_fields | name_fields) if item.get(key) is not None)
            if identity not in seen:
                seen.add(identity)
                results.append(item)
    return results


def query_seat_list(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("query_seat_list", **kwargs)


def code_capital_trend(date: Optional[str] = None, type_value: Optional[Any] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "type": type_value}
    return call_endpoint("code_capital_trend", params, **kwargs)


def get_trd_day(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("get_trd_day", **kwargs)


def find_seats(keyword: str, **kwargs: Any) -> List[Dict[str, Any]]:
    if not keyword:
        raise ValueError("查询席位候选必须提供 keyword。")
    response = query_seat_list(**kwargs)
    data = data_of(response)
    keyword_text = str(keyword).strip().lower()
    results: List[Dict[str, Any]] = []
    for item in _walk_items(data):
        values = " ".join(str(value) for value in item.values() if isinstance(value, (str, int, float)))
        if keyword_text in values.lower():
            results.append(item)
    return results


def get_contract_list(code: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code, "date": date}
    _require(params, ["code"], "查询合约列表")
    return call_endpoint("get_contract_list", params, **kwargs)


def get_total_position(code: str, date: Optional[str] = None, ct: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code, "ct": ct}
    _require(params, ["code"], "查询多空总持仓详情")
    return call_endpoint("get_total_position", params, **kwargs)


def get_position_detail(code: str, date: Optional[str] = None, ct: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code, "ct": ct}
    _require(params, ["code"], "查询龙虎榜持仓详情")
    return call_endpoint("get_position_detail", params, **kwargs)


def get_holding_detail(code: str, date: Optional[str] = None, ct: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    """Query total position detail and leaderboard position detail together."""
    return {
        "totalPositionDetail": get_total_position(code, date=date, ct=ct, **kwargs),
        "positionDetail": get_position_detail(code, date=date, ct=ct, **kwargs),
    }


def get_net_position_analysis(code: str, seats: Any, exchange: str, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code, "seat": _join_csv(seats), "exchange": exchange}
    _require(params, ["code", "seat", "exchange"], "查询净持仓分析")
    return call_endpoint("query_net_position", params, **kwargs)


def get_total_net_position(code: str, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code}
    _require(params, ["code"], "查询净持仓总量趋势")
    return call_endpoint("query_total_net_position", params, **kwargs)


def get_position_analysis(code: str, seats: Any, exchange: str, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code, "seat": _join_csv(seats), "exchange": exchange}
    _require(params, ["code", "seat", "exchange"], "查询持仓分析")
    return call_endpoint("query_position_analysis", params, **kwargs)


def get_total_position_analysis(code: str, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code}
    _require(params, ["code"], "查询多空总持仓分析")
    return call_endpoint("query_total_position_analysis", params, **kwargs)


def get_code_profit_loss(code: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code}
    _require(params, ["code"], "查询商品盈亏")
    return call_endpoint("query_goods_profit_loss", params, **kwargs)


def get_transaction_detail(code: str, date: Optional[str] = None, ct: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code, "ct": ct}
    _require(params, ["code"], "查询成交详情")
    return call_endpoint("query_transaction_detail", params, **kwargs)


def get_transaction_trend(code: str, date: Optional[str] = None, ct: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code, "ct": ct}
    _require(params, ["code"], "查询成交详情走势")
    return call_endpoint("get_total_transaction_detail", params, **kwargs)


def get_season_market_value(
    code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"code": code, "startDate": start_date, "endDate": end_date}
    _require(params, ["code"], "查询持仓季节市值")
    return call_endpoint("query_season_market_value", params, **kwargs)


def get_market_value(code: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code}
    _require(params, ["code"], "查询持仓市值")
    return call_endpoint("query_market_value", params, **kwargs)


def get_season_hold_trend(
    code: str,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"code": code, "startDate": start_date, "endDate": end_date}
    _require(params, ["code"], "查询持仓季节走势")
    return call_endpoint("get_season_hold_trend", params, **kwargs)


def get_hold_trend(code: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code}
    _require(params, ["code"], "查询持仓走势")
    return call_endpoint("get_hold_trend", params, **kwargs)


def get_seat_net_position_rank(code: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "code": code}
    _require(params, ["code"], "查询席位净持仓排行")
    return call_endpoint("get_seat_net_position_rank", params, **kwargs)


def get_position_list(code: str, seats: Any, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "codes": code, "seat": _join_csv(seats)}
    _require(params, ["codes", "seat"], "查询持仓列表")
    return call_endpoint("get_position_list", params, **kwargs)


def query_month_pact_codes(code: str, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code}
    _require(params, ["code"], "查询合约月份代码")
    return call_endpoint("query_month_pact_codes", params, **kwargs)


def get_history_position_volume(
    code: str,
    seat: str,
    month_cont: str,
    start_date: str,
    end_date: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"codes": code, "seat": seat, "monthCont": month_cont, "startDate": start_date, "endDate": end_date}
    _require(params, ["codes", "seat", "monthCont", "startDate"], "查询历史持仓量")
    return call_endpoint("history_position_volume", params, **kwargs)


def get_seat_profit_loss(
    seats: Any,
    sdate: Optional[str] = None,
    date: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"sdate": sdate, "date": date, "seat": _join_csv(seats)}
    _require(params, ["seat"], "查询席位盈亏")
    return call_endpoint("get_seat_profit_loss", params, **kwargs)


def get_position_structure(seats: Any, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "seat": _join_csv(seats)}
    _require(params, ["seat"], "查询持仓结构")
    return call_endpoint("get_position_structure", params, **kwargs)


def get_main_cont_trend(date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("get_main_cont_trend", {"date": date}, **kwargs)


def get_seat_analysis(seat: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"date": date, "seat": seat}
    _require(params, ["seat"], "查询席位分析")
    return call_endpoint("get_seat_analysis", params, **kwargs)


def get_code_seat_rank(code: str, ct: str, date: Optional[str] = None, **kwargs: Any) -> Dict[str, Any]:
    params = {"code": code, "ct": ct, "date": date}
    _require(params, ["code", "ct"], "查询品种合约席位排行")
    return call_endpoint("code_seat_rank", params, **kwargs)


def get_cftc_module(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("get_cftc_module", **kwargs)


def query_trader_user_info(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("query_trader_user_info", **kwargs)


def update_cfct_code_trader_user(cfct_code_traders: List[Dict[str, Any]], **kwargs: Any) -> Dict[str, Any]:
    """Save CFTI custom trader config. Requires explicit allow_write=True."""
    params = {"cfctCodeTraders": cfct_code_traders}
    _require(params, ["cfctCodeTraders"], "保存 CFTI 自定义交易者配置")
    return call_endpoint("update_cfct_code_trader_user", params, **kwargs)


def delete_trader_user(**kwargs: Any) -> Dict[str, Any]:
    """Restore default CFTI trader config. Requires explicit allow_write=True."""
    return call_endpoint("delete_trader_user", **kwargs)


def query_user_config_variety(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("query_user_config_variety", **kwargs)


def query_cftc_future_info(**kwargs: Any) -> Dict[str, Any]:
    return call_endpoint("query_cftc_future_info", **kwargs)


def get_code_trader_net_position(
    code: str,
    module: Any,
    date: Any = "-1",
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"code": code, "date": date, "module": module}
    _require(params, ["code", "module"], "查询品种交易者净持仓")
    return call_endpoint("get_code_trader_net_position", params, **kwargs)


def get_history_code_trader_net_position(
    code: str,
    module: Any,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    **kwargs: Any,
) -> Dict[str, Any]:
    params = {"startDate": start_date, "endDate": end_date, "code": code, "module": module}
    _require(params, ["code", "module"], "查询历史品种交易者净持仓")
    return call_endpoint("get_history_code_trader_net_position", params, **kwargs)


def list_endpoint_names() -> List[str]:
    return sorted(ENDPOINTS.keys())
def _run_cli() -> int:
    """Run one public API helper without generating inline Python code."""
    import argparse
    import inspect
    import sys

    parser = argparse.ArgumentParser(description="Call a public helper from this skill.")
    parser.add_argument("function", nargs="?", help="Public function name from get_data.py")
    parser.add_argument("--kwargs-json", default="{}", help="JSON object passed as keyword arguments")
    parser.add_argument("--list", action="store_true", help="List callable public helpers")
    args = parser.parse_args()

    public_helpers = {
        name: value
        for name, value in globals().items()
        if not name.startswith("_")
        and inspect.isfunction(value)
        and value.__module__ == __name__
    }
    if args.list:
        print(json.dumps(sorted(public_helpers), ensure_ascii=False, indent=2))
        return 0
    if not args.function or args.function not in public_helpers:
        print(json.dumps({"error": "unknown_function", "available": sorted(public_helpers)}, ensure_ascii=False), file=sys.stderr)
        return 2
    try:
        kwargs = json.loads(args.kwargs_json)
        if not isinstance(kwargs, dict):
            raise ValueError("--kwargs-json must decode to a JSON object")
        result = public_helpers[args.function](**kwargs)
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    except Exception as exc:
        print(json.dumps({"error": type(exc).__name__, "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(_run_cli())
