// Local API helper and on-demand read-only session viewer (never fetched on page load).
async function sessionRequest(url, options = {}) {
  const activeLocale = window.tideI18n?.language || navigator.language;
  const response = await fetch(url, {
    ...options,
    headers: { 'X-Tide-Local': '1', 'X-Tide-Locale': activeLocale, ...options.headers },
    cache: 'no-store'
  });
  if (!response.headers.get('content-type')?.includes('application/json')) {
    throw new Error(window.tideI18n?.language === 'en' ? 'Start the local server with tide or python3 cli.py' : '请使用 tide 或 python3 cli.py 启动本地服务');
  }
  const data = await response.json();
  if (!response.ok) throw Object.assign(new Error(data.error || (window.tideI18n?.language === 'en' ? 'Request failed' : '读取失败')), { code: data.code });
  return data;
}

function sessionTime(s) { return Date.parse(s?.updated) || 0; }
function sessionDate(s) {
  const n = sessionTime(s);
  return n ? new Intl.DateTimeFormat(window.tideI18n?.language === 'en' ? 'en' : 'zh-CN', {
    month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'
  }).format(n) : archiveText('时间未知', 'Unknown time');
}
function archiveText(zh, en) { return window.tideI18n?.language === 'en' ? en : zh; }

const sessionDialog = document.createElement('dialog');
sessionDialog.id = 'session-dialog';
sessionDialog.className = 'session-dialog';
sessionDialog.setAttribute('aria-labelledby', 'session-title');
sessionDialog.innerHTML = '<button class="dialog-close" id="close-session" aria-label="关闭会话">' + icon('close') + '</button><div id="session-detail"></div>';
document.body.append(sessionDialog);

let sessionOpenId = null, sessionData = null, sessionVisibleCount = 60, onlyQuestions = false, sessionFocus = null;
function closeSession() {
  sessionOpenId = null; sessionData = null; sessionFocus = null;
  sessionDialog.close(); syncModalState();
}
$('#close-session').addEventListener('click', closeSession);
sessionDialog.addEventListener('cancel', e => { e.preventDefault(); closeSession(); });
sessionDialog.addEventListener('click', e => { if (e.target === sessionDialog) closeSession(); });

// Open a referenced local session only when explicitly requested by the user.
async function openSession(id, focus = null, fallbackTitle = '') {
  id = String(id || '').split('#')[0];
  if (!id || !/^session-[\w-]+$/.test(id)) return;
  const title = topics.find(t => t.id === id)?.title || fallbackTitle || '会话记录';
  sessionOpenId = id; sessionData = null; sessionVisibleCount = 60; onlyQuestions = false;
  sessionFocus = focus && focus.turn > 0 ? { ...focus, scrolled: false } : null;
  $('#session-detail').innerHTML = `<header class="session-detail-header"><h2 id="session-title">${escapeHTML(title)}</h2><p role="status">正在读取对话…</p></header>`;
  if (!sessionDialog.open) sessionDialog.showModal();
  document.body.classList.add('modal-open');
  try {
    const data = await sessionRequest('/api/sessions/' + encodeURIComponent(id));
    if (sessionOpenId !== id) return;
    sessionData = data;
    renderSessionDetail();
  } catch (e) {
    if (sessionOpenId === id) {
      $('#session-detail').innerHTML = `<header class="session-detail-header"><h2 id="session-title">${escapeHTML(title)}</h2><p class="session-error" role="alert">${escapeHTML(e.message)}</p><button class="outline-button" data-session-retry="${escapeHTML(id)}">重试</button></header>`;
    }
  }
}

function renderSessionDetail() {
  const t = sessionData; if (!t) return;
  const E = escapeHTML;
  const messages = (t.messages || []).filter(m => !onlyQuestions || m.role === 'user');
  const focused = sessionFocus ? (t.messages || []).filter(m => m.role === 'user')[sessionFocus.turn - 1] || null : null;
  if (focused && !sessionFocus.scrolled) sessionVisibleCount = Math.max(sessionVisibleCount, messages.length - messages.indexOf(focused) + 2);
  const shown = messages.slice(-sessionVisibleCount);
  const focusNote = sessionFocus ? `<p class="session-focus-note">${archiveText(`会话定位 · 第 ${sessionFocus.turn} 轮${sessionFocus.label ? `：${E(sessionFocus.label)}` : ''}${focused ? '' : (t.limited ? '（这一轮不在当前展示的摘录中）' : '（未找到这一轮）')}`, `Located · Turn ${sessionFocus.turn}${sessionFocus.label ? `: ${E(sessionFocus.label)}` : ''}${focused ? '' : (t.limited ? ' (outside this excerpt)' : ' (turn not found)')}`)}</p>` : '';
  $('#session-detail').innerHTML = `<header class="session-detail-header"><div class="info-source">${badge(t.source)}${E(t.source)}<small>${t.remote ? E(t.hostName) + archiveText(' · 远程只读', ' · Remote read-only') : archiveText('本机只读', 'Local · read-only')}</small></div><h2 id="session-title">${E(t.title)}</h2><div class="session-detail-meta"><span>${E(t.project || archiveText('本机项目', 'Local project'))}</span><span>${E(sessionDate(t))}</span>${t.model ? `<span>${E(t.model)}</span>` : ''}</div><div class="session-detail-tools"><button class="outline-button" data-session-action="questions" aria-pressed="${onlyQuestions}">${onlyQuestions ? archiveText('显示全部消息', 'Show all messages') : archiveText('只看我的提问', 'My messages only')}</button><button class="outline-button" data-session-action="copy">${archiveText('复制当前展示内容', 'Copy visible transcript')}</button></div><p class="session-detail-note">${archiveText('只展示用户与助手的文字消息，工具记录和系统上下文不展示。', 'Showing text messages between user and assistant only; tool calls and system context are omitted.')}${t.historyCoverage === 'desktop_cache' ? ' ' + archiveText('当前为 Trae 桌面缓存，不包含加密库中的完整历史。', 'This is the Trae desktop cache, not the complete encrypted history.') : t.limited ? ' ' + archiveText('较长记录已截取，当前不是完整记录。', 'Long conversation truncated; showing recent excerpt.') : ''}</p>${focusNote}</header><div class="session-transcript">${shown.length < messages.length ? `<button class="outline-button earlier-messages" data-session-action="earlier">${archiveText(`展开更早的消息（还有 ${messages.length - shown.length} 条）`, `Show earlier messages (${messages.length - shown.length} more)`)}</button>` : ''}${shown.map(m => `<article class="session-message ${m.role}${m === focused ? ' is-focused' : ''}"${m === focused ? ' id="session-focus"' : ''}><div><strong>${m.role === 'user' ? archiveText('我', 'Me') : E(t.source)}</strong><small>${m.timestamp ? E(sessionDate({ updated: m.timestamp })) : ''}</small></div><pre>${E(m.text)}</pre></article>`).join('') || `<p>${archiveText('这段会话没有用户提问。', 'No user messages in this session.')}</p>`}</div><div id="session-feedback" role="status"></div>`;
  if (focused && !sessionFocus.scrolled) {
    sessionFocus.scrolled = true;
    requestAnimationFrame(() => $('#session-focus')?.scrollIntoView({ block: 'center' }));
  }
}

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.sessionRetry) openSession(b.dataset.sessionRetry);
  const action = b.dataset.sessionAction;
  if (action === 'questions') { onlyQuestions = !onlyQuestions; renderSessionDetail(); }
  if (action === 'earlier') { sessionVisibleCount += 60; renderSessionDetail(); }
  if (action === 'copy' && sessionData) {
    const en = window.tideI18n?.language === 'en';
    const messages = (sessionData.messages || []).filter(m => !onlyQuestions || m.role === 'user').slice(-sessionVisibleCount);
    const text = `${sessionData.title}\n${en ? 'Source: ' : '来源：'}${sessionData.source}\n\n` + messages.map(m => `${m.role === 'user' ? (en ? 'User' : '用户') : sessionData.source}${en ? ':\n' : '：\n'}${m.text}`).join('\n\n');
    try { await navigator.clipboard.writeText(text); $('#session-feedback').textContent = archiveText('已复制，可以粘贴到其他 Agent 继续聊。', 'Copied — paste into any agent to continue.'); }
    catch { $('#session-feedback').textContent = archiveText('浏览器未允许复制，请选中文字后手动复制。', 'Clipboard access blocked; select the text and copy manually.'); }
  }
});
