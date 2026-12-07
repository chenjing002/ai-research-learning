# A股十年三表工具

一个 Python 文件、一个依赖（DuckDB）。输入股票代码或准确简称，读取现有数据库中的十年合并年报全字段，输出可追溯 JSON。支持沪深北 A 股，包括银行、保险和证券公司的原始字段；不覆盖港股、美股。公司范围以本地 `raw_stock_basic` 为准，不承诺退市公司和历史简称查询。

## 为什么复用

检查了 `/Users/lin/Desktop/top-analysts`：

- `data/fetch.py` 已支持代码/简称，主要读取 S1/S2 静态 JSON，生成十年分析摘要；其中 S1 完整资产负债表展示最近五年。
- `scripts/data.py` 已支持会话数据查询与 DuckDB SQL，但尚无一个固定接口保证返回连续十年完整三张原始表并集中校验。
- `data/DATA_DICTIONARY.md` 指向 `/Users/lin/Desktop/business-model-explorer/data/bme.duckdb`，已有 `raw_stock_basic` 和三张原始表。

因此直接只读复用数据库，不复制 1.7 GB 数据，不引入爬虫、数据库服务、MCP 服务或新的 Agent 框架。不修改上述两个项目。

## 使用

本机已有可用的 Python 环境，直接执行：

```bash
/Users/lin/Desktop/business-model-explorer/.venv/bin/python financial_statements.py 贵州茅台 --out output/600519.json
/Users/lin/Desktop/business-model-explorer/.venv/bin/python financial_statements.py 000333.SZ --end-year 2024
```

独立安装只需 Python 3.10+ 和 `python -m pip install -r requirements.txt`。默认数据库路径是 `~/Desktop/business-model-explorer/data/bme.duckdb`，用环境变量 `BME_DUCKDB` 或 CLI `--db` 覆盖。

Agent 可以直接调用函数：

```python
from financial_statements import TOOL, get_financial_statements, ToolError

# TOOL 是函数调用定义；将同名调用分派给下列函数即可。
# 模型只传 company / end_year；数据库位置由宿主配置。
result = get_financial_statements(company="600519")
# 遇到无效输入/公司不明确，ToolError.payload 是结构化错误。
```

运行 `python financial_statements.py --schema` 可查看同一份定义。当前项目原本为空，没有现成的 Agent 运行框架；这里提供函数接口及命令行入口，项目 Agent 的使用规则见 `AGENTS.md`。

## 数据口径与结果

- `company.industry` 为所属行业，也直接作为同业分组字段，例如贵州茅台和五粮液都是 `"白酒"`，平安银行和招商银行都是 `"银行"`。取自同一本地快照的 `raw_stock_basic.industry`，去除首尾空格，缺失返回 `null`；缺失行业的公司不应视为同业。沿用上游行业分类，不假定是申万/中信分类，也不代表各历史年度的行业归属。
- “近十年”固定为上一自然年及之前九年。目前默认 **2016–2025**；年初尚未披露的年报仍报告缺失，不悄悄将窗口向前平移。可指定 `end_year`，不提供历史时点回测语义。
- 只取 `report_type=1`、报告期为 `1231` 的合并年报。利润表与现金流量表为全年累计，资产负债表为年末时点。没有掺入单季或母公司报表；不包含 `report_type=4` 追溯调整比较数。
- 同年多版本按 `update_flag`、实际公告日期（缺失时取公告日期）、抓取时间降序选择，规则与既有数据库项目一致。不跨版本拼接非空字段；同优先级存在冲突则拒绝该年度该表。无效/未来披露日期也拒绝。
- 保留上游全部字段和数值，不转亿元、不四舍五入。`null` 保留为空；上游 DOUBLE 精度不会因导出而提高。金额为元，EPS 为元/股，总股本为股，单位在 `fields` 中逐字段返回。
- 每行保留 `_row_hash`、`_source_url`、`_fetched_at`、公告日期等来源信息。定位单个数值用 `ts_code + statement + end_date + field + _row_hash`。
- 五项年报检查：资产=负债+权益；税前利润−所得税=净利润；三类现金净流量+汇率影响=现金净增加；期初现金+净增加=期末现金；利润表净利润=现金流量表补充资料净利润。绝对容差为人民币 1 元，缺少任一项记为 `unavailable`，不当作零。

| status | 含义 | CLI 退出码 |
|---|---|---|
| `ok` | 十年三表齐全且上述检查全部通过 | 0 |
| `needs_review` | 年份齐全，但存在差异、缺少校验字段或来源问题 | 2 |
| `incomplete` | 至少一表缺年或年度记录被拒绝 | 2 |
| `error` | 输入、公司识别或运行环境错误 | 1 |

使用 `--out` 将完整 JSON 写入文件，终端只打印摘要；不加则直接输出完整 JSON。退出码 2 时仍输出已有数据及具体问题，Agent 必须先查看 `coverage`、`validation` 和 `warnings`。

**准确性边界：** 当前是本地快照工具，不会联网更新，也不能保证供应商全量数据与所有原始年报完全一致。实查数据库 `_source_url` 为 `https://tuaremax.top`，所以只标注 Tushare 兼容格式，并保留真实来源；不将其称为 Tushare 官方直连或交易所原始数据。快照采集时间在 `source.selected_rows_fetched_at_*`，后续更正需要先由上游项目更新数据库再查询。`primary_filings_verified=false` 表示本次工具调用没有逐项核对年报，`ok` 不代表逐项审计通过。

字段口径参考官方文档：[利润表](https://tushare.pro/document/2?doc_id=33)、[资产负债表](https://tushare.pro/document/2?doc_id=36)、[现金流量表](https://tushare.pro/document/2?doc_id=44)。`revenue` 为营业收入，`total_revenue` 为营业总收入，不混用；`ebit`、`ebitda`、`free_cashflow` 属供应商派生字段，保留但不视为原报表披露科目。

## 验证

```bash
# 独立构造的临时数据库，不依赖真实快照
python -m unittest discover -s tests -v

# 加上真实数据库和公开年报锚点核对
BME_TEST_DB=/Users/lin/Desktop/business-model-explorer/data/bme.duckdb \
  /Users/lin/Desktop/business-model-explorer/.venv/bin/python -m unittest discover -s tests -v
```

2026-12-07 验证：20 项测试通过（17 项离线测试、3 项真实快照测试）。覆盖名称歧义、SQL 参数化、缺年、修订选择、冲突拒绝、报表口径、未来披露日期、空值、单位、勾稽失败、非有限数、数据库只读及 CLI 输出/退出码。

真实快照结果（2016–2025）：

| 公司 | 每表年数 | 通过/失败/无法计算 | 结果 |
|---|---:|---|---|
| 贵州茅台 600519.SH | 10 | 50 / 0 / 0 | ok |
| 美的集团 000333.SZ | 10 | 50 / 0 / 0 | ok |
| 平安银行 000001.SZ | 10 | 50 / 0 / 0 | ok |
| 艾融软件 920799.BJ | 10 | 38 / 2 / 10 | needs_review |
| 万达轴承 920002.BJ | 4 | 20 / 0 / 30 | incomplete |

艾融软件 2016/2020 年两表净利润相差 18.17 元 / -970,147.20 元；十个年度缺少汇率影响字段，保留待核实，不替上游改值。万达轴承缺 2016–2021 六年，不能承诺未披露/未采集的历史数据存在。

另外对照[贵州茅台2024年年度报告](https://static.cninfo.com.cn/finalpage/2025-04-03/1222993920.PDF)抽查了总资产、营业收入、归母净利润、经营现金净流量和期末现金及现金等价物，五项均与快照一致（原报表第 59、63–64、67–68 页）。可重现断言保存在真实快照测试中。仅此五项经过原年报抽查，不能外推为其他公司、年份或全部科目均已核实。

## 房企经营系统页面

`operating_system.py` 读取 `output/` 下七家“全国地产”公司的 JSON（2016–2025，以及 `_to2015.json` 的 2015 年末余额），把资产负债表按“开发销售 / 合作项目 / 持有经营 / 现金”与“客户施工方 / 合作方 / 债权人 / 股东”分组，计算资金循环比率，注入 `operating_system_template.html`，生成 `output/operating_system.html`。

```bash
PY=/Users/lin/Desktop/business-model-explorer/.venv/bin/python
for c in 000002 600048 001979 600383 600606 000069 000402; do
  $PY financial_statements.py $c --out output/$c.json
  $PY financial_statements.py $c --end-year 2015 --out output/${c}_to2015.json
done
$PY operating_system.py
```
