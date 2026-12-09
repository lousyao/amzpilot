/**
 * AmzPilot Helper —— 后台服务（MV3）
 *
 * 只做一件事：把 content script 抽到的数据 POST 到本地 AmzPilot。
 * 本地服务要求 Bearer token，token 存在 chrome.storage.local（popup 里填写）。
 * 失败时把最后一包放进 chrome.storage.local 的 pending，下一次上报前重试。
 */

const API = 'http://127.0.0.1:3556/api/v1/products/ingest'

async function post(payload) {
  const { token } = await chrome.storage.local.get(['token'])
  if (!token) return { ok: false, error: '未配置 token（点插件图标填写）' }
  const res = await fetch(API, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify(payload),
  })
  if (!res.ok) return { ok: false, error: `HTTP ${res.status}` }
  return { ok: true, data: await res.json() }
}

chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
  if (msg?.type !== 'amzpilot:ingest') return
  ;(async () => {
    const result = await post(msg.payload)
    if (!result.ok) {
      await chrome.storage.local.set({ pending: msg.payload, lastError: result.error })
    } else {
      await chrome.storage.local.remove(['pending', 'lastError'])
    }
    sendResponse(result)
  })()
  return true
})
