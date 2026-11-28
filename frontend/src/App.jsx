import { useEffect, useState } from 'react'
import { listTools, runAgent, runEvaluation } from './api.js'

const EXAMPLES = [
  '计算 (1+2)*3 等于多少',
  "统计 'hello world agent' 的字数和词数",
  '搜索 DAG 工作流引擎并总结一下',
]

export default function App() {
  const [instruction, setInstruction] = useState(EXAMPLES[0])
  const [tools, setTools] = useState([])
  const [response, setResponse] = useState(null)
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [evaluation, setEvaluation] = useState(null)

  useEffect(() => {
    listTools().then(setTools).catch((e) => setError(e.message))
  }, [])

  async function handleRun() {
    setLoading(true)
    setError('')
    setResponse(null)
    try {
      const data = await runAgent(instruction)
      setResponse(data)
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  async function handleEvaluate() {
    setLoading(true)
    try {
      setEvaluation(await runEvaluation())
    } catch (e) {
      setError(e.message)
    } finally {
      setLoading(false)
    }
  }

  const results = response?.result?.task_results || []
  const logs = response?.logs || []

  return (
    <div className="app">
      <header className="hero">
        <div className="badge">AI Agent · 工具调度 · DAG 工作流</div>
        <h1>AgentFlow</h1>
        <p>让智能体从「能聊」走向「能干」—— 输入指令，自动规划并执行多步骤任务。</p>
      </header>

      <main className="container">
        <section className="panel">
          <h2>① 输入指令</h2>
          <textarea
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            rows={3}
            placeholder="例如：计算 2+3*4"
          />
          <div className="examples">
            {EXAMPLES.map((ex) => (
              <button key={ex} className="chip" onClick={() => setInstruction(ex)}>
                {ex}
              </button>
            ))}
          </div>
          <button className="primary" onClick={handleRun} disabled={loading || !instruction.trim()}>
            {loading ? '执行中…' : '运行 Agent'}
          </button>
          {error && <p className="error">⚠ {error}</p>}
        </section>

        <section className="panel">
          <h2>② 执行结果</h2>
          {!response && !loading && <p className="muted">运行后这里展示工作流执行结果。</p>}
          {response && (
            <>
              <div className={`status ${response.result.status}`}>
                状态：{response.result.status} · 耗时 {response.result.elapsed_ms.toFixed(1)} ms
              </div>
              <h3>任务节点</h3>
              <ul className="task-list">
                {results.map((task) => (
                  <li key={task.task_id} className={task.status}>
                    <span className="dot" />
                    <div>
                      <strong>{task.task_id}</strong>
                      <span className="muted"> · {task.status}</span>
                      <div className="output">
                        {task.output ? JSON.stringify(task.output) : task.error || '—'}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
              <h3>工具调用日志</h3>
              <ul className="log-list">
                {logs.map((log, i) => (
                  <li key={i} className={log.success ? 'ok' : 'fail'}>
                    <code>{log.tool}</code> · {log.success ? '成功' : '失败'} ·{' '}
                    {log.elapsed_ms.toFixed(1)} ms
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <section className="panel">
          <h2>③ 工具能力</h2>
          <p className="muted">已注册 {tools.length} 个工具（自动生成 Function Calling Schema）</p>
          <div className="tool-grid">
            {tools.map((tool) => (
              <div key={tool.name} className="tool-card">
                <code>{tool.name}</code>
                <p>{tool.description}</p>
              </div>
            ))}
          </div>
          <button className="secondary" onClick={handleEvaluate} disabled={loading}>
            运行评测集
          </button>
          {evaluation && (
            <div className="eval-result">
              评测通过率：<strong>{(evaluation.accuracy * 100).toFixed(0)}%</strong>{' '}
              （{evaluation.passed}/{evaluation.total}）
            </div>
          )}
        </section>
      </main>

      <footer>AgentFlow · FastAPI + React + LangChain · MIT License</footer>
    </div>
  )
}
