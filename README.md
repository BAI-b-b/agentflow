# AgentFlow

一个能跑的 AI Agent 平台骨架。不是 demo，工具会真的读你的文件、跑你的测试、生成报告。

## 为什么做这个

招 AI Agent 研发的岗位，简历上写"熟悉 LangChain"没有说服力。我需要一个东西能证明：我理解 Agent 平台的核心问题不是"调哪个 LLM"，而是**怎么把一堆有依赖的任务可靠地跑完，并且在出错时知道哪里错了**。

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

跑测试：`pytest -q`（14 个，全过）。

## 要不要接 LLM

默认不接。想接的话：

```bash
pip install langchain-core langchain-openai
export AGENTFLOW_LLM_PROVIDER=openai
export OPENAI_API_KEY=sk-...
```

或者用本地 Ollama：

```bash
export AGENTFLOW_LLM_PROVIDER=ollama
export AGENTFLOW_LLM_MODEL=deepseek-r1:1.5b
```

LLM 输出解析失败会自动降级回规则规划器——线上不能因为模型抽风就挂掉。

`LangChainPlanner` 的代码在 `backend/planner/langchain_planner.py`，用 `ChatPromptTemplate | llm | StrOutputParser` 的 LCEL 写法。本机 Ollama 服务没开，所以这部分我只验证了代码结构和降级路径，没做真实模型调用。

## 目录

```
backend/
  engine/       DAG 引擎（拓扑排序、并行、依赖注入、失败传播）
                scheduler（并发控制、超时、指数退避重试）
  tools/        base（装饰器注册 + Schema 生成）
                builtin（算术、文本、检索等基础工具）
                realworld（AST 扫描、pytest、文件盘点、HTTP 探测）
  planner/      规则规划器 + LangChain 规划器
  agents/       Critic 质量复核
  storage.py    SQLite 执行历史
  api/          FastAPI 路由
apps/
  repo_doctor.py   仓库体检应用（完整 DAG 示例）
frontend/        React 界面
tests/           14 个测试
```

## 已知不足

说实话，这个版本还有几个地方没做完：

- **Critic 是规则式的**，不是 LLM 评审。规则稳定、可测，但判断不了"报告写得好不好"这种模糊问题。
- **前端还没接历史页**，目前只展示单次执行。API 已经好了，界面没跟上。
- **Redis/Celery 只在 docker-compose 里预留了**，没有真的分布式任务队列。本地用 asyncio 信号量做并发控制，单机够用，大规模任务得换 Celery。
- **规则规划器只认固定说法**，"帮我算一下三点五乘以二"识别不出来。要真正理解自然语言还是得接 LLM。
- **`http_probe` 只取前 512 字节**，适合健康检查，不适合抓正文。

这些不是隐藏 bug，是明确的下一步。写在 README 里比藏在代码里诚实。

## 技术栈

Python 3.10+ · FastAPI · Pydantic v2 · SQLite · asyncio · 可选 LangChain · React + Vite · Docker

## License

MIT
