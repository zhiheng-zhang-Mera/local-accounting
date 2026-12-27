# e2e_contract — 语言无关的 HTTP 契约测试

本目录只通过 HTTP 验证 `contracts/openapi.yaml` 与纯 Go 成品，不导入服务端实现。Go 可执行文件必须在不改动本目录用例的情况下通过全部测试。

## 运行

先启动被测纯 Go 服务（根目录双击 `启动衡账.cmd`，或直接运行 exe）：

```powershell
backend-go\bin\hengzhang.exe --root . --no-browser --port 8000
```

再在另一个终端运行（测试运行器需 Python、pytest、httpx；成品运行不需要）：

```powershell
cd tests\e2e_contract
..\..\.venv\Scripts\python.exe -m pytest
```

服务地址默认为 `http://127.0.0.1:8000`；可用 `ACCOUNTING_BASE_URL` 覆盖，但契约要求服务只监听回环地址。

## 当前范围

- 已落地健康探针、「未知 `/api/v1` 路径返回 JSON 404」及一条真实 HTTP 的黑盒记账闭环：建账 → 录入并过账现销凭证 → 校验现金流量表/资产负债表/利润表 → 全库自检。
- 期初、账簿、结转损益、结账/反结账、红冲、客户经营台账等更完整路径由浏览器端到端验收覆盖。
- 本目录不启动、不停止服务，也不假设 Python 进程模型；Go 单 exe 只需在运行测试前监听兼容地址。
- 测试不写死本机数据目录，不直接读取 SQLite 文件；对账务不变量的验证必须通过公开 API 完成。
