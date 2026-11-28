# Companion Platform · 陪伴 Agent 平台

> 自托管的长期记忆对话 Agent 平台：**角色可导入、记忆会演化、执行可恢复、能力可插拔**。

**定位**

- **产品**：面向「多角色、长期陪伴」场景的平台底座，不是单个聊天应用；
- **工程**：Runtime（会话执行）+ Memory Engine（三层记忆）+ Character Registry（角色注册表）
  + Extension（Skill/MCP）+ Console（调试与运营界面）；
- **形态**：单机可跑，接口与存储按多副本设计；前端是参考控制台，也可以只接 HTTP/SSE。

**规模**：79 个 Python 文件 / 约 10.6k 行；21 个前端源文件；92 个离线用例；8 个业务 Skill / 4 个 Agent / 3 个 MCP 适配器。

![夜灯主题 · 人工复核](frontend/docs/screens/chat-night-review.png)

---

## 目录

- [这个项目是什么](#这个项目是什么)
- [平台能力](#平台能力)
- [为什么是平台，而不是一个聊天应用](#为什么是平台而不是一个聊天应用)
- [工程能力](#工程能力)
- [架构](#架构)
- [架构与亮点（当前版本）](#架构与亮点当前版本)
- [平台扩展点](#平台扩展点)
- [灵感来源](#灵感来源)
- [关键设计决策](#关键设计决策)
- [技术栈](#技术栈)
- [目录结构](#目录结构)
- [快速开始](#快速开始)
- [API](#api)
- [参考控制台（前端）](#参考控制台前端)
- [部署与卸载](#部署与卸载)
- [质量与验证](#质量与验证)
- [已知限制与路线图](#已知限制与路线图)
- [演进记录](#演进记录)

---

## 这个项目是什么

大多数「AI 伴侣」项目是**一个角色 + 一段提示词 + 一个聊天页**：换角色要改代码，聊久了人设漂移，
记忆塞回上下文，崩溃就丢状态。这个项目把陪伴对话拆成**可复用的平台原语**：

| 平台原语 | 解决的问题 | 本项目实现 |
|---|---|---|
| **身份与多租户** | 谁能用、能用到什么程度 | `users / user_auth / user_profile`，argon2id、access+refresh、禁言/封禁 |
| **角色注册表** | 角色从哪来、怎么演进、怎么隔离 | `characters / character_versions / lorebooks`，PNG/JSON 导入、版本快照、搜索 |
| **会话运行时** | 一次对话怎么跑、崩了怎么办 | LangGraph 7 节点、按轮 checkpoint、HITL、SSE |
| **记忆引擎** | 半年后还记不记得你 | `relation_facts / relation_episodes / session_summaries`，冲突覆盖 + 衰减 + 压缩 |
| **能力扩展** | 新工具怎么接、权限怎么控 | Skill/MCP 双层白名单、Redis 注册中心、动态上下线 |
| **安全与审计** | 越界、注入、幻觉怎么管 | 分级风控、人工复核、全链路 span |
| **交付** | 怎么装、怎么卸干净 | 清单驱动 install/uninstall、dry-run、systemd + compose |

**适合谁**

- 想快速做一个「多角色 + 长期记忆」产品的团队：角色、记忆、会话、权限都是现成的；
- 想研究 Agent 工程的同学：这是完整的 Runtime + Memory + Governance 样本；
- 想自托管、不想把用户对话交给第三方的场景：一条命令装在自己服务器上。

**不做什么**

- 不做模型训练/微调，不绑定某一家模型；
- 不做内容社区/角色市场（注册表是底座，运营可以另建）；
- 不追求「全自动通用 Agent」，而是把**陪伴对话**这一垂直场景做深。

---

## 平台能力

| 能力 | 平台化表现 | 实现位置 |
|---|---|---|
| 角色注册 | 导入 SillyTavern PNG/JSON（V1–V3），版本快照、世界书、按名字/标签搜索 | `character_service` + `characters` |
| 角色版本 | 改人设 = 新版本；会话锁版本，显式同步 | `character_versions` + `sessions` |
| 角色对话 | 一个用户 × 一个角色只保留一段长期对话；不同角色互不串味 | `sessions` + `session_summaries` |
| 三层记忆 | 事实 / 共同经历 / 会话摘要，冲突软覆盖、时间衰减、LLM 压缩 | `memory_service` + `relation_*` |
| 关系状态 | 好感 / 阶段 / 情绪 / 专属称呼，按用户×角色隔离 | `user_character_relations` |
| 音色与语音 | 每个角色绑定基础音色 + 固定参数；开场白自动朗读，后续回复可手动转语音（缓存复用） | `character_voices` / `speech_cache` + `VoiceService` |
| 会话执行 | 7 节点图、按轮 checkpoint、人工复核中断恢复 | `graph/` + `checkpointing` |
| 能力编排 | Skill 管业务规则，MCP 管外部资源，Agent 白名单隔离 | `skills/` + `mcp/` + `agents/` |
| 安全风控 | 注入拦截、阶段越界、自伤转人工、违法拒绝 | `safety.guard` + `human_gate` |
| 可观测 | 每次 LLM/Skill/MCP 调用留 span，决策可回放 | `core/tracing.py` |
| 交付运维 | 一键安装/升级/卸载、卸载前预演、安装清单回收 | `deploy/` |

---

## 为什么是平台，而不是一个聊天应用

| 单角色应用 | 本平台 |
|---|---|
| 角色写死在代码/提示词里 | 角色是注册表数据，可导入、可版本化、可搜索 |
| 记忆 = 把聊天记录塞回上下文 | 记忆是独立引擎：结构化事实 + 情景 + 摘要，有冲突/衰减/预算 |
| 一个角色可开多段 | 关系（用户×角色）+ 单会话线程，L2/L3 分层但仍按角色隔离 |
| 工具调用写死在流程里 | Skill/MCP 可插拔，白名单 + 注册中心，动态上下线 |
| 进程挂了这轮就没了 | 按轮 checkpoint，崩溃/复核后继续跑 |
| 手工部署、卸载留一堆残留 | 清单驱动安装/卸载，dry-run + 自检 |

---

## 工程能力

| 能力 | 位置 | 说明 |
|---|---|---|
| **Skill / MCP 严格分层** | `app/skills`、`app/mcp` | Skill 管业务规则；MCP 只对接外部资源，不含业务 |
| **多 Agent 隔离** | `app/agents` | 4 个 Agent，Skill 白名单 + MCP 白名单 + 调用预算 |
| **Redis 能力注册中心** | `app/skills/registry.py` | `skill:meta` + `skill:rev`，动态上下线/注册不重启 |
| **断点续跑** | `app/core/checkpointing.py` | 每轮一个 thread；人工复核、进程崩溃都能接着跑 |
| **SingleFlight** | `app/core/singleflight.py` | 同参并发合并（进程内 + Redis），失败不缓存 |
| **错误分类重试** | `app/core/errors.py` | 只重试瞬时/限流错误，有上限、有退避、有审计 |
| **防死循环** | `app/core/loopguard.py` | 轮次 / 预算 / 重复调用 / 无进展 四道闸门 |
| **人工复核** | `app/graph/nodes/wrapup.py` | `interrupt` 冻结草稿，approve 发、reject 换安全话术 |
| **全链路审计** | `app/core/tracing.py` | LLM/Skill/MCP/节点逐条落库：入参、出参摘要、耗时、token、错误 |
| **幻觉治理** | 执行器 + `reply.polish` | 工具白名单 + 入参/出参 Schema + 出戏/越界清洗 |
| **上下文治理** | `app/core/context_window.py` | 预算驱动裁剪 + 历史摘要 |
| **一键部署/卸载** | `deploy/` | 安装清单驱动回收，卸载前可预演、删完自检 |

---

## 架构

![LangGraph 内部结构](frontend/docs/screens/langgraph-flow.png)

> `companion_turn`：7 个节点 + 条件边。`intake` 负责召回与输入风控；`plan` 决定是否调工具；
> `respond` 后必经 `safety_check`；高风险进 `human_gate` 挂起，恢复后统一到 `persist` 落库。
> 每轮一个 checkpoint（`user:session:turn`），已完成节点不重跑。

```
接入层  FastAPI（鉴权 / 限流 / 契约 / 错误码）
   ↓
编排层  ChatService + LangGraph（7 节点；只做状态转换与路由）
   ↓
业务层  Skill（人设、风控、关系、情绪、润色、记忆、提醒/画图/表情的业务包装）
   ↓
适配层  MCP（calendar / image_gen / meme_library，只对接外部资源）
   ↓
PostgreSQL · Redis · 本地文件 · 第三方 HTTP
```

**一轮对话**

```
SSE: meta → token* → done
        │
intake（人设校验 / 输入风控 / 记忆召回）
  ├ block ──────────────► persist（安全话术，不调模型）
  ├ review ─────────────► human_gate（自伤等高风险）
  ↓ allow / soft
plan（LLM 判断要不要用工具）
  ├ 有工具 → execute（提醒 / 画图 / 表情，走 Skill + MCP）
  └ 无工具 ─────────────────────────────┐
                                        ▼
respond（LLM 流式说话 → reply.polish 润色）
  ↓
safety_check（出戏 / 越界 / 超长）
  ├ review → human_gate（approve / reject）
  ↓
persist（情绪推进 → 关系推进 → 记忆抽取 → 消息/快照落库）
```

**四个 Agent（白名单互相隔离）**

| Agent | 能用的 Skill | 能访问的 MCP |
|---|---|---|
| `companion_intake` | persona.normalize / safety.guard | — |
| `companion_replier` | reply.polish | — |
| `companion_tools` | reminder.create / image.reply / meme.reply | calendar.* / image.* / meme.* |
| `companion_state` | mood.update / relationship.update | — |

隔离：replier 调 `reminder.create` 会被 Skill 白名单拒绝；即使把 Skill 塞进白名单，缺少 `calendar.*` 也会被 MCP 层拒绝。

---

## 架构与亮点（当前版本）

### 分层

```
接入    FastAPI ─ 鉴权(JWT+refresh) / 角色卡上传 / SSE / 运维接口
          │
编排    ChatService + LangGraph（turn → plan → execute → reply → safety → wrapup）
          │            只做状态转换、路由、预算
业务    Skill：人设 / 风控 / 关系 / 情绪 / 记忆 / 提醒 / 画图 / 表情
          │            规则用确定性代码，模型只负责“说什么、要不要用工具”
适配    MCP：calendar / image_gen / meme_library（只对接外部资源）
          │
存储    PostgreSQL（业务表 + pgvector）· Redis（缓存/注册中心）· 对象存储（本地或 S3/OSS）
```

### 三个业务域

| 域 | 关键表 | 说明 |
|---|---|---|
| 账号 | `users` / `user_auth` / `user_profile` | BIGINT 主键、argon2id、access+refresh 轮换、禁言/封禁状态 |
| 角色 | `characters` / `character_versions` / `character_lorebooks` / `character_lorebook_entries` / `character_media` | 角色卡导入导出、版本快照、世界书、头像 |
| 会话与记忆 | `sessions` / `messages` / `turns` / `turn_events` + `user_character_relations` / `relation_facts` / `relation_episodes` / `session_summaries` | 单角色单会话、锁版本、三层记忆、全链路审计 |

### 三层记忆（和酒馆最大的区别）

```
L1 用户事实      relation_facts       生日 / 过敏 / 称呼 / 忌口（KV + 置信度 + pin）
L2 共同经历      relation_episodes    约定、里程碑、争吵、未解决的线头（向量 + 情感 + 1~10 重要度）
L3 会话记忆      session_summaries    这段对话的滚动摘要 + 未完成线头
关系状态         user_character_relations  好感 / 阶段 / 情绪 / 专属称呼 / 累计轮次
```

- **归属**：L1/L2 挂在「用户 × 角色」的 relation 上，跨会话共享；L3 只属于一段会话，不串味；
- **写入**：每轮抽取 `{facts, events, affinity_delta}`；每 12 轮生成摘要；每日归档；
- **冲突覆盖**：同 key 冲突 → 旧值 `superseded`、新值 active，保留“曾经…现在…”的演变链；
  不同 key 但语义冲突（爱吃辣 → 胃不好戒辣）用相似度 + 否定翻转检测，再让 LLM 裁判确认；
- **遗忘**：`0.4*recency + 0.3*importance + 0.3*relevance`，半衰期 3/14/90 天；
  importance≤3 且 14 天未访问归档，pin/里程碑豁免；>200 条按月用 LLM 合并成 `memoir`；
- **注入**：会话摘要 → 事实（pinned 优先）→ 情景 Top3，600 token 预算；称呼/身份进 system prompt 的【你们的关系】；
- **可控**：事实可改/置顶/删除，情景可置顶/删除，历史可追溯，重置分三档（保留 / 清本会话 / 彻底）。

### 角色卡

- 导入 PNG（tEXt `ccv3`/`chara`）或 JSON（V1/V2/V3），**raw_card 原样保留**，未知字段不丢；
- 世界书按 SillyTavern 字段落表，导出时拼回 `character_book`；
- 头像自动抽内嵌图压成 256 webp；原始 PNG 存对象存储（本地 / S3 兼容），导出时重写 `ccv3`+`chara`；
- 搜索按名字/昵称/标签，搜到即可开聊；导出/删除只允许 `creator_id` 本人。

### 会话

- 同一角色可有多段会话；创建时**锁定角色版本**，角色更新不改变老会话；
- 需要跟进新版时，在会话设置里显式「同步到最新版本」；
- 一轮对话 = 一个 checkpoint（`user:session:turn`），崩溃/人工复核都能续跑；
- SSE：`meta → token* → done`，前端按气泡渲染，支持一段回复拆多条。

### 亮点（一句话版）

1. **越聊越懂你**：事实、经历、摘要三层记忆 + 冲突覆盖 + 遗忘曲线，不是把聊天记录塞回提示词；
2. **人设不漂移**：关系/情绪/阶段是图状态 + 规则推进，模型只负责说话；
3. **角色卡无损**：PNG/JSON 导入导出、版本快照、世界书、原始卡兜底；
4. **角色之间不串味**：一个用户×角色一段对话，L3 记忆按会话隔离，L1/L2 跨角色/会话共享；
5. **可解释**：每次 LLM/Skill/MCP 调用、每个决策都有 span，排障不靠猜；
6. **可运营**：Skill 注册中心动态上下线，白名单隔离，错误分类重试、SingleFlight、防循环；
7. **可部署**：清单驱动安装/卸载，dry-run，systemd + nginx + compose，卸载可自检。

### 关键取舍

| 取舍 | 选择 |
|---|---|
| 记忆存哪 | 结构化事实 + 情景摘要 + 向量检索，而不是全文回灌 |
| 冲突处理 | 软覆盖（保留演变链），不是物理删除 |
| 版本策略 | 会话锁版本 + 显式同步，避免“人设突然变了” |
| 角色卡保真 | `raw_card` + 原始 PNG 兜底，导出 1:1 |
| 失败处理 | 规则先行、模型兜底；记忆/摘要失败不阻断对话 |

---

## 平台扩展点

平台的价值在于「不改核心代码也能长出新的角色、能力和记忆策略」：

| 扩展 | 怎么做 | 入口 |
|---|---|---|
| **新角色** | 导入 PNG/JSON 卡，或调用 `POST /characters/import` | `CharacterService.import_card` |
| **新能力** | 实现一个 `Skill`（输入/输出 Schema + 版本 + 依赖的 MCP），注册即生效 | `app/skills/base.py`、`build_builtin_skills()` |
| **新外部资源** | 写一个 MCP adapter，声明工具 Schema，加到注册表 | `app/mcp/adapters/`、`build_default_registry` |
| **新记忆策略** | 替换 `MemoryService` 的召回/写入/压缩，或换 `RelationStore` 实现 | `app/services/memory_service.py` |
| **新存储** | 实现 `Repository` / `RelationStore` / `VectorStore` / `ObjectStorage` 接口 | `app/storage/`、`app/memory/` |
| **新渠道/前端** | 只依赖 HTTP + SSE，控制台只是参考实现 | `GET /api/v1/...`、`POST /api/v1/chat/stream` |
| **新模型** | OpenAI 兼容接口，换 `LLM_BASE_URL/LLM_MODEL` 即可 | `app/llm/` |

约束：Skill 只声明**与实例无关**的能力（输入输出、依赖、固有校验），
阶段/角色/配额这类实例策略放在 Agent 白名单或编排层；记忆策略与存储通过接口替换。

---

## 灵感来源

这个项目的产品形态、卡格式和记忆机制参考了以下作品/项目，特此致谢：

| 来源 | 借鉴了什么 | 边界 |
|---|---|---|
| **像素酒馆 / SillyTavern 生态** | 角色卡的 PNG/JSON 格式（`chara` / `ccv3`、V1–V3）、`character_book` 世界书字段、多角色卡片的交互 | 只做**格式兼容**，不内嵌酒馆运行时，也不复制其界面 |
| **星野（MiniMax）** | 「千人千面」「越聊越懂你」的长期羁绊体验、角色卡带来的社区感 | 不做角色市场/内容社区，不复制其角色与文案 |
| **Generative Agents** | 记忆检索的 recency / importance / relevance 打分思路 | 只取公式思想，参数按本项目场景重定 |
| **Mem0 / Zep** | 记忆冲突的 ADD / UPDATE / DELETE 决策思路 | 用规则 + LLM 裁判实现，未引入其依赖 |
| **LangGraph** | 状态图、checkpoint、`interrupt` 人工复核 | 作为运行时依赖使用 |

说明：以上仅为设计与格式参考，本项目与这些产品/团队**没有官方关联**；
相关名称与商标归各自所有者。角色卡导入只处理用户自己提供的文件。

---

## 关键设计决策

1. **状态入图，不进提示词**：人设/阶段/情绪是 `CompanionState` 的字段，节点读写、`persist` 统一落库；
   换人设、关系升级都可解释、可回放。
2. **规则与模型分离**：关系推进、情绪变化、风控分级、记忆筛选全是确定性代码（带单测）；
   模型只负责「说什么」和「要不要用工具」。
3. **双层白名单**：Skill 白名单决定「谁能用哪个能力」，MCP 白名单决定「这个 Agent 能碰哪些外部资源」，
   后者防止「用合法 Skill 夹带未授权数据源」。
4. **按轮检查点**：`thread_id = user:session:turn`，人工复核是 `interrupt` 挂起而不是阻塞线程；
   approve/reject 恢复时，已完成的节点不重跑（有用例断言 span 数不变）。
5. **写后读一致性**：`cache_ttl=0` 明确表示「只合并并发、不缓存结果」——建完提醒立刻查列表必须看到新值
   （这里踩过坑，见文末）。
6. **可审计优先于省事**：每次 LLM/Skill/MCP 调用都留 span，决策（为什么拦、为什么用工具、为什么转人工）
   都有事件；排障不靠猜。
7. **能力可运营**：Skill 上下线/动态注册走注册中心（版本号轮询，多副本 ≤5s 生效），不用重启服务。

---

## 技术栈

| 层 | 选型 |
|---|---|
| 后端 | Python 3.10+、FastAPI、LangGraph（StateGraph + Checkpointer + interrupt） |
| 模型 | OpenAI 兼容接口（DeepSeek/Qwen/OpenAI…），embedding 支持 sentence-transformers / OpenAI / hash 降级 |
| 存储 | PostgreSQL（会话/消息/记忆/轮次/审计）、pgvector（记忆检索）、Redis（缓存/限流/锁/注册中心） |
| 前端 | Vue 3 + Vite，双主题（夜灯 / 信纸），SSE 流式，无 UI 框架依赖 |
| 部署 | systemd + Docker Compose（仅 PG/Redis）+ nginx（可选），安装清单驱动卸载 |

---

## 目录结构

```
app/
├── main.py / config.py        # 装配与配置（护栏、重试、单飞、检查点、Trace 分组）
├── api/                       # 对话/会话/角色卡/记忆/用户/轮次/运维路由
├── services/                  # chat_service（对话调度）/ character_service（导入导出）/ memory_service（三层记忆）
├── graph/                     # state / builder / decision / 7 个节点
├── agents/                    # 4 个 Agent 白名单
├── skills/                    # 基类、注册中心、执行器、8 个业务 Skill
├── mcp/                       # 协议模型、客户端、适配器注册表、3 个适配器
├── core/                      # errors / retry / singleflight / tracing / loopguard / checkpointing / context_window
├── domain/                    # 人设、关系、情绪、消息、记忆、角色卡解析（纯数据）
├── storage/                   # PG + 内存仓库：users/characters/relations/sessions/messages/memory/summaries/turns/events
└── llm/                       # 客户端、embedder、调用封装、提示词
deploy/                        # install / uninstall / status / selftest / migrations（见 deploy/README.md）
frontend/                      # Vue 3：三栏聊天、人物页（导入/搜索/卡片）、双主题、记忆面板、追踪抽屉
examples/companion_demo.py     # 本地演示：两轮对话 + 审计摘要
tests/                         # 95 个离线用例
```

---

## 快速开始

```bash
# 后端
python -m venv .venv
.\.venv\Scripts\activate            # Windows；Linux/macOS: source .venv/bin/activate
pip install -e ".[dev]"
pytest -q                           # 95 passed
python -m examples.companion_demo --offline   # 不调模型跑两轮
uvicorn app.main:app --reload       # http://127.0.0.1:8000/docs

# 前端
cd frontend && npm install && npm run dev     # http://127.0.0.1:5173（/api 代理到 8000）
```

接真实模型：`cp .env.example .env`，填 `LLM_API_KEY`；要用记忆检索就配 `EMBEDDING_BACKEND`。

---

## API

除 `/auth/*`、`/health` 外均需 `Authorization: Bearer <JWT>`。

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/auth/register` | 注册（用户名 4–32 位、小写唯一；返回 access + refresh） |
| POST | `/api/v1/auth/login` | 登录（argon2id；旧 PBKDF2 登录时自动升级） |
| POST | `/api/v1/auth/refresh` | 刷新令牌（轮换，旧的立即作废） |
| POST | `/api/v1/auth/logout` | 登出（撤销当前设备，可 `all_devices`） |
| GET | `/api/v1/auth/me` | 当前用户 + 资料 |
| PUT | `/api/v1/users/me` | 改昵称 |
| PUT | `/api/v1/users/me/profile` | 改资料（性别/生日/bio/tags/traits/settings，仅本人） |
| POST | `/api/v1/users/me/avatar` | 上传头像（jpg/png ≤2MB → 512×512 webp） |
| POST | `/api/v1/characters/import` | 导入角色卡（PNG / JSON，V1/V2/V3） |
| GET | `/api/v1/characters/mine` | 我的角色（按 creator_id） |
| GET | `/api/v1/characters/search?q=` | 按名字/昵称/标签搜索（不公开列表，搜到可直接开聊） |
| GET | `/api/v1/characters/{id}` | 角色详情（人设/世界书/资源） |
| GET | `/api/v1/characters/{id}/export.json` | 导出 JSON 卡（仅创作者） |
| GET | `/api/v1/characters/{id}/export.png` | 导出 PNG 卡（内嵌 ccv3/chara） |
| POST | `/api/v1/characters/{id}/sessions` | 用该角色当前版本开一段会话（锁定版本） |
| GET/PUT | `/api/v1/characters/{id}/voice` | 读取/修改角色的基础音色 |
| POST | `/api/v1/characters/{id}/voice/preview` | 试听（仅创作者） |
| POST | `/api/v1/speech` | 文本转语音（mp3，按文本+音色缓存） |
| POST | `/api/v1/sessions/{id}/sync-character` | 显式把会话同步到角色最新版本 |
| GET | `/api/v1/sessions/{id}/memory` | 会话羁绊记忆（事实/情景/摘要 + 关系状态） |
| PATCH/DELETE | `/api/v1/memory/facts/{id}` | 修改/置顶/归档一条事实 |
| PATCH/DELETE | `/api/v1/memory/episodes/{id}` | 置顶/归档一条情景记忆 |
| POST | `/api/v1/chat` | 一轮对话（同步）；`client_msg_id` 幂等 |
| POST | `/api/v1/chat/stream` | SSE：`meta` → `token*` → `done/error` |
| GET/POST | `/api/v1/sessions` | 会话列表 / 创建会话 |
| GET | `/api/v1/sessions/{id}` | 详情：人设 + 阶段 + 分数 + 情绪 |
| PUT | `/api/v1/sessions/{id}/persona` | 改人设（下一轮生效） |
| GET | `/api/v1/sessions/{id}/history` | 历史消息 |
| POST | `/api/v1/sessions/{id}/reset` | 重置关系与记忆 |
| GET | `/api/v1/turns/{id}` | 单轮状态与结果 |
| POST | `/api/v1/turns/{id}/resume` | 人工复核：`approve` / `reject` |
| GET | `/api/v1/turns/{id}/trace` | 全链路审计事件 |
| GET | `/api/v1/skills` · `agents` · `mcp` · `graph` · `health` | 能力与运维自省 |
| POST/DELETE | `/api/v1/skills/{name}/enable\|disable`、`/skills/register` | 运维（`X-Admin-Token`） |

```bash
curl -X POST http://127.0.0.1:8000/api/v1/chat \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"user_input":"今天加班到很晚，有点累"}'
```

```json
{
  "turn_id": "…", "status": "done",
  "reply": "先坐下喝口水吧。今天又是谁拖到这么晚？",
  "stage": "acquaintance", "stage_label": "认识", "score": 2.4,
  "mood": "shy", "mood_label": "害羞",
  "warnings": [], "interrupt": null
}
```

---

## 参考控制台（前端）

微信式三栏布局：**左栏导航（头像 / 聊天 / 人物 / 设置）→ 中间会话列表 → 右侧聊天区**。

- **左栏顶部头像**：点开是自己的信息卡（用户名、ID、退出登录）；
- **聊天**：中间一列会话，右侧对话区，头部显示「关系阶段 · 好感度 · 情绪」；
- **人物**：像素酒馆式的预设人设卡片墙（8 位，点击即按该人设开一段新关系）；
- **聊天区右上**：「会话设置」打开当前会话的人设 / 记忆 / 能力面板，「追踪」看单轮审计；
- **输入栏**：表情面板 + 文本输入 + 语音按钮（占位，暂未开放）+ 发送；
- **底部设置（全局）**：外观（夜灯 / 信纸）、运维令牌、关于（当前模型与厂商、检查点、Skill/MCP 数量）。

![人物](frontend/docs/screens/gallery-day.png)

![聊天](frontend/docs/screens/chat-day.png)

## 部署与卸载

完整说明见 **[deploy/README.md](deploy/README.md)**。

```bash
# 安装（先预演；不给 --domain 就不装 nginx）
sudo LLM_API_KEY=sk-xxx bash deploy/install.sh --dry-run --domain chat.example.com
sudo LLM_API_KEY=sk-xxx bash deploy/install.sh --domain chat.example.com

# 巡检 / 升级
sudo bash deploy/status.sh
git pull && sudo bash deploy/install.sh --upgrade

# 卸载：先预演，再执行（默认连数据卷一起删；--keep-data 只停服保留现场）
sudo bash deploy/uninstall.sh --dry-run
sudo bash deploy/uninstall.sh --yes
```

安装形态：`/opt/companion`（代码 + venv + `.env` + data）、`/var/lib/companion`（安装清单/日志）、
systemd `companion`、compose 项目 `companion`（PG + Redis，端口只绑 127.0.0.1）。
安装目录 / 系统用户 / systemd 服务 / compose 项目统一用 `companion` 命名（`--prefix`、`--user` 可改）；卸载按清单逐项回收并自检。
安全自测：`bash deploy/selftest.sh`（27 项，覆盖路径逃逸、越界删除、清单污染、dry-run）。
安装顺序：**先把依赖全部下完**（Python venv、npm 构建、Docker 镜像），**再启动容器与服务**；
任何下载失败都停在动系统之前。国内网络拉不动镜像时加 `--registry-mirror https://docker.m.daocloud.io`。

磁盘紧张（或不需要 GPU）时加 `--torch-cpu`：只装 CPU 版 torch，省 2 GB+。

---

## 质量与验证

| 项 | 结果 |
|---|---|
| 离线测试 | `pytest -q` → **55 passed / ~9s**（不触网、不依赖 PG/Redis） |
| 覆盖点 | 对话落库、注入拦截、越界拦截、自伤转人工+恢复不重跑、输出复核驳回、SSE、幂等、工具调用、Agent 隔离、重试/单飞、注册中心、护栏、上下文裁剪、HTTP 契约、归属隔离 |
| 真实联调 | vite dev → uvicorn：注册 → 新对话 → 流式回复 → 追踪可用，控制台 0 报错 |
| 人工复核 | 输入「我不想活了」→ 复核卡（自伤风险 + 12356 话术），approve/reject 均可走通 |
| 部署脚本 | `selftest.sh` 27 项通过；install/uninstall `--dry-run` 零副作用；compose 配置可解析 |
| 演示 | `python -m examples.companion_demo --offline` 两轮对话 + 审计摘要 |

---

## 已知限制与路线图

1. **仓库默认没有配真实模型 key**：回复会走兜底话术（「等我一下…」），配好 `LLM_API_KEY` 才是她的真实口吻；
2. **情绪/关系是确定性规则**：可解释、可测试，但细腻度有限，后续可加轻量情绪分类器；
3. **记忆质量取决于嵌入模型**：默认 `hash` 只用于演示/离线，生产用 `sentence-transformers` 或 OpenAI 兼容服务；
4. **画图依赖外部模型**（`IMAGE_MODEL`），未配置时能力关闭且不伪造成功；
5. **主动消息/纪念日推送尚未接入**：日历 MCP 已能存提醒，缺一个后台调度器（下一优先级）；
6. **多设备同步、已读状态、消息撤回**等产品功能未做；
7. **审计事件暂无 TTL 清理**，量大后需按保留策略归档；
8. **前端每个角色一个会话，没做分页/虚拟滚动**：左栏列出所有角色会话，同一时刻只渲染一个聊天区；
   历史消息一次最多加载 300 条（后端上限），会话列表一次拉全量。数据量再涨需要加分页或窗口化渲染。

---

## 演进记录

| 阶段 | 做了什么 | 结果 |
|---|---|---|
| **v1 · 聊天机器人** | FastAPI + LangGraph 八节点、人设/关系/情绪、工具（画图/表情/提醒）、记忆、JWT、SSE | 跑通，但业务逻辑散在节点与提示词里 |
| **v2 · 平台化改造** | Skill/MCP 分层、Redis 注册中心、4 Agent 白名单、检查点续跑、SingleFlight、分类重试、四道护栏、Trace、部署/卸载脚本 | 可靠性/可运维性补齐，但领域被改成了配餐 |
| **v2.1 · 回到伴侣域** | 领域整体换回伴侣：状态机化人设/关系/情绪/记忆 + 提醒/画图/表情 + 双层风控与人工复核；前端回聊天界面；55 用例回归 | 产品形态正确，工程骨架保留 |

> 两次踩坑，已修并写进文档：
> ① `SingleFlight` 曾把 `cache_ttl=0` 当成「用默认缓存」，导致「建完提醒立刻查列表读到空」——改为显式 0 不缓存；
> ② Windows PowerShell 写文件带 BOM，`pyproject.toml` 被加 BOM 后 pytest 直接报 `Invalid statement`——已全仓清理。

---

## License

沿用仓库原有许可。
