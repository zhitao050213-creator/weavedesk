import { $, escapeHtml, fmtNum, fmtTime, apiGet } from './api.js';
import { setCollapsed, isSplitMode, setSplitDrawer, closeSplitDrawers, closeTopModal } from './layout.js';
import { renderMarkdown } from './markdown.js';
import { state } from './state.js';

/* ==================== DOCKED INLINE SIDEBAR READERS (NEVER FLOAT OVER WORKSPACE) ==================== */
const READER_SLOTS = {
  homeRight: {
    mainId: 'home-right-main',
    readerId: 'home-right-reader',
    titleId: 'home-right-reader-title',
    bodyId: 'home-right-reader-body',
    viewId: 'view-home',
    wideCls: 'right-wide',
    collapseKey: 'homeRight',
  },
  projLeft: {
    mainId: 'proj-left-main',
    readerId: 'proj-left-reader',
    titleId: 'proj-left-reader-title',
    bodyId: 'proj-left-reader-body',
    viewId: 'view-project',
    wideCls: 'left-wide',
    collapseKey: 'projLeft',
  },
  projRight: {
    mainId: 'proj-right-main',
    readerId: 'proj-right-reader',
    titleId: 'proj-right-reader-title',
    bodyId: 'proj-right-reader-body',
    viewId: 'view-project',
    wideCls: 'right-wide',
    collapseKey: 'projRight',
  },
};

export function activeRightSlot() {
  return state.view === 'project' ? 'projRight' : 'homeRight';
}

export function openSidebarReader(slotKey, title, html) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  if (isSplitMode()) {
    const viewKey = slotKey === 'homeRight' ? 'home' : 'project';
    const side = slotKey === 'projLeft' ? 'left' : 'right';
    setSplitDrawer(viewKey, side);
  } else if (state.collapsed[cfg.collapseKey]) {
    setCollapsed(cfg.collapseKey, false);
  }
  $(cfg.mainId).classList.add('hidden');
  $(cfg.readerId).classList.remove('hidden');
  $(cfg.titleId).textContent = title;
  $(cfg.bodyId).innerHTML = html;
  return $(cfg.bodyId);
}

export function closeSidebarReader(slotKey) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  $(cfg.readerId).classList.add('hidden');
  $(cfg.readerId).classList.remove('is-fullscreen');
  $(cfg.mainId).classList.remove('hidden');
  state.wideReader[slotKey] = false;
  state.fullscreenReader[slotKey] = false;
  $(cfg.viewId).classList.remove(cfg.wideCls);
  const wBtn = document.querySelector(`[data-widen-reader="${slotKey}"]`);
  if (wBtn) wBtn.textContent = '宽屏';
  const fBtn = document.querySelector(`[data-fullscreen-reader="${slotKey}"]`);
  if (fBtn) fBtn.textContent = '全屏';
}

function toggleReaderWide(slotKey) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  if (state.fullscreenReader[slotKey]) {
    toggleReaderFullscreen(slotKey, false);
  }
  state.wideReader[slotKey] = !state.wideReader[slotKey];
  $(cfg.viewId).classList.toggle(cfg.wideCls, state.wideReader[slotKey]);
}

function toggleReaderFullscreen(slotKey, forceVal = null) {
  const cfg = READER_SLOTS[slotKey];
  if (!cfg) return;
  const next = forceVal === null ? !state.fullscreenReader[slotKey] : Boolean(forceVal);
  state.fullscreenReader[slotKey] = next;
  $(cfg.readerId).classList.toggle('is-fullscreen', next);
  const fBtn = document.querySelector(`[data-fullscreen-reader="${slotKey}"]`);
  if (fBtn) {
    fBtn.textContent = next ? '退出全屏' : '全屏';
    if (!next && document.activeElement === fBtn) {
      fBtn.blur();
    }
  }
}

export async function openProjectFileInSidebar(slotKey, projectId, relPath, meta = {}) {
  const title = meta.title || `${relPath}`;
  openSidebarReader(slotKey, title, '<div class="empty-state">正在读取本地文件内容…</div>');
  try {
    const f = await apiGet(`/api/file?project_id=${encodeURIComponent(projectId)}&path=${encodeURIComponent(relPath)}`);
    const isMarkdown = !f.binary && /\.(md|markdown)$/i.test(f.path || relPath);
    const metaTags = [
      `<span>路径：${escapeHtml(f.path)}</span>`,
      meta.sourceLabel ? `<span>来源：${escapeHtml(meta.sourceLabel)}</span>` : '',
      meta.statusLabel ? `<span>状态：${escapeHtml(meta.statusLabel)}</span>` : '',
      `<span>${f.lines} 行 · ${fmtNum(f.size)} B</span>`,
      f.updated_at ? `<span>更新：${escapeHtml(fmtTime(f.updated_at))}</span>` : '',
      meta.linkedDecision ? `<span>关联决定：${escapeHtml(meta.linkedDecision)}</span>` : '',
    ]
      .filter(Boolean)
      .join('');

    const modeTabs = isMarkdown
      ? `<div class="reader-mode-switch" role="tablist">
           <button type="button" class="reader-mode-btn active" data-reader-mode="preview">预览</button>
           <button type="button" class="reader-mode-btn" data-reader-mode="source">&lt;/&gt; 源码</button>
         </div>`
      : '';
    const jumpAction = meta.linkedTurnUid
      ? `<button type="button" class="chip-btn chip-accent" id="btn-jump-file-turn">查看产出原对话</button>`
      : '';
    const toolbar = modeTabs || jumpAction ? `<div class="reader-toolbar">${modeTabs}${jumpAction}</div>` : '';
    const truncNote = f.truncated
      ? `<div class="stale-alert-row">文件较大，当前已截取前 120 KB 预览。</div>`
      : '';

    const contentBlock = isMarkdown
      ? `<div class="reader-md md-content" id="reader-md-view">${renderMarkdown(f.content)}</div>
         <pre class="reader-code hidden" id="reader-raw-view">${escapeHtml(f.content)}</pre>`
      : `<pre class="reader-code">${escapeHtml(f.content)}</pre>`;

    const bodyEl = openSidebarReader(
      slotKey,
      title,
      `<div class="reader-meta-bar">${metaTags}</div>${toolbar}${truncNote}${contentBlock}`
    );

    if (isMarkdown) {
      const mdView = bodyEl.querySelector('#reader-md-view');
      const rawView = bodyEl.querySelector('#reader-raw-view');
      wireMarkdownFileRefs(mdView, slotKey);
      bodyEl.querySelectorAll('.reader-mode-btn').forEach((btn) => {
        btn.addEventListener('click', () => {
          const isPrev = btn.dataset.readerMode === 'preview';
          bodyEl.querySelectorAll('.reader-mode-btn').forEach((b) => b.classList.toggle('active', b === btn));
          if (mdView) mdView.classList.toggle('hidden', !isPrev);
          if (rawView) rawView.classList.toggle('hidden', isPrev);
        });
      });
    }
    const jumpBtn = bodyEl.querySelector('#btn-jump-file-turn');
    if (jumpBtn && meta.linkedTurnUid) {
      jumpBtn.addEventListener('click', () => openTurnDrawer(projectId, meta.linkedTurnUid));
    }
  } catch (err) {
    openSidebarReader(
      slotKey,
      title,
      `<div class="detail-block">无法读取文件「${escapeHtml(relPath)}」：${escapeHtml(err.message)}</div>`
    );
  }
}

export function openGenericDrawer(title, html) {
  openSidebarReader(activeRightSlot(), title, html);
}

export async function openTurnDrawer(projectId, turnUid) {
  openGenericDrawer('加载脱敏原文中…', '<div class="empty-state">正在从本地 SQLite 回读完整原文与前后时间线…</div>');
  try {
    const data = await apiGet(`/api/turn?project_id=${encodeURIComponent(projectId)}&turn_uid=${encodeURIComponent(turnUid)}`);
    const e = data.entry || {};
    if (e.error) {
      openGenericDrawer('回读失败', `<div class="empty-state">${escapeHtml(e.error)}</div>`);
      return;
    }
    const filesHtml = (e.files || []).length
      ? `<div class="detail-block"><strong>本轮核实改动文件：</strong>\n${escapeHtml(e.files.join('\n'))}</div>`
      : '';
    const tlHtml = (data.timeline || []).length
      ? `<div class="detail-block"><strong>前后时间线（±2 轮）：</strong>\n${(data.timeline || [])
          .map((t) => `${t.is_anchor ? '> ' : '  '}[${t.created_at}] ${t.prompt_preview}`)
          .join('\n')}</div>`
      : '';
    const html = `
      <div class="detail-block"><strong>来源：</strong>${escapeHtml(e.source)} · ${escapeHtml(e.window_tag)}\n<strong>时间：</strong>${escapeHtml(e.created_at)}\n<strong>原件定位：</strong>raw/${escapeHtml(e.filename)} #${escapeHtml(e.answer_key)}</div>
      <div class="detail-block"><strong>用户提问（已脱敏）：</strong>\n${escapeHtml(e.prompt)}</div>
      <div class="detail-block"><strong>AI 回复（完整脱敏原文）：</strong>\n${escapeHtml(e.answer)}</div>
      ${filesHtml}
      ${tlHtml}
    `;
    openGenericDrawer(`完整原文回读 · ${e.source}`, html);
  } catch (err) {
    openGenericDrawer('读取失败', `<div class="empty-state">${escapeHtml(err.message)}</div>`);
  }
}

export function wireMarkdownFileRefs(container, slotKey = 'projRight') {
  if (!container) return;
  container.querySelectorAll('.md-file-ref[data-md-file]').forEach((el) => {
    const rel = (el.dataset.mdFile || '').trim();
    if (!rel || rel.startsWith('http')) return;
    el.classList.add('is-clickable');
    el.addEventListener('click', (ev) => {
      ev.stopPropagation();
      const pid = state.activeProjectId || state.homeData?.projects?.[0]?.id || 'weavedesk';
      openProjectFileInSidebar(slotKey, pid, rel, {
        title: `${rel}`,
        sourceLabel: '对话引用文件',
      });
    });
  });
}

export function wireReaderEvents() {
  // Docked sidebar reader controls (Back, Wide & Fullscreen toggle + Esc exit / Modal Esc + Focus Return)
  document.querySelectorAll('[data-close-reader]').forEach((btn) => {
    btn.addEventListener('click', () => closeSidebarReader(btn.dataset.closeReader));
  });
  document.querySelectorAll('[data-widen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleReaderWide(btn.dataset.widenReader);
      const isWide = state.wideReader[btn.dataset.widenReader];
      btn.textContent = isWide ? '还原' : '宽屏';
    });
  });
  document.querySelectorAll('[data-fullscreen-reader]').forEach((btn) => {
    btn.addEventListener('click', () => toggleReaderFullscreen(btn.dataset.fullscreenReader));
  });
  document.addEventListener('keydown', (ev) => {
    if (ev.key !== 'Escape') return;
    // 1. Exit fullscreen reader first
    const fsKeys = Object.keys(state.fullscreenReader).filter((k) => state.fullscreenReader[k]);
    if (fsKeys.length) {
      fsKeys.forEach((k) => toggleReaderFullscreen(k, false));
      return;
    }
    // 2. Close topmost open modal/drawer and restore keyboard focus to trigger
    if (closeTopModal()) {
      return;
    }
    // 3. Close split-screen overlay sidebar drawer if open
    if (isSplitMode() && (state.splitDrawer.home || state.splitDrawer.project)) {
      closeSplitDrawers();
    }
  });
}
