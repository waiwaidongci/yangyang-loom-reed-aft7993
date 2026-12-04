# 手织机钢筘毛刺复测排程

篱湾手织工房两班钢筘养护组的纯后端工作流。织机换筘后班组记录累计使用时长和首次验出毛刺的节点。历史表只算更换件的平均寿命，期末仍完好的钢筘被排除，当前钢筘已安稳运行的时数也未体现在下班复测。交接考虑现有时数后的近期毛刺概率、条件剩余中位时数，以及按计划织机分派的复测台位。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18327/healthz
curl --fail http://127.0.0.1:18327/api/workflow
```

直接访问 API 使用端口 19327，通过网关使用 18327，PostgreSQL 映射至 17827。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `liwan-reed-inspection-L12.csv` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-loom-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/loom-reed-wear-intervals` 定位 `liwan-reed-inspection-L12.csv`。自有批次通过 `POST /api/loom-reed-wear-intervals` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 含右删失的 Weibull 加速失效模型 指标 `holdout_censored_nll_gain`。门槛为 ≥ 0.12，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18327/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-loom-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/reed-inspection-roster?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

### 织机钢筘养护交接

`liwan-reed-inspection-L12.csv` 登记钢筘密度、粗糙纱线比例、打纬速度及使用小时。已结档研究分为准确毛刺观察（`burr_found=1`）和截至记录时仍无毛刺（右删失）。至少各有十二条。当前运转钢筘填 `study_record=0`，当前仍无毛刺，时长按累积使用小时填报。

Weibull AFT 用标准化测量估计对数尺度和一个全局形状参数。准确事件贡献概率密度，右删失贡献观测时长后的生存概率。按事件标志分层留出四分之一历史，验收相对无特征模型的平均负对数似然降幅。有运营条目时以全历史复拟合。对于已经使用 t 小时且仍无毛刺的钢筘，预测未来 h 小时首次出现毛刺的概率为 1−S(t+h)/S(t)，并报告条件剩余中位时长。历史回放只展示留出中尚无毛刺的条目。字段超出可见范围时交人工核对。

审批后 `capacity` 是可用复测台位数。班长按条件概率、计划开机倒计时和编号排序领取，交接按织机分组计数、剩余排程和待建立基准数据的钢筘。容量为零仍返回所有待办编号。

### 续用凭据与巡查补证交接（Solo-BingwuYear-11）

钢筘毛刺只在巡查时查验：同一钢筘按巡查时数排序，寿命时段取「上次无刺巡查时数 → 初见毛刺巡查时数」之差；始终无刺的钢筘以末次无刺巡查右删失。巡查批次（`POST /api/reed-inspection-records`，别名 `/api/reed-patrol-records`、`/api/reed-patrols`、`/api/patrol-records`、`/api/patrols`、`/api/inspection-records`、`/api/inspections`）以 `{name, kind, records[]}` 入账，`kind` 为 `patrol`/`supplement`/`correction`；`POST /api/supplementary-evidence` 是强制 `supplement` 的补证入口。每条记录接受 `reed_id`（或 `reed`/`id`）、`hours`（或 `run_hours`/`inspected_hours` 等）、`burr_found`（或 `burr`/`has_burr`）等别名，批次返回每筘时段与中位时段摘要，`GET /api/reed-inspection-records/{id}/intervals` 可回读。

审核员批准运行时，系统把该模型冻结为「凭据模型版本」（`GET /api/credential-versions`、`/api/credential-versions/{run_id}`）：固定分层留出的 38 个样本编号、训练缩放器与系数、无特征基线系数。晚到/更正巡查记录入账时，对所有命中其原留出样本的获批版本，用**冻结模型**在更正后的原留出样本上重算 `holdout_censored_nll_gain`；低于 0.12 即把该版本置为 `halted` 并停发这版凭据（`POST /api/continuation-credentials` 对 halted 版本返回 409 `credential_version_halted`），同时把该版本下已发未签的凭据置为 `awaiting_recheck`。

续用凭据按获批发布产物中该钢筘的 `conditional_median_hours_left`（条件剩余中位时数）开具，`scheduled_hours` 即原定时数并永久冻结在 `original_estimate` 中。开具入口：

- `POST /api/continuation-credentials`（别名 `/api/reed-credentials`、`/api/usage-credentials`、`/api/credentials`、`/api/credential`），体为 `{run_id, reed_id}` 开单筘，或 `{run_id, reed_ids:[...]}` / `{run_id, all_reeds:true}` 批量；也可 `POST /api/runs/{run_id}/continuation-credentials`（或 `/api/runs/{run_id}/credentials`）。同 `(run_id, reed_id)` 重复开具返回原凭据。
- 列表 `GET /api/continuation-credentials?state=&run_id=&reed_id=&limit=&offset=`，详情 `GET /api/continuation-credentials/{id}` 含时间线。

签收与补证并发由数据库行锁与状态机保证顺序：

1. **先签的照用**：凭据在补证入账前由审核员 `POST /api/continuation-credentials/{id}/sign`（评审员角色；另有 `/sign-off`、`/accept`、`PUT /sign`、`PUT|POST /review` 别名）签收，依据为 `original_estimate`，状态 `signed`、`signing_basis.basis="original"`；此后补证即使触发停发，也不改动已签凭据。
2. **补证先入账就等复核**：凭据先进入 `awaiting_recheck`，直接按原估计签收返回 409 `recheck_required`。审核员换用在同批更正样本上重新跑通并获批的新模型，经 `POST /api/continuation-credentials/{id}/reestimate`（体 `{run_id}`）或在签收时带 `reestimate_run_id` 复估：新模型给出的剩余中位时数 `>= scheduled_hours` 才准签，`signing_basis.basis="reestimated"` 记录新运行、新门槛指标与数值；不足则凭据置 `returned` 并以 409 `credential_hours_insufficient` 退回，`POST /api/continuation-credentials/{id}/reopen` 可按新获批模型重开一张关联 `replacement_of` 的新凭据。

原估计与签收依据均可回读：`GET /api/continuation-credentials/{id}/original-estimate` 与 `GET /api/continuation-credentials/{id}/signing-basis`，全部状态动作写入 `audit_events`（审核员经 `GET /api/audit` 读取），凭据详情的 `timeline` 也按资源回读。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `loom` | 类别字符串 |
| `density_teeth_cm` | 4–100 |
| `abrasive_yarn_pct` | 0–100 |
| `beatups_per_minute` | 6–160 |
| `run_hours` | 0.1–5000 |
| `needs_by_hours` | 0–120 |
| `study_record` | 0–1 |
| `burr_found` | 0–1 |

调优字段为 `forecast_hours`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
