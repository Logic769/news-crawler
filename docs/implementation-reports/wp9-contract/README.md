# WP9 共享契约 fixture（Web Vitest / Android JVM 共用）

- 规范来源：`E:\\news-insight\\app\\wire.py`（只读快照）+ `wp4-queue-design.md` §9.1。
- 本目录为唯一权威副本；`E:\\insight-web\\tests\\fixtures\\contract\\` 与
  `E:\\androidapp\\app\\src\\test\\resources\\contract\\` 为逐字节相同的镜像，由两端测试加载。
- 每个错误 fixture 含 `http_status`、`headers` 与 `body`；job fixture 与成功分页 fixture 为完整响应体。
- 错误夹具同时覆盖当前 wire 信封 `{code,msg,data:null,details?}` 与旧 `{error:{code,message,details}}` 形状。
- 不包含任何 token、密码、真实正文或个人信息。
- 统一错误消息优先级（Web/Android 一致）：顶层 `msg` > `error.message` > `detail` > 状态兜底；
  `details` 优先顶层，其次 `error.details`，再次 FastAPI `detail` 数组；服务端显式 `error.retryable=false` 不得自动重试（含 503）。
