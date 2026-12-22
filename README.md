# local-accounting

本地优先、离线可用的 Win11 小微企业复式记账软件。数据完全落盘本地，只监听 `127.0.0.1`；一个账套对应一个开启 WAL 的 SQLite 文件，金额自始至终使用整数「分」。

公开仓库：[zhiheng-zhang-Mera/local-accounting](https://github.com/zhiheng-zhang-Mera/local-accounting)

> **当前状态：仅完成 Phase 0（架构冻结与契约初始化）。** 尚未开始 Phase 1，未实现建账、凭证、账簿、报表等业务接口；当前可运行的业务能力只有健康探针，前端是 Phase 0 说明页脚手架。

## Phase 0 已交付

| 路径 | 内容 |
| --- | --- |
| [AGENT_WORKBOOK.txt](AGENT_WORKBOOK.txt) | 原始施工工作书，权威规范 |
| [contracts/schema.sql](contracts/schema.sql) | 13 张表、9 个防护触发器的 SQLite 权威 DDL；WAL、外键、STRICT 表、可重复执行 |
| [contracts/openapi.yaml](contracts/openapi.yaml) | OpenAPI 3.0.3；45 个路径、59 个操作、66 个组件 schema，覆盖 M1–M6/M9 的 HTTP 契约 |
| [seeds/small_biz_accounts.json](seeds/small_biz_accounts.json) | 247 个科目节点：66 个准则一级科目、181 个常用明细，其中 209 个末级科目 |
| [seeds/cash_flow_items.json](seeds/cash_flow_items.json) | 会小企03表的 16 个可分类现金流量项目 |
| [seeds/report_formulas.json](seeds/report_formulas.json) | 三表 107 行公式（53/32/22）及勾稽检查、取数语义 |
| [backend-py/](backend-py/) | FastAPI + SQLite 脚手架：仅健康探针、配置、DDL/种子装载、公式解析与测试工具 |
| [frontend/](frontend/) | React + TypeScript + Vite 脚手架与 Phase 0 说明页；无重型 UI 组件库 |
| [tests/e2e_contract/](tests/e2e_contract/) | 不导入后端代码的黑盒 HTTP 契约测试框架 |
| [backend-go/](backend-go/) | Phase 4 预留目录，无 Go 实现 |

`.gitignore` 已忽略 `data/`、Python 虚拟环境与缓存、`frontend/node_modules/`、`frontend/dist/` 及构建产物。`data/` 不进入版本库；运行时约定为 `data/ledgers/{ledger_id}.db` 与 `data/attachments/{ledger_id}/{YYYY-MM}/`。

### 已冻结的关键约定

- **金额**：所有 `*_cents` 字段为 JSON `int64` / SQLite `INTEGER`，Python 只用 `int`/`Decimal`，Go 只用 `int64`。SQLite `STRICT` 表拒绝把 `REAL` 写入金额列。
- **凭证写入**：领域层必须在单个 `BEGIN IMMEDIATE` 事务内验证「至少 2 行、每行恰有一个方向大于 0、借贷相等、启用末级科目、辅助核算匹配、现金流门禁」，任何失败整体回滚。DDL 另以触发器兜底审核/过账平衡、非草稿分录锁定与期间锁定。
- **状态机**：`DRAFT → AUDITED → POSTED`、`AUDITED → DRAFT`；`POSTED` 不可改、不可删、不可反审核，只能红字冲销或逐期反结账。期间结账锁定本期及之前全部期间。
- **唯一真相源**：账簿与报表必须从「期初余额 + 已过账凭证」全量重算；草稿和已审核未过账凭证不进入发生额。
- **现金流门禁**：涉及现金类科目、且不是纯内部资金划转的凭证，必须在现金类分录上指定 `cash_flow_code`；否则返回 `422 CASH_FLOW_REQUIRED`，没有绕过开关。
- **公式引擎**：冻结在 `seeds/report_formulas.json`，只支持 `acct(code)`、`line(line_no)`、`cf(code)`、`cash_opening()`、`cash_closing()` 与受限四则运算；不使用 `eval`。
- **本机边界**：服务只允许绑定 `127.0.0.1`；`ACCOUNTING_HOST` 设为其他值会在启动前直接报错。Vite 开发/预览服务器也只绑定回环地址。

种子来源：财政部[《关于印发〈小企业会计准则〉的通知》（财会〔2011〕17号）](https://kjs.mof.gov.cn/zhengcefabu/201111/t20111107_605525.htm)；科目表、报表行次与文字另对照[公开附录全文](https://www.dongao.com/fgk/xqykjzz/20180130848148.shtml)逐项核对。一级科目 66 个由自动化校验强制比对；二、三级明细与报表公式的取舍见文末待确认事项。

## 本地运行

环境：Python ≥ 3.11（本次在 Python 3.14.3 / SQLite 3.50.4 验证）；Node.js ≥ 20.19（本次在 Node 24.14.0 验证）。

```powershell
# 在仓库根目录 D:\Proj-accounting 执行
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".\backend-py[dev]"

# 终端 A：启动契约要求的本机后端（127.0.0.1:8000）
cd backend-py
..\.venv\Scripts\python.exe -m app
```

```powershell
# 终端 B：启动前端开发服务器（127.0.0.1:5173，/api 代理到 8000）
cd frontend
npm install
npm run dev
```

打开 <http://127.0.0.1:5173>。也可以本地验证静态构建：在 `frontend/` 执行 `npm run build`、`npm run preview` 后打开 <http://127.0.0.1:4173>。Phase 0 尚未实现由后端托管 `frontend/dist/` 的生产运行入口；该工作随业务实现/Phase 4 完成。

可通过 `ACCOUNTING_PORT` 改后端端口（前端代理目标需同步调整），通过 `ACCOUNTING_DATA_DIR` 改运行时数据目录。除 `127.0.0.1` 外的绑定一律拒绝。

## Phase 0 验收命令

```powershell
# 1) 后端单测、DDL 幂等/约束、种子树/公式、OpenAPI 静态校验（18 项）
cd backend-py
..\.venv\Scripts\python.exe -m pytest

# 2) 验收门禁：同一库重复建表两次、种子导入两次，并检查 66 个一级科目、孤儿节点、WAL 与外键
..\.venv\Scripts\python.exe -m app.tools.validate_phase0

# 3) 前端单测、类型检查与静态构建（5 项测试）
cd ..\frontend
npm test
npm run build

# 4) 黑盒 HTTP 契约：先在另一终端按“本地运行”启动后端（2 项）
cd ..\tests\e2e_contract
..\..\.venv\Scripts\python.exe -m pytest
```

本次最终验收结果、提交散列与远端状态记录在交付答复中。日常提交前请重复以上四组命令；任何一组失败都不应进入下一阶段。

## 目录与演进边界

```text
local-accounting/
├── AGENT_WORKBOOK.txt
├── contracts/{schema.sql,openapi.yaml}
├── seeds/{small_biz_accounts,cash_flow_items,report_formulas}.json
├── backend-py/app/{api,db,domain/accounting_engine,tools}
├── backend-go/                 # Phase 4 占位
├── frontend/src/
├── tests/e2e_contract/
└── data/                       # 运行时生成，.gitignore 忽略
```

Phase 1 起，领域规则必须进入 `backend-py/app/domain/accounting_engine/`，不得依赖 FastAPI、SQLite 连接或 React。OpenAPI 与 `tests/e2e_contract/` 在进入 Phase 4 前冻结；Go 版本不得修改二者来迁就实现。

## 待确认事项

以下事项属于工作书未逐字限定、但会影响后续实现/列报口径的业务选择，**不阻塞 Phase 0 建表与种子门禁**；建议在对应阶段开工前人工确认。

1. **明细科目预置范围**：66 个一级科目来自准则附录；其余 181 个二、三级节点（如银行账户类别、费用明细、增值税明细）是软件预置的常用明细，不是准则强制统一编码。是否保留这套默认明细，可结合首批目标企业调整。
2. **5403 与历史营业税**：5403 使用现行列报名称「税金及附加」（准则原文为「营业税金及附加」）；540302「营业税」作为历史可查科目保留但 `is_active=false`，默认不能挂新凭证。请确认是否需要改用准则原文名称或完全移除历史营业税明细。
3. **报表公式的简化与列报口径**：当前公式按总账科目净额取数，存货包含制造费用、工程施工、机械作业，未分配利润填 `3103 + 3104`，资产负债表的往来重分类（如应收账款贷方余额转预收账款）及一年内到期重分类未展开；这是为保证全量重算和表内平衡做的简化，需在 Phase 2 前确认是否升级为按辅助项明细拆分。
4. **期初余额的年度维度**：按工作书草案，`opening_balances` 每个账套只有一组期初数，不含会计年度/期间列。跨年结转时如何冻结旧年度并录入新年度期初，需要在 Phase 2 明确；当前 DDL 未擅自增加年度字段。
5. **现金流量门禁包含 1012**：工作书正文只点名 1001/1002；契约把 1012「其他货币资金」及其明细也纳入现金类科目与 `cash_flow_code` 门禁，以保证现金流量表「现金净增加额」始终能与资产负债表「货币资金」勾稽。若不希望 1012 受门禁，需要同步调整三表口径。
6. **利润表与本年利润核对的前提**：`report_formulas.json` 的 `net_profit_matches_current_year_profit` 校验要求当月已结转损益、且尚未把 3103 结转至 3104；尚未结转或已完成年度利润分配时会显示差异，这是提示口径而非数据错误。请确认界面是否需要在未结转期间默认隐藏该项。
