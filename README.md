# 沿街修缮·立面补贴轮次识别

青桥街道七人商业街服务组把经营户邮件里的 FAP 与街景修缮俗称转换为正确的申报轮次，并附商户租赁权限与预算上限。

交接结果为带轮次、俗称依据、预算上限和经营主体门槛的申报去向单。

## 本地运行

使用 Python 3.11.2。应用只依赖标准库，SQLite 以 WAL 模式保存状态。
在新数据文件上运行演示。命令接受 JSON 文件，也可使用 `-` 从标准输入读取。

```sh
export CATALOG_DB=data/example.sqlite3
python3 -m app seed
python3 -m app demo
python3 -m app --actor demo-viewer --role viewer search examples/query.json
python3 -m app --actor demo-viewer --role viewer search examples/dirty-query.json
python3 -m app operate examples/operation.json --key sample-operation
python3 -m app --actor demo-viewer --role viewer search examples/after-query.json
python3 -m app deltas --limit 4
python3 -m unittest
```

正常样例首条结果为 `G-N6`。异常样例结果为空或需澄清。
可在已配置 pytest 的测试环境中运行 `pytest -q`。

## 北街送牌单场景

北街补登了 8 张立面补贴告示（`BJ-XG-01`…`BJ-XG-08`，各带牌号 `BJXG01`…`BJXG08`），
每补登一张就恢复一次原公告（`BJ-GG-2026-001`，含 4 张街牌 `BJJP01`…`BJJP04`）。
旧变更明细把每次恢复误记成新告示已公布，计数从 1 涨到 8；商户在正式发布前查不到新告示。

判定以**发车时点已经正式公布的发布代次快照**为准：

- 早班车 08:30 现在发，早于补贴办 09:00 开门公布 → 随车只有原公告 4 个牌号，
  送牌单为「班次=早班」「随车牌号=[BJJP01,BJJP02,BJJP03,BJJP04]」；
  8 张新告示状态为「已补登·待开门正式公布」，赶不上今天唯一一趟车，等明天。
- 晚班车在 09:00 公布后发，才可载 4+8 共 12 个牌号（反事实班次，系统同样核对）。
- 恢复原公告的回执走幂等表：中断后同账号同键重试读回与原件完全一致的回执，只落一次账；
  补贴办随后发布第 2 代后，商户查询即可见全部 8 张新告示。
- 7 个窗口并发查变更单，`beijie-perf` 与 `tests/test_beijie.py` 校验 p95 ≤ 30ms。

```sh
export BEIJIE_DB=/workspace/data/beijie.sqlite3
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-init
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-report
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-manifest --shift morning
python3 -m app --db "$BEIJIE_DB" --actor demo-viewer --role viewer beijie-search examples/beijie-search.json
# 中断重试：使用补登时第 4 张恢复回执的原键与同一账号，读回与原件一致的回执
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher \
  beijie-restore examples/beijie-restore.json --key bj-restore-BJ-BG-20261210-01-04
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-publish  # 补贴办开门公布 8 张新告示
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-perf --windows 7 --repeats 100
python3 -m app --db "$BEIJIE_DB" --actor beijie-desk --role publisher beijie-artifacts --out-dir deliverables
```

`beijie-artifacts` 在 `deliverables/` 写出 `北街送牌单.json/.md`、
`北街八张告示公布状态报告.json/.md` 与附单的 `北街变更单.json`。
验收测试见 `tests/test_beijie.py`（含 HTTP 七窗口 p95 与中断回执重试）。

## 业务流程

- 08:30 导入北街与滨街的补贴窗口表。
- 08:45 分开登记 FAP 的两种辖区语义。
- 09:00 查找只提供缩写的商户咨询。
- 09:10 补充街区、费用与经营主体。
- 09:30 用真实邮件样例验证改写草稿。
- 10:00 资金用完后关闭轮次，邮件仍可指向下期。

## HTTP 服务

通过环境变量传入三枚不同、长度至少 24 位的 ASCII 令牌。
`viewer` 可查询和反馈，`editor` 可导入和预演，`publisher` 可发布、回滚和审计。
`CATALOG_DB` 指定本地 SQLite 文件。`CATALOG_PORT` 可覆盖 Compose 的宿主机端口。

```sh
export CATALOG_VIEWER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_EDITOR_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
export CATALOG_PUBLISHER_TOKEN=$(python3 -c 'import secrets; print(secrets.token_urlsafe(32))')
docker compose up --build -d
```

默认 Compose 端口为 19830，健康检查为 `/healthz`。本地可运行 `python3 -m app serve --seed`。
可用接口见 [HTTP 字段](docs/http.md)，上线与回滚规则见 [变更发布](docs/releases.md)。

## 目录结构

```text
app/                  Python 应用入口、命令和 HTTP 服务
  access.py           三角色授权与请求身份
  cli*.py             JSON 子命令、输入解析和错误退出
  http_api.py         ThreadingHTTPServer 与请求并发上限
  protocol.py         版本化 HTTP 路由及 JSON 请求边界
  db.py / schema.py   SQLite WAL 初始化、事务和表约束
  inventory.py        有序输入、软撤回与草稿快照
  postings.py         版本化倒排词项及增量更新
  releases.py         发布代次、校验与回滚
  release_checks.py   样例预演及校验签名
  search.py           请求读取固定代次并分发给领域引擎
  mutations.py        在同一事务内执行领域操作和重新发布
  feedback.py        曝光与反馈登记
  journal.py         幂等回执和审计事件
  beijie.py          北街告示补登案卷、公布状态报准、送牌单与并发性能
  domain/            本业务查询、写入规则与演示数据
    contracts.py    项目约定、演示数据和可用操作
    engine.py       在线检索、推荐或答案选择
    workflow.py     业务变更校验及生成记录变更
    rewrite.py       查询和写入共用的业务规则
    beijie.py       北街时序、班次/牌号规则与送牌单装配
tests/               unittest 业务规则、并发、发布与端到端测试
examples/            正常查询、异常查询和上线操作 JSON
docs/                HTTP 合约和发布运行说明
Dockerfile           固定到 Python 3.11.2 的基础镜像
compose.yaml         API 服务和 SQLite 命名卷
requirements.txt     空依赖清单
pyproject.toml       工程元数据和可选 pytest 发现配置
```
