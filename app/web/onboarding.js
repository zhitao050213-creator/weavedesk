import { renderHarnessSettings, renderSettingsInfo, modelEfforts, syncAgentModelSelectors } from './agents.js';
import { $, escapeHtml, apiGet, apiSend } from './api.js';
import { openModal, closeModal } from './layout.js';
import { state } from './state.js';
import { loadHome, loadProjectDetail } from './views.js';

/* ==================== UNIVERSAL HARNESS ONBOARDING WIZARD ==================== */
const ONBOARDING_STORAGE_KEY = 'weavedesk_onboarding_done_v1';
const CUSTOM_CLI_TEMPLATES = [
  { id: 'qwen', label: 'Qwen Code (qwen)', command: 'qwen', args: ['-p', '{prompt}'] },
  { id: 'goose', label: 'Goose (goose)', command: 'goose', args: ['run', '-t', '{prompt}'] },
  { id: 'cline', label: 'Cline CLI (cline)', command: 'cline', args: ['{prompt}'] },
  { id: 'generic', label: '通用 stdin CLI', command: '', args: [] },
];

const onbState = {
  step: 1,
  selectedId: '',
  autoChecked: false,
  busy: false,
};

function setOnboardingBusy(busy) {
  onbState.busy = busy;
  document.querySelectorAll(
    '#onb-stepper .onb-step, #onb-cards-container .onb-card, ' +
    '#btn-onb-to-step2, #btn-onb-to-step3, #btn-onb-back-step1, #btn-onb-back-step2'
  ).forEach(btn => { btn.disabled = busy; });
}

function _onbCatalog() {
  return Array.isArray(state.agentCatalog) ? state.agentCatalog : [];
}

function _onbAgentById(id) {
  const list = _onbCatalog();
  return list.find((a) => a.id === id) || list[0] || null;
}

function _onbStatusMeta(agent) {
  if (agent.can_execute) return { cls: 'is-ready', text: '● 已就绪' };
  if (agent.installed || agent.ready) return { cls: 'is-pending', text: '● 已安装 · 待登录' };
  return { cls: 'is-missing', text: '○ 未安装' };
}

function _onbPickInitialAgent() {
  const list = _onbCatalog();
  if (!list.length) return 'DSH';
  const cur = list.find((a) => a.id === onbState.selectedId);
  if (cur) return cur.id;
  const ready = list.find((a) => a.can_execute);
  if (ready) return ready.id;
  const installed = list.find((a) => a.installed);
  if (installed) return installed.id;
  return list[0].id;
}

function setOnboardingStep(step) {
  if (onbState.busy) return;
  onbState.step = step;
  for (const s of [1, 2, 3]) {
    const el = $(`onb-stage-${s}`);
    if (el) el.classList.toggle('hidden', s !== step);
  }
  document.querySelectorAll('#onb-stepper .onb-step').forEach((btn) => {
    const n = Number(btn.dataset.onbStep || 0);
    btn.classList.toggle('active', n === step);
    btn.classList.toggle('done', n < step);
  });
  if (step === 1) renderOnboardingStep1();
  if (step === 2) renderOnboardingStep2();
  if (step === 3) renderOnboardingStep3();
}

function renderOnboardingStep1() {
  const list = _onbCatalog();
  onbState.selectedId = _onbPickInitialAgent();
  const readyCnt = list.filter((a) => a.can_execute).length;
  const installedCnt = list.filter((a) => a.installed && !a.can_execute).length;
  const summaryEl = $('onb-scan-summary');
  if (summaryEl) {
    summaryEl.textContent =
      readyCnt > 0
        ? `已扫描本机 ${list.length} 个通道：${readyCnt} 个已就绪${installedCnt ? `，${installedCnt} 个已安装待登录` : ''}。点击任意一个即可查看或配置接入：`
        : `已扫描本机 ${list.length} 个通道：当前暂无已就绪引擎${installedCnt ? `（${installedCnt} 个已安装待登录）` : ''}。点选你手上的任意一个，下一步一键点亮：`;
  }

  const groups = [
    { title: '本地 Agent Harness（CLI）', items: list.filter((a) => (a.category || 'cli') === 'cli') },
    { title: '零费用本机模型', items: list.filter((a) => a.category === 'local') },
    { title: '云端 API（零安装，填 Key 即用）', items: list.filter((a) => a.category === 'api') },
  ].filter((g) => g.items.length > 0);

  const container = $('onb-cards-container');
  if (!container) return;
  container.innerHTML = groups
    .map(
      (g) => `
      <div>
        <div class="onb-group-title">${escapeHtml(g.title)}</div>
        <div class="onb-grid">
          ${g.items
            .map((a) => {
              const st = _onbStatusMeta(a);
              const sel = a.id === onbState.selectedId ? 'is-selected' : '';
              return `
                <button type="button" class="onb-card ${sel}" data-onb-agent="${escapeHtml(a.id)}">
                  <div class="onb-card-head">
                    <span class="onb-card-name">${escapeHtml(a.name || a.id)}</span>
                    <span class="onb-pill ${st.cls}">${st.text}</span>
                  </div>
                  <div class="onb-card-desc">${escapeHtml(a.tagline || a.detail || '')}</div>
                </button>`;
            })
            .join('')}
        </div>
      </div>`
    )
    .join('');

  container.querySelectorAll('.onb-card').forEach((card) => {
    card.addEventListener('click', () => {
      onbState.selectedId = card.dataset.onbAgent || onbState.selectedId;
      container.querySelectorAll('.onb-card').forEach((c) => {
        c.classList.toggle('is-selected', c.dataset.onbAgent === onbState.selectedId);
      });
    });
    card.addEventListener('dblclick', () => {
      onbState.selectedId = card.dataset.onbAgent || onbState.selectedId;
      setOnboardingStep(2);
    });
  });
}

function _onbSetMsg(elId, text, cls = '') {
  const el = $(elId);
  if (!el) return;
  el.textContent = text || '';
  el.className = `harness-test-msg ${cls}`.trim();
}

function _onbSyncCatalog(catalog, harnessCfg) {
  if (Array.isArray(catalog) && catalog.length) {
    state.agentCatalog = catalog;
    if (state.homeData?.system) {
      state.homeData.system.agent_catalog = catalog;
      state.homeData.system.agents = catalog;
      renderSettingsInfo(state.homeData.system);
    }
    if (state.projectData) {
      state.projectData.agent_catalog = catalog;
      const project = state.projectData.project;
      if (state.view === 'project' && project) {
        syncAgentModelSelectors(project.active_agent, project.active_model, project.reasoning_effort);
      }
    }
  }
  if (harnessCfg) {
    renderHarnessSettings(harnessCfg);
  }
}

function renderOnboardingStep2() {
  const agent = _onbAgentById(onbState.selectedId);
  const panel = $('onb-step2-panel');
  if (!agent || !panel) return;
  _onbSetMsg('onb-step2-msg', '');
  const st = _onbStatusMeta(agent);
  const cfg = state.harnessConfig || {};

  if ((agent.category || 'cli') === 'cli') {
    const cliKey = agent.cli_key || 'dsh';
    const cliEntry = (cfg.cli && cfg.cli[cliKey]) || {};
    const cmdVal = cliEntry.command || agent.resolved_path || '';
    const argsVal = Array.isArray(cliEntry.args) ? cliEntry.args.join(' ') : '';
    const agyPolicy = cliEntry.approval_policy || 'auto_read';

    const installBtnHtml = agent.can_install
      ? `<button type="button" id="btn-onb-install" class="chip-btn chip-accent">${agent.installed ? '已检测到 · 重新配置' : `一键安装 ${escapeHtml(agent.name)}`}</button>`
      : '';
    const loginBoxHtml = agent.can_login
      ? `
        <div class="onb-action-box">
          <div class="onb-action-head">
            <span class="onb-action-title">第二步 · 完成一次账号登录授权</span>
            <button type="button" id="btn-onb-login" class="chip-btn chip-accent">打开终端一键登录</button>
          </div>
          <div class="setting-desc">${escapeHtml(agent.login_hint || '弹出本机终端完成首次登录后回到织台点击测通即可。')}</div>
        </div>`
      : '';
    const policyBoxHtml =
      cliKey === 'antigravity'
        ? `
          <label class="field">
            <span>权限审核策略（推荐默认，像 Antigravity 本体一样只读自动放行）</span>
            <select id="onb-agy-policy">
              <option value="auto_read" ${agyPolicy === 'auto_read' ? 'selected' : ''}>智能审核（推荐：只读自动放行，动本地文件需确认）</option>
              <option value="manual" ${agyPolicy === 'manual' ? 'selected' : ''}>全部手动审核（每次工具调用均弹窗确认）</option>
              <option value="auto_all" ${agyPolicy === 'auto_all' ? 'selected' : ''}>全自动放行（无人值守）</option>
            </select>
          </label>`
        : '';
    const customBoxHtml =
      cliKey === 'custom'
        ? `
          <div class="onb-template-chips">
            <span class="setting-desc">快捷模板：</span>
            ${CUSTOM_CLI_TEMPLATES.map((t) => `<button type="button" class="chip-btn onb-tpl-btn" data-tpl-id="${t.id}">${escapeHtml(t.label)}</button>`).join('')}
          </div>
          <label class="field">
            <span>参数模板（支持 {prompt} / {model} / {workspace}，留空则通过 stdin 传提问）</span>
            <input id="onb-cli-args" type="text" value="${escapeHtml(argsVal)}" placeholder="例如：-p {prompt}" />
          </label>`
        : '';

    panel.innerHTML = `
      <div class="onb-banner">
        <div>
          <strong>${escapeHtml(agent.name || agent.id)}</strong>
          <div class="setting-desc">${escapeHtml(agent.detail || agent.tagline || '')}</div>
        </div>
        <span class="onb-pill ${st.cls}">${st.text}</span>
      </div>

      <div class="onb-action-box">
        <div class="onb-action-head">
          <span class="onb-action-title">第一步 · 确认本机已安装命令行</span>
          ${installBtnHtml}
        </div>
        <div class="setting-desc">${escapeHtml(agent.install_hint || '')}</div>
        <label class="field">
          <span>可执行文件路径（留空自动探测）</span>
          <input id="onb-cli-cmd" type="text" value="${escapeHtml(cmdVal)}" placeholder="留空自动探测本机路径，或粘贴完整可执行文件路径" />
        </label>
        ${customBoxHtml}
        ${policyBoxHtml}
      </div>

      ${loginBoxHtml}

      <div class="onb-action-box">
        <div class="onb-action-head">
          <span class="onb-action-title">${agent.can_login ? '第三步' : '第二步'} · 保存配置并测通</span>
          <button type="button" id="btn-onb-test" class="btn-primary">保存并测通此 Harness</button>
        </div>
        <div class="setting-desc">点击后将保存路径/策略并立即检测该 Harness 是否可正常响应。</div>
      </div>`;

    panel.querySelectorAll('.onb-tpl-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const tpl = CUSTOM_CLI_TEMPLATES.find((t) => t.id === btn.dataset.tplId);
        if (!tpl) return;
        if ($('onb-cli-cmd')) $('onb-cli-cmd').value = tpl.command;
        if ($('onb-cli-args')) $('onb-cli-args').value = tpl.args.join(' ');
      });
    });

    const installBtn = $('btn-onb-install');
    if (installBtn) {
      installBtn.addEventListener('click', async () => {
        if (onbState.busy) return;
        setOnboardingBusy(true);
        installBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在一键安装/配置 ${agent.name}（请稍候，最长可能需要 1~2 分钟）…`);
        try {
          const res = await apiSend('POST', '/api/harness/install-cli', { agent: cliKey, open_login: false });
          _onbSyncCatalog(res.agent_catalog, res.config);
          renderOnboardingStep2();
          _onbSetMsg('onb-step2-msg', `✓ ${res.message || '安装配置成功'}`, 'is-ok');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `安装提示：${err.message}`, 'is-err');
        } finally {
          installBtn.disabled = false;
          setOnboardingBusy(false);
        }
      });
    }

    const loginBtn = $('btn-onb-login');
    if (loginBtn) {
      loginBtn.addEventListener('click', async () => {
        if (onbState.busy) return;
        setOnboardingBusy(true);
        loginBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在打开 ${agent.name} 登录终端…`);
        try {
          const cmd = ($('onb-cli-cmd')?.value || '').trim();
          if (cmd) {
            await apiSend('POST', '/api/harness/config', { cli: { [cliKey]: { command: cmd } } });
          }
          const res = await apiSend('POST', '/api/harness/open-cli-login', { agent: cliKey });
          _onbSetMsg('onb-step2-msg', `✓ ${res.message || '已打开终端，完成登录后点击下方测通'}`, 'is-ok');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `打开登录终端失败：${err.message}`, 'is-err');
        } finally {
          loginBtn.disabled = false;
          setOnboardingBusy(false);
        }
      });
    }

    const testBtn = $('btn-onb-test');
    if (testBtn) {
      testBtn.addEventListener('click', async () => {
        if (onbState.busy) return;
        setOnboardingBusy(true);
        testBtn.disabled = true;
        _onbSetMsg('onb-step2-msg', `正在保存并探测 ${agent.name}…`);
        try {
          const patchEntry = { command: ($('onb-cli-cmd')?.value || '').trim() };
          if (cliKey === 'custom' && $('onb-cli-args')) {
            patchEntry.args = ($('onb-cli-args').value || '').trim();
          }
          if (cliKey === 'antigravity' && $('onb-agy-policy')) {
            patchEntry.approval_policy = $('onb-agy-policy').value || 'auto_read';
          }
          const saved = await apiSend('POST', '/api/harness/config', { cli: { [cliKey]: patchEntry } });
          _onbSyncCatalog(saved.agent_catalog, saved.harness);
          const tested = await apiSend('POST', '/api/harness/test', { provider: cliKey });
          _onbSyncCatalog(tested.agent_catalog, saved.harness);
          renderOnboardingStep2();
          _onbSetMsg(
            'onb-step2-msg',
            `${tested.ok ? '✓ 已就绪 · ' : '⚠ 尚未就绪 · '}${tested.detail || ''}`,
            tested.ok ? 'is-ok' : 'is-err'
          );
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `探测失败：${err.message}`, 'is-err');
        } finally {
          testBtn.disabled = false;
          setOnboardingBusy(false);
        }
      });
    }
    return;
  }

  if (agent.id === 'Ollama') {
    const ol = cfg.ollama || {};
    panel.innerHTML = `
      <div class="onb-banner">
        <div>
          <strong>Ollama 本地模型（零费用离线）</strong>
          <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
        </div>
        <span class="onb-pill ${st.cls}">${st.text}</span>
      </div>
      <div class="onb-action-box">
        <div class="setting-desc">${escapeHtml(agent.install_hint || '')}</div>
        <div class="field-row">
          <label class="field">
            <span>Ollama 服务地址</span>
            <input id="onb-ollama-url" type="text" value="${escapeHtml(ol.base_url || 'http://127.0.0.1:11434')}" />
          </label>
          <label class="field">
            <span>默认模型</span>
            <input id="onb-ollama-model" type="text" value="${escapeHtml(ol.default_model || agent.detected_model || 'qwen2.5:1.5b')}" />
          </label>
        </div>
        <div>
          <button type="button" id="btn-onb-test-ollama" class="btn-primary">保存并探测本机模型</button>
        </div>
      </div>`;
    const btn = $('btn-onb-test-ollama');
    if (btn) {
      btn.addEventListener('click', async () => {
        if (onbState.busy) return;
        setOnboardingBusy(true);
        btn.disabled = true;
        _onbSetMsg('onb-step2-msg', '正在连接本机 Ollama…');
        try {
          const saved = await apiSend('POST', '/api/harness/config', {
            ollama: {
              base_url: ($('onb-ollama-url')?.value || '').trim(),
              default_model: ($('onb-ollama-model')?.value || '').trim(),
            },
          });
          const tested = await apiSend('POST', '/api/harness/test', { provider: 'ollama' });
          _onbSyncCatalog(tested.agent_catalog || saved.agent_catalog, saved.harness);
          renderOnboardingStep2();
          _onbSetMsg('onb-step2-msg', `${tested.ok ? '✓ ' : '⚠ '}${tested.detail || ''}`, tested.ok ? 'is-ok' : 'is-err');
        } catch (err) {
          _onbSetMsg('onb-step2-msg', `连接失败：${err.message}`, 'is-err');
        } finally {
          btn.disabled = false;
          setOnboardingBusy(false);
        }
      });
    }
    return;
  }

  // OpenAI-API (9 mainstream presets + custom)
  const oa = cfg.openai_compat || {};
  const presets = cfg.presets || {};
  const presetKeys = Object.keys(presets).length
    ? Object.keys(presets)
    : ['deepseek', 'moonshot', 'zhipu', 'qwen', 'siliconflow', 'openai', 'gemini', 'openrouter', 'custom'];
  const curPreset = oa.preset || 'deepseek';
  panel.innerHTML = `
    <div class="onb-banner">
      <div>
        <strong>云端兼容 API（零安装，填 Key 即用）</strong>
        <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
      </div>
      <span class="onb-pill ${st.cls}">${st.text}</span>
    </div>
    <div class="onb-action-box">
      <div class="field-row">
        <label class="field">
          <span>选择服务商预设（覆盖主流厂商）</span>
          <select id="onb-oa-preset">
            ${presetKeys
              .map((k) => `<option value="${escapeHtml(k)}" ${k === curPreset ? 'selected' : ''}>${escapeHtml(presets[k]?.label || k)}</option>`)
              .join('')}
          </select>
        </label>
        <label class="field">
          <span>默认模型</span>
          <input id="onb-oa-model" type="text" value="${escapeHtml(oa.default_model || 'deepseek-chat')}" />
        </label>
      </div>
      <label class="field">
        <span>API Base URL</span>
        <input id="onb-oa-url" type="text" value="${escapeHtml(oa.base_url || 'https://api.deepseek.com/v1')}" />
      </label>
      <label class="field">
        <span>API Key（仅保存在本机 .local-memory，永不上传）</span>
        <input id="onb-oa-key" type="password" autocomplete="off" placeholder="${oa.has_api_key ? `已保存（${oa.api_key_preview}），留空保持不变` : '粘贴你的 API Key（如 sk-...）'}" />
      </label>
      <div>
        <button type="button" id="btn-onb-test-oa" class="btn-primary">保存并测通 API</button>
      </div>
    </div>`;

  const presetSel = $('onb-oa-preset');
  if (presetSel) {
    presetSel.addEventListener('change', () => {
      const p = presets[presetSel.value];
      if (!p) return;
      if ($('onb-oa-url')) $('onb-oa-url').value = p.base_url || '';
      if ($('onb-oa-model')) $('onb-oa-model').value = p.default_model || '';
    });
  }
  const btnOa = $('btn-onb-test-oa');
  if (btnOa) {
    btnOa.addEventListener('click', async () => {
      if (onbState.busy) return;
      setOnboardingBusy(true);
      btnOa.disabled = true;
      _onbSetMsg('onb-step2-msg', '正在保存并测试 API 连通性…');
      try {
        const oaPatch = {
          preset: $('onb-oa-preset')?.value || 'deepseek',
          base_url: ($('onb-oa-url')?.value || '').trim(),
          default_model: ($('onb-oa-model')?.value || '').trim(),
        };
        const rawKey = ($('onb-oa-key')?.value || '').trim();
        if (rawKey) oaPatch.api_key = rawKey;
        const saved = await apiSend('POST', '/api/harness/config', { openai_compat: oaPatch });
        const tested = await apiSend('POST', '/api/harness/test', { provider: 'openai_compat' });
        _onbSyncCatalog(tested.agent_catalog || saved.agent_catalog, saved.harness);
        renderOnboardingStep2();
        _onbSetMsg('onb-step2-msg', `${tested.ok ? '✓ ' : '⚠ '}${tested.detail || ''}`, tested.ok ? 'is-ok' : 'is-err');
      } catch (err) {
        _onbSetMsg('onb-step2-msg', `测试失败：${err.message}`, 'is-err');
      } finally {
        btnOa.disabled = false;
        setOnboardingBusy(false);
      }
    });
  }
}

function renderOnboardingStep3() {
  const agent = _onbAgentById(onbState.selectedId);
  const panel = $('onb-step3-panel');
  if (!agent || !panel) return;
  _onbSetMsg('onb-step3-msg', '');
  const st = _onbStatusMeta(agent);
  const models = Array.isArray(agent.models) && agent.models.length ? agent.models : [agent.detected_model || 'default'];
  const supportsHooks = ['Antigravity', 'Codex', 'DSH'].includes(agent.id);
  const defaultProj = state.view === 'project' ? state.projectData?.project : state.homeData?.projects?.[0];
  onbState.targetProjectId = defaultProj?.id;

  panel.innerHTML = `
    <div class="onb-banner">
      <div>
        <strong>已选择主力引擎：${escapeHtml(agent.name || agent.id)}</strong>
        <div class="setting-desc">${escapeHtml(agent.detail || '')}</div>
      </div>
      <span class="onb-pill ${st.cls}">${st.text}</span>
    </div>
    <div class="onb-action-box">
      <label class="field">
        <span>默认模型</span>
        <select id="onb-final-model">
          ${models.map((m) => `<option value="${escapeHtml(m)}">${escapeHtml((agent.model_labels && agent.model_labels[m]) ? `${agent.model_labels[m]} (${m})` : m)}</option>`).join('')}
        </select>
      </label>
      ${
        defaultProj
          ? `<label class="onb-check-row">
              <input id="onb-apply-default" type="checkbox" checked />
              <span>将 <strong>${escapeHtml(agent.name || agent.id)}</strong> 设为项目「${escapeHtml(defaultProj.name)}」的默认对话引擎</span>
            </label>`
          : ''
      }
      ${
        defaultProj && supportsHooks
          ? `<label class="onb-check-row">
              <input id="onb-install-hooks" type="checkbox" />
              <span>为「${escapeHtml(defaultProj.name)}」安装跨端记忆钩子（可选，需本机 Python 3，织台内对话可直接使用记忆）</span>
            </label>`
          : ''
      }
    </div>`;
}

async function openOnboardingModal(initialStep = 1) {
  openModal('modal-onboarding');
  try {
    const res = await apiGet('/api/harness/config');
    if (res.harness) renderHarnessSettings(res.harness);
    if (res.agent_catalog) _onbSyncCatalog(res.agent_catalog, res.harness);
  } catch {
    // Use cached catalog if offline
  }
  setOnboardingStep(initialStep);
}

export function maybeAutoOpenOnboarding(homeData) {
  if (onbState.autoChecked) return;
  onbState.autoChecked = true;
  if (localStorage.getItem(ONBOARDING_STORAGE_KEY) === '1') return;
  const catalog = homeData?.system?.agent_catalog || homeData?.system?.agents || [];
  if (catalog.length > 0 && !catalog.some((a) => a.can_execute)) {
    openOnboardingModal(1);
  }
}

export function wireOnboardingEvents() {
  const openBtn = $('btn-open-onboarding');
  if (openBtn) openBtn.addEventListener('click', () => openOnboardingModal(1));
  const settingsBtn = $('btn-settings-onboarding');
  if (settingsBtn) {
    settingsBtn.addEventListener('click', () => {
      closeModal('modal-settings');
      openOnboardingModal(1);
    });
  }
  document.querySelectorAll('#onb-stepper .onb-step').forEach((btn) => {
    btn.addEventListener('click', () => {
      const target = Number(btn.dataset.onbStep || 1);
      if (target >= 1 && target <= 3) setOnboardingStep(target);
    });
  });

  const rescanBtn = $('btn-onb-rescan');
  if (rescanBtn) {
    rescanBtn.addEventListener('click', async () => {
      if (onbState.busy) return;
      setOnboardingBusy(true);
      rescanBtn.disabled = true;
      rescanBtn.textContent = '扫描中…';
      try {
        const res = await apiSend('POST', '/api/harness/test', { provider: 'all' });
        _onbSyncCatalog(res.agent_catalog, res.harness);
        renderOnboardingStep1();
      } catch (err) {
        const s = $('onb-scan-summary');
        if (s) s.textContent = `扫描失败：${err.message}`;
      } finally {
        rescanBtn.disabled = false;
        rescanBtn.textContent = '重新扫描本机';
        setOnboardingBusy(false);
      }
    });
  }

  const skipBtn = $('btn-onb-skip');
  if (skipBtn) {
    skipBtn.addEventListener('click', () => {
      localStorage.setItem(ONBOARDING_STORAGE_KEY, '1');
      closeModal('modal-onboarding');
    });
  }
  const to2 = $('btn-onb-to-step2');
  if (to2) to2.addEventListener('click', () => setOnboardingStep(2));
  const back1 = $('btn-onb-back-step1');
  if (back1) back1.addEventListener('click', () => setOnboardingStep(1));
  const to3 = $('btn-onb-to-step3');
  if (to3) to3.addEventListener('click', () => setOnboardingStep(3));
  const back2 = $('btn-onb-back-step2');
  if (back2) back2.addEventListener('click', () => setOnboardingStep(2));

  const finishBtn = $('btn-onb-finish');
  if (finishBtn) {
    finishBtn.addEventListener('click', async () => {
      const agent = _onbAgentById(onbState.selectedId);
      const projectId = onbState.targetProjectId;
      const applyDefault = Boolean($('onb-apply-default')?.checked);
      const installHooks = Boolean($('onb-install-hooks')?.checked);
      const chosenModel = $('onb-final-model')?.value || agent?.detected_model || '';

      finishBtn.disabled = true;
      _onbSetMsg('onb-step3-msg', '正在保存默认配置…');
      try {
        if (projectId && agent && applyDefault) {
          await apiSend('PATCH', `/api/projects/${encodeURIComponent(projectId)}`, {
            active_agent: agent.id,
            active_model: chosenModel,
            reasoning_effort: modelEfforts(agent, chosenModel).selectedEffort || '',
          });
        }
        if (projectId && installHooks) {
          await apiSend('POST', `/api/projects/${encodeURIComponent(projectId)}/install-hooks`, { dry_run: false });
        }
        localStorage.setItem(ONBOARDING_STORAGE_KEY, '1');
        closeModal('modal-onboarding');
        await loadHome();
        if (state.view === 'project' && state.activeProjectId === projectId) {
          await loadProjectDetail();
        }
      } catch (err) {
        _onbSetMsg('onb-step3-msg', `应用配置失败：${err.message}`, 'is-err');
      } finally {
        finishBtn.disabled = false;
      }
    });
  }
}
