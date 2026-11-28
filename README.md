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

跑测试：`pytest -q`（24 个，全过）。工具评测集 27 个用例全过（算术 / 文本 / JSON / 检索 / 日期倒计时 / 真实工具，含预期报错路径），`GET /api/v1/evaluation` 返回总体与分工具通过率。

## 要不要接 LLM

默认不接，规则规划器零依赖可跑。想接的话，按模型二选一（依赖见 `requirements.txt` 注释）：

```bash
# OpenAI / 兼容接口
pip install langchain-openai
export AGENTFLOW_LLM_PROVIDER=openai
export OPENAI_API_KEY=sk-...

# 或本地 Ollama（无需 API Key）
pip install langchain-ollama
export AGENTFLOW_LLM_PROVIDER=ollama
export AGENTFLOW_LLM_MODEL=deepseek-r1:1.5b
```

LLM 输出解析失败会自动降级回规则规划器——线上不能因为模型抽风就挂掉。规划器还会从注册表自动读取真实工具列表喂给 LLM，避免小模型把 `calculator` 编成"计算器"导致工具找不到。

`LangChainPlanner` 用 `ChatPromptTemplate | llm | StrOutputParser` 的 LCEL 写法。**已在本机 Ollama + deepseek-r1:1.5b 上做过真实调用验证**：能解析出 calculator + text_stats + 依赖节点，端到端得到正确结果；实测连续 3 次里 2 次全通过、1 次因小模型规划出错误参数而失败（Critic 会标出失败节点）。这个波动是 1.5B 模型的真实能力边界，换更大的模型会稳定得多。默认不接 LLM 正是为了避开这种不确定性。

Critic 也支持同一套 LLM：配置 `AGENTFLOW_LLM_PROVIDER=ollama` 后自动启用模型复核，判断结果是否真正完成任务。已用本机 deepseek-r1:1.5b 验证，能给出中文评价（如"任务 'calc' 成功执行，计算结果正确"）。模型不可用或输出异常时自动降级为纯规则结论，规则层的失败判定不会被 LLM 推翻。

**未识别意图的兜底策略**：规则规划器遇到无法识别的开放问题（如"小米CEO是谁"），会探测本机 Ollama——可用则调用 `llm_answer` 真实推理，不可用则退回 `mock_llm`（Critic 会判"仅回显"FAIL，不假装完成）。探测结果进程内缓存，可用 `RulePlanner(registry, use_real_llm_fallback=False)` 强制离线模式。

这里有个必须说清的边界：**1.5B 模型的知识并不可靠**。实测"小米CEO是谁"它会幻觉出错误人名并编造履历。项目把确定性任务（算术、日期倒计时、文本统计、文件扫描）交给确定性工具，只有开放问题才交给模型——这是有意的分工。需要准确事实问答时，应换更大的模型或接真实检索源。

## 目录

```
backend/
  engine/       DAG 引擎（拓扑排序、并行、依赖注入、失败传播）
                scheduler（并发控制、超时、指数退避重试）
  tools/        base（装饰器注册 + Schema 生成）
                builtin（算术、文本、检索等基础工具）
                realworld（AST 扫描、pytest、文件盘点、HTTP 探测、日期倒计时、Ollama 问答兜底）
  planner/      规则规划器（中文数字、日期意图、Ollama 自动探测兜底）+ LangChain 规划器
  agents/       Critic（规则硬约束 + 可选 LLM 复核 + 自动降级）
  evaluation/   工具评测集（27 例，含异常路径与分工具统计）
  storage.py    SQLite 执行历史
  api/          FastAPI 路由
apps/
  repo_doctor.py   仓库体检应用（完整 DAG 示例）
frontend/        React 界面（执行历史、评测分工具统计、Critic 结果展示）
tests/           24 个测试
```

## 设计取舍与边界

以下不是没做完，是权衡之后的主动选择，写清楚省得误解：

- **Critic 是「规则硬约束 + 可选 LLM 复核」**。规则层检查失败节点、空输出、报告结构与长度，还会拦下"只回显指令没干活"的兜底节点——早期版本把"距离2027年还有多久"原样包成"已处理指令"却判 PASS，现在直接 FAIL。配置 LLM 后追加一次模型复核，判断结果是否真正完成任务。规则失败不会被 LLM 推翻，LLM 不可用或输出异常时自动降级。默认不接 LLM 是为了让核心链路离线可跑、结果可复现。
- **并发用 asyncio 信号量，不上 Redis/Celery**。当前规模单机足够，多机分布式队列是另一层复杂度，没有为"可能用到"提前引入。真到了那一步，`backend/engine/scheduler.py` 的接口可以直接换成 Celery backend。
- **规则规划器覆盖常见表达，不追求通用语义理解**。已支持中文数字和口语化运算（"三点五乘以二"→`3.5*2`、`十除以二`→`10/2`），但没有做通用 NLU——那应该交给 LLM，配置 `AGENTFLOW_LLM_PROVIDER` 即可切换到 LangChain 规划器，并有失败降级。
- **LLM 规划器默认关闭**。已用本地 Ollama + deepseek-r1:1.5b 真实调用验证（见上节），但小模型输出有波动，所以默认仍用规则规划器保证稳定。想开启按上节配置即可，失败会自动降级。
- **`http_probe` 默认读 64KB**，可通过 `max_bytes` 调整（0 表示不读正文），兼顾健康检查与内容抓取，仍然防止无上限读取撑爆输出。

这些边界是明确的，不是隐藏 bug。能补的已经补了，剩下的是有意保留的取舍。

## 技术栈

Python 3.10+ · FastAPI · Pydantic v2 · SQLite · asyncio · 可选 LangChain · React + Vite · Docker

## License

MIT
