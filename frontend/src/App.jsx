import { useEffect, useState } from 'react'
import {
  listTools, runAgent, runEvaluation,
  listHistory, getHistoryStats, getHistoryDetail,
} from './api.js'

const EXAMPLES = [
  '计算 (1+2)*3 等于多少',
  "统计 'hello world agent' 的字数和词数",
  '搜索 DAG 工作流引擎并总结一下',
  '从 {"a":{"b":7}} 中提取 a.b',
  '距离2027年还有多久',
  '广州近5天天气',
]

function Icon({ name, size = 18 }) {
  const paths = {
    logo: (
      <>
        <rect x="3" y="3" width="6" height="6" rx="1.5" />
        <rect x="15" y="3" width="6" height="6" rx="1.5" />
        <rect x="9" y="15" width="6" height="6" rx="1.5" />
        <path d="M6 9v3h12V9M12 12v3" />
      </>
    ),
    terminal: <path d="M4 17l6-5-6-5M12 19h8" />,
    flow: (
      <>
        <rect x="3" y="3" width="7" height="5" rx="1" />
        <rect x="14" y="3" width="7" height="5" rx="1" />
        <rect x="8.5" y="16" width="7" height="5" rx="1" />
        <path d="M6.5 8v4h11V8M12 12v4" />
      </>
    ),
    tool: (
      <path d="M14.7 6.3a1 1 0 000 1.4l1.6 1.6a1 1 0 001.4 0l3.77-3.77a6 6 0 01-7.94 7.94l-6.91 6.91a2.12 2.12 0 01-3-3l6.91-6.91a6 6 0 017.94-7.94l-3.76 3.76z" />
    ),
    history: (
      <>
        <path d="M3 12a9 9 0 109-9 9 9 0 00-6.36 2.64L3 8" />
        <path d="M3 3v5h5M12 7v5l4 2" />
      </>
    ),
    shield: <path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z" />,
    check: <path d="M20 6L9 17l-5-5" />,
    clock: (
      <>
        <circle cx="12" cy="12" r="9" />
        <path d="M12 7v5l3 2" />
      </>
    ),
    play: <path d="M6 4l14 8-14 8V4z" />,
    refresh: (
      <>
        <path d="M20 11a8 8 0 10-2.3 5.7" />
        <path d="M20 5v6h-6" />
      </>
    ),
    inbox: (
      <>
        <path d="M22 12h-6l-2 3h-4l-2-3H2" />
        <path d="M5.45 5.11L2 12v6a2 2 0 002 2h16a2 2 0 002-2v-6l-3.45-6.89A2 2 0 0016.76 4H7.24a2 2 0 00-1.79 1.11z" />
      </>
    ),
  }
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      {paths[name] || paths.flow}
    </svg>
  )
}

function StatusPill({ status }) {
  const label = { succeeded: '成功', failed: '失败', skipped: '跳过', running: '运行中' }[status] || status
  return <span className={`status-pill ${status || ''}`}>{label}</span>
}

function PanelHead({ num, icon, title, sub }) {
  return (
    <div className="panel-head">
      <div className="panel-title">
        <span className="panel-num">{num}</span>
        <span className="panel-icon"><Icon name={icon} size={17} /></span>
        <div>
          <h2>{title}</h2>
          {sub && <p className="panel-sub">{sub}</p>}
        </div>
      </div>
    </div>
  )
}

function OverviewCard({ icon, value, label, tone }) {
  return (
    <div className={`overview-card ${tone || ''}`}>
      <span className="overview-icon"><Icon name={icon} size={18} /></span>
      <div>
        <div className="overview-value">{value}</div>
        <div className="overview-label">{label}</div>
      </div>
    </div>
  )
}

function formatTime(ts) {
  if (!ts) return ''
  return new Date(ts * 1000).toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  })
}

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
      loadHistory()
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
  const verdict = response?.verdict
  const succeeded = results.filter((r) => r.status === 'succeeded').length

  return (
    <div className="app">
      <header className="hero">
        <div className="hero-pattern" />
        <div className="hero-inner">
          <div className="brand"><Icon name="logo" size={24} /> AgentFlow</div>
          <div className="badge">AI AGENT · TOOL ORCHESTRATION · DAG WORKFLOW</div>
          <h1>把自然语言，变成可执行的任务流</h1>
          <p>输入一条指令，自动规划多步骤工作流、调度工具、复核结果，全程可追溯。</p>
          <div className="hero-features">
            <span><Icon name="flow" size={15} /> DAG 调度</span>
            <span><Icon name="tool" size={15} /> 工具调用</span>
            <span><Icon name="shield" size={15} /> 质量复核</span>
          </div>
        </div>
      </header>

      <main className="container">
        <div className="overview">
          <OverviewCard icon="tool" value={tools.length} label="已注册工具" tone="indigo" />
          <OverviewCard icon="history" value={historyStats?.total ?? 0} label="累计执行" tone="violet" />
          <OverviewCard icon="check" value={historyStats?.succeeded ?? 0} label="成功执行" tone="green" />
          <OverviewCard icon="clock" value={`${historyStats?.avg_elapsed_ms ?? 0} ms`} label="平均耗时" tone="amber" />
        </div>

        <section className="panel">
          <PanelHead num="01" icon="terminal" title="输入指令" sub="让 Agent 自动拆解任务并调度工具" />
          <textarea
            value={instruction}
            onChange={(e) => setInstruction(e.target.value)}
            rows={3}
            placeholder="例如：计算 2+3*4"
          />
          <div className="examples">
            {EXAMPLES.map((ex) => (
              <button key={ex} className="chip" onClick={() => setInstruction(ex)}>
                {ex.length > 22 ? ex.slice(0, 22) + '…' : ex}
              </button>
            ))}
          </div>
          <div className="action-row">
            <button className="primary" onClick={handleRun} disabled={loading || !instruction.trim()}>
              {loading ? <><span className="spinner" />执行中…</> : <><Icon name="play" size={15} />运行 Agent</>}
            </button>
            <span className="hint">支持算术 / 文本统计 / 检索 / JSON 提取</span>
          </div>
          {error && <p className="error"><Icon name="shield" size={14} /> {error}</p>}
        </section>

        <section className="panel">
          <PanelHead
            num="02"
            icon="flow"
            title="执行结果"
            sub={response ? `${results.length} 个节点 · ${succeeded} 成功 · ${response.result.elapsed_ms.toFixed(1)} ms` : '运行后展示工作流细节'}
          />
          {!response && !loading && (
            <div className="empty-state">
              <Icon name="inbox" size={28} />
              <p>还没有执行记录，输入一条指令试试。</p>
            </div>
          )}
          {loading && (
            <div className="empty-state">
              <span className="spinner big" />
              <p>Agent 正在规划并调度工具…</p>
            </div>
          )}
          {response && !loading && (
            <>
              <div className="result-summary">
                <StatusPill status={response.result.status} />
                <span className="summary-item"><strong>{results.length}</strong> 节点</span>
                <span className="summary-item"><strong>{logs.length}</strong> 次工具调用</span>
                {verdict && (
                  <span className={`verdict ${verdict.passed ? 'pass' : 'fail'}`}>
                    <Icon name="shield" size={13} /> Critic {verdict.passed ? 'PASS' : 'FAIL'}
                  </span>
                )}
              </div>
              {verdict && !verdict.passed && verdict.reasons?.length > 0 && (
                <div className="verdict-reasons">
                  <strong>复核意见：</strong>{verdict.reasons.join('；')}
                </div>
              )}
              <h3>任务节点</h3>
              <ul className="task-list">
                {results.map((task) => (
                  <li key={task.task_id} className={task.status}>
                    <span className="dot" />
                    <div className="task-body">
                      <div className="task-title">
                        <strong>{task.task_id}</strong>
                        <StatusPill status={task.status} />
                      </div>
                      <div className="output">
                        {task.output ? JSON.stringify(task.output) : task.error || '—'}
                      </div>
                    </div>
                  </li>
                ))}
              </ul>
              <h3>工具调用日志</h3>
              <ul className="log-list">
                {logs.length === 0 && <li className="muted">无工具调用</li>}
                {logs.map((log, i) => (
                  <li key={i} className={log.success ? 'ok' : 'fail'}>
                    <span className={`log-dot ${log.success ? 'ok' : 'fail'}`} />
                    <code>{log.tool}</code>
                    <span className="log-status">{log.success ? '成功' : '失败'}</span>
                    <span className="log-time">{log.elapsed_ms.toFixed(1)} ms</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </section>

        <div className="grid-2">
          <section className="panel">
            <PanelHead
              num="03"
              icon="tool"
              title="工具能力"
              sub={`${tools.length} 个工具 · 自动生成 Function Calling Schema`}
            />
            <div className="tool-grid">
              {tools.map((tool) => (
                <div key={tool.name} className="tool-card">
                  <div className="tool-card-head">
                    <code>{tool.name}</code>
                    <span className="param-count">{tool.parameters?.length ?? 0} 参数</span>
                  </div>
                  <p>{tool.description}</p>
                </div>
              ))}
            </div>
            <div className="action-row">
              <button className="secondary" onClick={handleEvaluate} disabled={loading}>
                <Icon name="refresh" size={15} />运行评测集
              </button>
            </div>
            {evaluation && (
              <div className="eval-result">
                <div className="eval-score">
                  <strong>{(evaluation.accuracy * 100).toFixed(0)}%</strong>
                  <span>通过率</span>
                </div>
                <div className="eval-meta">
                  <span>{evaluation.passed} / {evaluation.total} 用例通过 · 含异常路径校验</span>
                  <span className="eval-bar"><i style={{ width: `${evaluation.accuracy * 100}%` }} /></span>
                </div>
              </div>
            )}
            {evaluation?.by_tool?.length > 0 && (
              <div className="tool-scores">
                {evaluation.by_tool.map((item) => (
                  <span key={item.tool} className="tool-score">
                    <code>{item.tool}</code>
                    <b>{item.passed}/{item.total}</b>
                  </span>
                ))}
              </div>
            )}
          </section>

          <section className="panel">
            <div className="panel-head">
              <div className="panel-title">
                <span className="panel-num">04</span>
                <span className="panel-icon"><Icon name="history" size={17} /></span>
                <div>
                  <h2>执行历史</h2>
                  <p className="panel-sub">每次执行自动落库，可回溯</p>
                </div>
              </div>
              <button className="chip" onClick={loadHistory}><Icon name="refresh" size={13} /> 刷新</button>
            </div>
            {history.length === 0 ? (
              <div className="empty-state small">
                <Icon name="inbox" size={24} />
                <p>暂无历史，运行一次 Agent 后自动落库。</p>
              </div>
            ) : (
              <ul className="history-list">
                {history.map((row) => (
                  <li key={row.id}>
                    <button className="history-item" onClick={() => handleHistoryDetail(row.id)}>
                      <StatusPill status={row.status} />
                      <span className="history-instruction">{row.instruction || row.workflow_name}</span>
                      <span className="history-time">{formatTime(row.created_at)}</span>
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
                  <p><strong>复核：</strong>{
                    historyDetail.verdict_json.passed
                      ? <span className="verdict pass">PASS</span>
                      : <span className="verdict fail">FAIL · {historyDetail.verdict_json.reasons?.join('; ')}</span>
                  }</p>
                )}
                <h3>任务节点</h3>
                <ul className="task-list">
                  {(historyDetail.result_json?.task_results || []).map((task) => (
                    <li key={task.task_id} className={task.status}>
                      <span className="dot" />
                      <div className="task-body">
                        <div className="task-title">
                          <strong>{task.task_id}</strong>
                          <StatusPill status={task.status} />
                        </div>
                        <div className="output">{task.output ? JSON.stringify(task.output) : task.error || '—'}</div>
                      </div>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </section>
        </div>
      </main>

      <footer>
        <span><Icon name="logo" size={14} /> AgentFlow</span>
        <span>FastAPI · React · SQLite · LangChain</span>
        <span>MIT License</span>
      </footer>
    </div>
  )
}
