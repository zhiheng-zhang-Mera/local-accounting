# e2e_contract — 语言无关的 HTTP 契约测试

本目录只通过 HTTP 验证 `contracts/openapi.yaml`，不导入 `backend-py/` 中的任何模块。Phase 4 的 Go 可执行文件必须在不改动本目录任何文件的情况下通过全部用例。

## 运行

先启动被测服务（当前 Phase 0 脚手架）：

```powershell
cd backend-py
..\.venv\Scripts\python.exe -m app
```

再在另一个终端运行：

```powershell
cd tests\e2e_contract
..\..\.venv\Scripts\python.exe -m pytest
```

服务地址默认为 `http://127.0.0.1:8000`；可用 `ACCOUNTING_BASE_URL` 覆盖，但契约要求服务只监听回环地址。

## 当前范围

- Phase 0 已落地健康探针与「未知 `/api/v1` 路径返回 JSON 404」两个黑盒用例。
- 凭证、账簿、报表、期间结账、备份恢复等业务契约测试在对应施工阶段随实现一起加入；测试断言和 OpenAPI 在进入 Phase 4 前冻结。
- 本目录不启动、不停止服务，也不假设 Python 进程模型；Go 单 exe 只需在运行测试前监听兼容地址。
- 测试不写死本机数据目录，不直接读取 SQLite 文件；对账务不变量的验证必须通过公开 API 完成。
