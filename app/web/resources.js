import { $, escapeHtml, fmtNum, fmtTime, apiGet, apiSend } from './api.js';
import { openModal } from './layout.js';
import { openProjectFileInSidebar } from './readers.js';
import { state } from './state.js';
import { loadProjectDetail } from './views.js';

async function mountProjectResourcePath(relPath) {
  const clean = (relPath || '').replace(/\\/g, '/').trim();
  if (!clean || !state.activeProjectId) return;
  const existing = (state.projectData?.project?.resources || []).map((r) => ({
    path: r.path,
    label: r.label,
    checked: r.checked,
  }));
  const found = existing.find((r) => r.path === clean);
  if (found) {
    found.checked = true;
  } else {
    existing.push({ path: clean, label: clean.split('/').pop(), checked: true });
  }
  await apiSend('PATCH', `/api/projects/${encodeURIComponent(state.activeProjectId)}`, { resources: existing });
  await loadProjectDetail();
}

async function loadResourcePickerList(q = '') {
  const listEl = $('res-picker-list');
  if (!listEl || !state.activeProjectId) return;
  listEl.innerHTML = '<div class="empty-state">正在扫描项目文件…</div>';
  try {
    const params = new URLSearchParams({ project_id: state.activeProjectId });
    if (q.trim()) params.set('q', q.trim());
    const data = await apiGet(`/api/files/list?${params.toString()}`);
    const files = data.files || [];
    if (!files.length) {
      listEl.innerHTML = '<div class="empty-state">未找到匹配的项目文件，可在上方直接拖入或上传本地文件。</div>';
      return;
    }
    listEl.innerHTML = files
      .map(
        (f) => `
        <button type="button" class="res-picker-row ${f.mounted ? 'is-mounted' : ''}" data-pick-path="${escapeHtml(f.path)}">
          <span>${f.mounted ? '已挂载 · ' : ''}${escapeHtml(f.path)}</span>
          <span class="res-picker-meta">${f.mounted ? '已挂载' : `${fmtNum(f.size)} B · 点击挂载`}</span>
        </button>`
      )
      .join('');
    listEl.querySelectorAll('[data-pick-path]').forEach((btn) => {
      btn.addEventListener('click', async () => {
        const p = btn.dataset.pickPath;
        const msg = $('res-modal-msg');
        try {
          await mountProjectResourcePath(p);
          if (msg) {
            msg.textContent = `已挂载并勾选：${p}`;
            msg.className = 'harness-test-msg is-ok';
          }
          await loadResourcePickerList($('res-picker-search')?.value || '');
        } catch (err) {
          if (msg) {
            msg.textContent = `挂载失败：${err.message}`;
            msg.className = 'harness-test-msg is-err';
          }
        }
      });
    });
  } catch (err) {
    listEl.innerHTML = `<div class="empty-state">扫描失败：${escapeHtml(err.message)}</div>`;
  }
}

async function handleResourceFileUpload(file) {
  const msg = $('res-modal-msg');
  if (!file || !state.activeProjectId) return;
  if (file.size > 512 * 1024) {
    if (msg) {
      msg.textContent = '单份上传资料不能超过 512 KB';
      msg.className = 'harness-test-msg is-err';
    }
    return;
  }
  if (msg) {
    msg.textContent = `正在导入 ${file.name}…`;
    msg.className = 'harness-test-msg';
  }
  try {
    const content = await file.text();
    const res = await apiSend('POST', '/api/files/import', {
      project_id: state.activeProjectId,
      filename: file.name,
      content,
    });
    if (msg) {
      msg.textContent = `已导入并挂载：${res.path}`;
      msg.className = 'harness-test-msg is-ok';
    }
    await loadProjectDetail();
    await loadResourcePickerList($('res-picker-search')?.value || '');
  } catch (err) {
    if (msg) {
      msg.textContent = `导入失败：${err.message}`;
      msg.className = 'harness-test-msg is-err';
    }
  }
}

function openAddResourceModal() {
  if ($('res-picker-search')) $('res-picker-search').value = '';
  if ($('res-manual-path')) $('res-manual-path').value = '';
  if ($('res-modal-msg')) {
    $('res-modal-msg').textContent = '';
    $('res-modal-msg').className = 'harness-test-msg';
  }
  openModal('modal-add-resource', $('res-picker-search'));
  loadResourcePickerList('');
}

export function renderDeliverables(files) {
  $('proj-deliverables-count').textContent = String(files.length);
  const el = $('proj-deliverables-list');
  if (!files.length) {
    el.innerHTML = `<div class="empty-state">尚无已交付文件记录</div>`;
    return;
  }
  el.innerHTML = files
    .map((f, idx) => {
      const badgeCls =
        f.status === 'conflict' ? 'dec-conflict' : f.status === 'stale' ? 'dec-pending' : 'dec-active';
      return `
        <div class="deliverable-item" data-idx="${idx}">
          <div class="deliverable-top">
            <span class="deliverable-path" title="${escapeHtml(f.path)}">${escapeHtml(f.path)}</span>
            <span class="dec-badge ${badgeCls}">${escapeHtml(f.status_label)}</span>
          </div>
          <div class="deliverable-meta">
            <span>${escapeHtml(f.source_label)}${f.linked_decision ? ' · ' + escapeHtml(f.linked_decision) : ''}</span>
            <span>${escapeHtml(fmtTime(f.updated_at))}</span>
          </div>
        </div>`;
    })
    .join('');

  el.querySelectorAll('.deliverable-item').forEach((item) => {
    item.addEventListener('click', () => {
      const f = files[Number(item.dataset.idx)];
      openProjectFileInSidebar('projRight', state.activeProjectId, f.path, {
        title: `${f.path}`,
        sourceLabel: f.source_label,
        statusLabel: f.status_label,
        status: f.status,
        linkedDecision: f.linked_decision,
        linkedTurnUid: f.linked_turn_uid,
        updatedAt: f.updated_at,
      });
    });
  });
}

export function wireResourcesEvents() {
  // Add / Upload resource (visual modal with file picker & drag-drop)
  $('btn-add-resource').addEventListener('click', () => openAddResourceModal());

  let resSearchTimer = null;
  const resSearchInput = $('res-picker-search');
  if (resSearchInput) {
    resSearchInput.addEventListener('input', () => {
      clearTimeout(resSearchTimer);
      resSearchTimer = setTimeout(() => loadResourcePickerList(resSearchInput.value), 160);
    });
  }
  const resPickBtn = $('btn-res-pick-local');
  const resFileInput = $('res-file-input');
  const resDropZone = $('res-drop-zone');
  if (resPickBtn && resFileInput) {
    resPickBtn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      resFileInput.click();
    });
    resFileInput.addEventListener('change', () => {
      const f = resFileInput.files?.[0];
      if (f) handleResourceFileUpload(f);
      resFileInput.value = '';
    });
  }
  if (resDropZone && resFileInput) {
    resDropZone.addEventListener('click', () => resFileInput.click());
    resDropZone.addEventListener('dragover', (ev) => {
      ev.preventDefault();
      resDropZone.classList.add('is-dragover');
    });
    resDropZone.addEventListener('dragleave', () => resDropZone.classList.remove('is-dragover'));
    resDropZone.addEventListener('drop', (ev) => {
      ev.preventDefault();
      resDropZone.classList.remove('is-dragover');
      const f = ev.dataTransfer?.files?.[0];
      if (f) handleResourceFileUpload(f);
    });
  }
  const resManualForm = $('form-res-manual');
  if (resManualForm) {
    resManualForm.addEventListener('submit', async (ev) => {
      ev.preventDefault();
      const inp = $('res-manual-path');
      const msg = $('res-modal-msg');
      const val = (inp?.value || '').trim();
      if (!val) return;
      try {
        await mountProjectResourcePath(val);
        inp.value = '';
        if (msg) {
          msg.textContent = `已挂载：${val}`;
          msg.className = 'harness-test-msg is-ok';
        }
        await loadResourcePickerList($('res-picker-search')?.value || '');
      } catch (err) {
        if (msg) {
          msg.textContent = `挂载失败：${err.message}`;
          msg.className = 'harness-test-msg is-err';
        }
      }
    });
  }
}
