import { useEffect, useState } from 'react'
import {
  listTools, runAgent, runEvaluation,
  listHistory, getHistoryStats, getHistoryDetail,
} from './api.js'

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
  const [history, setHistory] = useState([])
  const [historyStats, setHistoryStats] = useState(null)
  const [historyDetail, setHistoryDetail] = useState(null)

  function loadHistory() {
    return Promise.all([listHistory(), getHistoryStats()])
      .then(([rows, stats]) => {
        setHistory(rows)
        setHistoryStats(stats)
      })
      .catch((e) => setError(e.message))
  }

  useEffect(() => {
    listTools().then(setTools).catch((e) => setError(e.message))
    loadHistory()
  }, [])

  async function handleRun() {
    setLoading(true)
    setError('')
    setResponse(null)
    try {
      const data = await runAgent(instruction)
      setResponse(data)
      loadHistory()  // 每次执行后刷新历史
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

  async function handleHistoryDetail(id) {
    try {
      setHistoryDetail(await getHistoryDetail(id))
    } catch (e) {
      setError(e.message)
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

        <section className="panel">
          <div className="panel-head">
            <h2>④ 执行历史</h2>
            <button className="chip" onClick={loadHistory}>刷新</button>
          </div>
          {historyStats && (
            <div className="stats-row">
              <div className="stat-card"><strong>{historyStats.total}</strong><span>总执行</span></div>
              <div className="stat-card"><strong>{historyStats.succeeded}</strong><span>成功</span></div>
              <div className="stat-card"><strong>{historyStats.avg_elapsed_ms}</strong><span>平均耗时 (ms)</span></div>
            </div>
          )}
          {history.length === 0 ? (
            <p className="muted">暂无历史记录，运行一次 Agent 后会自动落库。</p>
          ) : (
            <ul className="history-list">
              {history.map((row) => (
                <li key={row.id}>
                  <button className="history-item" onClick={() => handleHistoryDetail(row.id)}>
                    <span className={`status ${row.status}`}>{row.status}</span>
                    <span className="history-instruction">{row.instruction || row.workflow_name}</span>
                    <span className="muted">#{row.id} · {row.elapsed_ms?.toFixed(1)} ms</span>
                  </button>
                </li>
              ))}
            </ul>
          )}
          {historyDetail && (
            <div className="history-detail">
              <div className="panel-head">
                <h3>执行 #{historyDetail.id} 详情</h3>
                <button className="chip" onClick={() => setHistoryDetail(null)}>关闭</button>
              </div>
              <p><strong>指令：</strong>{historyDetail.instruction || historyDetail.workflow_name}</p>
              {historyDetail.verdict_json && (
                <p><strong>复核：</strong>{historyDetail.verdict_json.passed ? 'PASS' : `FAIL · ${historyDetail.verdict_json.reasons?.join('; ')}`}</p>
              )}
              <h3>任务节点</h3>
              <ul className="task-list">
                {(historyDetail.result_json?.task_results || []).map((task) => (
                  <li key={task.task_id} className={task.status}>
                    <span className="dot" />
                    <div>
                      <strong>{task.task_id}</strong>
                      <span className="muted"> · {task.status}</span>
                      <div className="output">{task.output ? JSON.stringify(task.output) : task.error || '—'}</div>
                    </div>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>
      </main>

      <footer>AgentFlow · FastAPI + React · MIT License</footer>
    </div>
  )
}
