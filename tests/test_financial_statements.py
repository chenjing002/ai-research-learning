import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import duckdb

from financial_statements import (STATEMENTS, ToolError, choose_rows,
                                  get_financial_statements)


class FinancialStatementsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db = Path(self.temp.name) / "test.duckdb"
        with duckdb.connect(str(self.db)) as con:
            con.execute("CREATE TABLE raw_stock_basic(ts_code VARCHAR,symbol VARCHAR,name VARCHAR,list_date VARCHAR,list_status VARCHAR,industry VARCHAR)")
            con.execute("INSERT INTO raw_stock_basic VALUES ('600519.SH','600519','贵州茅台','20010827','L','白酒'),"
                        "('000001.SZ','000001','平安银行','19910403','L','银行'),"
                        "('601318.SH','601318','中国平安','20070301','L','保险')")
            for s in STATEMENTS:
                con.execute(f"CREATE TABLE raw_{s}(ts_code VARCHAR,end_date VARCHAR,ann_date VARCHAR,"
                            "f_ann_date VARCHAR,report_type VARCHAR,update_flag VARCHAR,"
                            "_fetched_at VARCHAR,_row_hash VARCHAR,_source_url VARCHAR,"
                            "total_assets DOUBLE,total_liab DOUBLE,total_hldr_eqy_inc_min_int DOUBLE,"
                            "total_profit DOUBLE,income_tax DOUBLE,n_income DOUBLE,net_profit DOUBLE,"
                            "n_cashflow_act DOUBLE,n_cashflow_inv_act DOUBLE,n_cash_flows_fnc_act DOUBLE,"
                            "eff_fx_flu_cash DOUBLE,n_incr_cash_cash_equ DOUBLE,c_cash_equ_beg_period DOUBLE,"
                            "c_cash_equ_end_period DOUBLE,basic_eps DOUBLE,total_share DOUBLE,revenue DOUBLE)")
                for year in range(2015, 2025):
                    con.execute(f"INSERT INTO raw_{s} VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                                ['600519.SH', f'{year}1231', f'{year+1}0401', f'{year+1}0401', '1', '0',
                                 '2025-06-01T00:00:00+00:00', f'{s}-{year}', 'https://example.test',
                                 100, 40, 60, 20, 5, 15, 15, 30, -10, -5, 0, 15, 25, 40, 1.5, 1000, None])

    def get(self, company='600519', **kwargs):
        return get_financial_statements(company, end_year=2024, db_path=self.db, **kwargs)

    def change(self, sql):
        with duckdb.connect(str(self.db)) as con:
            con.execute(sql)

    def test_full_ten_years_and_units(self):
        r = self.get()
        self.assertEqual(r['status'], 'ok')
        self.assertEqual(r['requested_years'], list(range(2015, 2025)))
        self.assertEqual(r['validation']['counts'], {'pass': 50})
        self.assertEqual(r['fields']['income']['basic_eps']['unit'], 'CNY_yuan_per_share')
        self.assertEqual(r['fields']['balancesheet']['total_share']['unit'], 'shares')
        self.assertIsNone(r['statements']['income'][0]['revenue'])
        json.dumps(r, allow_nan=False)

    def test_code_name_and_suffix_resolve_same_company(self):
        for q in ['600519', '600519.sh', ' 贵州茅台 ']:
            self.assertEqual(self.get(q)['company']['ts_code'], '600519.SH')

    def test_fuzzy_name_does_not_pick_a_company(self):
        for q in ['茅台', '平安', "' OR 1=1 --", '600519.SZ', '']:
            with self.subTest(q=q), self.assertRaises(ToolError):
                self.get(q)

    def test_missing_year_does_not_shift_window(self):
        self.change("DELETE FROM raw_cashflow WHERE end_date='20181231'")
        r = self.get()
        self.assertEqual(r['status'], 'incomplete')
        self.assertEqual(r['coverage']['cashflow']['missing_periods'], ['20181231'])
        self.assertEqual(r['requested_years'][0], 2015)

    def test_parent_and_quarterly_rows_excluded(self):
        self.change("INSERT INTO raw_income SELECT * REPLACE ('6' AS report_type, 999 AS n_income) FROM raw_income")
        self.change("INSERT INTO raw_income SELECT * REPLACE ('20240930' AS end_date) FROM raw_income LIMIT 1")
        self.assertEqual(self.get()['validation']['counts'], {'pass': 50})

    def test_preferred_revision_and_no_cell_backfill(self):
        self.change("INSERT INTO raw_income SELECT * REPLACE ('1' AS update_flag, 'new' AS _row_hash, NULL AS income_tax) FROM raw_income WHERE end_date='20241231'")
        r = self.get()
        self.assertEqual(r['statements']['income'][-1]['_row_hash'], 'new')
        self.assertIsNone(r['statements']['income'][-1]['income_tax'])
        self.assertEqual(r['status'], 'needs_review')

    def test_same_rank_conflict_is_rejected(self):
        self.change("INSERT INTO raw_income SELECT * REPLACE ('conflict' AS _row_hash, 999 AS n_income) FROM raw_income WHERE end_date='20241231'")
        r = self.get()
        self.assertEqual(r['status'], 'incomplete')
        self.assertEqual(r['validation']['issues'][0]['code'], 'conflicting_versions')

    def test_future_disclosure_is_rejected(self):
        self.change("UPDATE raw_income SET f_ann_date='29990101' WHERE end_date='20241231'")
        self.assertEqual(self.get()['status'], 'incomplete')

    def test_broken_accounting_identity_is_flagged(self):
        self.change("UPDATE raw_balancesheet SET total_assets=101.01 WHERE end_date='20241231'")
        self.assertEqual(self.get()['validation']['counts']['fail'], 1)
        self.assertEqual(self.get()['status'], 'needs_review')

    def test_missing_fx_is_not_assumed_zero(self):
        self.change("UPDATE raw_cashflow SET eff_fx_flu_cash=NULL WHERE end_date='20241231'")
        self.assertEqual(self.get()['validation']['counts']['unavailable'], 1)

    def test_nonfinite_is_null_with_issue(self):
        self.change("UPDATE raw_income SET revenue='NaN'::DOUBLE WHERE end_date='20241231'")
        r = self.get()
        self.assertEqual(r['status'], 'needs_review')
        self.assertIsNone(r['statements']['income'][-1]['revenue'])
        json.dumps(r, allow_nan=False)

    def test_database_is_not_modified(self):
        before = self.db.read_bytes()
        self.get()
        self.assertEqual(self.db.read_bytes(), before)

    def test_invalid_year(self):
        for year in [True, 2024.5, 2999, 1999]:
            with self.assertRaises(ToolError):
                get_financial_statements('600519', year, db_path=self.db)

    def test_missing_database_not_created(self):
        path = Path(self.temp.name) / 'missing.duckdb'
        with self.assertRaises(ToolError):
            get_financial_statements('600519', db_path=path)
        self.assertFalse(path.exists())

    def test_cli_json_and_exit_status(self):
        command = [sys.executable, 'financial_statements.py', '600519', '--end-year', '2024', '--db', str(self.db)]
        output = Path(self.temp.name) / 'result.json'
        proc = subprocess.run(command + ['--out', str(output)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertEqual(json.loads(output.read_text())['status'], 'ok')
        self.assertEqual(json.loads(proc.stdout)['output'], str(output.resolve()))
        self.change("DELETE FROM raw_cashflow WHERE end_date='20241231'")
        proc = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 2)
        self.assertEqual(json.loads(proc.stdout)['status'], 'incomplete')

    def test_output_cannot_overwrite_database(self):
        before = self.db.read_bytes()
        proc = subprocess.run([sys.executable, 'financial_statements.py', '600519', '--end-year', '2024',
                               '--db', str(self.db), '--out', str(self.db)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(json.loads(proc.stdout)['code'], 'invalid_output')
        self.assertEqual(self.db.read_bytes(), before)

    def test_revision_date_and_fetch_time_break_ties(self):
        row = self.get()['statements']['income'][-1]
        newer = copy.deepcopy(row)
        newer.update(f_ann_date='20250501', _row_hash='newer')
        latest = copy.deepcopy(newer)
        latest.update(_fetched_at='2025-07-01T00:00:00+00:00', _row_hash='latest')
        chosen, issues = choose_rows([row, newer, latest], '20251231')
        self.assertEqual(chosen[0]['_row_hash'], 'latest')
        self.assertEqual(issues, [])


@unittest.skipUnless(os.environ.get('BME_TEST_DB'), 'Set BME_TEST_DB for real snapshot checks')
class RealSnapshotTests(unittest.TestCase):
    def test_moutai_2024_primary_report_anchors(self):
        # Primary filing, 1-based PDF pages: BS 59; IS 63–64; CF 67–68.
        # https://static.cninfo.com.cn/finalpage/2025-04-03/1222993920.PDF
        r = get_financial_statements('贵州茅台', 2025, db_path=os.environ['BME_TEST_DB'])
        anchors = {
            'balancesheet': {'total_assets': 298944579918.70},
            'income': {'revenue': 170899152276.34, 'n_income_attr_p': 86228146421.62},
            'cashflow': {'n_cashflow_act': 92463692168.43, 'c_cash_equ_end_period': 169970089257.83},
        }
        for s, values in anchors.items():
            row = next(row for row in r['statements'][s] if row['end_date'] == '20241231')
            for field, expected in values.items():
                self.assertAlmostEqual(row[field], expected, delta=0.01)
        self.assertEqual(r['validation']['counts'], {'pass': 50})

    def test_shenzhen_and_bank_have_ten_years(self):
        for company in ['美的集团', '000001.SZ']:
            r = get_financial_statements(company, 2025, db_path=os.environ['BME_TEST_DB'])
            self.assertEqual(r['status'], 'ok')
            self.assertEqual(r['validation']['counts'], {'pass': 50})

    def test_beijing_missing_years_and_disagreements_are_visible(self):
        r = get_financial_statements('920002.BJ', 2025, db_path=os.environ['BME_TEST_DB'])
        self.assertEqual(r['status'], 'incomplete')
        r = get_financial_statements('艾融软件', 2025, db_path=os.environ['BME_TEST_DB'])
        self.assertEqual(r['company']['ts_code'], '920799.BJ')
        self.assertEqual(r['status'], 'needs_review')


if __name__ == '__main__':
    unittest.main()
