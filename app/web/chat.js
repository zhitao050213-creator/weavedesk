import {
  setComposerBusy,
  changeProjectEngine,
  runOneClickInstallAntigravityCli,
  runOpenAntigravityCliLogin,
  clearChatErrorActions,
} from './agents.js';
import { $, escapeHtml, fmtNum, fmtTime, apiSend } from './api.js';
import { renderMarkdown } from './markdown.js';
import { buildRecallParams, updateTokenCounter, renderRecallPanel } from './memory.js';
import { wireMarkdownFileRefs } from './readers.js';
import { CUSTOM_MODEL_SENTINEL, state } from './state.js';
import { loadProjectDetail } from './views.js';

export function renderChatStream(messages) {
  const stream = $('proj-chat-stream');
  const allMsgs = [...messages, ...state.debugMessages];
  if (!allMsgs.length) {
    stream.innerHTML = `<div class="empty-state">该项目尚无对话。在下方输入消息开始。</div>`;
    return;
  }

  stream.innerHTML = allMsgs
    .map((m) => {
      const focused = m.turn_uid === state.focusTurnUid ? 'focused' : '';
      return `
        <div class="turn-pair ${focused}" data-turn-uid="${escapeHtml(m.turn_uid)}">
          <div class="msg-row user">
            <div class="msg-bubble" title="查看本轮记忆的入选依据">${escapeHtml(m.prompt)}</div>
            <div class="msg-meta">${escapeHtml(m.source)} · ${escapeHtml(m.window_tag || '调试')} · ${escapeHtml(fmtTime(m.created_at))} · 本轮 ${fmtNum(m.est_tokens)} tok</div>
          </div>
          <div class="msg-row ai">
            <div class="msg-bubble md-content">${renderMarkdown(m.answer)}</div>
          </div>
        </div>`;
    })
    .join('');

  wireMarkdownFileRefs(stream, 'projRight');

  stream.querySelectorAll('.turn-pair').forEach((pair, index) => {
    const msg = allMsgs[index];
    const uid = msg.turn_uid;
    pair.querySelector('.msg-row.user .msg-bubble').addEventListener('click', async () => {
      if ($('btn-run-chat').disabled) return;
      state.focusTurnUid = uid;
      state.recallPrefs.viewOverrides = {};
      state.lastRecallQuery = msg.prompt || '';
      stream.querySelectorAll('.turn-pair').forEach((el) => el.classList.toggle('focused', el.dataset.turnUid === uid));
      const messages = state.debugMessages;
      const recall = await apiSend('POST', '/api/recall', {
        project_id: state.activeProjectId,
        query: msg.prompt,
        session_id: state.activeSessionId,
        use_memory: $('proj-use-memory').checked,
        ...buildRecallParams(),
      });
      if (messages !== state.debugMessages || $('btn-run-chat').disabled || state.focusTurnUid !== uid) return;
      renderRecallPanel(recall);
      updateTokenCounter({
        turn_tokens: msg.est_tokens,
        session_tokens: state.projectData?.token_counter?.session_tokens || msg.est_tokens,
        injected_memory_tokens: recall.budget?.used_tokens || 0,
      });
    });
  });

  // Scroll focused turn into view
  const focusedEl = stream.querySelector('.turn-pair.focused');
  if (focusedEl && focusedEl !== stream.lastElementChild) {
    focusedEl.scrollIntoView({ block: 'nearest' });
  } else {
    stream.scrollTop = stream.scrollHeight;
  }
}

function renderChatErrorActions(agent, errCode, errMsg) {
  const box = $('proj-error-actions');
  if (!box) return;
  box.innerHTML = '';
  const needsSetup =
    errCode === 'cli_not_found' ||
    errCode === 'auth_error' ||
    errCode === 'config_error' ||
    errCode === 'rate_limited' ||
    /未找到.*CLI|未配置 API Key|quota|usage limit|RESOURCE_EXHAUSTED/i.test(errMsg || '');
  if (!needsSetup) {
    box.classList.add('hidden');
    return;
  }

  const fallback = state.agentCatalog.find(item => item.id !== agent && item.can_execute);

  if (fallback) {
    const switchBtn = document.createElement('button');
    switchBtn.type = 'button';
    switchBtn.className = 'chip-btn chip-accent';
    switchBtn.textContent = `一键改用 ${fallback.label || fallback.name}`;
    switchBtn.addEventListener('click', () => changeProjectEngine(fallback.id));
    box.appendChild(switchBtn);
  }

  if (agent === 'Antigravity' && (errCode === 'cli_not_found' || /未找到/.test(errMsg || ''))) {
    const installBtn = document.createElement('button');
    installBtn.type = 'button';
    installBtn.className = 'chip-btn';
    installBtn.textContent = '一键安装并配置 Antigravity CLI';
    installBtn.addEventListener('click', () => {
      const errNode = $('proj-recall-error');
      runOneClickInstallAntigravityCli(errNode, installBtn, {
        onDone: (res) => {
          box.innerHTML = '';
          if (res?.needs_login) {
            const loginBtn = document.createElement('button');
            loginBtn.type = 'button';
            loginBtn.className = 'chip-btn chip-accent';
            loginBtn.textContent = '打开终端完成首次登录';
            loginBtn.addEventListener('click', () => runOpenAntigravityCliLogin(errNode, loginBtn));
            box.appendChild(loginBtn);
          }
        },
      });
    });
    box.appendChild(installBtn);
  }

  const cfgBtn = document.createElement('button');
  cfgBtn.type = 'button';
  cfgBtn.className = 'chip-btn';
  cfgBtn.textContent = '打开 API 配置';
  cfgBtn.addEventListener('click', () => {
    $('btn-open-harness-settings')?.click();
  });
  box.appendChild(cfgBtn);

  box.classList.remove('hidden');
}

export function wireChatEvents() {
  // Real model execution via Harness SSE Streaming + Stop Generation (Enter submits directly)
  let activeChatAbort = null;
  const retryByConversation = new Map();
  const runChatBtn = $('btn-run-chat');
  const stopChatBtn = $('btn-stop-chat');
  const projInputForm = $('proj-input-form');
  const draftInputBox = $('proj-input-box');
  if (draftInputBox) {
    draftInputBox.addEventListener('input', () => {
      if (!state.activeProjectId) return;
      if (draftInputBox.value) {
        state.composerDrafts[state.activeProjectId] = draftInputBox.value;
      } else {
        delete state.composerDrafts[state.activeProjectId];
      }
    });
  }
  if (stopChatBtn) {
    stopChatBtn.addEventListener('click', () => {
      if (!activeChatAbort) return;
      stopChatBtn.disabled = true;
      runChatBtn.textContent = '断开中…';
      activeChatAbort.abort();
    });
  }
  if (projInputForm && runChatBtn) {
    projInputForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const box = $('proj-input-box');
      const originalInput = box.value;
      const q = originalInput.trim();
      const messages = state.debugMessages;
      const current = () => state.view === 'project' && state.debugMessages === messages;
      const error = $('proj-recall-error');
      const streamEl = $('proj-chat-stream');
      if (runChatBtn.disabled) return;
      if (!q) {
        box.focus();
        return;
      }

      const projectId = state.activeProjectId;
      const sessionId = state.activeSessionId;
      const agent = $('proj-agent-select').value;
      const model = $('proj-model-select').value;
      const effort = $('proj-effort-select')?.value || '';
      const useMemory = $('proj-use-memory').checked;

      error.textContent = '';
      clearChatErrorActions();
      if (!agent || !model || model === CUSTOM_MODEL_SENTINEL) {
        error.textContent = '请先选择 Agent 和模型。';
        return;
      }
      // Keep the last attempt for an uncertain outcome or archive retry.
      const conversation = JSON.stringify([projectId, sessionId]);
      const previous = retryByConversation.get(conversation);
      const runId = previous?.prompt === q ? previous.runId : (
        crypto.randomUUID?.() ||
        Array.from(crypto.getRandomValues(new Uint8Array(16)), byte => byte.toString(16).padStart(2, '0')).join('')
      );
      retryByConversation.set(conversation, { prompt: q, runId });
      // Clear composer immediately on send so sent messages never linger in the input box.
      box.value = '';
      if (projectId) delete state.composerDrafts[projectId];
      setComposerBusy(true);
      stopChatBtn.disabled = false;
      stopChatBtn.classList.remove('hidden');
      const stopLabel = stopChatBtn.textContent;
      const origLabel = runChatBtn.textContent;
      runChatBtn.textContent = '发送中…';

      const controller = new AbortController();
      activeChatAbort = controller;

      // Append live streaming bubble immediately
      const livePair = document.createElement('div');
      livePair.className = 'turn-pair focused';
      livePair.innerHTML = `
        <div class="msg-row user">
          <div class="msg-bubble">${escapeHtml(q)}</div>
          <div class="msg-meta">${escapeHtml(agent)} / ${escapeHtml(model)}</div>
        </div>
        <div class="msg-row ai">
          <div class="msg-bubble md-content streaming-bubble">
            <div class="streaming-status" role="status">正在组装记忆与全局规定…</div>
            <div class="streaming-permissions"></div>
            <div class="streaming-text"></div>
          </div>
        </div>`;
      if (streamEl) {
        const empty = streamEl.querySelector('.empty-state');
        if (empty) empty.remove();
        streamEl.appendChild(livePair);
        streamEl.scrollTop = streamEl.scrollHeight;
      }
      const statusNode = livePair.querySelector('.streaming-status');
      const permNode = livePair.querySelector('.streaming-permissions');
      const textNode = livePair.querySelector('.streaming-text');

      let accText = '';
      let donePayload = null;
      let streamErr = '';
      let streamErrCode = '';
      let cancelled = false;
      let disconnected = false;

      // A late preview must not replace the execution's recall panel.
      state.recallRequestSeq += 1;
      $('recall-scroll').classList.remove('is-updating');
      if (q !== state.lastRecallQuery) {
        state.recallPrefs.viewOverrides = {};
      }
      state.lastRecallQuery = q;

      try {
        const resp = await fetch('/api/chat/stream', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            run_id: runId,
            project_id: projectId,
            session_id: sessionId,
            prompt: q,
            agent,
            model,
            reasoning_effort: effort,
            use_memory: useMemory,
            persist: true,
            ...buildRecallParams(),
          }),
          signal: controller.signal,
        });
        if (!resp.ok || !resp.body) {
          const failure = await resp.json().catch(() => ({}));
          streamErr = failure.error || `HTTP ${resp.status}`;
          streamErrCode = failure.code || '';
          throw new Error(streamErr);
        }
        const reader = resp.body.getReader();
        const decoder = new TextDecoder('utf-8');
        let buffer = '';

        const handleBlock = (block) => {
          let evName = 'message';
          const dataLines = [];
          for (const rawLine of block.split(/\r?\n/)) {
            if (rawLine.startsWith('event:')) evName = rawLine.slice(6).trim();
            else if (rawLine.startsWith('data:')) dataLines.push(rawLine.slice(5).trim());
          }
          if (!dataLines.length || donePayload || cancelled || streamErr) return;
          let payload;
          try {
            payload = JSON.parse(dataLines.join('\n'));
          } catch {
            return;
          }
          if (evName === 'cancelled') {
            cancelled = true;
            if (!accText && payload.partial) {
              accText = payload.partial;
              textNode.innerHTML = renderMarkdown(accText);
            }
          } else if (evName === 'meta') {
            if (current()) runChatBtn.textContent = '等待响应…';
            if (statusNode) statusNode.textContent = `已加载 ${(payload.recall?.pinned_global_rules || []).length} 条全局规定，等待 ${agent} 响应…`;
            if (current() && payload.recall) renderRecallPanel(payload.recall);
          } else if (evName === 'reasoning') {
            if (!accText) {
              if (current()) runChatBtn.textContent = '推理中…';
              statusNode.textContent = '正在推理，等待正文…';
            }
          } else if (evName === 'status') {
            if (statusNode) statusNode.textContent = payload.message || '执行中…';
          } else if (evName === 'permission_auto') {
            if (statusNode && !accText) {
              const tName = payload.tool_name || '只读操作';
              const tTitle = payload.title && payload.title !== tName ? ` · ${payload.title}` : '';
              const cnt = Number(payload.count || 0);
              const suffix = cnt > 0 ? `（本轮已自动放行 ${cnt} 项只读）` : '';
              statusNode.classList.remove('hidden');
              statusNode.textContent = `自动审核放行：${tName}${tTitle}${suffix}`;
            }
          } else if (evName === 'permission_request') {
            if (current()) runChatBtn.textContent = '等待授权…';
            if (statusNode) {
              statusNode.classList.remove('hidden');
              statusNode.textContent = payload.reason
                ? `需要你审核（${payload.reason}），确认后继续执行…`
                : '需要你在下方确认工具权限后继续执行…';
            }
            if (permNode && payload.request_id) {
              const card = document.createElement('div');
              card.className = 'perm-card';
              card.dataset.permId = payload.request_id;
              const opts = Array.isArray(payload.options) ? payload.options : [];
              const detailText = payload.detail || payload.title || '';
              const reasonHtml = payload.reason ? `<span class="perm-reason">${escapeHtml(payload.reason)}</span>` : '';
              card.innerHTML = `
                <div class="perm-head">
                  <span class="perm-badge">需要审核</span>
                  <span class="perm-tool">${escapeHtml(payload.tool_name || '工具调用')}</span>
                  ${reasonHtml}
                </div>
                ${detailText ? `<div class="perm-detail">${escapeHtml(detailText)}</div>` : ''}
                <div class="perm-actions">
                  ${opts
                    .map((opt) => {
                      const isAllow = /^allow/i.test(opt.kind || '') || /^allow/i.test(opt.option_id || '');
                      const cls = isAllow ? 'btn-primary perm-opt-btn' : 'btn-secondary perm-opt-btn';
                      return `<button type="button" class="${cls}" data-opt-id="${escapeHtml(opt.option_id || '')}">${escapeHtml(opt.name || opt.option_id || '确认')}</button>`;
                    })
                    .join('')}
                </div>`;
              card.querySelectorAll('.perm-opt-btn').forEach((btn) => {
                btn.addEventListener('click', async () => {
                  const optId = btn.dataset.optId || '';
                  card.querySelectorAll('.perm-opt-btn').forEach((b) => {
                    b.disabled = true;
                  });
                  btn.textContent = '提交中…';
                  try {
                    await apiSend('POST', '/api/chat/permission', {
                      request_id: payload.request_id,
                      option_id: optId,
                    });
                  } catch (err) {
                    card.querySelectorAll('.perm-opt-btn').forEach((b) => {
                      b.disabled = false;
                    });
                    if (error) error.textContent = `提交授权失败：${err.message}`;
                  }
                });
              });
              permNode.appendChild(card);
              if (current() && streamEl) streamEl.scrollTop = streamEl.scrollHeight;
            }
          } else if (evName === 'permission_resolved') {
            if (current()) runChatBtn.textContent = '执行中…';
            if (statusNode) statusNode.textContent = '已处理授权，继续执行…';
            const card = permNode?.querySelector(`.perm-card[data-perm-id="${CSS.escape(payload.request_id || '')}"]`);
            if (card) {
              const isAllow = /^allow/i.test(payload.kind || '') || /^allow/i.test(payload.option_id || '');
              card.classList.add(isAllow ? 'is-allowed' : 'is-denied');
              const actions = card.querySelector('.perm-actions');
              if (actions) {
                actions.innerHTML = `<span class="perm-result-tag">${isAllow ? '✓ ' : '✕ '}${escapeHtml(payload.option_name || payload.option_id || '已处理')}</span>`;
              }
            }
          } else if (evName === 'delta') {
            if (!payload.text) return;
            if (current()) runChatBtn.textContent = '生成中…';
            statusNode.classList.add('hidden');
            accText += payload.text || '';
            if (textNode) textNode.innerHTML = renderMarkdown(accText);
            if (current()) streamEl.scrollTop = streamEl.scrollHeight;
          } else if (evName === 'done') {
            donePayload = payload;
          } else if (evName === 'error') {
            streamErr = payload.error || '执行失败';
            streamErrCode = payload.code || '';
          }
        };

        while (true) {
          const { value, done } = await reader.read();
          if (done) {
            buffer += decoder.decode();
            break;
          }
          buffer += decoder.decode(value, { stream: true });
          const parts = buffer.split(/\r?\n\r?\n/);
          buffer = parts.pop() || '';
          for (const part of parts) {
            if (part.trim()) handleBlock(part);
          }
          if (donePayload || cancelled || streamErr) {
            reader.cancel().catch(() => {});
            break;
          }
        }
        if (buffer.trim()) handleBlock(buffer);
      } catch (err) {
        disconnected = controller.signal.aborted;
        if (!disconnected && !streamErr) streamErr = `连接中断，后台状态未知。 ${err.message}`;
      } finally {
        if (donePayload || cancelled) retryByConversation.delete(conversation);
        activeChatAbort = null;
        setComposerBusy(false);
        stopChatBtn.classList.add('hidden');
        stopChatBtn.textContent = stopLabel;
        runChatBtn.textContent = origLabel;
      }

      if (!current()) {
        if (disconnected && state.view === 'project') {
          error.textContent = '已断开上一会话的输出，后台可能仍在运行。';
        }
        return;
      }
      if (!donePayload) {
        let notice = '连接提前结束，后台状态未知。请先核对项目记录再重试。';
        if (cancelled) notice = '后台已确认取消本次执行。';
        else if (disconnected) notice = '已停止接收输出，后台可能仍在运行。请先核对项目记录再重试。';
        else if (streamErr) notice = streamErr;
        if (accText) {
          statusNode.classList.remove('hidden');
          statusNode.textContent = '部分输出';
        } else {
          livePair.remove();
          if (!cancelled && !box.value) {
            box.value = originalInput;
            if (projectId && originalInput) {
              state.composerDrafts[projectId] = originalInput;
            }
          }
        }
        error.textContent = notice;
        if (streamErr) renderChatErrorActions(agent, streamErrCode, streamErr);
        return;
      }

      state.activeSessionId = donePayload.session_id || state.activeSessionId;
      state.focusTurnUid = donePayload.turn?.turn_uid || '';
      statusNode.classList.remove('hidden');
      statusNode.textContent = '执行完成，正在刷新记录…';
      textNode.innerHTML = renderMarkdown(donePayload.turn?.answer || accText);
      messages.length = 0;
      setComposerBusy(true);
      runChatBtn.textContent = '刷新中…';
      try {
        await loadProjectDetail(q);
      } catch (err) {
        if (current()) {
          statusNode.textContent = '执行完成';
          error.textContent = `执行已完成，记录刷新失败。请重新打开项目查看。 ${err.message}`;
        }
        return;
      } finally {
        setComposerBusy(false);
        runChatBtn.textContent = origLabel;
      }
      if (!current()) return;
      state.recallPrefs.viewOverrides = {};
      if (donePayload.recall) {
        renderRecallPanel(donePayload.recall);
      }
      if (donePayload.token_counter) {
        updateTokenCounter({
          turn_tokens: donePayload.token_counter.turn_tokens || 0,
          session_tokens: state.projectData?.token_counter?.session_tokens || donePayload.token_counter.turn_tokens || 0,
          injected_memory_tokens: donePayload.token_counter.injected_memory_tokens || 0,
          exact: Boolean(donePayload.token_counter.exact),
          resumed: Boolean(donePayload.token_counter.resumed),
          cache_read_tokens: Number(donePayload.token_counter.cache_read_tokens || 0),
        });
      }
    });
  }
}
