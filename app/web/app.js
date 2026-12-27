import { wireHarnessEvents, wireEngineEvents } from './agents.js';
import { wireChatEvents } from './chat.js';
import { wireDecisionsEvents } from './decisions.js';
import { renderHome, startIdeaPlaceholderCarousel, wireIdeasEvents, wireHomeEvents } from './home.js';
import { applyTheme, applyCollapseLayout, wireLayoutEvents, wireQuickInputEvents } from './layout.js';
import { wireRecallEvents } from './memory.js';
import { maybeAutoOpenOnboarding, wireOnboardingEvents } from './onboarding.js';
import { renderProjectDetail, wireProjectsEvents, wireHooksEvents, wireNewChatEvents } from './projects.js';
import { wireReaderEvents } from './readers.js';
import { wireResourcesEvents } from './resources.js';
import { state } from './state.js';
import { wireVoiceInputs } from './voice.js';
import { bindViews, loadHome } from './views.js';

function wireEvents() {
  wireLayoutEvents(wireReaderEvents);
  wireHarnessEvents();
  wireIdeasEvents();
  wireDecisionsEvents();
  wireHomeEvents();
  wireProjectsEvents();
  wireResourcesEvents();
  wireQuickInputEvents();
  wireHooksEvents();
  wireNewChatEvents();
  wireRecallEvents();
  wireEngineEvents();
  wireChatEvents();
}

/* ==================== BOOT ==================== */
async function init() {
  bindViews(renderHome, renderProjectDetail);
  applyTheme(localStorage.getItem('weavedesk_theme') || 'light');
  applyCollapseLayout();
  wireEvents();
  wireOnboardingEvents();
  wireVoiceInputs();
  startIdeaPlaceholderCarousel();
  await loadHome();
  maybeAutoOpenOnboarding(state.homeData);
  document.documentElement.dataset.workspaceReady = 'true';
}

init().catch((err) => {
  console.error(err);
  alert(`加载 WeaveDesk 失败：${err.message}`);
});
