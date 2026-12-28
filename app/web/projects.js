import { renderSettingsInfo, syncAgentModelSelectors, setComposerBusy, clearChatErrorActions } from './agents.js';
import { $, escapeHtml, apiSend } from './api.js';
import { renderChatStream } from './chat.js';
import { openModal, closeModal, applyCollapseLayout, updateProjectCollapseHints } from './layout.js';
import { updateSavingsHint, updateTokenCounter, renderRecallPanel } from './memory.js';
import { closeSidebarReader, openProjectFileInSidebar } from './readers.js';
import { renderDeliverables } from './resources.js';
import { state } from './state.js';
import { loadHome, loadProjectDetail } from './views.js';

function saveCurrentProjectDraft() {
  const box = $('proj-input-box');
  if (!box || !state.activeProjectId) return;
  const val = box.value;
  if (val) {
    state.composerDrafts[state.activeProjectId] = val;
  } else {
    delete state.composerDrafts[state.activeProjectId];
  }
}

export async function openProject(projectId, sessionId = '', turnUid = '') {
  closeSidebarReader('homeRight');
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  if (!$('btn-stop-chat').classList.contains('hidden')) {
    $('btn-stop-chat').textContent = '停止上一会话';
    $('btn-run-chat').textContent = '上一会话执行中…';
  }
  if (state.activeProjectId && state.activeProjectId !== projectId) {
    saveCurrentProjectDraft();
  }
  if (state.activeProjectId !== projectId) {
    $('proj-input-box').value = state.composerDrafts[projectId] || '';
  } else if (state.activeSessionId !== sessionId && sessionId) {
    saveCurrentProjectDraft();
  }
  state.activeProjectId = projectId;
  state.activeSessionId = sessionId;
  state.focusTurnUid = turnUid;
  state.debugMessages = [];
  state.recallPrefs.taskIntent = '';
  state.recallPrefs.viewOverrides = {};
  state.intentPickerOpen = false;
  state.lastRecallQuery = '';
  state.view = 'project';
  $('view-home').classList.add('hidden');
  $('view-idea').classList.add('hidden');
  $('view-project').classList.remove('hidden');
  $('proj-recall-error').textContent = '';
  updateSavingsHint({}, {});
  clearChatErrorActions();
  await loadComposerSession();
}

async function loadComposerSession() {
  const messages = state.debugMessages;
  state.loadingSession = true;
  setComposerBusy();
  try {
    await loadProjectDetail();
  } catch (err) {
    if (messages === state.debugMessages) {
      $('proj-recall-error').textContent = `加载会话失败，请重新打开项目。 ${err.message}`;
    }
    return;
  }
  if (messages === state.debugMessages) {
    state.loadingSession = false;
    setComposerBusy();
  }
}

export function backToHome() {
  saveCurrentProjectDraft();
  closeSidebarReader('projLeft');
  closeSidebarReader('projRight');
  state.view = 'home';
  $('view-project').classList.add('hidden');
  $('view-idea').classList.add('hidden');
  $('view-home').classList.remove('hidden');
  loadHome();
}

export function renderProjectDetail(data) {
  const p = data.project;
  state.agentCatalog = data.agent_catalog || state.agentCatalog;
  $('proj-title').textContent = p.name;
  $('proj-root-path').textContent = p.root;
  const lvlBadge = $('proj-level-badge');
  const isSub = Boolean(p.parent_id);
  lvlBadge.textContent = isSub ? '子项目' : '主项目';
  lvlBadge.classList.toggle('is-sub', isSub);

  // Render DSH-style primary vertical Main + Sub-projects tree inside Left Sidebar (above Resources!)
  const hier = data.hierarchy;
  const treeEl = $('proj-sidebar-tree');
  const addSubBtn = $('btn-sidebar-add-sub');
  if (hier && hier.main_project) {
    const mainP = hier.main_project;
    const subs = hier.subprojects || [];
    $('ws-crumb-title').textContent = isSub ? `${mainP.name} / ${p.name}` : mainP.name;
    if (addSubBtn) {
      addSubBtn.onclick = () => openNewProjectModal({ parent_id: mainP.id });
    }
    const homeMainCard = (state.homeData?.projects || []).find((mp) => mp.id === mainP.id);
    const subTurnsMap = {};
    (homeMainCard?.subprojects || []).forEach((s) => {
      subTurnsMap[s.id] = s.stats?.turn_count ?? 0;
    });
    const mainTurns = homeMainCard?.stats?.turn_count;

    treeEl.innerHTML = `
      <button class="tree-row tree-main ${p.id === mainP.id ? 'active' : ''}" data-switch-id="${escapeHtml(mainP.id)}">
        <span class="tree-row-left">
          <span class="tree-row-name">${escapeHtml(mainP.code || '00')} ${escapeHtml(mainP.name)}（主）</span>
        </span>
        ${mainTurns !== undefined ? `<span class="tree-row-meta">${mainTurns}轮</span>` : ''}
      </button>
      ${subs
        .map(
          (s) => `
        <button class="tree-row tree-sub ${p.id === s.id ? 'active' : ''}" data-switch-id="${escapeHtml(s.id)}">
          <span class="tree-row-left">
            <span class="subproj-dot ${s.status === 'paused' ? 'paused' : ''}"></span>
            <span class="tree-row-name">${escapeHtml(s.name)}</span>
          </span>
          <span class="tree-row-meta">${subTurnsMap[s.id] !== undefined ? `${subTurnsMap[s.id]}轮` : ''}</span>
        </button>`
        )
        .join('')}
    `;
    treeEl.querySelectorAll('[data-switch-id]').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (btn.dataset.switchId !== state.activeProjectId) {
          openProject(btn.dataset.switchId);
        }
      });
    });
  }

  syncAgentModelSelectors(p.active_agent, p.active_model, p.reasoning_effort);

  const statusBtn = $('btn-toggle-proj-status');
  statusBtn.textContent = p.status_label;
  statusBtn.className = `status-pill ${
    p.effective_status === 'attention'
      ? 'status-attention'
      : p.effective_status === 'paused'
        ? 'status-paused'
        : 'status-active'
  }`;

  // Explicit Blocker & Next Todo Banner
  $('proj-blocker-text').textContent = p.blocker || '暂无明显卡点（点击右侧「编辑进度」可随时记录）';
  $('proj-todo-text').textContent = p.next_todo || '暂未填写下一步待办';
  const alertEl = $('proj-stale-alerts');
  if (p.stale_alerts && p.stale_alerts.length) {
    alertEl.classList.toggle('stale-only', !(data.decisions || []).some(d => d.status === 'conflict'));
    alertEl.classList.remove('hidden');
    alertEl.textContent = `决策联动预警：${p.stale_alerts.join('；')}`;
  } else {
    alertEl.classList.add('hidden');
  }

  // Resources (checkbox toggles context inclusion; clicking filename opens file INLINE in Left Sidebar!)
  const resEl = $('proj-resources-list');
  const resources = p.resources || [];
  if (!resources.length) {
    resEl.innerHTML = `<div class="empty-state">暂无资料，点击右上「＋ 添加」挂载项目文件</div>`;
  } else {
    resEl.innerHTML = resources
      .map(
        (r, idx) => `
        <div class="resource-item">
          <input type="checkbox" data-res-idx="${idx}" ${r.checked ? 'checked' : ''} title="勾选是否纳入本轮参考上下文" />
          <button type="button" class="resource-open-btn" data-res-path="${escapeHtml(r.path)}" data-res-label="${escapeHtml(r.label)}" title="在左侧栏内直接打开预览">
            <div class="resource-label">S${idx + 1} · ${escapeHtml(r.label)}</div>
            <div class="resource-path">${escapeHtml(r.path)}${r.exists ? '' : '（未找到）'}</div>
          </button>
        </div>`
      )
      .join('');
    resEl.querySelectorAll('input[type="checkbox"]').forEach((chk) => {
      chk.addEventListener('change', async () => {
        const updated = resources.map((r, i) => ({
          path: r.path,
          label: r.label,
          checked: i === Number(chk.dataset.resIdx) ? chk.checked : r.checked,
        }));
        await apiSend('PATCH', `/api/projects/${encodeURIComponent(p.id)}`, { resources: updated });
      });
    });
    resEl.querySelectorAll('.resource-open-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        openProjectFileInSidebar('projLeft', p.id, btn.dataset.resPath, {
          title: `${btn.dataset.resLabel}`,
          sourceLabel: '项目参考资料（Resources）',
        });
      });
    });
  }

  // Chat stream + Debug turns
  renderChatStream(data.messages || []);

  // Token counter
  updateTokenCounter(data.token_counter);

  // Right Upper: Explainable Hot/Warm/Cold Recall (surface priority alerts first)
  renderRecallPanel(data.recall, { initialLoad: true });

  // Right Lower: Deliverables
  renderDeliverables(data.deliverables || []);
  updateProjectCollapseHints(data);
  applyCollapseLayout();
}

export function openNewProjectModal(preset = {}) {
  const form = $('form-new-project');
  form.reset();

  const mainProjects = state.homeData?.projects || (state.projectData?.hierarchy?.main_project ? [state.projectData.hierarchy.main_project] : []);
  const parentSel = $('new-proj-parent-select');
  parentSel.innerHTML =
    `<option value="">主项目（独立大项目）</option>` +
    mainProjects.map((mp) => `<option value="${escapeHtml(mp.id)}">子项目 · 归属「${escapeHtml(mp.name)}」</option>`).join('');

  if (preset.parent_id) {
    parentSel.value = preset.parent_id;
  }
  const syncParentFields = () => {
    const isSub = Boolean(parentSel.value);
    $('modal-new-project-title').textContent = isSub ? '＋ 新建分工子项目' : '＋ 构建一个新主项目';
    $('new-proj-code-field').classList.toggle('hidden', !isSub);
    $('new-proj-root-field').classList.toggle('hidden', isSub);
  };
  parentSel.onchange = syncParentFields;
  syncParentFields();

  if (preset.template) form.elements.template.value = preset.template;
  if (preset.blocker) form.elements.blocker.value = preset.blocker;
  if (preset.todo) form.elements.next_todo.value = preset.todo;
  const pickMsg = $('new-proj-root-msg');
  if (pickMsg) {
    pickMsg.textContent = '';
    pickMsg.className = 'harness-test-msg';
  }
  openModal('modal-new-project', form.elements.name);
}

export function wireProjectsEvents() {
  // Native OS folder picker for mounting local project directory (works in desktop shell & browser)
  const pickDirBtn = $('btn-pick-project-dir');
  if (pickDirBtn) {
    pickDirBtn.addEventListener('click', async () => {
      const form = $('form-new-project');
      const rootInput = $('new-proj-root-input') || form?.elements?.root;
      const msgEl = $('new-proj-root-msg');
      pickDirBtn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在打开系统文件夹选择器…';
        msgEl.className = 'harness-test-msg';
      }
      try {
        let picked = '';
        let cancelled = false;
        if (window.pywebview?.api?.pick_directory) {
          picked = String((await window.pywebview.api.pick_directory()) || '').trim();
          cancelled = !picked;
        } else {
          const res = await apiSend('POST', '/api/fs/pick-directory', {
            initial_dir: (rootInput?.value || '').trim(),
          });
          picked = String(res?.path || '').trim();
          cancelled = Boolean(res?.cancelled) || !picked;
        }
        if (picked && rootInput) {
          rootInput.value = picked;
          const nameInput = form?.elements?.name;
          if (nameInput && !nameInput.value.trim()) {
            const parts = picked.replace(/[\\/]+$/, '').split(/[\\/]/).filter(Boolean);
            if (parts.length) nameInput.value = parts[parts.length - 1];
          }
          if (msgEl) {
            msgEl.textContent = `已选择目录：${picked}`;
            msgEl.className = 'harness-test-msg is-ok';
          }
        } else if (cancelled && msgEl) {
          msgEl.textContent = '';
          msgEl.className = 'harness-test-msg';
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `无法打开文件夹选择器（可直接粘贴路径）：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        pickDirBtn.disabled = false;
      }
    });
  }

  // Create new main project or sub-project
  $('form-new-project').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    const payload = Object.fromEntries(fd.entries());
    const res = await apiSend('POST', '/api/projects', payload);
    ev.target.reset();
    closeModal('modal-new-project', true);
    if (state.view === 'project' && res.project?.id) {
      await openProject(res.project.id);
    } else {
      await loadHome();
    }
  });

  // Workspace navigation & status
  $('btn-back-home').addEventListener('click', backToHome);
  $('btn-toggle-proj-status').addEventListener('click', async () => {
    const cur = state.projectData?.project?.status || 'active';
    const next = cur === 'active' ? 'paused' : 'active';
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, { status: next });
    await loadProjectDetail();
  });

  // Edit progress modal
  $('btn-edit-progress').addEventListener('click', () => {
    const p = state.projectData?.project || {};
    const form = $('form-edit-progress');
    form.elements.status.value = p.status || 'active';
    form.elements.blocker.value = p.blocker || '';
    form.elements.next_todo.value = p.next_todo || '';
    openModal('modal-edit-progress', form.elements.next_todo);
  });
  $('form-edit-progress').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const fd = new FormData(ev.target);
    await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, Object.fromEntries(fd.entries()));
    closeModal('modal-edit-progress', true);
    await loadProjectDetail();
  });
}

export function wireHooksEvents() {
  // One-click install project memory hooks in Settings
  const installHooksBtn = $('btn-install-project-hooks');
  if (installHooksBtn) {
    installHooksBtn.addEventListener('click', async () => {
      const msgEl = $('harness-hooks-msg');
      const pid = state.activeProjectId || state.homeData?.projects?.[0]?.id || 'weavedesk';
      installHooksBtn.disabled = true;
      if (msgEl) {
        msgEl.textContent = '正在为当前项目安装 Antigravity & Codex 记忆钩子…';
        msgEl.className = 'harness-test-msg';
      }
      try {
        const res = await apiSend('POST', `/api/projects/${encodeURIComponent(pid)}/install-hooks`, { dry_run: false });
        if (res.agent_catalog) {
          state.agentCatalog = res.agent_catalog;
          if (state.homeData?.system) {
            state.homeData.system.agent_catalog = res.agent_catalog;
            renderSettingsInfo(state.homeData.system);
          }
        }
        if (msgEl) {
          msgEl.textContent = `已为项目安装并保护记忆钩子（${res.project_root}）`;
          msgEl.className = 'harness-test-msg is-ok';
        }
      } catch (err) {
        if (msgEl) {
          msgEl.textContent = `安装失败：${err.message}`;
          msgEl.className = 'harness-test-msg is-err';
        }
      } finally {
        installHooksBtn.disabled = false;
      }
    });
  }
}

export function wireNewChatEvents() {
  $('btn-new-chat').addEventListener('click', () => {
    $('proj-input-box').value = '';
    if (state.activeProjectId) {
      delete state.composerDrafts[state.activeProjectId];
    }
    $('proj-recall-error').textContent = '';
    clearChatErrorActions();
    state.activeSessionId = newClientSessionId();
    state.focusTurnUid = '';
    state.debugMessages = [];
    state.recallPrefs.viewOverrides = {};
    state.intentPickerOpen = false;
    state.lastRecallQuery = '';
    updateSavingsHint({}, {});
    loadComposerSession();
  });
}

function newClientSessionId() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return `wd-${crypto.randomUUID()}`;
  }
  const ts = Date.now().toString(36);
  const rand = Math.random().toString(36).slice(2, 10) + Math.random().toString(36).slice(2, 10);
  return `wd-${ts}-${rand}`;
}
