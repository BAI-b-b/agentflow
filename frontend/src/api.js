// 前端 API 客户端：统一封装后端请求与错误处理

export async function runAgent(instruction, context = {}) {
  const response = await fetch('/api/v1/agent/run', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ instruction, context }),
  })
  if (!response.ok) {
    const detail = await response.json().catch(() => ({}))
    throw new Error(detail.detail || `请求失败: ${response.status}`)
  }
  return response.json()
}

export async function listTools() {
  const response = await fetch('/api/v1/tools')
  if (!response.ok) throw new Error('加载工具列表失败')
  return response.json()
}

export async function runEvaluation() {
  const response = await fetch('/api/v1/evaluation')
  if (!response.ok) throw new Error('评测请求失败')
  return response.json()
}

export async function listHistory(limit = 20) {
  const response = await fetch(`/api/v1/history?limit=${limit}`)
  if (!response.ok) throw new Error('加载历史失败')
  return response.json()
}

export async function getHistoryStats() {
  const response = await fetch('/api/v1/history/stats/summary')
  if (!response.ok) throw new Error('加载统计失败')
  return response.json()
}

export async function getHistoryDetail(id) {
  const response = await fetch(`/api/v1/history/${id}`)
  if (!response.ok) throw new Error('加载详情失败')
  return response.json()
}
