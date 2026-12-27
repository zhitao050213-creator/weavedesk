import { $, escapeHtml, apiGet, apiSend } from './api.js';
import { openModal, closeModal, openQuickInputModal } from './layout.js';
import { activeRightSlot, openSidebarReader, closeSidebarReader, openGenericDrawer } from './readers.js';
import { state } from './state.js';
import { loadHome, loadProjectDetail } from './views.js';

export function openGlobalRuleModal(rule = null) {
  const form = $('form-global-rule');
  form.reset();
  if (rule) {
    $('modal-global-rule-title').textContent = `修改全局规定 · ${rule.id}`;
    $('btn-global-rule-submit').textContent = '保存修改';
    form.elements.rule_id.value = rule.id;
    form.elements.title.value = rule.title || '';
    form.elements.content.value = rule.content || '';
    form.elements.enabled.checked = rule.enabled !== false;
  } else {
    $('modal-global-rule-title').textContent = '添加全局规定';
    $('btn-global-rule-submit').textContent = '保存并全局生效';
    form.elements.rule_id.value = '';
    form.elements.enabled.checked = true;
  }
  openModal('modal-global-rule', $('rule-title-input'));
}

export function openGlobalRuleReader(rule) {
  if (!rule) return;
  const enabled = rule.enabled !== false;
  const html = `
    <div class="detail-block"><strong>标题：</strong>${escapeHtml(rule.title)}\n<strong>编号：</strong>${escapeHtml(rule.id)}\n<strong>生效范围：</strong>所有项目 · 所有对话必遵守（永不截断）\n<strong>状态：</strong>${enabled ? '全局生效中' : '已停用'}\n<strong>更新时间：</strong>${escapeHtml(rule.updated_at || rule.created_at || '')}</div>
    <div class="detail-block"><strong>规定正文：</strong>\n${escapeHtml(rule.content)}</div>
    <div class="drawer-actions">
      <button id="reader-rule-edit" class="btn-primary">修改规定</button>
      <button id="reader-rule-toggle" class="btn-secondary">${enabled ? '暂停生效' : '重新启用'}</button>
      <button id="reader-rule-delete" class="btn-danger">删除</button>
    </div>
  `;
  const bodyEl = openSidebarReader(activeRightSlot(), `全局规定 · ${rule.id}`, html);
  bodyEl.querySelector('#reader-rule-edit').addEventListener('click', () => {
    closeSidebarReader(activeRightSlot());
    openGlobalRuleModal(rule);
  });
  bodyEl.querySelector('#reader-rule-toggle').addEventListener('click', async () => {
    const res = await apiSend('PATCH', `/api/global-rules/${encodeURIComponent(rule.id)}`, { enabled: !enabled });
    await refreshCurrentView();
    openGlobalRuleReader(res.rule);
  });
  bodyEl.querySelector('#reader-rule-delete').addEventListener('click', async () => {
    if (!window.confirm(`确认删除全局规定「${rule.title}」？`)) return;
    await apiSend('DELETE', `/api/global-rules/${encodeURIComponent(rule.id)}`, {});
    closeSidebarReader(activeRightSlot());
    await refreshCurrentView();
  });
}

export function openAllGlobalRulesReader(rules) {
  const blocks = (rules || [])
    .map(
      (r) =>
        `<div class="detail-block"><strong>${escapeHtml(r.id)} · ${escapeHtml(r.title)}</strong>\n${escapeHtml(r.content)}</div>`
    )
    .join('');
  openSidebarReader(
    activeRightSlot(),
    `全局规定 (${(rules || []).length})`,
    `<div class="reader-meta-bar"><span>作用域：所有项目、所有子项目、所有对话自动置顶遵守</span></div>${blocks || '<div class="empty-state">暂无全局规定</div>'}`
  );
}

function openDecisionModal(mode = 'create', dec = null, defaultProjectId = '') {
  const form = $('form-decision');
  form.reset();
  form.elements.mode.value = mode;
  form.elements.event_id.value = dec ? dec.event_id : '';

  const projects = state.homeData?.projects || (state.projectData?.project ? [state.projectData.project] : []);
  const projSel = $('dec-project-select');
  const chosenProj = (dec && dec.project_id) || defaultProjectId || state.activeProjectId || projects[0]?.id || 'weavedesk';
  projSel.innerHTML = projects
    .map((p) => `<option value="${escapeHtml(p.id)}" ${p.id === chosenProj ? 'selected' : ''}>${escapeHtml(p.name)}</option>`)
    .join('');

  const topicInput = $('dec-topic-input');
  const summaryInput = $('dec-summary-input');
  const topicNote = $('dec-topic-note');
  const auditHint = $('dec-audit-hint');

  if (mode === 'edit' && dec) {
    const isActive = dec.status === 'active' && dec.kind === 'confirmed';
    $('modal-decision-title').textContent = isActive ? `修改决策 · ${dec.event_id}` : `确认并修订建议 · ${dec.event_id}`;
    $('btn-decision-submit').textContent = isActive ? '保存新版本（自动替代旧版）' : '确认并生效';
    projSel.disabled = true;
    topicInput.value = dec.topic || '';
    topicInput.readOnly = isActive;
    topicNote.textContent = isActive ? '（修订现行决策保留原主题以维持审计链）' : '（拍板时可调整主题）';
    summaryInput.value = dec.summary || '';
    auditHint.textContent = isActive
      ? `将生成新的用户确认记录替代 ${dec.event_id}，旧版自动归入历史可追溯；若旧版绑定了稿件，将自动标为 stale 提醒复核。`
      : `将把你的修订内容正式登记为「现行」用户决策，并写入本地原话证据通过 V0.5 硬核验。`;
  } else {
    $('modal-decision-title').textContent = '添加重要决策';
    $('btn-decision-submit').textContent = '保存并生效';
    projSel.disabled = false;
    topicInput.readOnly = false;
    topicNote.textContent = '';
    auditHint.textContent =
      '提交后将自动写入本地原话证据并通过 V0.5 硬核验，所有 Agent（Antigravity / Codex / DSH）下次对话自动置顶遵守。';
  }

  openModal('modal-decision', mode === 'edit' ? summaryInput : topicInput);
}

export function openDecisionDrawer(dec) {
  if (!dec) return;
  const deps = (dec.dependencies || [])
    .map((d) => `• ${d.target_ref}（${d.status}）`)
    .join('\n');
  const superseded = (dec.superseded_by || []).length
    ? `\n<strong>已被替代：</strong>${escapeHtml(dec.superseded_by.join(', '))}`
    : '';
  const canEdit = dec.status === 'active' || dec.status === 'pending' || dec.status === 'unverified';
  const isActiveConfirmed = dec.status === 'active' && dec.kind === 'confirmed';

  const actionsHtml = canEdit
    ? `<div class="drawer-actions">
        <button id="drawer-dec-edit" class="btn-primary">${dec.status === 'pending' ? '修改并拍板生效' : '修改此决策'}</button>
        ${isActiveConfirmed ? '<button id="drawer-dec-bind" class="btn-secondary">绑定受影响稿件</button>' : ''}
        ${isActiveConfirmed ? '<button id="drawer-dec-retract" class="btn-danger">撤回此决策</button>' : ''}
      </div>`
    : '';

  const html = `
    <div class="detail-block"><strong>主题：</strong>${escapeHtml(dec.topic)}\n<strong>编号：</strong>${escapeHtml(dec.event_id)}\n<strong>状态：</strong>${escapeHtml(dec.status_label)}（${escapeHtml(dec.kind)}）\n<strong>登记方：</strong>${escapeHtml(dec.recorded_by)}\n<strong>时间：</strong>${escapeHtml(dec.occurred_at)}${superseded}</div>
    <div class="detail-block"><strong>核心摘要：</strong>\n${escapeHtml(dec.summary)}</div>
    <div class="detail-block"><strong>本地硬核验原话：</strong>\n「${escapeHtml(dec.quote)}」\n\n证据位置：${escapeHtml(dec.source_file)} #${escapeHtml(dec.message_id)}</div>
    ${deps ? `<div class="detail-block"><strong>绑定稿件依赖：</strong>\n${escapeHtml(deps)}</div>` : ''}
    ${actionsHtml}
  `;
  openGenericDrawer(`重要决策 · ${dec.event_id}`, html);

  const editBtn = $('drawer-dec-edit');
  if (editBtn) {
    editBtn.addEventListener('click', () => {
      closeSidebarReader(activeRightSlot());
      openDecisionModal('edit', dec);
    });
  }
  const bindBtn = $('drawer-dec-bind');
  if (bindBtn) {
    bindBtn.addEventListener('click', async () => {
      let suggestions = [];
      try {
        const listed = await apiGet(`/api/files/list?project_id=${encodeURIComponent(dec.project_id || state.activeProjectId || 'weavedesk')}`);
        suggestions = (listed.files || []).map((f) => f.path);
      } catch {
        // ignore autocomplete lookup errors
      }
      const ref = await openQuickInputModal({
        title: `绑定受影响稿件 · ${dec.event_id}`,
        label: '项目相对路径 *',
        placeholder: '例如 docs/method.md（可从下拉提示选择）',
        hint: '绑定后，若此决策日后被修订或撤回，该稿件将自动亮起 stale 预警提醒复核。',
        suggestions,
      });
      if (!ref || !ref.trim()) return;
      try {
        const res = await apiSend('PATCH', `/api/decisions/${encodeURIComponent(dec.event_id)}`, {
          project_id: dec.project_id,
          action: 'bind_dep',
          dep_refs: ref.trim(),
        });
        await refreshCurrentView();
        openDecisionDrawer(res.decision);
      } catch (err) {
        alert(`绑定失败：${err.message}`);
      }
    });
  }
  const retractBtn = $('drawer-dec-retract');
  if (retractBtn) {
    retractBtn.addEventListener('click', async () => {
      const reason = await openQuickInputModal({
        title: `撤回决定 · ${dec.event_id}`,
        label: `撤回「${dec.topic}」的理由（至少 4 个字）*`,
        defaultValue: `撤回决定 ${dec.event_id}，暂不设替代`,
        minLength: 4,
        submitLabel: '确认撤回',
        hint: '撤回将写入原话证据，并自动把已绑定的旧稿标记为 stale。',
      });
      if (!reason || !reason.trim()) return;
      try {
        await apiSend('PATCH', `/api/decisions/${encodeURIComponent(dec.event_id)}`, {
          project_id: dec.project_id,
          action: 'retract',
          summary: reason.trim(),
        });
        closeSidebarReader(activeRightSlot());
        await refreshCurrentView();
      } catch (err) {
        alert(`撤回失败：${err.message}`);
      }
    });
  }
}

async function refreshCurrentView() {
  if (state.view === 'project' && state.activeProjectId) {
    await loadProjectDetail();
  } else {
    await loadHome();
  }
}

export function wireDecisionsEvents() {
  $('btn-home-add-rule').addEventListener('click', () => openGlobalRuleModal());
  $('btn-proj-add-decision').addEventListener('click', () => openDecisionModal('create', null, state.activeProjectId));
  $('btn-clear-date').addEventListener('click', () => {
    state.homeDateFilter = '';
    loadHome();
  });

  // Add / Edit Global Rule submission
  $('form-global-rule').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const ruleId = form.elements.rule_id.value.trim();
    const payload = {
      title: form.elements.title.value.trim(),
      content: form.elements.content.value.trim(),
      enabled: form.elements.enabled.checked,
    };
    try {
      if (ruleId) {
        await apiSend('PATCH', `/api/global-rules/${encodeURIComponent(ruleId)}`, payload);
      } else {
        await apiSend('POST', '/api/global-rules', payload);
      }
      closeModal('modal-global-rule', true);
      await refreshCurrentView();
    } catch (err) {
      alert(`保存全局规定失败：${err.message}`);
    }
  });

  // Add / Edit Decision form submission
  $('form-decision').addEventListener('submit', async (ev) => {
    ev.preventDefault();
    const form = ev.target;
    const mode = form.elements.mode.value;
    const eventId = form.elements.event_id.value;
    const projectId = $('dec-project-select').value;
    const topic = form.elements.topic.value.trim();
    const summary = form.elements.summary.value.trim();
    const depRefs = form.elements.dep_refs.value.trim();
    try {
      if (mode === 'edit' && eventId) {
        await apiSend('PATCH', `/api/decisions/${encodeURIComponent(eventId)}`, {
          project_id: projectId,
          action: 'edit',
          topic,
          summary,
          dep_refs: depRefs,
        });
      } else {
        await apiSend('POST', '/api/decisions', {
          project_id: projectId,
          topic,
          summary,
          dep_refs: depRefs,
        });
      }
      closeModal('modal-decision', true);
      await refreshCurrentView();
    } catch (err) {
      alert(`保存决策失败：${err.message}`);
    }
  });
}
