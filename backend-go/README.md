# 衡账纯 Go 单文件版（v3.0.0）

`backend-go/server` 是完整业务后端与本地启动器合一程序：

- 纯 Go SQLite（`modernc.org/sqlite`，无 CGO / 无 Python）
- Excel（`github.com/xuri/excelize/v2`）
- `embed.FS` 内嵌 `frontend/dist`、`contracts/schema.sql`、全部 `seeds/*.json`
- 全部 API 按既有快照实现；没有 Python、Node 或 Go 运行时依赖
- 默认监听 `127.0.0.1:8000`，占用时自动选择空闲端口
- 数据默认写入程序/项目根目录的 `data`；可用 `ACCOUNTING_DATA_DIR` 覆盖
- 浏览器页面通过 `/api/v1/session/*` 心跳租约；关闭最后一个页面后 Go 服务执行 SQLite WAL checkpoint、关闭数据库并退出

构建：

```powershell
.\installer\build-launcher.ps1
```

产物：`backend-go\bin\hengzhang.exe`。

开发时直接运行：

```powershell
.\backend-go\bin\hengzhang.exe --root . --port 18090 --no-browser
```

自动化验收可用 `ACCOUNTING_DISABLE_AUTO_EXIT=1` 暂时禁用“无页面时退出”；正常桌面使用不要设置该变量。
