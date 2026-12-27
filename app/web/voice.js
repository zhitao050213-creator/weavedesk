import { $ } from './api.js';
import { state } from './state.js';

/* ==================== VOICE INPUT (WEB SPEECH API + CTRL+M) ==================== */
const voiceState = {
  recognition: null,
  activeInput: null,
  activeBtn: null,
  prefixText: '',
  finalText: '',
  listening: false,
};

function getSpeechRecognitionCtor() {
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
}

function showVoiceFeedback(inputEl, message) {
  if (!message) return;
  if (inputEl && inputEl.id === 'proj-input-box' && $('proj-recall-error')) {
    $('proj-recall-error').textContent = message;
    return;
  }
  if (inputEl && inputEl.id === 'idea-input-box' && $('idea-error')) {
    $('idea-error').textContent = message;
    return;
  }
  const badge = $('home-idea-badge');
  if (badge) {
    if (!badge.dataset.defaultText) badge.dataset.defaultText = badge.textContent;
    badge.textContent = message;
    clearTimeout(badge._voiceTimer);
    badge._voiceTimer = setTimeout(() => {
      badge.textContent = badge.dataset.defaultText || '零门槛 · 说句大白话就能开始';
    }, 5000);
  }
}

function clearVoiceFeedback(inputEl) {
  if (inputEl && inputEl.id === 'proj-input-box' && $('proj-recall-error')) {
    if (/语音|麦克风|Win \+ H|Fn/.test($('proj-recall-error').textContent || '')) {
      $('proj-recall-error').textContent = '';
    }
  } else if (inputEl && inputEl.id === 'idea-input-box' && $('idea-error')) {
    if (/语音|麦克风|Win \+ H|Fn/.test($('idea-error').textContent || '')) {
      $('idea-error').textContent = '';
    }
  }
}

function setVoiceBtnListening(btn, listening) {
  if (!btn) return;
  btn.classList.toggle('is-listening', listening);
  btn.setAttribute('aria-pressed', listening ? 'true' : 'false');
  btn.title = listening ? '正在聆听，再次点击或按 Ctrl + M 停止' : '语音输入（Ctrl + M）';
}

function stopVoiceInput() {
  if (!voiceState.recognition) return;
  try {
    voiceState.recognition.stop();
  } catch (_) {
    // ignore stop race
  }
}

async function toggleVoiceInput(targetId, btnEl) {
  const inputEl = $(targetId);
  if (!inputEl) return;

  // Inside Windows desktop WebView2, invoke native Windows Voice Typing (Win+H)
  // because standalone WebView2 Runtime omits Chromium's proprietary Web Speech API keys.
  if (window.pywebview?.api?.start_native_dictation) {
    clearVoiceFeedback(inputEl);
    inputEl.focus();
    try {
      const nativeRes = await window.pywebview.api.start_native_dictation();
      if (nativeRes && nativeRes.ok) {
        return;
      }
    } catch (_) {
      // Fall through to Web Speech API
    }
  }

  if (voiceState.listening) {
    const sameTarget = voiceState.activeInput === inputEl;
    stopVoiceInput();
    if (sameTarget) return;
  }

  const SpeechCtor = getSpeechRecognitionCtor();
  const isMac = /Mac|iPhone|iPad/i.test(navigator.platform || navigator.userAgent || '');
  const sysHint = isMac ? '按两下 Fn 键' : '按 Win + H';
  if (!SpeechCtor) {
    showVoiceFeedback(inputEl, `当前窗口不支持网页语音 API，可直接${sysHint}使用系统语音输入`);
    return;
  }

  clearVoiceFeedback(inputEl);
  const rec = new SpeechCtor();
  rec.lang = 'zh-CN';
  rec.continuous = true;
  rec.interimResults = true;

  const existing = inputEl.value || '';
  voiceState.recognition = rec;
  voiceState.activeInput = inputEl;
  voiceState.activeBtn = btnEl || document.querySelector(`.voice-btn[data-voice-target="${targetId}"]`);
  voiceState.prefixText = existing && !/\s$/.test(existing) ? `${existing} ` : existing;
  voiceState.finalText = '';
  voiceState.listening = true;
  setVoiceBtnListening(voiceState.activeBtn, true);
  inputEl.focus();

  rec.onresult = (ev) => {
    let interim = '';
    let finals = '';
    for (let i = 0; i < ev.results.length; i += 1) {
      const part = ev.results[i][0]?.transcript || '';
      if (ev.results[i].isFinal) {
        finals += part;
      } else {
        interim += part;
      }
    }
    voiceState.finalText = finals;
    const nextVal = `${voiceState.prefixText}${finals}${interim}`.trimStart();
    inputEl.value = nextVal;
    inputEl.dispatchEvent(new Event('input', { bubbles: true }));
  };

  rec.onerror = (ev) => {
    const code = ev?.error || '';
    if (code === 'aborted' || code === 'no-speech') return;
    let msg = `语音识别失败（${code || '未知错误'}），也可直接${sysHint}使用系统语音输入`;
    if (code === 'not-allowed' || code === 'service-not-allowed') {
      msg = `未获得麦克风权限，请在系统隐私设置中允许访问麦克风，或${sysHint}使用系统语音输入`;
    } else if (code === 'audio-capture') {
      msg = '未检测到可用麦克风，请检查麦克风设备连接';
    } else if (code === 'network') {
      msg = `浏览器语音服务连接失败（需联网/代理），可直接${sysHint}使用系统自带语音输入`;
    }
    showVoiceFeedback(inputEl, msg);
  };

  rec.onend = () => {
    setVoiceBtnListening(voiceState.activeBtn, false);
    if (voiceState.activeInput === inputEl) {
      voiceState.listening = false;
      voiceState.recognition = null;
      voiceState.activeInput = null;
      voiceState.activeBtn = null;
      inputEl.focus();
    }
  };

  try {
    rec.start();
  } catch (err) {
    setVoiceBtnListening(voiceState.activeBtn, false);
    voiceState.listening = false;
    voiceState.recognition = null;
    showVoiceFeedback(inputEl, `无法启动语音识别：${err.message || err}`);
  }
}

function resolveDefaultVoiceTarget() {
  const active = document.activeElement;
  if (active && active.id && document.querySelector(`.voice-btn[data-voice-target="${active.id}"]`)) {
    return active.id;
  }
  if (state.view === 'project' && $('proj-input-box')) return 'proj-input-box';
  if (state.view === 'idea' && $('idea-input-box')) return 'idea-input-box';
  return 'home-idea-input';
}

export function wireVoiceInputs() {
  document.querySelectorAll('.voice-btn[data-voice-target]').forEach((btn) => {
    btn.addEventListener('click', () => {
      toggleVoiceInput(btn.dataset.voiceTarget || '', btn);
    });
  });

  document.addEventListener('keydown', (ev) => {
    if (ev.ctrlKey && !ev.metaKey && !ev.altKey && (ev.key === 'm' || ev.key === 'M')) {
      ev.preventDefault();
      const targetId = resolveDefaultVoiceTarget();
      const btn = document.querySelector(`.voice-btn[data-voice-target="${targetId}"]`);
      toggleVoiceInput(targetId, btn);
    }
  });
}
