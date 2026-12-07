# 财务数据工具

- 查询中国上市公司三表，使用 `financial_statements.py`，详见 `README.md`；当前范围为沪深北 A 股。
- 本机运行：`/Users/lin/Desktop/business-model-explorer/.venv/bin/python financial_statements.py '<代码或准确简称>' --out output/statements.json`。
- 函数接口为 `get_financial_statements(company, end_year=None)`，`TOOL` 提供对应函数调用定义。
- 同业比较按返回的 `company.industry` 分组，使用同一快照的行业分类；`null` 表示行业未知，不能归入同业组。该字段是快照中的行业归属，不是历史年度行业分类。
- 先读取结果的 `status`、`coverage`、`validation`、`source`。`needs_review` 和 `incomplete` 不得说成数据已全部验证。
- 默认最近十个完整会计年度；保留元/股/元每股单位、合并口径、原始空值。不得把营业收入与营业总收入、货币资金与现金等价物混用。
- 引用数字带上公司、报告期、表、字段及 `_row_hash`，说明快照抓取日期。数据来自供应商快照，不是实时抓取或全字段原年报核验。
- 不为凑十年而估算/补零，不将冲突或缺失隐藏。需要更新数据时先说明快照限制，由既有上游采集流程更新。
- 保持单文件实现与只读数据库访问；修改后运行 `python -m unittest discover -s tests -v`。设置 `BME_TEST_DB` 可运行真实快照验证。
