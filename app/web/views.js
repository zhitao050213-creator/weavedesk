import { apiGet } from './api.js';
import { state } from './state.js';

// Loaders are shared by actions across screens. Only the entry point binds renderers.
let renderHome;
let renderProjectDetail;

export function bindViews(home, project) {
  renderHome = home;
  renderProjectDetail = project;
}

export async function loadHome() {
  const params = new URLSearchParams();
  if (state.homeQuery) params.set('q', state.homeQuery);
  if (state.homeDateFilter) params.set('date', state.homeDateFilter);
  const data = await apiGet(`/api/home?${params.toString()}`);
  state.homeData = data;
  renderHome(data);
}

export async function loadProjectDetail(query = '') {
  const messages = state.debugMessages;
  const params = new URLSearchParams({ history: 'project' });
  if (state.activeSessionId) params.set('session_id', state.activeSessionId);
  if (state.focusTurnUid) params.set('turn_uid', state.focusTurnUid);
  if (query) params.set('query', query);
  const data = await apiGet(`/api/projects/${encodeURIComponent(state.activeProjectId)}?${params.toString()}`);
  if (state.view !== 'project' || messages !== state.debugMessages) return;
  state.projectData = data;
  state.activeSessionId = data.active_session_id || '';
  state.focusTurnUid = data.focus_turn_uid || '';
  renderProjectDetail(data);
}
