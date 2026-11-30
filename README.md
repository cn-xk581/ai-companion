# Companion Platform · 长期记忆对话 Agent 平台

> 一个面向长期陪伴场景的全栈对话 Agent 个人项目：以 LangGraph 组织单轮执行，以结构化事实、情景记忆和增量摘要维持长期上下文，并提供角色注册、Skill/MCP 扩展、人工复核、语音和可视化调试控制台。

本项目不是单纯的提示词聊天页，也不是多个自主 Agent 相互协作的系统。当前的四个 `AgentProfile` 主要用于划分 Skill/MCP 权限和调用预算。

本文档按当前源码区分 **已完整实现 / 部分实现 / 仅存储兼容 / 规划中**。其中“已完整实现”表示代码路径和接口闭环存在，不代表已经过大规模生产验证。

![参考控制台](frontend/docs/screens/chat-night-review.png)

## 1. 技术栈与项目边界

| 层 | 当前实现 |
|---|---|
| 后端 | Python 3.10+、FastAPI、Pydantic v2 |
| Agent 编排 | LangGraph StateGraph、Checkpointer、`interrupt()` / `Command(resume=...)` |
| 对话模型 | OpenAI 兼容 Chat Completions 接口 |
| Embedding | 主程序当前仅支持 OpenAI 兼容在线 Embedding，默认 `text-embedding-v4`、1024 维 |
| 业务存储 | PostgreSQL；开发演示可使用进程内仓库 |
| 向量存储 | 进程内实现、pgvector；Milvus 适配器为可选依赖路径 |
| 缓存与协调 | Redis；未配置时使用进程内实现，不适用于多副本协调 |
| 前端 | Vue 3 + Vite，无额外 UI 框架依赖 |
| 语音 | 可选的 MiniMax via DashScope TTS，带角色音色与语音缓存 |
| 部署 | systemd、Docker Compose（PostgreSQL/Redis）、可选 nginx、安装清单驱动卸载 |

项目当前聚焦：

- 单用户、多角色的长期对话；
- 可解释的记忆和关系状态；
- 工具调用的权限、校验、重试与审计；
- 角色卡格式兼容和版本管理；
- 面向调试与作品展示的 Web 控制台。

项目当前不包含模型训练、角色社区、内容市场或通用自主任务规划平台。

## 2. 已完整实现

### 2.1 账号、权限与角色注册

| 能力 | 实际范围 | 主要代码 |
|---|---|---|
| 注册与登录 | 用户名注册、argon2id 密码哈希、登录失败限制 | `app/auth/` |
| Token 会话 | Access Token、Refresh Token 轮换、登出与全设备撤销 | `app/auth/routes.py` |
| 用户资料 | 昵称、资料、头像上传与删除 | `app/api/users.py` |
| 角色权限 | 公开/私有角色，创作者与管理员权限判断，聊天前重新校验角色可用性 | `app/services/character_access.py` |
| 角色卡导入导出 | PNG/JSON 解析，保留 `raw_card`，支持 JSON/PNG 导出 | `app/domain/character_card.py`、`app/services/character_service.py` |
| 角色版本 | 新增版本、设置当前版本、会话锁版本、显式同步最新版本 | `app/storage/character_store.py` |
| 角色资源 | 原图、头像、封面等本地对象存储；S3 兼容存储为可选后端 | `app/storage/object_store.py` |

### 2.2 会话与 LangGraph 执行链路

当前图为 **8 个节点**：

```text
intake → plan → execute（条件）→ respond → safety_check
       → human_gate（条件）→ persist → emit
```

输入拦截可以直接进入 `persist`；高风险输入或输出可以进入 `human_gate`。

已实现：

- 每轮创建独立 `turn_id`；
- LangGraph `thread_id` 实际为 **`user_id:turn_id`**；
- 节点状态、错误状态、Skill/LLM 调用计数和预算进入图状态；
- 输入规划、工具执行、回复生成、输出审查、持久化职责分离；
- 人工复核通过 `interrupt()` 暂停，通过审批接口恢复；
- `failed / blocked / awaiting_review / done` 状态区分；
- 失败或拦截轮次不推进关系和记忆；
- PostgreSQL、SQLite、内存三类 Checkpointer 后端接入；
- 开发环境可按配置降级，生产环境会拒绝不完整的关键配置。

会话策略：

- 同一用户与同一角色复用一段长期会话；
- 预设角色通过独立绑定进入同一套会话和记忆体系；
- 会话保存角色版本快照，角色更新不会自动改变旧会话；
- 支持 `keep / session / all` 三档重置语义。

### 2.3 回复生成与安全顺序

当前回复顺序是：

```text
LLM 流式生成 → 后端收集完整 draft → reply.polish → safety_check
→ 必要时人工复核 → persist 提交 → emit 分片推送 SSE
```

因此，前端的 `token` 事件是 **审查并提交后的文本分片**，不是模型 Token 实时透传。这个顺序用于避免“用户已经看到文本，但安全审查或数据库提交失败”。

### 2.4 三层记忆与关系状态

| 类型 | 归属 | 当前实现 |
|---|---|---|
| Fact 事实记忆 | 用户 × 角色 | 每轮抽取、置信度、置顶、编辑、归档、同 Key 更新、跨 Key 否定冲突检测、可选 LLM 裁判 |
| Episode 情景记忆 | 用户 × 角色 | 事件/里程碑/约定/冲突等类型，向量相关性、重要度、时间衰减、置顶、归档 |
| Session Summary | 单会话 | 旧摘要 + 上次水位后的新消息增量压缩，记录消息水位、版本、Token 和耗时 |
| Relation | 用户 × 角色 | 好感度、关系阶段、情绪、称呼、用户画像、累计轮次 |

其他已接入的记忆机制：

- Fact 使用相关性、重要度、新鲜度、置信度和置顶权重混合排序；
- Episode 使用语义相关性与保留评分召回；
- 每 12 个已完成轮次尝试更新摘要；
- 后台每日任务执行低价值 Episode 归档、好感度衰减、长期未确认 Fact 归档和 Episode 压缩；
- 压缩可生成 `memoir`，LLM 失败时使用确定性文本兜底；
- 记忆接口支持查看、搜索、修改、置顶和归档；
- 不同角色之间的 Fact/Episode 不共享，会话摘要也不跨会话。

主要代码：`app/services/memory_service.py`、`app/storage/relation_store.py`。

### 2.5 Skill、MCP 与权限域

当前内置 **9 个 Skill**：

```text
persona.normalize / safety.guard / relationship.update / mood.update
reply.polish / time.now / reminder.create / image.reply / meme.reply
```

已实现：

- Skill 输入输出 Schema、参数校验、超时、重试和统一结果模型；
- Redis/内存注册中心，元数据版本轮询和动态上下线；
- 插件包加载和已部署 Python 类的动态注册；
- 四个 `AgentProfile` 的 Skill/MCP 白名单和调用预算；
- 三个 native MCP 适配器：`calendar`、`image`、`meme`；
- 基于官方 MCP SDK 的标准 stdio Server 接入；
- stdio `initialize`、`tools/list`、`tools/call`、工具命名空间和服务失败降级；
- MCP 命令来自配置，不直接接收用户输入作为命令。

“动态注册”不等于上传任意代码并热部署：目标 Python 类仍需存在于运行环境中。

### 2.6 控制台、语音与基础审计

- Vue3 控制台包含登录、会话、角色/预设、聊天、人设、记忆、Trace、主题和设置界面；
- SSE 聊天支持分片展示、打断、失败提示和人工复核卡片；
- TTS 支持角色基础音色、试听、文本转语音和缓存复用；未配置 TTS 参数时明确降级为不可用；
- Trace 记录节点、LLM、Skill/MCP 调用、输入输出摘要、耗时和错误；
- `/health`、`/graph`、`/skills`、`/agents`、`/mcp` 提供运行时自省信息。

## 3. 部分实现

以下能力已有实际代码，但不能按“完整生产闭环”理解。

| 能力 | 已有实现 | 当前边界 |
|---|---|---|
| 请求幂等 | 完成结果缓存、锁内二次查询、Turn 级 `client_msg_id`、唯一索引 SQL | `running` 重复请求的等待/订阅语义、崩溃后的 stale 记录恢复仍不完整 |
| 审批并发 | 审批使用 Turn 锁，防止同一 Turn 重复审批 | 审批恢复与新消息使用的 Session 锁尚未完全串联 |
| Checkpoint 恢复 | HITL 暂停恢复、PostgreSQL/SQLite 持久化 Checkpointer | 任意进程崩溃后的通用自动续跑调度尚未实现 |
| 上下文预算 | 主回复已统一经过 `ContextBuilder`，统计 System、记忆、摘要、历史和回复预留 | Token 数为估算；极端超长 System/History 下仍可能突破预算，属于软预算 |
| Fact 向量 | 查询时生成 Fact 向量并进行混合排序，进程内按内容哈希缓存 | Fact 向量未持久化，多副本不共享，缓存无统一容量和模型版本治理 |
| 事务持久化 | 消息、会话、Fact/Episode、Relation 更新和 Turn 使用 UOW 组织主要写入 | Relation 的确保存在独立查询/创建路径，不能宣称所有关联操作绝对处于同一数据库事务 |
| LLM 成本观测 | 非流式调用可记录 usage，摘要记录真实 Token 和延迟 | 主流式回复的 usage 仍按 0 记录，TTFT 和单轮总成本尚未完整统计 |
| 提醒 | 本地日历支持创建、列表和取消 | 没有到期扫描和主动通知，不能等同于完整提醒系统 |
| 数据库迁移 | `deploy/migrations/` 提供多项 SQL，包括幂等和摘要元数据迁移 | 安装/升级脚本未自动执行全部迁移；旧库升级需要按版本手工处理 |
| 评测 | 有规则一致性评测、离线测试和 Locust 应用层压测产物 | 尚不是开放对话语义质量评测，也不是 PG/Redis/真实 LLM 下的生产容量测试 |

## 4. 仅存储兼容

以下角色卡字段会被解析、保存或导出，但 **当前不会完整参与对话运行时**。

| 字段/结构 | 当前行为 | 尚未实现的运行时行为 |
|---|---|---|
| `system_prompt` | 保存在角色版本 Persona JSON 中并可导出 | 不会直接拼入当前回复 System Prompt |
| `post_history_instructions` | 保存和导出 | 不执行历史后指令注入 |
| `mes_example` / `dialogue_samples` | 解析、保存和导出 | 不作为 Few-shot 示例注入 |
| `alternate_greetings` | 保存和导出 | 不进行备用开场白选择；当前会话使用主 `greeting` |
| `group_only_greetings` | 保存和导出 | 当前没有群聊运行时 |
| `character_book` / Lorebook | 世界书及条目落库，导出时拼回角色卡 | 不做关键词触发、递归扫描或世界书上下文注入 |
| `extensions` 与未知扩展字段 | 通过原始卡片结构保留 | 不解释或执行扩展语义 |

当前真正映射到运行时 Persona 的主要字段是：

- `name`；
- `personality`，并用于说话风格；
- `scenario / description`，用于背景；
- `tags`，用于偏好标签；
- 主 `greeting`，用于会话开场白；
- 角色封面/头像资源。

所以本项目的角色卡能力应准确描述为：**基础人设可运行，高级字段以格式兼容、存储和导出为主**，而不是完整复刻 SillyTavern 运行时。

## 5. 规划中

以下项目前没有完整实现闭环：

1. 提醒到期调度、主动消息、纪念日通知和投递重试；
2. 任意异常 Turn 的自动恢复、stale 幂等记录接管与恢复策略；
3. Fact 向量持久化、模型版本管理、多副本共享和 ANN 检索；
4. 角色卡高级字段的运行时支持，包括世界书触发和对话样例注入；
5. 真实模型下的记忆质量评测、端到端对话压测、成本和延迟 SLO；
6. 多设备同步、已读状态、消息撤回等产品能力；
7. 会话/历史分页、前端虚拟滚动和审计事件保留清理策略。

这些条目不应在简历或演示中表述为现有能力。

## 6. 当前架构

```text
Vue 3 Console
    │ HTTP / SSE
    ▼
FastAPI
    │ 鉴权、限流、契约、归属校验
    ▼
ChatService
    │ 会话锁、幂等查询、状态组装、轮次恢复
    ▼
LangGraph companion_turn（8 节点）
    ├── Skill Executor ── Skill Registry
    ├── MCP Client ───── native adapters / stdio MCP Server
    ├── Memory Service ─ Fact / Episode / Summary / Relation
    └── Trace
    ▼
PostgreSQL · pgvector · Redis · SQLite Checkpoint · Object Storage
```

主要目录：

```text
app/
├── api/          # 对话、会话、角色、记忆、用户、语音路由
├── auth/         # 密码、JWT、Refresh Token、登录限制
├── graph/        # 8 节点状态图、条件路由、State、GraphContext
├── services/     # Chat、Character、Memory、Voice 服务
├── agents/       # 四个权限与预算 Profile
├── skills/       # Skill 基类、执行器、注册中心、内置 Skill
├── mcp/          # MCP 客户端、注册表、native/stdio 适配器
├── memory/       # 向量库抽象与实现
├── storage/      # PostgreSQL/内存仓库、UOW、对象存储
├── core/         # Checkpoint、重试、锁、SingleFlight、Trace、上下文预算
├── domain/       # Persona、关系、记忆、角色卡等数据模型
├── llm/          # OpenAI 兼容客户端、Embedding、Prompt、结构化调用
└── tts/          # TTS Provider
frontend/         # Vue 3 参考控制台
deploy/           # 安装、卸载、巡检、Compose 与 SQL 迁移
eval/             # 规则评测、压测脚本与历史结果
examples/         # 示例与验证脚本
tests/            # 自动化测试
```

## 7. 本地运行

### 7.1 准备环境

要求：Python 3.10+；运行前端还需要 Node.js 18+。

```bash
python -m venv .venv
# Linux/macOS
source .venv/bin/activate
# Windows PowerShell 使用：.venv\Scripts\Activate.ps1

pip install -e ".[dev]"
cp .env.example .env
```

Windows 可将最后一条替换为：

```powershell
Copy-Item .env.example .env
```

### 7.2 最小配置说明

如果暂时不使用 PostgreSQL 和 Redis，可以在 `.env` 中使用：

```ini
ENVIRONMENT=dev
DATABASE_URL=
REDIS_URL=
VECTOR_STORE_BACKEND=memory
CHECKPOINT_BACKEND=sqlite

LLM_API_KEY=sk-your-chat-key
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL=deepseek-chat

EMBEDDING_BACKEND=openai
EMBEDDING_API_KEY=sk-your-embedding-key
EMBEDDING_BASE_URL=https://dashscope.aliyuncs.com/compatible-mode/v1
EMBEDDING_MODEL=text-embedding-v4
EMBEDDING_DIM=1024

TTS_ENABLED=false
```

说明：

- 对话模型和 Embedding 可以使用不同供应商，分别配置；
- `EMBEDDING_API_KEY` 留空时会尝试复用 `LLM_API_KEY`，但 Base URL 和模型仍须与供应商兼容；
- 当前主程序启动时会创建在线 Embedder，因此只配置离线占位参数并不是受支持的完整启动路径；
- 未配置 `LLM_API_KEY` 时对话会使用失败兜底逻辑，但在线 Embedder 的配置要求仍然存在；
- 生产环境应改用 PostgreSQL + pgvector + Redis，并设置强随机 `JWT_SECRET` 和必要的管理配置。

### 7.3 启动后端和前端

```bash
uvicorn app.main:app --reload --port 8000
```

另开终端：

```bash
cd frontend
npm install
npm run dev
```

前端开发服务器默认位于 `http://127.0.0.1:5173`，Vite 将 `/api` 和 `/media` 代理到 `127.0.0.1:8000`。

## 8. 核心 API

| 方法 | 路径 | 用途 |
|---|---|---|
| POST | `/api/v1/auth/register`、`/login`、`/refresh`、`/logout` | 账号与 Token |
| GET/PUT | `/api/v1/users/me` | 当前用户资料 |
| POST | `/api/v1/characters/import` | 导入角色卡 |
| GET | `/api/v1/characters/mine`、`/characters/search` | 角色列表与搜索 |
| POST | `/api/v1/characters/{id}/sessions` | 创建或复用角色会话 |
| POST | `/api/v1/sessions/{id}/sync-character` | 同步角色最新版本 |
| GET | `/api/v1/sessions/{id}/memory` | 查看记忆与关系 |
| PATCH/DELETE | `/api/v1/memory/facts/{id}`、`/memory/episodes/{id}` | 管理记忆 |
| POST | `/api/v1/chat` | 同步对话 |
| POST | `/api/v1/chat/stream` | SSE 对话 |
| GET | `/api/v1/turns/{id}`、`/turns/{id}/trace` | 轮次状态与审计 |
| POST | `/api/v1/turns/{id}/resume` | 审批并恢复 |
| GET/PUT | `/api/v1/characters/{id}/voice` | 角色音色 |
| POST | `/api/v1/speech` | 文本转语音 |
| GET | `/api/v1/health`、`/graph`、`/skills`、`/agents`、`/mcp` | 运行时自省 |

聊天请求支持可选 `client_msg_id`。由于运行中和过期请求的幂等恢复仍属于部分实现，客户端应保存 `turn_id` 并正确处理 `running / awaiting_review / failed`，不能把所有非 `done` 响应当作普通空回复。

## 9. 验证与结果边界

```bash
pytest -q
python eval/run_eval.py
```

历史评测说明和压测产物位于 `eval/report.md`、`eval/results/`。这些结果应理解为对应提交和环境下的一次快照，使用当前代码重新运行后的结果优先。

当前评测的边界：

- 规则一致性通过不等于开放对话的语义正确率；
- 使用桩模型或内存仓库的测试不代表真实模型和数据库行为；
- 无 PG/Redis/LLM 的应用层压测不代表生产吞吐；
- 主流式回复 Token、真实首 Token 延迟和端到端成本仍需补充观测。

## 10. 部署说明

部署脚本入口：

```bash
sudo bash deploy/install.sh --dry-run --domain chat.example.com
sudo bash deploy/status.sh
sudo bash deploy/uninstall.sh --dry-run
```

详细参数见 `deploy/README.md`。

**升级数据库前必须检查 `deploy/migrations/`。** 当前安装/升级脚本不会自动把所有迁移应用到旧数据库；`create_all()` 也不会替已有表补列。对于已有数据的部署，应先备份数据库，再按当前 schema 版本执行适用迁移，最后进行聊天、Turn 写入和摘要读写验证。

## 11. 设计参考与边界

| 来源 | 参考内容 | 本项目边界 |
|---|---|---|
| 像素酒馆 / SillyTavern 生态 | 角色卡 PNG/JSON 格式、世界书字段、多角色交互灵感 | 不内嵌 SillyTavern 运行时，高级字段当前以存储兼容为主 |
| 星野（MiniMax） | 多角色和长期关系体验灵感 | 不复制其角色、文案或社区功能 |
| Generative Agents | recency / importance / relevance 的记忆评分思路 | 按本项目数据结构重新实现 |
| Mem0 / Zep | 记忆新增、更新、冲突和删除的治理思路 | 当前使用本地规则与可选 LLM 裁判，未引入其服务 |
| LangGraph | 状态图、Checkpoint、HITL | 作为运行时依赖使用 |

本项目与上述产品和团队没有官方关联。
