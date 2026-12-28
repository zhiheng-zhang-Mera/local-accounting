# 衡账 · 本地小微企业复式记账软件（纯净 Go 单文件版）

> 面向使用者的操作手册见 **[使用说明书.md](</D:/Proj-accounting/使用说明书.md>)**：按“想做什么 → 点哪里 → 输入什么”编写，覆盖建账、期初、凭证、报表、结账、客户台账、银行流水、导入导出、备份恢复和自动退出。

**v3.0.0** 将业务后端从 Python 完整迁移到纯 Go：单个 `hengzhang.exe` 内嵌全部前端、schema、科目/现金流/报表种子，使用纯 Go SQLite 与 excelize；**运行时不需要 Python、Node.js、Go，不需要联网，也不依赖 CGO**。

项目根目录 `D:\Proj-accounting` 与验收副本 `D:\test-proj-accounting` 保持同一 `main` 提交。仓库已清理历史 Python 后端、临时缓存和重复生成文件，只保留 Go 成品源码、前端源码、契约种子、安装器、测试与使用文档。

## 一键使用

- **项目根目录启动器**：[启动衡账.cmd](</D:/Proj-accounting/启动衡账.cmd>)。双击后若 `backend-go\bin\hengzhang.exe` 不存在，会先调用 [build-launcher.ps1](</D:/Proj-accounting/installer/build-launcher.ps1>) 用本机 Go 编译，再启动纯 Go 服务并打开默认浏览器。
- 直接调用：`backend-go\bin\hengzhang.exe --root . --no-browser --port 18090`。
- 默认地址 <http://127.0.0.1:8000/>；被占用时自动选择空闲回环端口；只监听 `127.0.0.1`。
- 数据默认在程序/项目根目录的 `data`；可用 `ACCOUNTING_DATA_DIR` 覆盖。
- 本机已安装 Go 1.27.5（`%LOCALAPPDATA%\Programs\Go`，用户 PATH）；目标机器使用安装包时不需要 Go。

### 自动保存与退出

- 所有业务写操作通过 API **同步提交**到 SQLite（一账套一个 DB、WAL），没有延迟写入队列。
- 每个浏览器页面在 `/api/v1/session/*` 登记租约并每 3 秒心跳。
- 关闭最后一个页面后，Go 服务在宽限期（5 秒）后执行 `PRAGMA wal_checkpoint(TRUNCATE)`、关闭全部账套数据库并退出进程；浏览器强制结束未发送关闭通知时，心跳 TTL（12 秒）后同样自动退出。
- 多标签页：关闭一个但仍有其他衡账页面时不会退出；刷新时旧租约离开、新租约在宽限期内进入，不会误退出。
- 页面弹窗中尚未点击“保存/提交”的内容仍需按页面按钮提交；已提交的修改全部在关闭页面时自动落盘。自动化脚本可设置 `ACCOUNTING_DISABLE_AUTO_EXIT=1` 临时禁用无页面退出。

## 已实现功能

### 1. 账套与基础资料

- 多账套新建与切换，每账套独立 SQLite 文件。
- 一键复制账套（数据库快照 + 全部附件完整复制；自动命名为 `原名-副本-1`、`原名-副本-2`…）；账套名称与企业名称可随时重命名，原账套与副本互不影响。
- 小企业会计准则 250 个预置科目节点（66 个一级、212 个末级），辅助核算（客户/供应商/部门/项目）。
- 年度期初余额、试算平衡、月度期初快照。

### 2. 凭证管理

- 新增、查看、修改、删除、分页查询；草稿 → 已审核 → 已记账；反审核、过账、红字冲销。
- 借贷平衡、至少两行、启用末级科目、辅助核算匹配、现金流项目门禁。
- 常用凭证模板保存/套用/删除；凭证附件上传/下载/删除；审计日志。

### 3. 账簿与报表

- 科目余额表、总账、明细账、序时账、辅助核算余额/明细账。
- 资产负债表（53 行）、利润表（32 行）、现金流量表（22 行），按《小企业会计准则》公式从年度期初与已过账凭证全量重算。
- 往来重分类 `debit_side` / `credit_side`、未结转本年利润、结转凭证不冲减利润表、现金流勾稽。
- 报表 Excel 导出、单报表 CSV 导出。

### 4. 期末处理

- 自动生成结转损益凭证草稿（结转至 3103 本年利润）、未结转/未过账/期初不平衡时阻止结账。
- 期末结账锁期、必须逐期逆序反结账。

### 5. 客户公司经营台账

- 客户档案、买入/卖出交易、数量/单价/总额/运费/销售成本/利润、资金流水。
- 年度/月度/全周期汇总；持续总额跨月跨年永不清零；应收/应付/欠款方向由数据库触发器维护。
- 客户台账支持按产品、备注、日期和买卖类型分页查询，并可直接编辑交易。
- 商品库存按名称和单位归集，期初加累计买入、减累计卖出；交易编辑和删除立即反映在库存中。
- 全账套按客户分别汇总应收和应付，超收与超付单列。

### 6. 出纳与批量导入导出

- 银行流水 CSV/XLSX 导入、勾选多条并批量生成凭证草稿。
- 科目 Excel 导入导出；凭证 Excel 按期间导入导出。
- **批量导出 CSV（ZIP）**：科目表、辅助核算档案、年度期初余额、凭证列表、凭证分录、科目余额表、序时账、客户公司、客户交易、客户资金流水、资产负债表、利润表、现金流量表，共 13 个 UTF-8 BOM CSV；同时提供整数分与元文本列。

### 7. 数据安全与中文工作台

- 全库一致性自检、操作日志、账套 ZIP 备份下载、恢复为**新账套**（保留原账套与附件）。
- 中文工作台九个页面：工作台、凭证管理、账簿查询、财务报表、期末处理、客户经营台账、出纳流水、基础资料、数据安全；响应式布局。
- **不含报税、发票、税务申报。**

## 安装包 v3.1.0（纯净 Go）

```powershell
cd D:\Proj-accounting
.\installer\build-package.ps1 -SkipFrontendBuild
```

构建产物为 `衡账-快速安装包-v3.1.0.zip`。解压后可直接运行 `启动衡账.cmd`，便携版数据默认存放在程序旁的 `data` 目录。安装包包含程序、启动入口、安装脚本、使用说明和包清单，运行时只需 Windows 和浏览器。

- `build-package.ps1` 编译 `backend-go/server`（先同步 schema/seeds/frontend/dist 到内嵌目录），把唯一 exe 放入安装包。
- `installer/install.ps1` 只复制纯 Go 程序、启动入口和文档，写 `install.json`（`runtime=pure-go`、`python_runtime_required=false`），创建“衡账”快捷方式。
- 安装后 `启动衡账.cmd` 直接执行 `hengzhang.exe`；不再需要 `start.ps1` 或嵌入式 Python。

### 构建与自动化验收

```powershell
cd D:\Proj-accounting\frontend; npm run build; npm test
cd ..; .\installer\build-launcher.ps1
. .\backend-go\bin\hengzhang.exe --root . --no-browser --port 18090

# 另开终端：冻结 HTTP 契约测试（测试运行器需要 Python/pytest/httpx，成品运行不需要）
# 首次运行测试：python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r tests\e2e_contract\requirements.txt
cd tests\e2e_contract
$env:ACCOUNTING_BASE_URL='http://127.0.0.1:18090'
..\..\.venv\Scripts\python.exe -m pytest -q
```

产品运行只需要 `hengzhang.exe`；Python 只用于运行黑盒契约测试和前端构建工具 `npm`，均不属于运行时依赖。旧 Python 后端已清理，不再保留重复实现。

## 关键业务口径

- **金额**：数据库 INTEGER 分，Go `int64`，JSON 整数分；前端整数运算。Excel 元列使用精确 decimal/格式化读取。
- **凭证写入**：单事务校验借贷平衡、至少两行、启用末级科目、辅助核算、现金流门禁。
- **期间锁**：结账后本期及之前全部锁定；反结账逐期逆序。
- **报表来源**：`期初余额 + 已过账凭证` 全量重算；已审核未过账不进入账簿报表。
- **结转凭证**：收入费用结转到 3103；利润表排除结转对损益科目清零影响；资产负债表用 `pnl_profit()` 纳入结转前利润。
- **客户持续总额**：永不按年度/月度清零，持续总额 = 累计销售 + 累计采购。
- **报税**：不包含。

## 目录

```text
项目根目录/
├── 启动衡账.cmd                    根目录启动器
├── backend-go/server/main.go       纯 Go HTTP 服务、静态页面与生命周期
├── backend-go/server/*.go          会计、账簿、报表、客户、银行、Excel/CSV、备份恢复
├── backend-go/server/embedded/    构建时生成的内嵌 schema、seeds、frontend/dist（.gitignore 忽略）
├── backend-go/bin/hengzhang.exe    编译产物（约 16.4 MB，.gitignore 忽略）
├── frontend/src/session.ts         页面租约、心跳、关闭页面离开
├── installer/build-launcher.ps1    同步内嵌资产并编译纯 Go exe
├── installer/build-package.ps1     纯 Go 安装包构建
├── contracts/、seeds/              权威 DDL 与种子
├── tests/e2e_contract/             冻结黑盒契约
├── 使用说明书.md                   面向使用者的分步操作手册
└── data/                           运行数据，.gitignore 忽略
```

## 尚未覆盖的增强项

- 报税/发票、工资、固定资产、多用户权限、多币种、业务数据云同步不在本次范围。
- 银行流水/Excel 导入为同步单文件操作，不含后台队列。
