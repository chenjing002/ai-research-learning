#!/usr/bin/env python3
"""Read ten years of consolidated A-share statements from the existing BME snapshot."""
from __future__ import annotations

import argparse
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
import json
import math
import os
from pathlib import Path
import re
import sys
from zoneinfo import ZoneInfo

DEFAULT_DB = Path.home() / "Desktop/business-model-explorer/data/bme.duckdb"
STATEMENTS = {"balancesheet": "资产负债表", "income": "利润表", "cashflow": "现金流量表"}
DOCS = {"balancesheet": 36, "income": 33, "cashflow": 44}
META = {"ts_code", "ann_date", "f_ann_date", "end_date", "report_type", "comp_type",
        "end_type", "update_flag"}
TOOL = {
    "type": "function", "name": "get_financial_statements",
    "description": "按A股代码或准确简称读取最近十个完整会计年度的合并三表。返回公司所属行业company.industry（可用于同业分组）、本地快照原始字段、单位、来源、缺年及校验；非实时数据，非逐项年报核验。",
    "parameters": {"type": "object", "properties": {
        "company": {"type": "string", "description": "六位股票代码、带SH/SZ/BJ后缀代码，或准确股票简称"},
        "end_year": {"type": ["integer", "null"], "description": "末年，默认上一自然年；固定返回该年及之前九年"}},
        "required": ["company"], "additionalProperties": False},
}


class ToolError(ValueError):
    def __init__(self, code, message, **details):
        super().__init__(message)
        self.payload = {"status": "error", "code": code, "message": message, **details}


def query_rows(con, sql, params=()):
    cursor = con.execute(sql, params)
    return [dict(zip([c[0] for c in cursor.description], row)) for row in cursor.fetchall()]


def resolve_company(con, company):
    if not isinstance(company, str) or not company.strip():
        raise ToolError("invalid_company", "请输入股票代码或准确简称。")
    q = company.strip()
    # Never infer exchange from the first digit or silently choose a fuzzy match.
    rows = query_rows(con, "SELECT DISTINCT ts_code, symbol, name, list_date, list_status, "
                      "nullif(trim(industry), '') AS industry "
                      "FROM raw_stock_basic WHERE upper(ts_code)=? OR symbol=? OR name=?",
                      [q.upper(), q, q])
    if len(rows) == 1:
        if not re.fullmatch(r"\d{6}\.(SH|SZ|BJ)", rows[0]["ts_code"]):
            raise ToolError("unsupported_market", "目前只支持沪深北A股。")
        return rows[0]
    candidates = rows or query_rows(con, "SELECT DISTINCT ts_code, name FROM raw_stock_basic "
                                   "WHERE contains(name, ?) ORDER BY ts_code LIMIT 20", [q])
    raise ToolError("ambiguous_company" if len(rows) > 1 else "company_not_found",
                    "未找到唯一精确匹配，请使用准确简称或当前股票代码。", candidates=candidates)


def valid_date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{8}", value):
        return False
    try:
        datetime.strptime(value, "%Y%m%d")
        return True
    except ValueError:
        return False


def choose_rows(rows, today):
    """Same revision ordering as BME. Never coalesce cells across different versions."""
    groups, issues = {}, []
    for row in rows:
        period = row["end_date"]
        disclosure = row.get("f_ann_date") or row.get("ann_date")
        if not valid_date(disclosure) or not period <= disclosure <= today:
            issues.append({"code": "invalid_disclosure_date", "end_date": period,
                           "row_hash": row.get("_row_hash"), "disclosure_date": disclosure})
            continue
        groups.setdefault(period, []).append(row)

    def rank(row):
        return (str(row.get("update_flag") or "0"),
                row.get("f_ann_date") or row.get("ann_date") or "",
                row.get("_fetched_at") or "")

    selected = []
    for period, versions in sorted(groups.items()):
        versions.sort(key=lambda r: (rank(r), r.get("_row_hash") or ""), reverse=True)
        winner = dict(versions[0])
        tied = [r for r in versions if rank(r) == rank(winner)]
        values = {json.dumps({k: v for k, v in r.items() if not k.startswith("_")},
                             sort_keys=True, default=str) for r in tied}
        if len(values) > 1:
            issues.append({"code": "conflicting_versions", "end_date": period,
                           "row_hashes": [r.get("_row_hash") for r in tied]})
            continue  # An arbitrary hash must never settle a numerical disagreement.
        winner["_available_versions"] = len(versions)
        selected.append(winner)
    return selected, issues


def check_identity(name, period, terms):
    """terms = (qualified field, signed coefficient, raw value); null is never zero."""
    missing = [key for key, _, value in terms if value is None]
    result = {"name": name, "end_date": period}
    if missing:
        return {**result, "status": "unavailable", "missing_fields": missing}
    residual = sum(Decimal(str(value)) * sign for _, sign, value in terms)
    return {**result, "status": "pass" if abs(residual) <= Decimal("1") else "fail",
            "residual_yuan": float(residual), "tolerance_yuan": 1}


def validate_statements(statements, periods):
    checks = []
    indexed = {s: {r["end_date"]: r for r in rows} for s, rows in statements.items()}
    for period in periods:
        b, i, c = (indexed[s].get(period, {}) for s in ("balancesheet", "income", "cashflow"))
        identities = [
            ("assets_equal_liabilities_plus_equity", [("balancesheet.total_assets", 1, b.get("total_assets")),
             ("balancesheet.total_liab", -1, b.get("total_liab")),
             ("balancesheet.total_hldr_eqy_inc_min_int", -1, b.get("total_hldr_eqy_inc_min_int"))]),
            ("profit_after_tax", [("income.total_profit", 1, i.get("total_profit")),
             ("income.income_tax", -1, i.get("income_tax")), ("income.n_income", -1, i.get("n_income"))]),
            ("cash_movement", [("cashflow.n_cashflow_act", 1, c.get("n_cashflow_act")),
             ("cashflow.n_cashflow_inv_act", 1, c.get("n_cashflow_inv_act")),
             ("cashflow.n_cash_flows_fnc_act", 1, c.get("n_cash_flows_fnc_act")),
             ("cashflow.eff_fx_flu_cash", 1, c.get("eff_fx_flu_cash")),
             ("cashflow.n_incr_cash_cash_equ", -1, c.get("n_incr_cash_cash_equ"))]),
            ("cash_opening_plus_change_equals_closing", [
             ("cashflow.c_cash_equ_beg_period", 1, c.get("c_cash_equ_beg_period")),
             ("cashflow.n_incr_cash_cash_equ", 1, c.get("n_incr_cash_cash_equ")),
             ("cashflow.c_cash_equ_end_period", -1, c.get("c_cash_equ_end_period"))]),
            ("income_matches_cashflow_net_profit", [("income.n_income", 1, i.get("n_income")),
             ("cashflow.net_profit", -1, c.get("net_profit"))]),
        ]
        checks.extend(check_identity(name, period, terms) for name, terms in identities)
    return checks


def get_financial_statements(company: str, end_year: int | None = None, *, db_path=None) -> dict:
    """Agent callable. db_path is host configuration, not a model-supplied tool argument."""
    import duckdb

    today = datetime.now(ZoneInfo("America/Los_Angeles")).date()
    end_year = today.year - 1 if end_year is None else end_year
    if type(end_year) is not int or not 2000 <= end_year < today.year:
        raise ToolError("invalid_end_year", "末年必须是2000年至上一自然年之间的整数。")
    path = Path(db_path or os.environ.get("BME_DUCKDB", DEFAULT_DB)).expanduser().resolve()
    if not path.is_file():
        raise ToolError("database_not_found", "找不到本地BME数据库，请配置BME_DUCKDB。", path=str(path))
    periods = [f"{y}1231" for y in range(end_year - 9, end_year + 1)]
    statements, fields, issues, coverage = {}, {}, [], {}
    with duckdb.connect(str(path), read_only=True) as con:
        company_info = resolve_company(con, company)
        for statement in STATEMENTS:
            table = f"raw_{statement}"  # fixed allowlist, no user SQL identifiers
            raw = query_rows(con, f"SELECT * FROM {table} WHERE ts_code=? AND report_type='1' "
                             "AND end_date BETWEEN ? AND ? AND right(end_date,4)='1231'",
                             [company_info["ts_code"], periods[0], periods[-1]])
            selected, problems = choose_rows(raw, today.strftime("%Y%m%d"))
            issues.extend({"statement": statement, **p} for p in problems)
            for row in selected:
                for key, value in row.items():
                    if isinstance(value, float) and not math.isfinite(value):
                        row[key] = None
                        issues.append({"code": "nonfinite_value", "statement": statement,
                                       "end_date": row["end_date"], "field": key})
                if not all(row.get(k) for k in ("_row_hash", "_source_url", "_fetched_at")):
                    issues.append({"code": "missing_provenance", "statement": statement,
                                   "end_date": row["end_date"]})
            statements[statement] = selected
            missing = sorted(set(periods) - {r["end_date"] for r in selected})
            coverage[statement] = {"rows": len(selected), "missing_periods": missing}
            # All numeric vendor columns are retained, including fields not in the derived mapping.
            columns = query_rows(con, f"DESCRIBE {table}")
            fields[statement] = {r["column_name"]: {
                "unit": "shares" if r["column_name"] == "total_share" else
                        "CNY_yuan_per_share" if r["column_name"] in ("basic_eps", "diluted_eps") else "CNY_yuan"
            } for r in columns if r["column_name"] not in META and not r["column_name"].startswith("_")}

    checks = validate_statements(statements, periods)
    counts = dict(Counter(c["status"] for c in checks))
    complete = all(not c["missing_periods"] for c in coverage.values())
    status = "incomplete" if not complete else "needs_review" if issues or counts.get("fail") or counts.get("unavailable") else "ok"
    fetch_times = [r["_fetched_at"] for rows in statements.values() for r in rows if r.get("_fetched_at")]
    warnings = ["仅查询本地快照，未联网刷新；抓取时间不代表已覆盖所有后续更正。",
                "仅report_type=1合并年报；未混入母公司、单季报表或report_type=4追溯调整比较数。",
                "校验通过仅代表所列勾稽关系成立，不等于全部科目已经与交易所年报逐项核实。",
                "null表示上游未提供，不能当作0；ebit、ebitda、free_cashflow为供应商派生字段。"]
    return {"status": status, "company": company_info,
            "requested_years": list(range(end_year - 9, end_year + 1)),
            "basis": "consolidated", "frequency": "annual",
            "period_kind": {"balancesheet": "point", "income": "full_year", "cashflow": "full_year"},
            "source": {"kind": "local_snapshot", "database": str(path),
                       "schema": "Tushare-compatible; actual source is each row's _source_url",
                       "retrieved_at": datetime.now(timezone.utc).isoformat(),
                       "selected_rows_fetched_at_min": min(fetch_times, default=None),
                       "selected_rows_fetched_at_max": max(fetch_times, default=None),
                       "primary_filings_verified": False,
                       "revision_policy": "update_flag DESC, disclosure_date DESC, _fetched_at DESC; conflicts rejected",
                       "field_docs": {s: f"https://tushare.pro/document/2?doc_id={d}" for s, d in DOCS.items()}},
            "coverage": coverage, "fields": fields, "statements": statements,
            "validation": {"counts": counts, "checks": checks, "issues": issues}, "warnings": warnings}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("company", nargs="?")
    parser.add_argument("--end-year", type=int)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--out", type=Path, help="Write full JSON; print a compact summary")
    parser.add_argument("--schema", action="store_true", help="Print Agent function tool definition")
    args = parser.parse_args()
    if args.schema:
        print(json.dumps(TOOL, ensure_ascii=False, indent=2))
        return 0
    if not args.company:
        parser.error("company is required")
    try:
        import duckdb
        result = get_financial_statements(args.company, args.end_year, db_path=args.db)
        if args.out:
            output = args.out.expanduser().resolve()
            source = Path(result["source"]["database"])
            if output == source or (output.exists() and output.samefile(source)):
                raise ToolError("invalid_output", "输出路径不能覆盖源数据库。")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            result = {k: result[k] for k in ("status", "company", "requested_years", "coverage", "warnings")} | {
                "validation_counts": result["validation"]["counts"], "output": str(output)}
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0 if result["status"] == "ok" else 2
    except ToolError as exc:
        print(json.dumps(exc.payload, ensure_ascii=False))
        return 1
    except (ImportError, OSError) as exc:
        print(json.dumps({"status": "error", "code": "environment_error", "message": str(exc)}, ensure_ascii=False))
        return 1
    except duckdb.Error as exc:
        print(json.dumps({"status": "error", "code": "database_error", "message": str(exc)}, ensure_ascii=False))
        return 1


if __name__ == "__main__":
    sys.exit(main())
