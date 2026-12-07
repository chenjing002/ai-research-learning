#!/usr/bin/env python3
"""把房地产公司十年三表整理成“资金循环”数据，并注入 operating_system_template.html。

输入：financial_statements.py 写出的 output/<代码>.json（2016–2025）与
output/<代码>_to2015.json（只取 2015 年末资产负债表作期初余额）。
输出：output/operating_system_data.json 与 output/operating_system.html。

金额统一换算为亿元（原始单位元 ÷ 1e8），只做分组与比率，不改上游数值。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output"
COMPANIES = ["000002", "600048", "001979", "600383", "600606", "000069", "000402"]
YI = 1e8

# 资产端：资金被放进了哪些“容器”。fields 为求和字段；alt 为新旧准则字段缺失时的替代口径。
ASSET_GROUPS = [
    ("inv", "存货（土地+在建+现房）", [["inventories"]]),
    ("cash", "货币资金", [["money_cap"]]),
    ("jv_loan", "其他应收款（合作方往来等）", [["oth_rcv_total"], ["oth_receiv", "int_receiv", "div_receiv"]]),
    ("jv_eq", "长期股权投资（联营合营）", [["lt_eqt_invest"]]),
    ("ip", "投资性房地产", [["invest_real_estate"]]),
    ("prepay", "预付款项（多为土地款）", [["prepayment"]]),
    ("opa", "自持经营资产（固定/在建/无形/使用权/商誉等）", None),
    ("recv", "应收账款与合同资产", None),
]
SOURCE_GROUPS = [
    ("cust", "客户预付（合同负债+预收）", [["contract_liab", "adv_receipts"]]),
    ("supp", "应付票据及账款（建安供应商）", [["accounts_pay"], ["acct_payable", "notes_payable"]]),
    ("othpay", "其他应付款（合作方往来等）", [["oth_pay_total"], ["oth_payable", "int_payable", "div_payable"]]),
    ("tax", "应交税费（含土增税）", [["taxes_payable"]]),
    ("debt", "有息负债", [["st_borr", "non_cur_liab_due_1y", "st_bonds_payable", "lt_borr", "bond_payable", "lease_liab"]]),
    ("mi", "少数股东权益（合作方资本）", [["minority_int"]]),
    ("eq", "归母股东权益", [["total_hldr_eqy_exc_min_int"]]),
]
# 各分组展开时显示的原始字段（亿元），便于下钻核对。
DETAIL = {
    "inv": ["inventories"], "cash": ["money_cap"],
    "jv_loan": ["oth_rcv_total", "oth_receiv", "int_receiv", "div_receiv"],
    "jv_eq": ["lt_eqt_invest"], "ip": ["invest_real_estate"], "prepay": ["prepayment"],
    "opa": ["fix_assets_total", "fix_assets", "cip_total", "cip", "intan_assets", "use_right_assets",
            "lt_amor_exp", "goodwill"],
    "recv": ["accounts_receiv_bill", "accounts_receiv", "notes_receiv", "contract_assets", "lt_rec"],
    "cust": ["contract_liab", "adv_receipts"],
    "supp": ["accounts_pay", "acct_payable", "notes_payable"],
    "othpay": ["oth_pay_total", "oth_payable", "int_payable", "div_payable"],
    "tax": ["taxes_payable"],
    "debt": ["st_borr", "non_cur_liab_due_1y", "st_bonds_payable", "lt_borr", "bond_payable", "lease_liab"],
    "mi": ["minority_int"],
    "eq": ["total_hldr_eqy_exc_min_int", "oth_eqt_tools", "cap_rese", "surplus_rese", "undistr_porfit"],
    "other_a": ["oth_cur_assets", "defer_tax_assets", "oth_nca", "trad_asset", "oth_eq_invest", "oth_illiq_fin_assets"],
    "other_l": ["oth_cur_liab", "oth_ncl", "lt_payable", "estimated_liab", "defer_tax_liab",
                               "payroll_payable"],
}


def val(row, field):
    v = row.get(field)
    return None if v is None else float(v)


def pick(row, options):
    """第一个至少有一个非空字段的口径；全部为空返回 None（不当作 0）。"""
    for fields in options:
        vals = [val(row, f) for f in fields]
        if any(v is not None for v in vals):
            return sum(v for v in vals if v is not None)
    return None


def first(row, *fields):
    for f in fields:
        if val(row, f) is not None:
            return val(row, f)
    return None


def nz(*vals):
    return sum(v for v in vals if v is not None)


def balance(b):
    a = {k: pick(b, opts) for k, _, opts in ASSET_GROUPS if opts}
    a["opa"] = nz(first(b, "fix_assets_total", "fix_assets"), first(b, "cip_total", "cip"),
                  val(b, "intan_assets"), val(b, "use_right_assets"), val(b, "lt_amor_exp"),
                  val(b, "goodwill"), val(b, "produc_bio_assets"))
    a["recv"] = nz(first(b, "accounts_receiv_bill") if val(b, "accounts_receiv_bill") is not None
                   else nz(val(b, "accounts_receiv"), val(b, "notes_receiv")),
                   val(b, "contract_assets"), val(b, "lt_rec"))
    ta = val(b, "total_assets")
    a["other_a"] = ta - nz(*a.values())
    s = {k: pick(b, opts) for k, _, opts in SOURCE_GROUPS}
    tl = val(b, "total_liab")
    s["other_l"] = tl - nz(s["cust"], s["supp"], s["othpay"], s["tax"], s["debt"])
    debt_st = nz(val(b, "st_borr"), val(b, "non_cur_liab_due_1y"), val(b, "st_bonds_payable"))
    return {**{k: (v or 0) / YI for k, v in a.items()}, **{k: (v or 0) / YI for k, v in s.items()},
            "ta": ta / YI, "tl": tl / YI, "debt_st": debt_st / YI,
            "perp": (val(b, "oth_eqt_tools") or 0) / YI,
            "resid_check": (ta - tl - nz(s["mi"], s["eq"])) / YI}


def income(i, c):
    g = lambda r, f: (val(r, f) or 0) / YI
    rev = g(i, "revenue")
    cogs = g(i, "oper_cost")
    # 减值取现金流量表补充资料（损失为正），避免利润表新旧格式正负号不一致。
    impair = g(c, "prov_depr_assets") + g(c, "credit_impa_loss")
    sga = g(i, "sell_exp") + g(i, "admin_exp") + g(i, "rd_exp")
    d = {"rev": rev, "cogs": cogs, "gp": rev - cogs, "tax_sur": g(i, "biz_tax_surchg"), "sga": sga,
         "fin": g(i, "fin_exp"), "int_exp": g(i, "fin_exp_int_exp"), "impair": impair,
         "inv_inc": g(i, "invest_income"), "fv": g(i, "fv_value_chg_gain"),
         # 上游未提供时保留 None，不当作 0。
         "jv_inc": None if val(i, "ass_invest_income") is None else g(i, "ass_invest_income"),
         "op": g(i, "operate_profit"), "pretax": g(i, "total_profit"), "it": g(i, "income_tax"),
         "ni": g(i, "n_income"), "ni_p": g(i, "n_income_attr_p"), "ni_m": g(i, "minority_gain")}
    d["other_pl"] = d["op"] - (d["gp"] - d["tax_sur"] - sga - d["fin"] - impair + d["inv_inc"] + d["fv"])
    return d


GAP_FIELDS = {"income": ["revenue", "oper_cost", "biz_tax_surchg", "invest_income", "ass_invest_income", "operate_profit",
                         "n_income_attr_p", "minority_gain"],
              "cashflow": ["c_fr_sale_sg", "c_paid_goods_s", "c_recp_borrow", "c_prepay_amt_borr", "c_pay_dist_dpcp_int_exp",
                           "n_incr_cash_cash_equ", "prov_depr_assets"]}


def gaps(st, years):
    """本页用到、但上游为空的字段，逐年列出。"""
    return [{"year": y, "statement": s, "field": f} for y in years for s, fs in GAP_FIELDS.items()
            for f in fs if val(st[s][y], f) is None]


def cashflow(c):
    g = lambda f: (val(c, f) or 0) / YI
    d = {"sale_cash": g("c_fr_sale_sg"), "goods_paid": g("c_paid_goods_s"), "tax_paid": g("c_paid_for_taxes"),
         "staff_paid": g("c_paid_to_for_empl"), "oth_op_in": g("c_fr_oth_operate_a"),
         "oth_op_out": g("oth_cash_pay_oper_act"), "cfo": g("n_cashflow_act"),
         "capex": g("c_pay_acq_const_fiolta"), "inv_out": g("c_paid_invest"),
         "inv_in": g("c_disp_withdrwl_invest") + g("c_recp_return_invest"),
         "inv_oth_in": g("oth_recp_ral_inv_act"), "inv_oth_out": g("oth_pay_ral_inv_act"), "cfi": g("n_cashflow_inv_act"),
         "mi_in": g("incl_cash_rec_saims"), "eq_in": g("c_recp_cap_contrib") - g("incl_cash_rec_saims"),
         "borrow": g("c_recp_borrow") + g("proc_issue_bonds"), "repay": g("c_prepay_amt_borr"),
         "div_int": g("c_pay_dist_dpcp_int_exp"), "div_mi": g("incl_dvd_profit_paid_sc_ms"),
         "fin_oth_in": g("oth_cash_recp_ral_fnc_act"), "fin_oth_out": g("oth_cashpay_ral_fnc_act"),
         "cff": g("n_cash_flows_fnc_act"), "cash_end": g("c_cash_equ_end_period"),
         "disp": g("n_recp_disp_fiolta") + g("n_recp_disp_sobu"), "acq_sub": g("n_disp_subs_oth_biz"),
         "d_cash": g("n_incr_cash_cash_equ"), "fx": g("eff_fx_flu_cash")}
    d["oth_op_net"] = d["cfo"] - (d["sale_cash"] - d["goods_paid"] - d["tax_paid"] - d["staff_paid"])
    return d


def ratio(a, b):
    return None if b in (None, 0) or a is None else a / b


def ratios(bs, prev, pl, cf):
    avg = lambda k: (bs[k] + prev[k]) / 2 if prev else None
    eq_all = bs["eq"] + bs["mi"]
    r = {
        "gm": ratio(pl["gp"], pl["rev"]),
        "gm_net": ratio(pl["gp"] - pl["tax_sur"], pl["rev"]),
        "npm": ratio(pl["ni"], pl["rev"]),
        "roe": ratio(pl["ni_p"], avg("eq")),
        "turn": ratio(pl["rev"], avg("ta")),
        "mult": ratio(avg("ta"), (bs["eq"] + bs["mi"] + prev["eq"] + prev["mi"]) / 2 if prev else None),
        "inv_years": ratio(avg("inv"), pl["cogs"]),
        "cust_cover": ratio(bs["cust"], bs["inv"]),
        "backlog": ratio(bs["cust"], pl["rev"]),
        "collect": ratio(cf["sale_cash"], pl["rev"]),
        "reinvest": ratio(cf["goods_paid"], cf["sale_cash"]),
        "opm": ratio(bs["cust"] + bs["supp"] + bs["othpay"] + bs["tax"], bs["ta"]),
        "debt_ta": ratio(bs["debt"], bs["ta"]),
        "net_gear": ratio(bs["debt"] - bs["cash"], eq_all),
        "cash_st": ratio(bs["cash"], bs["debt_st"]),
        "adj_lev": ratio(bs["tl"] - bs["cust"], bs["ta"] - bs["cust"]),
        "mi_share": ratio(bs["mi"], eq_all),
        "mi_profit": ratio(pl["ni_m"], pl["ni"]) if pl["ni"] > 0 else None,
        "jv_exp": ratio(bs["jv_loan"] + bs["jv_eq"], bs["ta"]),
        "jv_ret": ratio(pl["jv_inc"], avg("jv_eq")),
        "hold": ratio(bs["ip"] + bs["opa"], bs["ta"]),
        "impair_rev": ratio(pl["impair"], pl["rev"]),
        "int_cover": ratio(pl["pretax"] + pl["int_exp"], pl["int_exp"]) if pl["int_exp"] else None,
    }
    return r


def attention(years, bs):
    """每个资产负债表分组：平均占比、峰值占比、扩张期与收缩期对总资产变化的贡献。"""
    tas = [bs[y]["ta"] for y in years]
    peak = years[tas.index(max(tas))]
    first_y, last_y = years[0], years[-1]
    out = {}
    for key in [k for k, _, _ in ASSET_GROUPS] + ["other_a"] + [k for k, _, _ in SOURCE_GROUPS] + ["other_l"]:
        shares = [bs[y][key] / bs[y]["ta"] for y in years]
        d_up = bs[peak]["ta"] - bs[first_y]["ta"]
        d_dn = bs[last_y]["ta"] - bs[peak]["ta"]
        # 总资产变化不足期初 5% 时，“贡献度”分母太小，不计算。
        floor = 0.05 * bs[first_y]["ta"]
        out[key] = {"avg_share": sum(shares) / len(shares), "max_share": max(shares),
                    "first_share": shares[0], "last_share": shares[-1],
                    "up_contrib": ratio(bs[peak][key] - bs[first_y][key], d_up) if abs(d_up) >= floor else None,
                    "down_contrib": ratio(bs[last_y][key] - bs[peak][key], d_dn) if abs(d_dn) >= floor else None}
    return {"peak_year": peak, "items": out}


def load_company(code):
    full = json.loads((OUT / f"{code}.json").read_text(encoding="utf-8"))
    early = json.loads((OUT / f"{code}_to2015.json").read_text(encoding="utf-8"))
    st = {s: {r["end_date"][:4]: r for r in rows} for s, rows in full["statements"].items()}
    years = sorted(st["balancesheet"])
    b2015 = next(r for r in early["statements"]["balancesheet"] if r["end_date"] == "20151231")
    bs = {y: balance(st["balancesheet"][y]) for y in years}
    prev = {"2015": balance(b2015)}
    pl = {y: income(st["income"][y], st["cashflow"][y]) for y in years}
    cf = {y: cashflow(st["cashflow"][y]) for y in years}
    rt = {y: ratios(bs[y], bs.get(str(int(y) - 1)) or prev.get(str(int(y) - 1)), pl[y], cf[y]) for y in years}
    detail = {y: {k: {f: round(val(st["balancesheet"][y], f) / YI, 2) for f in fs
                      if val(st["balancesheet"][y], f) is not None} for k, fs in DETAIL.items()} for y in years}
    rnd = lambda d: {k: (round(v, 4) if isinstance(v, float) else v) for k, v in d.items()}
    return {
        "code": full["company"]["ts_code"], "name": full["company"]["name"],
        "industry": full["company"]["industry"], "status": full["status"],
        "validation": full["validation"]["counts"],
        "fetched_at": full["source"]["selected_rows_fetched_at_max"],
        "years": years,
        "bs": {y: rnd(bs[y]) for y in years}, "bs2015": rnd(prev["2015"]),
        "pl": {y: rnd(pl[y]) for y in years}, "cf": {y: rnd(cf[y]) for y in years},
        "ratios": {y: rnd(rt[y]) for y in years}, "detail": detail,
        "attention": attention(years, bs), "gaps": gaps(st, years),
        "hashes": {y: {s: st[s][y]["_row_hash"] for s in st} for y in years},
        "ann_dates": {y: st["balancesheet"][y].get("f_ann_date") or st["balancesheet"][y].get("ann_date")
                      for y in years},
    }


def main():
    data = {"unit": "亿元（原始元 ÷ 1e8）",
            "groups": {"assets": [[k, n] for k, n, _ in ASSET_GROUPS] + [["other_a", "其他资产"]],
                       "sources": [[k, n] for k, n, _ in SOURCE_GROUPS[:5]] + [["other_l", "其他负债"]]
                       + [[k, n] for k, n, _ in SOURCE_GROUPS[5:]]},
            "companies": [load_company(c) for c in COMPANIES]}
    for c in data["companies"]:
        bad = [y for y in c["years"] if abs(c["bs"][y]["resid_check"]) > 0.01]
        assert not bad, f"{c['name']} 资产≠负债+权益: {bad}"
    (OUT / "operating_system_data.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    template = (ROOT / "operating_system_template.html").read_text(encoding="utf-8")
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    html = template.replace("/*__DATA__*/null", payload)
    (OUT / "operating_system.html").write_text(html, encoding="utf-8")
    print(f"wrote {OUT / 'operating_system.html'} ({len(html) / 1024:.0f} KB)")


if __name__ == "__main__":
    main()
