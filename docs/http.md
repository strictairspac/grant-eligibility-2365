# HTTP 字段

启动前设置 CATALOG_VIEWER_TOKEN、CATALOG_EDITOR_TOKEN 和 CATALOG_PUBLISHER_TOKEN，三个值须各不相同且至少 24 字符。
通过 Authorization: Bearer … 传递凭据。服务监听回环地址时，可直接从同机调用。各角色可用 CATALOG_<ROLE>_ACTOR 绑定稳定业务账号。

| 方法 | 路径 | 输入或作用 |
|---|---|---|
| GET | /healthz | 运行时版本、SQLite 日志模式和当前发布 |
| GET | /v1/profile | 项目场景、查询样例和操作名称 |
| POST | /v1/search | query 对象和可选 observe 布尔值，记录曝光后返回 impression_id |
| POST | /v1/feedback | impression_id、item_id、event |
| GET | /v1/deltas | after、ceiling、limit，游标页只含变更元数据 |
| GET | /v1/releases | 版本、策略摘要和草稿状态 |
| POST | /v1/preview | revision、可选 examples 数组 |
| POST | /v1/ingest | 一个或多个具备 id 和单调 sequence 的 events |
| POST | /v1/stage | policy 对象 |
| POST | /v1/publish | revision、expected_generation、可选校验字段 |
| POST | /v1/rollback | expected_generation、target_generation |
| POST | /v1/operate | command、payload、expected_generation |
| GET | /v1/audit | after |
| GET | /v1/measurements | generation |
| POST | /v1/beijie/init | 幂等初始化北街 8 张告示补登案卷（editor） |
| GET | /v1/beijie/report | 8 张新告示逐张准确公布状态与 1→8 误标核对（editor+） |
| GET | /v1/beijie/change-order | order_no 可选；北街变更单及 16 条明细、附送牌单附件（editor+，7 窗口并发查询目标） |
| GET | /v1/beijie/manifest | shift=morning/evening、at 可选；按发车时点已公布代次核对并预览送牌单（editor+） |
| GET | /v1/beijie/notices | q；商户视角只返回当前生效代次内的北街告示（viewer） |
| POST | /v1/beijie/manifest | shift、at_minute；出具并持久化送牌单，可带 Idempotency-Key（editor） |
| POST | /v1/beijie/restore | order_no、notice_id；重试恢复原公告回执，必须带 Idempotency-Key，同键读回原回执（editor） |
| POST | /v1/beijie/publish-new | at_minute 可选（默认 09:00）；补贴办开门正式公布 8 张新告示（publisher） |

北街送牌单的判定规则：早班 08:30 发车时只有第 1 代中的原公告 4 个牌号（BJJP01–BJJP04）随车；
8 张新告示 09:00 才随第 2 代公布，故早班单为「早班」+ 4 牌号，8 张等明天；
晚班在公布后发车才是「晚班」+ 12 牌号（BJJP01–04、BJXG01–08）。

变更请求需指定 Idempotency-Key。同账号使用相同键重放内容会读回原结果。换内容须换键。
输入错误、未授权、版本冲突分别返回 400、401/403、409。错误响应带 error 和 message。
