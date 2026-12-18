const $ = id => document.getElementById(id)
let token = '', busy = false, lastRequest, pending, rawImport, groupIndex = 0, answers = new Map(), localError = ''
let theme = 'light', themeReady = false, themeSaving = false
function drawTheme() {
  document.documentElement.dataset.theme = theme
  const button = $('theme-toggle'), dark = theme === 'dark'
  button.setAttribute('aria-label', dark ? '切换为浅色主题' : '切换为深色主题')
  button.title = button.getAttribute('aria-label')
  button.innerHTML = dark
    ? '<svg viewBox="0 0 24 24" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.93 4.93l1.42 1.42m11.3 11.3 1.42 1.42M4.93 19.07l1.42-1.42m11.3-11.3 1.42-1.42"/></svg>'
    : '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M21 12.8A9 9 0 0 1 11.2 3 9 9 0 1 0 21 12.8Z"/></svg>'
  button.disabled = !themeReady || !token || themeSaving
}
async function loadTheme() {
  try {
    const response = await fetch('/api/preferences',{cache:'no-store'})
    if (!response.ok) throw Error()
    const saved = await response.json(); theme = saved.theme === 'dark' ? 'dark' : 'light'
  } catch { /* Import remains available even if preferences cannot be read. */ }
  themeReady = true; drawTheme()
}
$('theme-toggle').onclick = async () => {
  if (!token || !themeReady || themeSaving) return
  themeSaving=true;theme=theme==='dark'?'light':'dark';drawTheme()
  try {
    const response=await fetch('/api/preferences',{method:'POST',headers:{'Content-Type':'application/json','X-Local-Token':token},body:JSON.stringify({theme})})
    if(!response.ok) throw Error()
    hide('theme-notice',true)
  } catch { $('theme-notice').textContent='主题未能保存，下次启动可能恢复原设置。';hide('theme-notice',false) }
  finally {themeSaving=false;drawTheme()}
}
function hide(id, value) { $(id).hidden = value }
function render(state) {
  token = state.token; busy = state.busy
  if (state.ready && !busy) { if(['login','manual'].includes(lastRequest?.action)) sessionStorage.setItem('on-start',lastRequest.action);location.replace('/'); return }
  const facts = state.pending
  rawImport = state.rawImport
  document.body.classList.toggle('in-flow', busy || !!facts || !!rawImport)
  if (facts?.id !== pending?.id) { pending = facts; groupIndex = 0; answers.clear(); if (facts) drawQuestions() }
  hide('welcome', busy || !!facts || !!rawImport)
  hide('raw-update', busy || !rawImport)
  if (rawImport) {
    $('raw-counts').textContent = `已读到 ${rawImport.counts.members} 张成员卡、${rawImport.counts.snaps} 张留影。`
    $('raw-source').textContent = rawImport.existingHome || ''
    hide('raw-existing', !rawImport.existingHome); hide('raw-no-source', !!rawImport.existingHome)
  }
  hide('progress', !busy)
  hide('facts', busy || !facts)
  hide('legacy', busy || !!facts || !!rawImport)
  const error = localError || state.error
  hide('error-box', !error || busy)
  $('error').textContent = error || ''
  const initializing = ['manual','login','download'].includes(lastRequest?.action)
  $('error-box').querySelector('h2').textContent = initializing ? '游戏资料尚未准备好' : '这次还没导入成功'
  hide('replace', initializing)
  hide('retry', !lastRequest)
  $('status').textContent = state.message
  $('home').textContent = state.home
  $('notice').textContent = state.notice || ''
  hide('notice', !state.notice || busy)
  document.querySelectorAll('.steps li').forEach((li, i) => {
    li.classList.toggle('done', i + 1 < state.step)
    if (i + 1 === state.step) li.setAttribute('aria-current', 'step'); else li.removeAttribute('aria-current')
  })
  for (const button of document.querySelectorAll('button')) button.disabled = busy || !token
  $('raw-copy').disabled = busy || !token || !$('raw-consent').checked
  drawTheme()
}
async function poll() {
  try {
    const response = await fetch('/api/desktop', { cache: 'no-store' })
    if (!response.ok) throw new Error()
    render(await response.json())
  } catch {
    busy = false; localError = '暂时连接不到本机程序。请关闭窗口后重新启动，原始文件会保留。'
    hide('progress', true); hide('error-box', false); $('error').textContent = localError
  }
  setTimeout(poll, 600)
}
async function submit(action, value) {
  if (busy || !token) return
  lastRequest = { action, value }; localError = ''; busy = true
  hide('error-box', true); hide('welcome', true); hide('facts', true); hide('progress', false)
  $('status').textContent = '正在检查你选择的内容…'
  for (const button of document.querySelectorAll('button')) button.disabled = true
  try {
    const response = await fetch('/api/desktop/' + action, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Local-Token': token }, body: JSON.stringify(value) })
    const result = await response.json()
    if (!response.ok) throw new Error(result.error || '操作暂未完成，请重新选择文件后再试。')
    render(result)
  } catch (error) {
    busy = false; localError = error instanceof TypeError ? '连接暂时中断，请重试。若仍无法连接，请关闭窗口后重新启动。' : error.message
    hide('progress', true); hide('error-box', false); $('error').textContent = localError
    for (const button of document.querySelectorAll('button')) button.disabled = false
  }
}
function chooseFile() { $('account').value = ''; $('account').click() }
$('login').onclick=()=>submit('login',{})
$('manual').onclick=()=>submit('manual',{})
$('choose').onclick = chooseFile
$('replace').onclick = chooseFile
$('raw-replace').onclick = chooseFile
$('another').onclick = chooseFile
$('account').onchange = async () => {
  const file = $('account').files[0]
  if (!file) return
  if (file.size > 16 * 1024 * 1024) { localError = '文件超过 16 MiB，请选择 OtoNote 导出的个人卡库 JSON。'; return }
  try { $('raw-consent').checked = false; const text=await file.text();let format;try{format=JSON.parse(text)?.format}catch{};await submit(format==='on-team.library/1'?'archive':'begin',{text,name:file.name}) }
  catch { localError = '没有读到文件，请重新选择。' }
}
$('retry').onclick = () => { if (lastRequest) submit(lastRequest.action, lastRequest.value) }
$('origin').onchange = () => hide('source', !!$('origin').value)
$('migrate').onclick = () => submit('migrate', { path: $('origin').value || $('source').value })
$('raw-consent').onchange = () => { $('raw-copy').disabled = busy || !token || !$('raw-consent').checked }
$('raw-copy').onclick = () => { if (rawImport && $('raw-consent').checked) submit('raw-copy', { id: rawImport.id, confirmCopy: true }) }
function option(value, label) { const el = document.createElement('option'); el.value = value; el.textContent = label; return el }
function drawQuestions() {
  hide('fact-error', true)
  $('summary').textContent = `已读到 ${pending.counts.members} 张成员卡、${pending.counts.snaps} 张留影`
  const issues = $('issues'); issues.replaceChildren()
  for (const text of pending.issues) { const p = document.createElement('p'); p.className = 'issue'; p.textContent = text; issues.append(p) }
  const group = pending.groups[groupIndex], questions = $('questions'); questions.replaceChildren()
  hide('fact-actions', !group || pending.issues.length > 0)
  $('facts-heading').textContent = pending.issues.length ? '还缺少一些养成信息' : '再确认一下乐队道具'
  hide('facts-help', !group)
  if (!group) return
  const header = document.createElement('div'); header.className = 'band-header'
  const title = document.createElement('h3'); title.textContent = `${group.band} · ${groupIndex + 1}/${pending.groups.length}`
  const none = document.createElement('button'); none.type = 'button'; none.textContent = '这一组都未拥有'
  none.onclick = () => { for (const item of group.items) answers.set(item.id, { id: item.id, owned: false, level: null }); drawQuestions() }
  header.append(title, none); questions.append(header)
  for (const item of group.items) {
    const row = document.createElement('div'); row.className = 'item-row'
    const label = document.createElement('label'); label.htmlFor = `item-${item.id}`; label.textContent = item.name
    const owned = document.createElement('select'); owned.id = label.htmlFor
    owned.append(option('', '请选择'), option('no', '未拥有'), option('yes', '已拥有'))
    const level = document.createElement('select'); level.setAttribute('aria-label', `${item.name}的等级`)
    level.append(option('', '选等级'), ...item.levels.map(n => option(String(n), `Lv.${n}`)))
    const value = answers.get(item.id); owned.value = value ? (value.owned ? 'yes' : 'no') : ''; level.value = value?.level == null ? '' : String(value.level)
    level.hidden = owned.value !== 'yes'
    owned.onchange = () => { level.hidden = owned.value !== 'yes'; if (owned.value) answers.set(item.id, { id: item.id, owned: owned.value === 'yes', level: owned.value === 'yes' && level.value ? Number(level.value) : null }); else answers.delete(item.id) }
    level.onchange = () => answers.set(item.id, { id: item.id, owned: true, level: level.value ? Number(level.value) : null })
    row.append(label, owned, level); questions.append(row)
  }
  hide('back', groupIndex === 0)
  $('next').textContent = groupIndex === pending.groups.length - 1 ? '确认并开始使用' : '下一步'
}
$('back').onclick = () => { groupIndex--; localError = ''; drawQuestions() }
$('next').onclick = () => {
  const group = pending.groups[groupIndex]
  if (group.items.some(item => { const a = answers.get(item.id); return !a || (a.owned && !item.levels.includes(a.level)) })) {
    $('fact-error').textContent = '请确认这一组的每件道具；已拥有的道具还需要选择实际等级。'; hide('fact-error', false); return
  }
  localError = ''
  if (groupIndex + 1 < pending.groups.length) { groupIndex++; drawQuestions() }
  else submit('complete', { id: pending.id, answers: [...answers.values()] })
}
loadTheme();poll()
