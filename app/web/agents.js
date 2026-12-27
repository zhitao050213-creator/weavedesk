import { $, escapeHtml, fmtTime, apiGet, apiSend } from './api.js';
import { openModal, openQuickInputModal } from './layout.js';
import { buildRecallParams, renderRecallControlBar, refreshRecallWithPrefs } from './memory.js';
import { EFFORT_LABELS, CUSTOM_MODEL_SENTINEL, state } from './state.js';

export function renderHarnessSettings(harnessCfg) {
  if (!harnessCfg) return;
  state.harnessConfig = harnessCfg;
  const ol = harnessCfg.ollama || {};
  const oa = harnessCfg.openai_compat || {};
  const olUrl = $('harness-ollama-url');
  const olModel = $('harness-ollama-model');
  const oaPreset = $('harness-openai-preset');
  const oaUrl = $('harness-openai-url');
  const oaModel = $('harness-openai-model');
  const oaKey = $('harness-openai-key');
  const keyStatus = $('harness-key-status');

  if (olUrl) olUrl.value = ol.base_url || 'http://127.0.0.1:11434';
  if (olModel) olModel.value = ol.default_model || 'qwen2.5:1.5b';
  if (oaPreset) {
    const presets = harnessCfg.presets || {};
    const keys = Object.keys(presets);
    if (keys.length) {
      oaPreset.innerHTML = keys
        .map((k) => `<option value="${escapeHtml(k)}">${escapeHtml(presets[k]?.label || k)}</option>`)
        .join('');
    }
    oaPreset.value = oa.preset || 'deepseek';
  }
  if (oaUrl) oaUrl.value = oa.base_url || 'https://api.deepseek.com/v1';
  if (oaModel) oaModel.value = oa.default_model || 'deepseek-chat';
  if (oaKey) oaKey.value = '';
  const cli = harnessCfg.cli || {};
  if ($('harness-cli-codex')) $('harness-cli-codex').value = cli.codex?.command || '';
  if ($('harness-cli-agy')) $('harness-cli-agy').value = cli.antigravity?.command || '';
  if ($('harness-cli-agy-policy')) $('harness-cli-agy-policy').value = cli.antigravity?.approval_policy || 'auto_read';
  if ($('harness-cli-dsh')) $('harness-cli-dsh').value = cli.dsh?.command || '';
  if ($('harness-cli-dsh-profile')) $('harness-cli-dsh-profile').value = cli.dsh?.profile || 'desktop';
  if (keyStatus) {
    if (oa.has_api_key) {
      const srcLabel = oa.api_key_source === 'config' ? '本地配置' : `环境变量 ${oa.api_key_source.replace(/^env:/, '')}`;
      keyStatus.textContent = `已配置（${srcLabel} · ${oa.api_key_preview}）`;
      keyStatus.classList.add('is-ready');
    } else {
      keyStatus.textContent = '未配置';
      keyStatus.classList.remove('is-ready');
    }
  }
}

async function openHarnessSettingsModal() {
  openModal('modal-settings');
  try {
    const res = await apiGet('/api/harness/config');
    if (res.harness) renderHarnessSettings(res.harness);
    if (res.agent_catalog) {
      state.agentCatalog = res.agent_catalog;
      if (state.homeData?.system) {
        state.homeData.system.agent_catalog = res.agent_catalog;
        state.homeData.system.harness = res.harness;
        renderSettingsInfo(state.homeData.system);
      }
    }
  } catch (err) {
    const msg = $('harness-save-msg');
    if (msg) {
      msg.textContent = `读取配置失败：${err.message}`;
      msg.className = 'harness-test-msg is-err';
    }
  }
}

export function renderSettingsInfo(sys) {
  if (!sys) return;
  if (sys.harness) renderHarnessSettings(sys.harness);
  const agentsEl = $('settings-agents-list');
  const syncRow = `
    <div class="status-row">
      <span>Tailscale 多端同步</span>
      <span>${escapeHtml(sys.sync?.status || '未配置')} ${sys.sync?.timestamp ? '· ' + escapeHtml(fmtTime(sys.sync.timestamp)) : ''}</span>
    </div>`;
  const catalog = sys.agent_catalog || sys.agents || [];
  const agentRows = catalog
    .map(
      (a) => `
      <div class="agent-setting-card">
        <div class="agent-setting-top">
          <strong>${escapeHtml(a.name)}</strong>
          <span>${a.ready ? '已就绪 · ' : '未就绪 · '}${escapeHtml(a.detail)}</span>
        </div>
        <div class="agent-models-row">
          <span class="model-select-caption">可选模型：</span>
          ${(a.models || []).map((m) => `<span class="model-tag">${escapeHtml(m)}</span>`).join('')}
          <button class="chip-btn btn-add-agent-model" data-agent="${escapeHtml(a.id)}">＋ 自定义</button>
        </div>
      </div>`
    )
    .join('');
  agentsEl.innerHTML = agentRows + syncRow;
  agentsEl.querySelectorAll('.btn-add-agent-model').forEach((btn) => {
    btn.addEventListener('click', () => promptAddCustomModel(btn.dataset.agent));
  });

  const r = sys.memory_rules || {};
  $('settings-rules-box').innerHTML = `
    <div class="rule-kv">热记忆门槛：得分 ≥ ${r.hot_min} 或命中 ≥ ${r.hot_hits} 实义词</div>
    <div class="rule-kv">温记忆门槛：得分 ≥ ${r.warm_min}</div>
    <div class="rule-kv">热时期上限：前 ${r.hot_periods} 个活跃时期</div>
    <div class="rule-kv">上下文总预算：≤ ${r.context_limit} 字</div>
    <div class="rule-kv">热记忆截断：首条 ≤ ${r.primary_answer_cap} 字 / 次条 ≤ ${r.hot_answer_cap} 字</div>
    <div class="rule-kv">温记忆压缩：≤ ${r.warm_summary_cap} 字摘要</div>
  `;
}

async function promptAddCustomModel(agentId) {
  const name = await openQuickInputModal({
    title: `＋ 为 ${agentId} 添加自定义模型`,
    label: '模型名称 *',
    placeholder: '例如 claude-opus-4 / deepseek-v3 / qwen2.5:7b',
    hint: '添加后会保存在本机配置并立即出现在该 Agent 的模型下拉列表中。',
  });
  if (!name || !name.trim()) return null;
  const clean = name.trim();
  const res = await apiSend('POST', '/api/models', { agent: agentId, model: clean });
  state.agentCatalog = res.agent_catalog || state.agentCatalog;
  if (state.homeData?.system) {
    state.homeData.system.agent_catalog = state.agentCatalog;
    renderSettingsInfo(state.homeData.system);
  }
  return clean;
}

export function syncAgentModelSelectors(agentId, modelName, effort) {
  const catalog = state.agentCatalog || [];
  const agentSel = $('proj-agent-select');
  const modelSel = $('proj-model-select');
  const effortSel = $('proj-effort-select');
  const effortWrap = $('proj-effort-wrap');
  const dot = $('proj-agent-dot');

  const activeAgentObj = catalog.find((a) => a.id === agentId) || catalog[0];
  if (!activeAgentObj) return;

  agentSel.innerHTML = catalog
    .map((a) => `<option value="${escapeHtml(a.id)}" ${a.id === activeAgentObj.id ? 'selected' : ''}>${escapeHtml(a.name)}</option>`)
    .join('');

  const models = [...(activeAgentObj.models || [])];
  const chosenModel = (agentId === activeAgentObj.id && modelName)
    || activeAgentObj.default_model || activeAgentObj.detected_model || models[0] || '';
  if (chosenModel && !models.includes(chosenModel)) {
    models.unshift(chosenModel);
  }
  const modelLabels = activeAgentObj.model_labels || {};
  modelSel.innerHTML =
    models
      .map((m) => {
        const label = modelLabels[m] ? `${modelLabels[m]} (${m})` : m;
        return `<option value="${escapeHtml(m)}" ${m === chosenModel ? 'selected' : ''}>${escapeHtml(label)}</option>`;
      })
      .join('') +
    `<option value="${CUSTOM_MODEL_SENTINEL}">＋ 自定义模型…</option>`;

  const canExecute = activeAgentObj.can_execute ?? activeAgentObj.ready;
  dot.classList.toggle('offline', !canExecute);

  const { effortOptions, selectedEffort } = modelEfforts(activeAgentObj, chosenModel, agentId === activeAgentObj.id && effort);
  effortSel.innerHTML = effortOptions
    .map(level => `<option value="${escapeHtml(level)}">${escapeHtml(EFFORT_LABELS[level] || level)}</option>`)
    .join('');
  effortSel.value = selectedEffort || '';
  effortWrap.classList.toggle('hidden', !selectedEffort);
  const effortBadge = selectedEffort
    ? `<span class="engine-mini-pill">推理：${escapeHtml(EFFORT_LABELS[selectedEffort] || selectedEffort)}</span>`
    : '';
  const statusBadge = canExecute
    ? `<span class="engine-status-pill online">● 在线</span>`
    : `<span class="engine-status-pill offline">○ 待连接</span>`;
  const chosenLabel = modelLabels[chosenModel] || chosenModel;
  $('proj-engine-text').innerHTML = `
    <div class="engine-main-line">${escapeHtml(activeAgentObj.name)} · ${escapeHtml(chosenLabel)}</div>
    <div class="engine-sub-line">${effortBadge}${statusBadge}</div>
  `;
}

export function setComposerBusy(busy = state.composerBusy) {
  state.composerBusy = busy;
  for (const id of ['proj-agent-select', 'proj-model-select', 'proj-effort-select', 'proj-use-memory',
    'btn-run-chat', 'btn-new-chat', 'btn-open-harness-settings']) {
    const el = $(id);
    if (el) el.disabled = Boolean(busy || state.loadingSession);
  }
}

export async function changeProjectEngine(agent, model, effort) {
  const project = state.projectData?.project;
  if (!project || $('btn-run-chat').disabled) return;
  const messages = state.debugMessages;
  const current = () => state.view === 'project' && state.debugMessages === messages;
  const beforeReadback = state.recallPrefs.memoryReadback && project.active_agent === 'Ollama';
  setComposerBusy(true);
  try {
    if (model === CUSTOM_MODEL_SENTINEL) {
      model = await promptAddCustomModel(agent);
      if (!current()) return;
      if (!model) {
        syncAgentModelSelectors(project.active_agent, project.active_model, project.reasoning_effort);
        return;
      }
    }
    syncAgentModelSelectors(agent, model, effort);
    const selection = {
      active_agent: $('proj-agent-select').value,
      active_model: $('proj-model-select').value,
      reasoning_effort: $('proj-effort-select').value,
    };
    if (!selection.active_model || selection.active_model === CUSTOM_MODEL_SENTINEL) {
      throw new Error('请先配置可用模型');
    }
    const res = await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, selection);
    if (!current()) return;
    const saved = res.project;
    Object.assign(state.projectData.project, {
      active_agent: saved.active_agent,
      active_model: saved.active_model,
      reasoning_effort: saved.reasoning_effort,
    });
    syncAgentModelSelectors(saved.active_agent, saved.active_model, saved.reasoning_effort);
    $('proj-recall-error').textContent = '';
    clearChatErrorActions();
  } catch (err) {
    if (!current()) return;
    syncAgentModelSelectors(project.active_agent, project.active_model, project.reasoning_effort);
    $('proj-recall-error').textContent = `切换失败：${err.message}`;
  } finally {
    setComposerBusy(false);
    if (current()) {
      renderRecallControlBar(state.projectData?.recall);
      if (Boolean(beforeReadback) !== buildRecallParams().memory_readback) refreshRecallWithPrefs();
    }
  }
}

export async function runOneClickInstallAntigravityCli(msgEl, btnEl, { onDone } = {}) {
  const origLabel = btnEl ? btnEl.textContent : '';
  if (btnEl) {
    btnEl.disabled = true;
    btnEl.textContent = '正在安装 agy…';
  }
  if (msgEl) {
    msgEl.textContent = '正在下载并运行 Antigravity CLI 官方安装脚本，预计需 10～60 秒…';
    msgEl.className = 'harness-test-msg';
  }
  try {
    const res = await apiSend('POST', '/api/harness/install-cli', { agent: 'antigravity', open_login: false });
    if (res.config?.cli?.antigravity?.command && $('harness-cli-agy')) {
      $('harness-cli-agy').value = res.config.cli.antigravity.command;
    }
    if (res.agent_catalog) {
      state.agentCatalog = res.agent_catalog;
      if (state.homeData?.system) {
        state.homeData.system.agent_catalog = res.agent_catalog;
        if (res.harness && state.homeData.system.harness) {
          state.homeData.system.harness.cli = res.harness;
        }
        renderSettingsInfo(state.homeData.system);
      }
      if (state.projectData) {
        state.projectData.agent_catalog = res.agent_catalog;
      }
    }
    if (msgEl) {
      msgEl.textContent = `${res.message}`;
      msgEl.className = 'harness-test-msg is-ok';
    }
    if (typeof onDone === 'function') onDone(res);
    return res;
  } catch (err) {
    if (msgEl) {
      msgEl.textContent = `安装失败：${err.message}`;
      msgEl.className = 'harness-test-msg is-err';
    }
    return null;
  } finally {
    if (btnEl) {
      btnEl.disabled = false;
      btnEl.textContent = origLabel;
    }
  }
}

export async function runOpenAntigravityCliLogin(msgEl, btnEl) {
  if (btnEl) btnEl.disabled = true;
  try {
    const res = await apiSend('POST', '/api/harness/open-cli-login', { agent: 'antigravity' });
    if (msgEl) {
      msgEl.textContent = `${res.message}`;
      msgEl.className = 'harness-test-msg is-ok';
    }
  } catch (err) {
    if (msgEl) {
      msgEl.textContent = `${err.message}`;
      msgEl.className = 'harness-test-msg is-err';
    }
  } finally {
    if (btnEl) btnEl.disabled = false;
  }
}

export function wireHarnessEvents() {
  // Home controls & Idea Dialog flow (Hero Idea Hub + Quick Chips + Collapsible Starter Templates)
  $('btn-open-settings').addEventListener('click', () => openHarnessSettingsModal());
  const btnOpenHarness = $('btn-open-harness-settings');
  if (btnOpenHarness) {
    btnOpenHarness.addEventListener('click', () => openHarnessSettingsModal());
  }

  // Harness local config & connectivity test
  const presetSel = $('harness-openai-preset');
  if (presetSel) {
    presetSel.addEventListener('change', () => {
      const presets = state.harnessConfig?.presets || {};
      const chosen = presets[presetSel.value];
      if (!chosen) return;
      if ($('harness-openai-url')) $('harness-openai-url').value = chosen.base_url || '';
      if ($('harness-openai-model')) $('harness-openai-model').value = chosen.default_model || '';
    });
  }

  const saveHarnessFromForm = async (extraOpenAi = {}) => {
    const saveMsg = $('harness-save-msg');
    const btn = $('btn-save-harness');
    if (btn) btn.disabled = true;
    if (saveMsg) {
      saveMsg.textContent = '正在保存到本机配置…';
      saveMsg.className = 'harness-test-msg';
    }
    try {
      const payload = {
        ollama: {
          base_url: ($('harness-ollama-url')?.value || '').trim(),
          default_model: ($('harness-ollama-model')?.value || '').trim(),
        },
        openai_compat: {
          preset: $('harness-openai-preset')?.value || 'custom',
          base_url: ($('harness-openai-url')?.value || '').trim(),
          default_model: ($('harness-openai-model')?.value || '').trim(),
          api_key: ($('harness-openai-key')?.value || '').trim(),
          ...extraOpenAi,
        },
        cli: {
          codex: { command: ($('harness-cli-codex')?.value || '').trim() },
          antigravity: {
            command: ($('harness-cli-agy')?.value || '').trim(),
            approval_policy: $('harness-cli-agy-policy')?.value || 'auto_read',
          },
          dsh: {
            command: ($('harness-cli-dsh')?.value || '').trim(),
            profile: ($('harness-cli-dsh-profile')?.value || '').trim(),
          },
        },
      };
      const res = await apiSend('POST', '/api/harness/config', payload);
      if (res.harness) renderHarnessSettings(res.harness);
      if (res.agent_catalog) {
        state.agentCatalog = res.agent_catalog;
        if (state.homeData?.system) {
          state.homeData.system.agent_catalog = res.agent_catalog;
          state.homeData.system.harness = res.harness;
          renderSettingsInfo(state.homeData.system);
        }
        if (state.view === 'project' && state.projectData?.project) {
          const curAgent = $('proj-agent-select')?.value || state.projectData.project.active_agent;
          const curModel = $('proj-model-select')?.value || state.projectData.project.active_model;
          const curEffort = $('proj-effort-select')?.value || state.projectData.project.reasoning_effort;
          syncAgentModelSelectors(curAgent, curModel, curEffort);
        }
      }
      if (saveMsg) {
        saveMsg.textContent = '已保存到本机 .local-memory/harness_config.json';
        saveMsg.className = 'harness-test-msg is-ok';
      }
      return true;
    } catch (err) {
      if (saveMsg) {
        saveMsg.textContent = `保存失败：${err.message}`;
        saveMsg.className = 'harness-test-msg is-err';
      }
      return false;
    } finally {
      if (btn) btn.disabled = false;
    }
  };

  const harnessForm = $('form-harness-config');
  if (harnessForm) {
    harnessForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      await saveHarnessFromForm();
    });
  }

  const clearKeyBtn = $('btn-clear-openai-key');
  if (clearKeyBtn) {
    clearKeyBtn.addEventListener('click', async () => {
      if ($('harness-openai-key')) $('harness-openai-key').value = '';
      await saveHarnessFromForm({ api_key: '', clear_api_key: true });
    });
  }

  const wireHarnessTest = (btnId, provider, msgId) => {
    const btn = $(btnId);
    if (!btn) return;
    btn.addEventListener('click', async () => {
      const msgEl = $(msgId);
      btn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在保存并测试连通…';
        msgEl.className = 'harness-test-msg';
      }
      const saved = await saveHarnessFromForm();
      if (!saved) {
        btn.disabled = false;
        return;
      }
      try {
        const res = await apiSend('POST', '/api/harness/test', { provider });
        if (msgEl) {
          const lat = res.latency_ms !== undefined ? `（${res.latency_ms}ms）` : '';
          msgEl.textContent = `${res.ok ? '正常 · ' : '异常 · '}${res.detail || ''}${lat}`;
          msgEl.className = `harness-test-msg ${res.ok ? 'is-ok' : 'is-err'}`;
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `检测失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        btn.disabled = false;
      }
    });
  };
  wireHarnessTest('btn-test-ollama', 'ollama', 'harness-ollama-test-msg');
  wireHarnessTest('btn-test-openai', 'openai_compat', 'harness-openai-test-msg');
  const installAgyBtn = $('btn-install-agy-cli');
  if (installAgyBtn) {
    installAgyBtn.addEventListener('click', () => {
      runOneClickInstallAntigravityCli($('harness-cli-test-msg'), installAgyBtn);
    });
  }

  const loginAgyBtn = $('btn-login-agy-cli');
  if (loginAgyBtn) {
    loginAgyBtn.addEventListener('click', () => {
      runOpenAntigravityCliLogin($('harness-cli-test-msg'), loginAgyBtn);
    });
  }

  const testCliBtn = $('btn-test-cli');
  if (testCliBtn) {
    testCliBtn.addEventListener('click', async () => {
      const msgEl = $('harness-cli-test-msg');
      testCliBtn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在保存并探测 Codex / DSH / Antigravity CLI…';
        msgEl.className = 'harness-test-msg';
      }
      const saved = await saveHarnessFromForm();
      if (!saved) {
        testCliBtn.disabled = false;
        return;
      }
      try {
        const results = await Promise.all([
          apiSend('POST', '/api/harness/test', { provider: 'codex' }),
          apiSend('POST', '/api/harness/test', { provider: 'dsh' }),
          apiSend('POST', '/api/harness/test', { provider: 'antigravity' }),
        ]);
        const summary = results
          .map((r) => `${r.ok ? '可用 · ' : '未检测到 · '}${r.detail}`)
          .join(' ｜ ');
        const anyOk = results.some((r) => r.ok);
        if (msgEl) {
          msgEl.textContent = summary;
          msgEl.className = `harness-test-msg ${anyOk ? 'is-ok' : ''}`;
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `探测失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        testCliBtn.disabled = false;
      }
    });
  }
}

export function wireEngineEvents() {
  // Linked Agent / Model / Effort selectors
  $('proj-agent-select').addEventListener('change', ev => changeProjectEngine(ev.target.value));
  for (const id of ['proj-model-select', 'proj-effort-select']) {
    $(id).addEventListener('change', () => changeProjectEngine(
      $('proj-agent-select').value, $('proj-model-select').value, $('proj-effort-select').value
    ));
  }
}

export function clearChatErrorActions() {
  const box = $('proj-error-actions');
  if (!box) return;
  box.innerHTML = '';
  box.classList.add('hidden');
}

export function modelEfforts(agent, model, preferred) {
  const perModel = agent.model_efforts?.[model];
  const effortOptions = agent.supports_effort
    ? (Array.isArray(perModel) ? perModel : (agent.efforts || []))
    : [];
  const selectedEffort = [preferred, agent.default_efforts?.[model], agent.default_effort,
    agent.detected_effort, effortOptions[0]].find(level => effortOptions.includes(level));
  return { effortOptions, selectedEffort };
}
