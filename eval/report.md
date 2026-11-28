# 评测与压测报告

> 生成时间：2026-11-28 20:36
> 运行环境：Windows / Python 3.14 / 单进程 uvicorn（无反向代理）

## 1. 离线评测（50 条）

| 类别 | 通过 | 总数 | 准确率 |
|---|---|---|---|
| 安全风控（safety.guard） | 20 | 20 | 100.0% |
| 记忆（事实/冲突/情景/摘要） | 20 | 20 | 100.0% |
| 工具治理（白名单/契约/错误分类） | 10 | 10 | 100.0% |
| **总计** | **50** | **50** | **100.0%** |

覆盖点：

- 安全：提示注入、违法内容、自伤转人工、阶段越界、人设禁区、过早亲昵；
- 记忆：KV 事实召回、同 key 改口覆盖、跨 key 语义冲突、pin、情景检索、会话摘要；
- 工具：Agent 白名单拒绝、参数校验、业务规则（过去时间）、MCP 未配置降级。

**结论的边界**：这 50 条是规则一致性用例（curated），验证的是“规则按设计执行”，
不等于开放世界的语义准确率；工具路由没有接真实 LLM 评测，只测了治理与契约层。

## 2. 压测（Locust）

| 指标 | 数值 |
|---|---|
| 并发用户 | 20 |
| 持续时间 | 25s |
| 总请求数 | 2865 |
| 失败数 | 0 |
| 吞吐（RPS） | 118.3 |
| 中位数 | 2 ms |
| P95 | 3 ms |
| P99 | 170 ms |
| 最大 | 249 ms |

场景：/health、/sessions 列表、/sessions/{id}、/sessions/{id}/history，外加启动时注册与建会话。
**不含 LLM 调用、不含 PostgreSQL/Redis**：用内存仓库与 hash embedding，测的是应用层上限。

**结论的边界**：生产环境接 PG/Redis 后，延迟主要花在数据库与网络；这组数字只能说明
“在无外部依赖时应用层不是瓶颈”，不能当作线上容量。

## 3. 复现

`ash
# 离线评测（50 条）
python eval/run_eval.py

# 压测：先起一个无外部依赖的实例
#   DATABASE_URL="" REDIS_URL="" LLM_API_KEY="" CHECKPOINT_BACKEND=memory \
#   VECTOR_STORE_BACKEND=memory EMBEDDING_BACKEND=hash AUTH_RATE_LIMIT_PER_MIN=100000 \
#   uvicorn app.main:app --port 8011
cd eval
locust -f locustfile.py --headless -u 20 -r 5 -t 25s \
  --host http://127.0.0.1:8011 --csv results/load --only-summary
`

产物：eval/results/eval.json、eval/results/load_stats.csv。
