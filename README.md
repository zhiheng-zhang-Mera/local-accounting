# local-accounting

本地优先、离线可用的 Win11 小微企业复式记账软件。数据完全落盘本地，只监听 `127.0.0.1`；一个账套对应一个开启 WAL 的 SQLite 文件，金额自始至终使用整数「分」。

公开仓库：[zhiheng-zhang-Mera/local-accounting](https://github.com/zhiheng-zhang-Mera/local-accounting)

> **当前状态：完成 Phase 0 v1.1 基线修订（schema_version=2）。** 已纳入用户六项确认、M10 客户公司经营台账（买入/卖出、资金流水、持续总额）及精斗云式 UI 目标；尚未开始 Phase 1 业务实现，当前可运行能力仍只有健康探针，前端仍是 Phase 0 说明页脚手架。

## Phase 0 已交付

| 路径 | 内容 |
| --- | --- |
| [AGENT_WORKBOOK.txt](AGENT_WORKBOOK.txt) | 原始施工工作书 + v1.1 用户确认与新增需求，权威规范 |
| [contracts/schema.sql](contracts/schema.sql) | 18 张表、16 个防护触发器的 SQLite 权威 DDL；WAL、外键、STRICT 表、可重复执行 |
| [contracts/openapi.yaml](contracts/openapi.yaml) | OpenAPI 3.0.3；v1.1，54 个路径、74 个操作、87 个组件 schema，覆盖 M1–M6/M9 与 M10 的 HTTP 契约 |
| [seeds/small_biz_accounts.json](seeds/small_biz_accounts.json) | 250 个科目节点：66 个准则一级科目、184 个常用明细，其中 212 个末级科目 |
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
- **年度/月度期初**：`opening_balances` 按 `fiscal_year` 保存每年 1 月 1 日的年度期初，是唯一可维护来源；`monthly_opening_records` 保存由年度期初 + 已过账凭证重算生成的只读月度快照。
- **现金流门禁**：涉及现金类科目 `1001/1002/1012` 及其后代、且不是纯内部资金划转的凭证，必须在现金类分录上指定 `cash_flow_code`；否则返回 `422 CASH_FLOW_REQUIRED`，没有绕过开关。
- **公式引擎**：冻结在 `seeds/report_formulas.json`，支持 `acct(code)`、`debit_side(code)`、`credit_side(code)`、`line(line_no)`、`cf(code)`、`cash_opening()`、`cash_closing()` 与受限四则运算；不使用 `eval`。往来项目按辅助项/末级科目的借贷余额方向重分类；净利润与本年利润核对项带 `default_visible=false`，默认在界面隐藏。
- **M10 客户公司经营台账**：与 `aux_items(customer)` 共用客户主档，另存联系信息、买入/卖出交易、资金流动日志及跨月跨年不清零的持续总额。交易记录产品、数量、单价、总额、运输费、销售成本、利润；利润口径为 SELL 收入减销售成本与运输费，BUY 利润为 0；欠款状态由累计应收/应付余额是否大于 0 派生。触发器保证持续总额与交易/流水同事务一致；该台账不自动写会计凭证。
- **UI 目标**：轻量本地复刻“金蝶精斗云·云会计”的信息架构与视觉语言，使用原创代码与素材，不复制专有代码、图标、字体或商标。全部用户可见文案、状态、提示与可访问性标签使用简体中文，仅保留数字、货币符号、回环地址等必要字符。
- **本机边界**：服务只允许绑定 `127.0.0.1`；`ACCOUNTING_HOST` 设为其他值会在启动前直接报错。Vite 开发/预览服务器也只绑定回环地址。

种子来源：财政部[《关于印发〈小企业会计准则〉的通知》（财会〔2011〕17号）](https://kjs.mof.gov.cn/zhengcefabu/201111/t20111107_605525.htm)；科目表、报表行次与文字另对照[公开附录全文](https://www.dongao.com/fgk/xqykjzz/20180130848148.shtml)逐项核对。一级科目 66 个由自动化校验强制比对；税金明细已拆到税种末级科目。

## 快速安装包（Windows，免配置 Python）

项目根目录当前生成 `衡账-快速安装包-v1.1.0.zip`（约 30 MB）及同名 `.sha256` 校验文件；安装包是生成物，不提交 Git，可用仓库内脚本重新构建。

1. 将 ZIP 完整解压到普通文件夹。
2. 双击 `快速安装.cmd`。安装器不需要管理员权限、不写注册表、运行时不需要联网；默认安装到 `%LOCALAPPDATA%\HengZhang\app`，并创建“衡账”桌面/开始菜单快捷方式后自动启动。
3. 浏览器打开 `http://127.0.0.1:8000/`（端口被占用时自动换用空闲回环端口），以启动窗口显示的地址为准。关闭服务窗口即退出。

硬件适配由 `installer/install.ps1` 与 `installer/start.ps1` 自动完成：

- **处理器架构**：内置 Python 3.14.3 的 `win_amd64` 与 `win_arm64` 两套原生运行时和匹配依赖，自动选择；不支持 32 位 Windows。
- **系统版本**：64 位 Windows 10 1809（17763）及以上；目标平台为 Windows 11。
- **内存与 CPU**：物理内存低于 8 GB 或逻辑核心少于 3 个时自动启用低内存模式；后端固定单进程，在低内存模式下降并发上限、缩短长连接保持并关闭访问日志（`ACCOUNTING_LOW_MEMORY=1`）。
- **磁盘**：安装前检查目标盘可用空间，至少约 180 MB；安装只复制当前架构的运行时以节省空间，更新时保留 `data` 目录。
- **端口与图形**：自动避开被占用的 8000 端口；页面为纯静态资源，不依赖 GPU 或 CDN。
- **便携运行**：不安装也可直接双击包内 `启动衡账.cmd`，使用包内运行时直接启动。

`installer/assets/使用说明.txt`（包内名称 `使用说明.txt`）给出完整中文安装与卸载说明。当前安装包内容仍为 Phase 0 v1.1 基线：可查看中文说明页和本机健康检查，凭证、账簿、报表及客户公司经营台账业务功能尚未实现。

重新构建安装包（开发机需要 Node.js/npm；首次构建需要网络下载官方嵌入式 Python 与目标架构依赖，之后可复用缓存）：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\installer\build-package.ps1
```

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
# 1) 后端单测、DDL 幂等/约束、客户持续总额触发器、种子树/公式、OpenAPI 及静态托管校验（23 项）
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

本次 v1.1 最终验收结果、提交散列与远端状态记录在交付答复中。日常提交前请重复以上四组命令；任何一组失败都不应进入下一阶段。

## 目录与演进边界

```text
local-accounting/
├── AGENT_WORKBOOK.txt
├── contracts/{schema.sql,openapi.yaml}
├── seeds/{small_biz_accounts,cash_flow_items,report_formulas}.json
├── backend-py/app/{api,db,domain/accounting_engine,tools}
├── backend-go/                 # Phase 4 占位
├── frontend/src/
├── installer/                  # 快速安装包构建与安装/启动脚本
├── tests/e2e_contract/
└── data/                       # 运行时生成，.gitignore 忽略
```

Phase 1 起，领域规则必须进入 `backend-py/app/domain/accounting_engine/`，不得依赖 FastAPI、SQLite 连接或 React。客户公司经营台账的领域服务与复式记账引擎分开，避免经营台账破坏法定账簿平衡。OpenAPI 与 `tests/e2e_contract/` 在进入 Phase 4 前冻结；Go 版本不得修改二者来迁就实现。

## 已确认的 v1.1 基线决策

1. 保留默认预置科目树。
2. 「税金及附加」按税种拆为末级明细记录，新增地方教育附加、环境保护税、其他税费；5403 只作汇总，540302 营业税保留但默认停用。
3. 报表公式升级为按辅助项/末级科目的借贷余额方向重分类（`debit_side`/`credit_side`）。
4. 期初余额采用年度记录 + 月度快照；每个客户公司额外持久化跨年不清零的持续总额。
5. 现金流量门禁明确纳入 1012 其他货币资金及其明细。
6. 净利润与本年利润核对项保留计算和返回，但默认隐藏。
7. 新增 M10 客户公司经营台账，并将精斗云式本地轻量 UI 作为后续实现目标。

## 仍需人工确认（不阻塞 v1.1 契约验收）

1. **客户交易利润口径**：为实现「利润额」，基线在用户列出的字段之外增加了 `cost_cents`（销售成本）；当前约定 SELL 利润 = 交易总额 − 销售成本 − 运输费，BUY 不确认利润且成本必须为 0。请确认成本是否需要按产品批次/移动加权自动取数，以及数量是否只允许正整数件数单位。
2. **客户台账与总账的衔接**：当前 M10 是独立经营台账，不自动生成凭证、不进三大报表；若后续需要按交易自动生成销售收入/成本/运费/收付款凭证，需要确认对应科目、税额拆分与凭证生成规则。
3. **一年内到期重分类与客户账龄**：往来按辅助项方向重分类已升级，但一年内到期的非流动项目仍需到期日字段；客户台账目前只记录日期与欠款余额，未做到期日/账龄分层。请确认 M10 是否需要增加合同到期日、发票号与账龄。
