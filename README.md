# 签名网关

接收签名请求并按证书类型分配签名通道，核验签名结果、记录操作审计和证书轮换。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 证书管理 | `certificate` | 证书 | 证书编号、证书类型、颁发机构 |
| 签名通道 | `channel` | 通道 | 通道编号、通道类型、当前负载 |
| 签名请求 | `request` | 签名请求 | 请求编号、请求摘要、请求时间 |
| 签名结果 | `result` | 签名结果 | 结果编号、签名值、签名时间 |
| 轮换策略 | `rotate` | 轮换 | 轮换编号、旧证书号、新证书号 |
| 审计记录 | `audit` | 审计 | 审计编号、操作时间、操作类型 |
| 证书吊销 | `revoke` | 吊销 | 吊销编号、证书编号、吊销原因 |
| 签名策略 | `policy` | 策略 | 策略名称、算法类型、密钥长度 |
| 频率限制 | `throttle` | 频率 | 限制编号、请求上限、时间窗口 |
| 时间戳服务 | `timestamp` | 时间戳 | 时间戳编号、签章时间、时间戳令牌 |
| 批量签名 | `batch_sign` | 批量签名 | 批次编号、待签数量、完成数量 |
| 证书链 | `chain` | 证书链 | 链编号、根证书号、中间证书 |
| 在线验证 | `ocsp` | 在线验证 | 验证编号、证书编号、验证时间 |
| 加密机状态 | `hsm` | 加密机 | 设备编号、运行状态、密钥槽数 |
| 密钥备份 | `backup` | 密钥备份 | 备份编号、备份日期、备份方式 |
| 租户隔离 | `tenant` | 租户 | 租户编号、租户名称、签章额度 |
| 异常告警 | `alert` | 告警 | 告警编号、告警类型、告警时间 |
| 批量签章 | `batch` | 批量签章 | 批次编号、任务数量、完成条数 |
| 链上存证 | `notarize` | 存证 | 存证编号、交易哈希、存证时间 |
| 额度管理 | `limit` | 额度 | 额度编号、日剩余量、月剩余量 |

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。

## 加密机批量清退（hsm × channel 联动）

退役设备支持多选后按整组提交一次清退，逐台处置各自所挂签名通道，相关状态只在
`app/services/hsm.py`、`app/services/channel.py` 内流转，台账存于下划线开头的内部模块
（`_retirement` 清退申请、`_handoff` 交接待办、`_receipt` 回执台账），不进入业务模块清单与概览。

| 接口 | 说明 |
| --- | --- |
| `POST /api/hsm/retirement` | 多选设备按整组提交清退，body `{ "device_codes": ["M1","M2"] }`；同组重复提交只生效一次，已清退设备跳过且不覆盖原回执 |
| `GET  /api/hsm/retirement` | 清退申请列表（含清退回执号 RT-NNNN） |
| `POST /api/hsm/channels/attach` | 通道挂接 `{ "device_code", "channel_code" }`；设备已清退时关联实际清退回执并落到交接待办，挂接不生效 |
| `GET  /api/hsm/handoff?status=` | 交接待办（原确认待办 / 停接通道 / 迟到挂接），可按状态过滤「暂待核对」 |
| `GET  /api/hsm/receipts?channel_code=` | 回执台账，可按通道过滤 |
| `GET  /api/hsm/receipts/{receipt_no}` | 沿原受理号查回单条回执（是否生效、是否结案、关联清退回执） |

清退规则：

- 只停接**已选设备**所挂通道，其他设备（如 M3/Q5）不受影响。
- 清退前已受理的通道确认（如 Q1）标记「只办原动作」，持原受理号经现有
  `POST /api/channel/{id}/actions`（`action=通道确认`、`remark=原受理号`）完成最后一次确认，
  沿原回执结案；非原动作、错误受理号、结案后再办均拒绝。
- 清退前未受理的通道（如 Q2），新的「通道确认/提交确认」一律拒绝、保留拦截回执，
  且不会进入可接单状态（保持「已停接」）。
- 迟到挂接（如 Q3）关联实际清退回执，在交接待办与回执台账两处都可查到结果。
- 重复执行同一清退申请只生效一次，每台设备只清退一次。
