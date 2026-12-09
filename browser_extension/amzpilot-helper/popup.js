const tokenInput = document.getElementById('token')
const msg = document.getElementById('msg')

chrome.storage.local.get(['token', 'lastError'], res => {
  if (res.token) tokenInput.value = res.token
  if (res.lastError) {
    msg.textContent = `上次上报失败：${res.lastError}`
    msg.className = 'err'
  }
})

document.getElementById('save').addEventListener('click', async () => {
  await chrome.storage.local.set({ token: tokenInput.value.trim() })
  msg.textContent = '已保存'
  msg.className = 'ok'
})
