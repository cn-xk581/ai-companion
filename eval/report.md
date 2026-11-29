# 评测与压测报告

> 生成时间：2026-11-29 09:35
> 运行环境：Windows / Python 3.14 / 单进程 uvicorn（无反向代理）
> 代码版本：`e9bbded` 之后（含 TTS 幂等、预设绑定、单会话、管理员、头像与立绘）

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

本轮修正：提醒用例不再写死日期，按预期结果动态生成未来/过去时间，避免评测随日期失效。

**结论的边界**：这 50 条是规则一致性用例（curated），验证的是“规则按设计执行”，
不等于开放世界的语义准确率；工具路由没有接真实 LLM 评测，只测了治理与契约层。

## 2. 自动化回归（110 条）

`pytest -q` → **110 passed / ~18s**（不触网、不依赖 PG/Redis）。

新增覆盖（相对上一版报告）：

- 单会话：同一用户 × 同一角色/预设只复用一段，`preset_id` 聊天后不丢；
- 预设：首次点击创建影子角色并绑定记忆，重复点击复用，影子角色不出现在「我的角色」；
- 流式安全：draft 先审查后推送，复核态不泄露 draft，token 拼接等于最终回复；
- 角色权限：公开/私有/管理员 × view/chat/edit/export 矩阵，搜索不漏私有角色，转私有后旧会话下一轮 403；
- 事务：消息 / 会话 / 关系/记忆 / turn 同一 UoW，异常全回滚；
- 标准 MCP：stdio 握手、动态 tools/list、真实 Time Server 调用、配置解析；
- 语音：并发同段文本只执行一次，第二个请求 409；完成后命中缓存；
- 管理员：`is_admin` 账号免运维令牌切换能力，普通用户仍 403；
- 角色卡：PNG/JSON 导入导出、头像/封面、会话版本锁定；
- 记忆：事实/情景/摘要、冲突覆盖、pin、衰减与注入预算。

## 3. 压测（Locust）

| 指标 | 数值 |
|---|---|
| 并发用户 | 20 |
| 持续时间 | 25s |
| 总请求数 | 2825 |
| 失败数 | 0 |
| 吞吐（RPS） | 116.96 |
| 中位数 | 2 ms |
| P95 | 10 ms |
| P99 | 200 ms |
| 最大 | 326 ms |

场景：`/health`、`/sessions` 列表、`/sessions/{id}`、`/sessions/{id}/history`，外加启动时注册与建会话。

**不含 LLM 调用、不含 PostgreSQL/Redis**：用内存仓库与 hash embedding，测的是应用层上限。
注册限流在本轮压测中调高到 `AUTH_RATE_LIMIT_PER_MIN=1000`，否则 20 个并发用户会在 1 分钟内触发 429，失败率会被认证防护污染。

**结论的边界**：生产环境接 PG/Redis 后，延迟主要花在数据库与网络；这组数字只能说明
“在无外部依赖时应用层不是瓶颈”，不能当作线上容量。

## 4. 复现

```bash
# 离线评测（50 条，动态时间）
python eval/run_eval.py

# 自动化回归（110 条）
pytest -q

# 压测：先起一个无外部依赖的实例
DATABASE_URL="" REDIS_URL="" LLM_API_KEY="" \
CHECKPOINT_BACKEND=memory VECTOR_STORE_BACKEND=memory EMBEDDING_BACKEND=hash \
AUTH_RATE_LIMIT_PER_MIN=1000 \
uvicorn app.main:app --port 8011

cd eval
locust -f locustfile.py --headless -u 20 -r 5 -t 25s \
  --host http://127.0.0.1:8011 --csv results/load --only-summary
```

产物：`eval/results/eval.json`、`eval/results/load_stats.csv`。
