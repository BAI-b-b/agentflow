# AgentFlow

一个能跑的 AI Agent 平台骨架。不是 demo，工具会真的读你的文件、跑你的测试、生成报告。

## 为什么做这个

自己动手搭 Agent 平台时，我很快发现难点不在"调哪个 LLM"，而在**怎么把一堆有依赖的任务可靠地跑完，并且在出错时知道哪里错了**。模型可以换，但这套调度、追溯、兜底的机制是绕不开的。于是决定从零写一个能跑的最小系统，把这几个问题真正解决一遍。

所以这个项目重点做了三件事：

1. **DAG 工作流引擎**：任务之间有依赖，无依赖的并行跑，有依赖的等上游。上游挂了，下游标 SKIPPED，不傻等。
2. **工具真的干活**：`ast_scan` 用 Python AST 扫代码，`run_pytest` 真的起子进程跑测试，`http_probe` 真的发请求。没有 `mock_` 前缀的工具充当主力。
3. **跑完能追溯**：每次执行落 SQLite，有 Critic 做质量复核，能查历史、看统计。

## 一个具体例子：仓库体检

`apps/repo_doctor.py` 是完整应用。给它一个代码仓库，它会：

```
文件盘点 ─┐
AST 扫描 ─┼─→ 汇总报告（Markdown）
运行测试 ─┘
```

前三项并行，报告节点等三者都完成才执行。实测扫描本项目自身：

```
$ python apps/repo_doctor.py . --no-tests
状态: succeeded · 耗时 59.6 ms
文件数: 43 · 静态问题: 13
Critic: PASS []
```

它真的找出了 13 个问题——包括 `examples/basic_usage.py` 里多处调试 `print()`，和 `routes.py` 里 107 行的超长函数。报告会写到 `--report` 指定的文件。

## 跑起来

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn backend.main:app --reload --port 8000
```

打开 `http://localhost:8000/docs`。

不用配 API Key。默认用规则规划器，能完整跑通。

```bash
# 端到端跑一个指令
curl -X POST localhost:8000/api/v1/agent/run \
  -H 'Content-Type: application/json' \
  -d '{"instruction": "计算 (1+2)*3"}'

# 体检某个目录
curl -X POST localhost:8000/api/v1/apps/repo-doctor \
  -H 'Content-Type: application/json' \
  -d '{"path": "backend", "run_tests": false}'

# 看历史
curl localhost:8000/api/v1/history
curl localhost:8000/api/v1/history/stats/summary
```

跑测试：`pytest -q`（40 个，全过）。工具评测集 30 个用例全过（算术 / 文本 / JSON / 检索 / 日期倒计时 / 事实检索 / 真实工具，含预期报错路径），`GET /api/v1/evaluation` 返回总体与分工具通过率。

**内置真实工具**：`ast_scan`（代码静态分析）、`run_pytest`、`file_inventory`、`http_probe`（HTTP 探测）、`date_diff`（日期倒计时）、`web_search`（事实检索）、`llm_answer`（证据约束问答）、`weather`（城市天气预报）、`distance`（城市直线距离）。天气走 Open-Meteo（5 天，经本机 7897 代理）优先、wttr.in 直连（3 天）回退，带 10 分钟缓存；问"广州近5天天气"会直接规划成单个 `weather` 节点，不会再误用 `http_probe` 抓原始响应头。`distance` 用 haversine 大圆公式精确计算城市间直线距离，不靠检索或模型记忆——"广州到北京直线距离""上海离北京多远"会规划成单个 `distance` 节点，直接给出 1888 公里这样的精确结果。

## 要不要接 LLM

默认不接，规则规划器零依赖可跑。想接的话，按模型四选一（当前 `.env` 默认方案 A）：

```bash
# 方案 A：腾讯云 TokenHub - Hy4 flash（当前默认，OpenAI 兼容，国内直连）
# 1) 腾讯云控制台 -> TokenHub -> 开通服务 -> API Key 管理 -> 创建
#    必须用 TokenHub 的 sk- 密钥，不是 CAM 的 SecretId/SecretKey
# 2) 写入 .env（Key 只放本地，切勿提交仓库）
AGENTFLOW_LLM_PROVIDER=hy4
AGENTFLOW_LLM_BASE_URL=https://api.hunyuan.cloud.tencent.com/v1
AGENTFLOW_LLM_API_KEY=你的_TokenHub_Key
AGENTFLOW_LLM_MODEL=hy4-flash

# 方案 B：Agnes 3.0 Flash（免费、OpenAI 兼容）
# 1) 在 https://platform.agnes-ai.com/settings/apiKeys 创建 API Key
# 2) 国际站 Key 必须用 apihub 端点，国内站会返回 401
export AGENTFLOW_LLM_PROVIDER=agnes
export AGENTFLOW_LLM_BASE_URL=https://apihub.agnes-ai.com/v1
export AGENTFLOW_LLM_API_KEY=你的_Agnes_Key
export AGENTFLOW_LLM_MODEL=agnes-3.0-flash

# 方案 C：其它 OpenAI 兼容服务
export AGENTFLOW_LLM_PROVIDER=openai
export AGENTFLOW_LLM_BASE_URL=https://api.example.com/v1
export AGENTFLOW_LLM_API_KEY=sk-...
export AGENTFLOW_LLM_MODEL=gpt-4o-mini

# 方案 D：本地 Ollama（无需 API Key，显式指定可忽略上面的兼容配置）
export AGENTFLOW_LLM_PROVIDER=ollama
export AGENTFLOW_LLM_MODEL=deepseek-r1:1.5b
```

**注意**：WorkBuddy 内置的 Hy4 flash 免费额度只在其应用内可用，没有对外 API 端点；本项目调用 Hy4 flash 必须自己申请 TokenHub Key。

**全切模型模式**：当前 `llm_answer` 对所有有证据的事实题都调用配置的大模型抽取（不再走本地快速路径），模型名统一显示实际调用名。证据约束仍保留：模型输出必须是证据子集才采纳，否则回退证据原句，避免幻觉。

**Agnes 接入要点**：

- 不需要 CC Switch。CC Switch 是给 Claude Code / Codex 这类 CLI 工具改配置用的，管不到本项目这个 FastAPI 应用；本项目直接读环境变量即可。
- 兼容端点用 OpenAI 的 `/chat/completions`，请求头 `Authorization: Bearer <key>`，响应取 `choices[0].message.content`。国内站 `https://api.agnes-ai.cn/v1`，国际站 `https://apihub.agnes-ai.com/v1`，两站 Key 不通用，按注册站点选择。实测：用国际站 Key 访问国内站返回 HTTP 401「无效的令牌」，换国际站端点即 200——配置时若报 401，先核对端点与 Key 是否同一站点。两站均可国内直连，无需代理。
- `llm_answer` 与 Critic 复核共用同一通道；`langchain-openai` / `langchain-ollama` 是**可选**的：装了可用 LangChain 规划器，没装则 Critic 与问答走内置 urllib 通道，核心功能不受影响。本机已安装 `langchain-openai 1.8.5`，并在 Agnes 配置下验证：`_build_llm()` 返回 `ChatOpenAI`、规划器自动升级为 `LangChainPlanner`、Critic 启用 LangChain 复核。Python 3.13 安装时 `tiktoken` 需 cp313 wheel，若 pip 解析失败可从 `files.pythonhosted.org` 手动下载后本地安装（清华镜像对该 wheel 返回 403，PyPI 官方源直连可用）。
- 环境变量也可简写为 `AGNES_API_KEY`（Agnes 专用）或 `OPENAI_API_KEY`（通用兜底），优先级：`AGENTFLOW_LLM_API_KEY` > `AGNES_API_KEY` > `OPENAI_API_KEY`。

LLM 输出解析失败会自动降级回规则规划器——线上不能因为模型抽风就挂掉。规划器还会从注册表自动读取真实工具列表喂给 LLM，避免小模型把 `calculator` 编成"计算器"导致工具找不到。

`LangChainPlanner` 用 `ChatPromptTemplate | llm | StrOutputParser` 的 LCEL 写法。**已在本机 Ollama + deepseek-r1:1.5b 上做过真实调用验证**：能解析出 calculator + text_stats + 依赖节点，端到端得到正确结果；实测连续 3 次里 2 次全通过、1 次因小模型规划出错误参数而失败（Critic 会标出失败节点）。这个波动是 1.5B 模型的真实能力边界，换更大的模型会稳定得多。默认不接 LLM 正是为了避开这种不确定性。

Critic 也支持同一套 LLM：配置上述任一 provider 后自动启用模型复核，判断结果是否真正完成任务。已用本机 deepseek-r1:1.5b 验证，能给出中文评价（如"任务 'calc' 成功执行，计算结果正确"）。Agnes 等 OpenAI 兼容接口在未安装 `langchain-openai` 时也能复核（走内置 HTTP 通道）。模型不可用或输出异常时自动降级为纯规则结论，规则层的失败判定不会被 LLM 推翻。

**开放问题的兜底策略**：规则规划器遇到无法识别、又不带事实疑问词的开放问题，会判断是否有真实 LLM——配了 Hy4 flash / Agnes（base_url + key）或本机 Ollama 可用则调用 `llm_answer` 真实推理，否则退回 `mock_llm`（Critic 会判"仅回显"FAIL，不假装完成）。探测结果进程内缓存，可用 `RulePlanner(registry, use_real_llm_fallback=False)` 强制离线模式。

**工具能力全接大模型**：配置真实 LLM 时，原先用 mock 回显的两条链路也切到真实模型——①「搜索/检索 + 总结」从 `mock_search → mock_llm` 改为 `web_search → llm_answer`；②开放问题兜底从 `mock_llm` 改为 `llm_answer`。LangChainPlanner 的 prompt 也明确禁止使用 `mock_search`/`mock_llm`。`mock_*` 工具本身保留，仅供离线评测与演示。总结类问题（含"总结/归纳/概述"）的 `llm_answer` 走**综合模式**：基于全部证据句整合回答（字符二元组覆盖率校验防幻觉），普通事实题仍是"抄一句"抽取式。无证据时返回当前生效模型名，不再误报默认值。

## 事实问答：真实检索源

"小米CEO是谁"这类事实问题**不直接丢给模型**——实测 1.5B 模型会幻觉出错误人名并编造履历。规划器把它们拆成「检索 → 基于证据回答」的两节点 DAG：

```
web_search ──→ llm_answer(evidence)
```

`web_search` 是分层检索源：

1. **本地精选百科语料优先**：内置少量带维基出处的定义句段落，用关键词匹配 + 证据句打分抽取，离线可复现、稳定。
2. **在线维基百科作长尾补充**：本地未覆盖时才调用，带快速失败（3s）与连续失败熔断，外网/代理不通也不会卡住或抛错。
3. **拿不到证据就诚实拒绝**：返回 `evidence_found=False` / `source=none`，`llm_answer` 直接回"检索源未找到可靠证据"，Critic 判 FAIL，绝不假装完成。

为什么要"本地优先"：维基百科全文里"2026年4月，小米CEO雷军预告小米YU7 GT…"这类时间线句会同时命中关键词，实测盖过"雷军是…首席执行官"的定义句，导致答非所问。因此在线证据句做了新闻/日期降权，且定义句质量更可控的本地语料优先；`source` / `note` 字段如实标注证据来自哪里。

**答案以证据为准**：`llm_answer` 只把干净的证据原文喂给模型，且只有当模型输出**完全是证据的子集**（如精简成"雷军"）时才采用；照抄资料噪声、编造人名、"资料中未找到"一律回退到证据原句。返回带 `grounded` / `evidence_used`，来源可追溯。实测同一条"小米CEO是谁"连续 3 次均稳定返回「雷军是小米集团的创始人、董事长兼首席执行官（CEO）」，复核 PASS。

**检索相关性加固（真实 bug 回归）**：早期"中国有多少省份"被拆出泛化词"中国"，命中所有含该字的语料，加上 CEO/创始人关系词堆砌，最终选中小米CEO句答非所问。现已三重加固：① 疑问量词（多少/几个/哪些）进入停用词，长中文块拆 2-gram 提取核心实词（"中国省份"→"中国"+"省份"）；② 泛化词（中国/公司/一种等）降权，句子必须命中至少一个非泛化核心词才算证据；③ 打分改为"关键词覆盖度优先 + 关系词仅小幅加权"，含"省份"的行政区划句压过只堆关系词的小米句。已补本地语料"中国行政区划"。

**模型调用策略**：曾实现过高置信度本地证据的"快速抽取"短路（0.9ms），但当前已按需求改为**所有有证据的事实题一律调用配置的大模型**（如 Hy4 flash）做抽取，统一回答体验与模型来源。代价是事实题从毫秒级变为一次模型往返（Hy4 flash 官方标称解码 >150 tps）；证据硬约束不变，杜绝幻觉。若日后想恢复极速模式，只需在 `llm_answer` 里恢复 `source=local_kb 且 score>=6` 的短路分支。

**边界**：本地语料只覆盖少量演示实体，冷门问题依赖在线维基百科与外网；1.5B 模型仍不强，这里用"抽取式 + 证据兜底"把它约束住，而不是指望它记住事实。要覆盖更广的事实，扩充 `backend/tools/realworld.py` 的 `_LOCAL_CORPUS` 或换更大模型 + 检索源即可。评测与离线演示可给 `web_search` 传 `offline_only=True` 强制只用本地语料。

## 目录

```
backend/
  engine/       DAG 引擎（拓扑排序、并行、依赖注入、失败传播）
                scheduler（并发控制、超时、指数退避重试）
  tools/        base（装饰器注册 + Schema 生成）
                builtin（算术、文本、检索等基础工具）
                realworld（AST 扫描、pytest、文件盘点、HTTP 探测、日期倒计时、分层事实检索、证据约束问答）
  planner/      规则规划器（中文数字、日期意图、事实问答 DAG、Agnes/Ollama 自动探测兜底）+ LangChain 规划器
  agents/       Critic（规则硬约束 + 可选 LLM 复核：LangChain 或内置 HTTP + 自动降级）
  evaluation/   工具评测集（30 例，含异常路径与分工具统计）
  storage.py    SQLite 执行历史
  api/          FastAPI 路由
apps/
  repo_doctor.py   仓库体检应用（完整 DAG 示例）
frontend/        React 界面（执行历史、评测分工具统计、Critic 结果展示）
tests/           40 个测试
```

## 设计取舍与边界

以下不是没做完，是权衡之后的主动选择，写清楚省得误解：

- **Critic 是「规则硬约束 + 可选 LLM 复核」**。规则层检查失败节点、空输出、报告结构与长度，还会拦下"只回显指令没干活"的兜底节点——早期版本把"距离2027年还有多久"原样包成"已处理指令"却判 PASS，现在直接 FAIL；事实问答没拿到可靠证据也判 FAIL，不假装完成。配置 LLM 后追加一次模型复核，判断结果是否真正完成任务。规则失败不会被 LLM 推翻，LLM 不可用或输出异常时自动降级。默认不接 LLM 是为了让核心链路离线可跑、结果可复现。
- **事实问答是"抽取式"而非"生成式"**。答案以检索到的证据原句为准，模型只在能安全精简时改写，且输出必须完全出自证据，否则回退原句。这是用 1.5B 小模型时避免幻觉的主动取舍，不是能力缺失。
- **并发用 asyncio 信号量，不上 Redis/Celery**。当前规模单机足够，多机分布式队列是另一层复杂度，没有为"可能用到"提前引入。真到了那一步，`backend/engine/scheduler.py` 的接口可以直接换成 Celery backend。
- **规则规划器覆盖常见表达，不追求通用语义理解**。已支持中文数字和口语化运算（"三点五乘以二"→`3.5*2`、`十除以二`→`10/2`），但没有做通用 NLU——那应该交给 LLM，配置 `AGENTFLOW_LLM_PROVIDER` 即可切换到 LangChain 规划器，并有失败降级。
- **LLM 规划器默认关闭**。已用本地 Ollama + deepseek-r1:1.5b 真实调用验证（见上节），但小模型输出有波动，所以默认仍用规则规划器保证稳定。想开启按上节配置即可，失败会自动降级。
- **`http_probe` 默认读 64KB**，可通过 `max_bytes` 调整（0 表示不读正文），兼顾健康检查与内容抓取，仍然防止无上限读取撑爆输出。

这些边界是明确的，不是隐藏 bug。能补的已经补了，剩下的是有意保留的取舍。

## 技术栈

Python 3.10+ · FastAPI · Pydantic v2 · SQLite · asyncio · 可选 LangChain · React + Vite · Docker

## License

MIT
