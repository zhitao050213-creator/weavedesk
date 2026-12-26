"""WeaveDesk local workspace registry, explainable memory recall, and observability bridge.

Pure Python standard library; reuses memory/src/ directly without modifying its return contracts.
"""
from __future__ import annotations

import collections
import datetime as dt
import hashlib
import io
import json
import os
import re
import sqlite3
import sys
import threading
import time
import urllib.request
import uuid
from contextlib import closing, redirect_stdout
from pathlib import Path

BUNDLE_ROOT = (
    Path(sys._MEIPASS)
    if (getattr(sys, 'frozen', False) and hasattr(sys, '_MEIPASS'))
    else Path(__file__).resolve().parent.parent
)
REPO_ROOT = (
    Path(sys.executable).resolve().parent
    if getattr(sys, 'frozen', False)
    else Path(__file__).resolve().parent.parent
)
MEMORY_SRC = BUNDLE_ROOT / 'memory' / 'src'
if str(BUNDLE_ROOT) not in sys.path:
    sys.path.insert(0, str(BUNDLE_ROOT))
if str(MEMORY_SRC) not in sys.path:
    sys.path.insert(0, str(MEMORY_SRC))

import associations  # noqa: E402
import config as cfg  # noqa: E402
import decisions  # noqa: E402
import links  # noqa: E402
import paths  # noqa: E402
import readback  # noqa: E402
import scheduler  # noqa: E402
import store  # noqa: E402
from harness import HarnessError, HarnessManager, OPENAI_PRESETS, RunRequest, estimate_tokens  # noqa: E402

STATUS_LABELS = {
    'active': '进行中',
    'paused': '已暂停',
    'attention': '待裁定',
}
DECISION_STATUS_LABELS = {
    'active': '现行',
    'pending': '待确认',
    'superseded': '已替代',
    'retracted': '已撤回',
    'conflict': '冲突待裁定',
    'unverified': '待核实',
}
DELIVERABLE_STATUS_LABELS = {
    'current': '最新',
    'stale': '前提已变更',
    'conflict': '冲突待裁定',
}


def _safe_iso_date(ts_str: str) -> str:
    if not ts_str:
        return ''
    return str(ts_str)[:10]


IDEA_PREFIX_RE = re.compile(
    r'^(?:我(?:想|要|打算|准备|计划|希望|有个新想法|有一个想法|想做|想写|想开发|想建|想搞|想研究|想学|想整理)?|'
    r'帮我(?:做|写|开发|建|设计|规划|研究|整理|搞)?|'
    r'请(?:帮我)?(?:做|写|开发|建|设计|规划|研究|整理)?|'
    r'关于|针对|做一个|写一个|开发一个|构建一个|建一个|一个|一款|一套)+'
)

IDEA_TEMPLATE_RULES = [
    ('毕业论文', ('论文', '开题', '毕设', '文献综述', '实验章节', '答辩', '期刊', '投稿', '科研')),
    ('软件开发', ('软件', 'app', '网站', '网页', '插件', '程序', '工具', '系统', '代码', '开发', '客户端', 'api', '脚本')),
    ('数据分析', ('数据', '分析', '统计', '图表', '实验参数', '模型评估', '回归', '指标', '复盘')),
    ('产品设计', ('产品', 'prd', '原型', '交互', '界面', 'ui', 'ux', '用户体验', '需求文档')),
    ('深度调研', ('调研', '竞品', '对比', '行业', '报告', '评测', '分析一下', '市场')),
    ('长文创作', ('书', '小说', '长文', '公众号', '专栏', '文章', '故事', '剧本', '大纲')),
    ('学习备考', ('学习', '备考', '考试', '考研', '复习', '背单词', '课程', '刷题', '笔记')),
    ('会议跟进', ('会议', '纪要', '跟进', '排期', '周报', 'okr', '任务分配', '协作')),
]


def distill_idea_summary(idea_text: str) -> dict:
    """Distill a user's free-form idea into a concise project title, template, and kickoff plan."""
    raw = re.sub(r'\s+', ' ', (idea_text or '').strip())
    if not raw:
        raise ValueError('请先输入你的新想法')

    # Pick first clause and strip conversational lead-ins
    first_clause = re.split(r'[。！？!?；;\n]', raw)[0].strip()
    cleaned = IDEA_PREFIX_RE.sub('', first_clause).strip(' ：:，,、的了呢吧啊呀')
    if len(cleaned) < 2:
        cleaned = first_clause.strip(' ：:，,、') or raw

    # Trim trailing filler phrases and keep title crisp (4~14 chars)
    cleaned = re.sub(r'(?:的想法|的方案|的项目|的计划|怎么样|可以吗|行不行|怎么实现|怎么做)$', '', cleaned).strip()
    if len(cleaned) > 14:
        sub = re.split(r'[，,、和与并用来让可以]', cleaned)[0].strip()
        title = sub[:14] if len(sub) >= 4 else cleaned[:14]
    else:
        title = cleaned or '新想法项目'
    title = title.strip(' ：:，,、的') or '新想法项目'

    low = raw.lower()
    template = '通用研究'
    for tpl_name, keywords in IDEA_TEMPLATE_RULES:
        if any(k in low for k in keywords):
            template = tpl_name
            break

    plan_by_tpl = {
        '软件开发': ('明确核心场景与 MVP 最小闭环边界', '拆解首版界面与底层接口，拉出独立开发分支'),
        '毕业论文': ('锁定研究问题、核心资料与实验方案口径', '整理文献大纲并登记首条实验方案决定'),
        '数据分析': ('统一数据源清洗口径与核心评价指标', '跑通首轮基线统计并沉淀参数对照记录'),
        '产品设计': ('确认核心目标用户与第一版交互草图', '梳理核心用户路径并拍板产品定位'),
        '深度调研': ('确定调研维度与对比样本清单', '收集一手资料并汇总结构化对比结论'),
        '长文创作': ('锁定全篇核心论点、结构大纲与风格口径', '先完成第一章试写并把核心设定记入决策账本'),
        '学习备考': ('盘点知识盲区清单与阶段复习节奏', '按专题拆解子项目并建立高频复盘记忆'),
        '会议跟进': ('对齐参与方目标、决议清单与时间节点', '把已拍板事项写入重要决策并跟踪阻塞项'),
        '通用研究': ('拆解该想法的关键前提与第一阶段目标', '补充参考资料并明确下一步可执行动作'),
    }
    blocker, next_todo = plan_by_tpl.get(template, plan_by_tpl['通用研究'])

    return {
        'title': title,
        'template': template,
        'blocker': blocker,
        'next_todo': next_todo,
    }


def _slugify(name: str) -> str:
    slug = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff]+', '-', (name or '').strip()).strip('-').lower()
    return slug or 'project'


def _default_resources_for(root: Path) -> list[dict]:
    candidates = [
        ('README.md', '项目总览 README'),
        ('AGENTS.md', '协作与记忆规则 AGENTS'),
        ('memory/README.md', '记忆引擎说明 V0.5'),
        ('harness/README.md', '多 Agent 调度层说明'),
        ('app/README.md', '图形界面层说明'),
    ]
    found = []
    for rel, label in candidates:
        p = root / rel
        if p.is_file():
            found.append({'path': rel, 'label': label, 'checked': True})
    if not found and root.is_dir():
        for child in sorted(root.iterdir()):
            if child.is_file() and not child.name.startswith('.') and child.suffix.lower() in {'.md', '.txt', '.json', '.py'}:
                found.append({'path': child.name, 'label': child.name, 'checked': True})
                if len(found) >= 4:
                    break
    return found


def _raw_dir_for_project(project: dict) -> Path:
    data_dir = Path(project['data_dir'])
    return data_dir / 'raw'


def _safe_read_json(path: Path, default):
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        return default


def _write_json_atomic(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
    os.replace(tmp, path)


def _list_ollama_models(url: str = cfg.OLLAMA_URL) -> tuple[bool, list[str]]:
    tags_url = url.replace('/api/generate', '/api/tags')
    try:
        req = urllib.request.Request(tags_url, method='GET')
        with urllib.request.urlopen(req, timeout=0.6) as resp:
            if resp.status != 200:
                return False, []
            data = json.loads(resp.read().decode('utf-8'))
            names = [str(m.get('name') or '').strip() for m in (data.get('models') or []) if m.get('name')]
            chat_models = [n for n in names if not n.lower().startswith(('bge-', 'nomic-embed', 'mxbai-embed'))]
            return True, chat_models or names
    except Exception:
        return False, []


def _detect_codex_model() -> tuple[str, str]:
    """Read only non-secret model / reasoning_effort defaults from ~/.codex/config.toml."""
    cfg_file = Path.home() / '.codex' / 'config.toml'
    model = ''
    effort = ''
    if not cfg_file.is_file():
        return model, effort
    try:
        for raw_line in cfg_file.read_text(encoding='utf-8', errors='ignore').splitlines():
            line = raw_line.strip()
            if not line or line.startswith('#'):
                continue
            m = re.match(r'^model\s*=\s*["\']([^"\']+)["\']', line)
            if m and not model:
                model = m.group(1).strip()
            e = re.match(r'^model_reasoning_effort\s*=\s*["\']([^"\']+)["\']', line)
            if e and not effort:
                effort = e.group(1).strip().lower()
    except OSError:
        pass
    return model, effort


def _dedupe_keep_order(items: list[str]) -> list[str]:
    seen = set()
    out = []
    for x in items:
        s = str(x or '').strip()
        if s and s not in seen:
            seen.add(s)
            out.append(s)
    return out


DEFAULT_AGENT_MODELS = {
    # Values are the CLI-accepted ids / families verified against the installed CLIs.
    # Antigravity: model families & fixed-budget ids; --effort resolves to "<family>-<effort>" variants.
    'Antigravity': [
        'gemini-4-neon',
        'gemini-4-carbon',
        'gemini-helium',
        'gemini-4-hydrogen',
        'gemini-pro-orchestrator-neon',
        'gemini-pro-orchestrator',
        'claude-opus-5-5',
        'claude-sonnet-5-5',
    ],
    # Codex: visible (visibility=list) slugs from `codex debug models`.
    'Codex': ['gpt-6.2-sol', 'gpt-6.3-astra', 'gpt-6.2-astra', 'gpt-6.1-sol', 'gpt-6.1-terra', 'gpt-6-sol', 'gpt-6-astra', 'gpt-6-luna', 'gpt-5.6-luna'],
    # DSH: headless default is deepseek-flash; also includes verified legacy ids.
    'DSH': ['deepseek-flash', 'deepseek-v4-pro', 'deepseek-chat', 'deepseek-reasoner'],
    'Claude-Code': ['sonnet', 'opus', 'haiku', 'claude-sonnet-4-5', 'claude-opus-4-1'],
    'Gemini-CLI': ['gemini-2.5-pro', 'gemini-2.5-flash'],
    'OpenCode': ['default', 'deepseek/deepseek-chat', 'openai/gpt-4o', 'anthropic/claude-sonnet-4'],
    'Aider': ['default', 'deepseek/deepseek-chat', 'openai/gpt-4o', 'anthropic/claude-sonnet-4'],
    'Custom-CLI': ['default'],
    'Ollama': [cfg.OLLAMA_MODEL],
    'OpenAI-API': ['deepseek-chat', 'deepseek-reasoner', 'gpt-4o-mini', 'gemini-2.5-flash'],
}

# Single source of truth for onboarding wizard install/login automation across all mainstream Harnesses.
CLI_ONBOARDING_SPECS: dict[str, dict] = {
    'antigravity': {
        'agent_id': 'Antigravity',
        'label': 'Antigravity',
        'tagline': 'Google Antigravity · 支持 ACP 双向对话与智能审核',
        'candidates': ('agy', 'agy.exe', 'agy.cmd', 'antigravity', 'antigravity.exe', 'antigravity.cmd'),
        'install_method': 'script',
        'login_args': [],
        'install_hint': '支持一键自动下载官方脚本安装，装完弹终端登录一次即可。',
        'login_hint': '弹出终端运行 agy，按屏幕提示完成一次 Google 账号登录。',
    },
    'dsh': {
        'agent_id': 'DSH',
        'label': 'DeepSeek Harness (DSH)',
        'tagline': 'DeepSeek 官方本地 Agent Harness · 自动走 headless 通道',
        'candidates': ('dsh', 'dsh.exe', 'dsh.cmd'),
        'install_method': 'manual',
        'login_args': [],
        'install_hint': '如果你已安装 DeepSeek Harness 桌面端或 CLI，织台会自动识别 dsh；也可手动指定 dsh.exe 路径。',
        'login_hint': '弹出终端运行 dsh，按提示登录 DeepSeek 账号或配置 DEEPSEEK_API_KEY。',
    },
    'codex': {
        'agent_id': 'Codex',
        'label': 'Codex',
        'tagline': 'OpenAI 官方 Codex CLI · 支持会话续聊与推理档位',
        'candidates': ('codex', 'codex.exe', 'codex.cmd'),
        'install_method': 'npm',
        'npm_package': '@openai/codex',
        'login_args': ['login'],
        'install_hint': '通过 npm 一键安装 @openai/codex，随后登录 ChatGPT / OpenAI 账号。',
        'login_hint': '弹出终端运行 codex login，浏览器确认一次授权即可直连。',
    },
    'claude': {
        'agent_id': 'Claude-Code',
        'label': 'Claude Code',
        'tagline': 'Anthropic 官方 Claude Code CLI · 支持多轮 --resume 续聊',
        'candidates': ('claude', 'claude.exe', 'claude.cmd'),
        'install_method': 'npm',
        'npm_package': '@anthropic-ai/claude-code',
        'login_args': [],
        'install_hint': '通过 npm 一键安装 @anthropic-ai/claude-code，随后在终端登录 Claude 账号或设置 ANTHROPIC_API_KEY。',
        'login_hint': '弹出终端运行 claude 完成首次账号授权后即可在织台直连。',
    },
    'gemini': {
        'agent_id': 'Gemini-CLI',
        'label': 'Gemini CLI',
        'tagline': 'Google 开源 Gemini CLI · 支持 Google 账号或 Gemini API Key',
        'candidates': ('gemini', 'gemini.exe', 'gemini.cmd'),
        'install_method': 'npm',
        'npm_package': '@google/gemini-cli',
        'login_args': [],
        'install_hint': '通过 npm 一键安装 @google/gemini-cli，随后在终端登录 Google 账号。',
        'login_hint': '弹出终端运行 gemini 完成一次授权后即可在织台直连。',
    },
    'opencode': {
        'agent_id': 'OpenCode',
        'label': 'OpenCode',
        'tagline': '热门开源多模型终端 Agent · 兼容多家模型提供商',
        'candidates': ('opencode', 'opencode.exe', 'opencode.cmd'),
        'install_method': 'npm',
        'npm_package': 'opencode-ai',
        'login_args': [],
        'install_hint': '通过 npm 一键安装 opencode-ai，安装后可直接在终端配置提供商。',
        'login_hint': '弹出终端运行 opencode 完成模型/凭据初始化。',
    },
    'aider': {
        'agent_id': 'Aider',
        'label': 'Aider',
        'tagline': '经典开源 AI 结对编程 CLI · 支持 DeepSeek/OpenAI/Claude Key',
        'candidates': ('aider', 'aider.exe'),
        'install_method': 'pip',
        'pip_package': 'aider-chat',
        'login_args': ['--help'],
        'install_hint': '通过当前 Python 环境一键 pip install aider-chat 安装，配合环境变量 API Key 使用。',
        'login_hint': 'Aider 通过环境变量（如 DEEPSEEK_API_KEY / OPENAI_API_KEY）认证，无需单独网页登录。',
    },
    'custom': {
        'agent_id': 'Custom-CLI',
        'label': '其他任意 CLI Harness',
        'tagline': 'Qwen Code / Goose / Cline CLI 或任意支持命令行的本地 Agent',
        'candidates': (),
        'install_method': 'manual',
        'login_args': [],
        'install_hint': '填入任意本地 Agent 命令路径与参数模板（支持 {prompt} / {model} / {workspace}），即可接入织台记忆。',
        'login_hint': '请按该工具自身文档在终端完成一次登录后，回到织台点击测通。',
    },
}
DEFAULT_ANTIGRAVITY_MODEL_EFFORTS = {
    'gemini-4-neon': ['low', 'medium', 'high', 'xhigh'],
    'gemini-4-carbon': ['low', 'medium', 'high'],
    'gemini-helium': ['low', 'medium', 'high', 'xhigh'],
    'gemini-4-hydrogen': ['low', 'medium', 'high', 'xhigh'],
    'gemini-pro-orchestrator-neon': [],
    'gemini-pro-orchestrator': [],
    'claude-opus-5-5': ['low', 'medium', 'high'],
    'claude-sonnet-5-5': ['low', 'medium', 'high'],
}
DEFAULT_ANTIGRAVITY_MODEL_LABELS = {
    'gemini-4-neon': 'Gemini Neon',
    'gemini-4-carbon': 'Gemini Carbon',
    'gemini-helium': 'Gemini Helium',
    'gemini-4-hydrogen': 'Gemini Hydrogen',
    'gemini-pro-orchestrator-neon': 'Orchestrator (Neon)',
    'gemini-pro-orchestrator': 'Orchestrator (Carbon)',
    'claude-opus-5-5': 'Claude Opus 5.5',
    'claude-sonnet-5-5': 'Claude Sonnet 5.5',
}
VALID_EFFORTS = ('off', 'low', 'medium', 'high', 'xhigh', 'max')
EFFORT_LABELS = {'off': '关', 'low': '低', 'medium': '中', 'high': '高', 'xhigh': '超高', 'max': '最大'}


DEFAULT_GLOBAL_RULES = [
    {
        'id': 'GR-01',
        'title': '隐私与安全底线',
        'content': '所有项目均禁止将本地记忆库、私人日志、个人路径或真实密钥提交到公开仓库。',
        'enabled': True,
        'created_at': '2026-12-25T20:00:00',
        'updated_at': '2026-12-25T20:00:00',
    },
    {
        'id': 'GR-02',
        'title': '事实核验优先于猜测',
        'content': '所有对话中涉及精确参数、表格、代码实现或历史结论时，须先核对原件或代码，禁止编造与模糊猜测。',
        'enabled': True,
        'created_at': '2026-12-25T20:00:00',
        'updated_at': '2026-12-25T20:00:00',
    },
]


class AppWorkspace:
    """Manages WeaveDesk projects, live memory reads, explainable recall, and local state."""

    def __init__(self, repo_root: Path = REPO_ROOT, data_dir: Path | None = None, state_file: Path | None = None):
        self.repo_root = Path(repo_root).resolve()
        self.data_dir = Path(data_dir).resolve() if data_dir else (self.repo_root / '.local-memory').resolve()
        self.state_file = Path(state_file).resolve() if state_file else (self.data_dir / 'app_state.json')
        self.harness = HarnessManager(self.data_dir)
        self._catalog_lock = threading.Lock()
        self._catalog_cache: tuple[str, float, list[dict]] | None = None
        self._catalog_refreshing = False
        self._project_tokens_cache: dict[str, tuple[int, int, int]] = {}
        self._ensure_state()

    def _discover_window_subprojects(self, main_proj: dict) -> list[dict]:
        """Auto-discover existing numbered window_tags (01..09) from local SQLite as sub-projects."""
        raw_dir, conn = self._open_memory(main_proj)
        if conn is None:
            return []
        tags = []
        try:
            rows = conn.execute(
                """
                SELECT window_tag, COUNT(*) AS cnt
                FROM turns
                WHERE category = 'normal' AND session_id != 'ui-user-decisions'
                GROUP BY window_tag
                ORDER BY window_tag ASC
                """
            ).fetchall()
            for r in rows:
                wt = (r['window_tag'] or '').strip()
                m = re.match(r'^(\d{2})(.+)$', wt)
                if m and m.group(1) != '00':
                    tags.append((m.group(1), m.group(2).strip(), wt))
        except sqlite3.OperationalError:
            pass
        finally:
            conn.close()

        defaults_meta = {
            '01': ('产品与竞品', '梳理竞品形态与差异化', '沉淀 V0.1 交互验收清单'),
            '02': ('系统架构', '跨模块接口边界与状态迁移', '对齐 app/ 与 harness/ 协议'),
            '03': ('记忆工程', '热温冷粒计算与检索优化', '持续打磨口语去噪与多端同步'),
            '04': ('多 Agent 调度', 'Mac 原型迁入 harness/ 目录', '接通 Codex / Antigravity / DSH 实时执行'),
            '05': ('毕业论文流', '论文 6 阶段模板与旧稿防过期', '验证方法稿 stale 联动提醒'),
            '06': ('工程与验收', 'Windows 并发与回归门禁', '维持全量自动化测试全绿'),
            '07': ('开发学习', '按需随用随学', '记录 Git/架构实操笔记'),
        }
        now_iso = dt.datetime.now().isoformat(timespec='seconds')
        subs = []
        for code, short_name, wt in tags:
            label, blocker, todo = defaults_meta.get(code, (short_name, '', ''))
            subs.append(
                {
                    'id': f"{main_proj['id']}-sub-{code}",
                    'parent_id': main_proj['id'],
                    'code': code,
                    'name': f'{code} {label}',
                    'window_tag': wt,
                    'root': main_proj['root'],
                    'data_dir': main_proj['data_dir'],
                    'template': main_proj.get('template', '软件开发'),
                    'status': 'active',
                    'active_agent': main_proj.get('active_agent') or 'Antigravity',
                    'active_model': main_proj.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
                    'reasoning_effort': main_proj.get('reasoning_effort') or 'medium',
                    'blocker': blocker,
                    'next_todo': todo,
                    'resources': main_proj.get('resources') or [],
                    'created_at': now_iso,
                }
            )
        return subs

    def _ensure_state(self) -> None:
        if self.state_file.is_file():
            return
        main_proj = {
            'id': 'weavedesk',
            'parent_id': '',
            'code': '00',
            'window_tag': '',
            'name': 'WeaveDesk 织台',
            'root': str(self.repo_root),
            'data_dir': str(self.data_dir),
            'template': '软件开发',
            'status': 'active',
            'active_agent': 'Antigravity',
            'active_model': DEFAULT_AGENT_MODELS['Antigravity'][0],
            'reasoning_effort': 'high',
            'blocker': '',
            'next_todo': '',
            'resources': _default_resources_for(self.repo_root),
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        subs = self._discover_window_subprojects(main_proj)
        initial = {
            'version': 3,
            'custom_models': {},
            'global_rules': [dict(r) for r in DEFAULT_GLOBAL_RULES],
            'projects': [main_proj] + subs,
        }
        _write_json_atomic(self.state_file, initial)

    def _load_state(self) -> dict:
        self._ensure_state()
        data = _safe_read_json(self.state_file, {'version': 3, 'projects': [], 'global_rules': []})
        if not isinstance(data, dict) or not isinstance(data.get('projects'), list):
            return {'version': 3, 'projects': [], 'global_rules': [dict(r) for r in DEFAULT_GLOBAL_RULES]}
        dirty = False
        # Upgrade v1 -> v2 seamlessly: add parent_id/code fields & auto-discover 01~07 sub-projects once
        if int(data.get('version') or 1) < 2:
            for p in data['projects']:
                p.setdefault('parent_id', '')
                p.setdefault('code', '00' if p.get('id') == 'weavedesk' else '')
                p.setdefault('window_tag', '')
            main_wd = next((p for p in data['projects'] if p.get('id') == 'weavedesk' and not p.get('parent_id')), None)
            has_wd_subs = any(p.get('parent_id') == 'weavedesk' for p in data['projects'])
            if main_wd and not has_wd_subs:
                discovered = self._discover_window_subprojects(main_wd)
                existing_ids = {p['id'] for p in data['projects']}
                for s in discovered:
                    if s['id'] not in existing_ids:
                        data['projects'].append(s)
            data['version'] = 2
            dirty = True
        if int(data.get('version') or 2) < 3 or 'global_rules' not in data:
            if not isinstance(data.get('global_rules'), list):
                data['global_rules'] = [dict(r) for r in DEFAULT_GLOBAL_RULES]
            data['version'] = 3
            dirty = True
        if dirty:
            self._save_state(data)
        return data

    def _active_global_rules(self, state: dict | None = None) -> list[dict]:
        st = state if state is not None else self._load_state()
        rules = st.get('global_rules') if isinstance(st.get('global_rules'), list) else []
        return [dict(r) for r in rules if r.get('enabled', True)]

    def create_global_rule(self, payload: dict) -> dict:
        title = (payload.get('title') or '').strip()
        content = (payload.get('content') or '').strip()
        if not title:
            raise ValueError('规定标题不能为空')
        if len(content) < 4:
            raise ValueError('规定内容至少需要 4 个字符')
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        existing = {r.get('id') for r in rules}
        idx = 1
        while f'GR-{idx:02d}' in existing:
            idx += 1
        now_iso = dt.datetime.now().isoformat(timespec='seconds')
        rule = {
            'id': f'GR-{idx:02d}',
            'title': title,
            'content': content,
            'enabled': bool(payload.get('enabled', True)),
            'created_at': now_iso,
            'updated_at': now_iso,
        }
        rules.insert(0, rule)
        self._save_state(state)
        return rule

    def update_global_rule(self, rule_id: str, payload: dict) -> dict:
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        target = next((r for r in rules if r.get('id') == rule_id), None)
        if target is None:
            raise KeyError(f'找不到全局规定：{rule_id}')
        if 'title' in payload:
            t = str(payload['title'] or '').strip()
            if not t:
                raise ValueError('规定标题不能为空')
            target['title'] = t
        if 'content' in payload:
            c = str(payload['content'] or '').strip()
            if len(c) < 4:
                raise ValueError('规定内容至少需要 4 个字符')
            target['content'] = c
        if 'enabled' in payload:
            target['enabled'] = bool(payload['enabled'])
        target['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return dict(target)

    def delete_global_rule(self, rule_id: str) -> dict:
        state = self._load_state()
        rules = state.setdefault('global_rules', [])
        before = len(rules)
        state['global_rules'] = [r for r in rules if r.get('id') != rule_id]
        if len(state['global_rules']) == before:
            raise KeyError(f'找不到全局规定：{rule_id}')
        self._save_state(state)
        return {'deleted': rule_id}

    def _save_state(self, state: dict) -> None:
        _write_json_atomic(self.state_file, state)

    def _find_project(self, project_id: str) -> tuple[dict, dict]:
        state = self._load_state()
        for proj in state['projects']:
            if proj['id'] == project_id:
                return state, proj
        if state['projects'] and not project_id:
            return state, state['projects'][0]
        raise KeyError(f'Project not found: {project_id}')

    def _open_memory(self, project: dict) -> tuple[Path, sqlite3.Connection | None]:
        raw_dir = _raw_dir_for_project(project)
        db_file = paths.db_path_for(raw_dir)
        if raw_dir.is_dir():
            store.sync_index(raw_dir)
            return raw_dir, store.connect(raw_dir)
        if db_file.is_file():
            return raw_dir, store.connect(raw_dir)
        return raw_dir, None

    def _project_decisions(self, project: dict) -> list[dict]:
        raw_dir = _raw_dir_for_project(project)
        if not raw_dir.is_dir() and not paths.db_path_for(raw_dir).is_file():
            return []
        try:
            items = decisions.compute_states(raw_dir)
        except Exception:
            return []
        out = []
        for item in items:
            row = dict(item)
            row['project_id'] = project['id']
            row['project_name'] = project['name']
            row['status_label'] = DECISION_STATUS_LABELS.get(row.get('status', ''), row.get('status', ''))
            out.append(row)
        return out

    def _project_deliverables(self, project: dict, conn: sqlite3.Connection | None, decs: list[dict]) -> list[dict]:
        root = Path(project['root'])
        by_path: dict[str, dict] = {}

        # 1. Decision dependencies (highest signal: carry stale/conflict alerts)
        for d in decs:
            for dep in d.get('dependencies') or []:
                ref = (dep.get('target_ref') or '').replace('\\', '/').strip()
                if not ref:
                    continue
                st = dep.get('status') or 'current'
                entry = by_path.setdefault(
                    ref,
                    {
                        'path': ref,
                        'source': 'decision_dep',
                        'source_label': '决策绑定稿件',
                        'status': st,
                        'status_label': DELIVERABLE_STATUS_LABELS.get(st, st),
                        'linked_decision': d.get('event_id', ''),
                        'linked_topic': d.get('topic', ''),
                        'linked_turn_uid': '',
                        'updated_at': d.get('occurred_at', '')[:19],
                    },
                )
                if st in ('conflict', 'stale'):
                    entry['status'] = st
                    entry['status_label'] = DELIVERABLE_STATUS_LABELS.get(st, st)
                    entry['linked_decision'] = d.get('event_id', '')
                    entry['linked_topic'] = d.get('topic', '')

        # 2. V0.5 turn_files (verified file edits captured by Stop hook)
        if conn is not None:
            try:
                rows = conn.execute(
                    """
                    SELECT tf.path, tf.turn_uid, t.created_at, t.source
                    FROM turn_files tf
                    LEFT JOIN turns t ON t.turn_uid = tf.turn_uid
                    ORDER BY COALESCE(t.ts, 0) DESC, tf.path ASC
                    LIMIT 30
                    """
                ).fetchall()
                for r in rows:
                    rel = (r['path'] or '').replace('\\', '/').strip()
                    if not rel:
                        continue
                    if rel in by_path:
                        if not by_path[rel]['linked_turn_uid']:
                            by_path[rel]['linked_turn_uid'] = r['turn_uid']
                        continue
                    by_path[rel] = {
                        'path': rel,
                        'source': 'turn_files',
                        'source_label': f"AI 交付 ({r['source'] or 'Hook'})",
                        'status': 'current',
                        'status_label': '已核实改动',
                        'linked_decision': '',
                        'linked_topic': '',
                        'linked_turn_uid': r['turn_uid'] or '',
                        'updated_at': (r['created_at'] or '')[:19],
                    }
            except sqlite3.OperationalError:
                pass

        # 3. Fallback: recently modified project deliverables so new/fresh workspaces aren't empty
        if len(by_path) < 4 and root.is_dir():
            ignore_dirs = {'.git', '.local-memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}
            candidates = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in ignore_dirs and not d.startswith('.')]
                for fn in filenames:
                    if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        mtime = fp.stat().st_mtime
                    except OSError:
                        continue
                    rel = fp.relative_to(root).as_posix()
                    candidates.append((mtime, rel))
            candidates.sort(reverse=True)
            for mtime, rel in candidates[:6]:
                if rel in by_path:
                    continue
                by_path[rel] = {
                    'path': rel,
                    'source': 'workspace',
                    'source_label': '工作区文件',
                    'status': 'current',
                    'status_label': '工作区最新',
                    'linked_decision': '',
                    'linked_topic': '',
                    'linked_turn_uid': '',
                    'updated_at': dt.datetime.fromtimestamp(mtime).isoformat(timespec='seconds'),
                }
                if len(by_path) >= 8:
                    break

        out = []
        for rel, item in by_path.items():
            full = root / rel
            item['exists'] = full.is_file()
            if item['exists'] and not item['updated_at']:
                try:
                    item['updated_at'] = dt.datetime.fromtimestamp(full.stat().st_mtime).isoformat(timespec='seconds')
                except OSError:
                    pass
            out.append(item)

        priority = {'conflict': 0, 'stale': 1, 'current': 2}
        out.sort(key=lambda x: (priority.get(x['status'], 2), x['source'] != 'decision_dep', x['source'] != 'turn_files', -(len(x['updated_at']) > 0), x['updated_at']), reverse=False)
        # Keep urgent status first, otherwise most recently updated first
        urgent = [x for x in out if x['status'] in ('conflict', 'stale')]
        normal = sorted([x for x in out if x['status'] not in ('conflict', 'stale')], key=lambda x: x.get('updated_at') or '', reverse=True)
        return (urgent + normal)[:12]

    def _subproject_window_tags(self, state: dict, main_project: dict) -> set[str]:
        """Return window_tags owned by direct sub-projects sharing the same data_dir."""
        main_id = main_project.get('id') or ''
        if not main_id or main_project.get('parent_id'):
            return set()
        main_dd = str(Path(main_project['data_dir']).resolve()).lower()
        tags: set[str] = set()
        for p in state.get('projects') or []:
            if p.get('parent_id') != main_id:
                continue
            wt = (p.get('window_tag') or '').strip()
            if not wt:
                continue
            sub_dd = str(Path(p.get('data_dir') or main_project['data_dir']).resolve()).lower()
            if sub_dd == main_dd:
                tags.add(wt)
        return tags

    def _project_window_scope(self, state: dict, project: dict) -> tuple[str, tuple[str, ...]]:
        """Return SQL WHERE fragment & params isolating a project's own conversation stream (Plan A)."""
        if project.get('parent_id'):
            wt = (project.get('window_tag') or '').strip()
            if wt:
                return 'window_tag = ?', (wt,)
            return '', ()
        sub_tags = sorted(self._subproject_window_tags(state, project))
        if sub_tags:
            placeholders = ','.join('?' for _ in sub_tags)
            return f'window_tag NOT IN ({placeholders})', tuple(sub_tags)
        return '', ()

    def _collect_project_card(
        self,
        project: dict,
        *,
        sub_window_tags: set[str] | None = None,
    ) -> tuple[dict, list[dict], list[dict], list[dict], list[dict]]:
        raw_dir, conn = self._open_memory(project)
        decs = self._project_decisions(project)
        deliverables = self._project_deliverables(project, conn, decs)

        turn_count = 0
        est_tokens = 0
        recent_turns = []
        hot_candidates = []
        daily_rows = []
        latest_turn = None

        decision_terms = set()
        for d in decs:
            if d.get('status') in ('active', 'pending', 'conflict'):
                decision_terms.update(store.extract_terms(d.get('topic', '') + ' ' + d.get('summary', ''), drop_stop=True).keys())
        decision_terms = {t for t in decision_terms if len(t) >= cfg.MIN_TERM and t not in store.WEAK_GENERIC_TERMS}

        if conn is not None:
            try:
                wt_filter = (project.get('window_tag') or '').strip() if project.get('parent_id') else ''
                if wt_filter:
                    rows = conn.execute(
                        """
                        SELECT turn_uid, session_id, period_id, source, window_tag, created_at, ts,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND session_id != 'ui-user-decisions' AND window_tag = ?
                        ORDER BY ts DESC, turn_seq DESC
                        """,
                        (wt_filter,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT turn_uid, session_id, period_id, source, window_tag, created_at, ts,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND session_id != 'ui-user-decisions'
                        ORDER BY ts DESC, turn_seq DESC
                        """
                    ).fetchall()
                files_by_uid: dict[str, int] = {}
                try:
                    for fr in conn.execute('SELECT turn_uid, COUNT(*) AS cnt FROM turn_files GROUP BY turn_uid').fetchall():
                        files_by_uid[fr['turn_uid']] = int(fr['cnt'])
                except sqlite3.OperationalError:
                    pass
                period_counts: dict[str, int] = {}
                try:
                    for pr in conn.execute('SELECT period_id, turn_count FROM periods').fetchall():
                        period_counts[pr['period_id']] = int(pr['turn_count'] or 1)
                except sqlite3.OperationalError:
                    pass

                turn_count = len(rows)
                measured_map = self._measured_usage_map()
                latest_ts = max((float(r['ts'] or 0.0) for r in rows), default=0.0)
                for r in rows:
                    p_clean = (r['prompt_clean'] or '').strip()
                    a_clean = (r['answer_clean'] or '').strip()
                    m_use = measured_map.get(r['turn_uid'])
                    if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                        t_tok = int(m_use['total_tokens'])
                        tok_exact = True
                    else:
                        p_tok = estimate_tokens(p_clean)
                        a_tok = estimate_tokens(a_clean)
                        t_tok = p_tok + a_tok
                        tok_exact = False
                    est_tokens += t_tok
                    daily_rows.append((_safe_iso_date(r['created_at']), t_tok, r['source'] or 'Unknown'))

                    item = {
                        'turn_uid': r['turn_uid'],
                        'session_id': r['session_id'],
                        'project_id': project['id'],
                        'project_name': project['name'],
                        'source': r['source'] or 'Unknown',
                        'window_tag': r['window_tag'] or '通用',
                        'created_at': (r['created_at'] or '')[:19],
                        'date': _safe_iso_date(r['created_at']),
                        'prompt_preview': p_clean.replace('\n', ' ')[:110],
                        'clue': r['clue'] or '',
                        'summary': (r['summary'] or a_clean.replace('\n', ' ')[:140]),
                        'answer_chars': len(a_clean),
                        'est_tokens': t_tok,
                        'token_exact': tok_exact,
                    }
                    if len(recent_turns) < 30 and (not sub_window_tags or item['window_tag'] not in sub_window_tags):
                        recent_turns.append(item)

                    # Compute Recent Hot Memory score for Home right-column Memory Bank
                    ts_val = float(r['ts'] or 0.0)
                    age_hours = max(0.0, (latest_ts - ts_val) / 3600.0) if latest_ts > 0 and ts_val > 0 else 999.0
                    if age_hours <= 24:
                        recency = 3.2
                        recency_tag = '近 24h'
                    elif age_hours <= 72:
                        recency = 2.2
                        recency_tag = '近 3 天'
                    elif age_hours <= 168:
                        recency = 1.2
                        recency_tag = '近 7 天'
                    else:
                        recency = 0.3
                        recency_tag = '历史'

                    substance = 0.0
                    reasons = []
                    f_cnt = files_by_uid.get(r['turn_uid'], 0)
                    if f_cnt > 0:
                        substance += 2.8
                        reasons.append(f'关联 {f_cnt} 个交付文件')
                    if r['clue'] or r['summary']:
                        substance += 1.6
                        reasons.append('已提炼线索/摘要')
                    if len(a_clean) >= 600:
                        substance += 2.0
                        reasons.append('高信息密度')
                    elif len(a_clean) >= 260:
                        substance += 1.0
                        reasons.append('实质讨论')
                    if period_counts.get(r['period_id'], 1) >= 3:
                        substance += 0.8
                        reasons.append('活跃讨论周期')
                    if decision_terms:
                        row_terms = store.extract_terms(p_clean + ' ' + a_clean[:600], drop_stop=True)
                        if len(decision_terms.intersection(row_terms.keys())) >= 2:
                            substance += 1.5
                            reasons.append('呼应重要决策')

                    chatter_penalty = -3.0 if (len(a_clean) < 220 and f_cnt == 0 and not r['clue']) else 0.0
                    hot_score = round(recency + substance + chatter_penalty, 2)
                    is_hot = hot_score >= 4.5 and substance >= 2.0
                    hot_item = dict(item)
                    hot_item['memory_tier'] = 'hot' if is_hot else 'warm'
                    hot_item['memory_tier_label'] = '最近热记忆' if is_hot else '温记忆'
                    hot_item['priority'] = cfg.TIER_PRIORITY['hot' if is_hot else 'warm']
                    hot_item['hot_score'] = hot_score
                    hot_item['hot_reason'] = ' · '.join([recency_tag] + reasons[:2]) if reasons else recency_tag
                    hot_item['_ts'] = ts_val
                    hot_candidates.append(hot_item)

                if recent_turns:
                    latest_turn = recent_turns[0]
            finally:
                conn.close()

        stale_count = sum(1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'stale')
        conflict_count = sum(1 for d in decs if d.get('status') == 'conflict') + sum(
            1 for d in decs for dep in (d.get('dependencies') or []) if dep.get('status') == 'conflict'
        )
        active_dec_count = sum(1 for d in decs if d.get('status') == 'active')
        pending_dec_count = sum(1 for d in decs if d.get('status') == 'pending')

        base_status = project.get('status', 'active')
        if base_status not in ('active', 'paused'):
            base_status = 'active'
        effective_status = 'attention' if (conflict_count > 0 or stale_count > 0) else base_status

        recent_file = deliverables[0]['path'] if deliverables else ''
        recent_summary = ''
        recent_at = project.get('updated_at') or project.get('created_at') or ''
        recent_source = ''
        if latest_turn:
            recent_summary = latest_turn['prompt_preview'] or latest_turn['summary']
            recent_at = latest_turn['created_at']
            recent_source = latest_turn['source']
        elif recent_file:
            recent_summary = f'最近更新文件：{recent_file}'
            recent_at = deliverables[0].get('updated_at') or recent_at

        card = {
            'id': project['id'],
            'parent_id': project.get('parent_id') or '',
            'code': project.get('code') or '',
            'window_tag': project.get('window_tag') or '',
            'name': project['name'],
            'root': project['root'],
            'data_dir': project['data_dir'],
            'template': project.get('template', '通用研究'),
            'status': base_status,
            'effective_status': effective_status,
            'status_label': STATUS_LABELS.get(effective_status, '进行中'),
            'active_agent': project.get('active_agent') or 'Antigravity',
            'active_model': project.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
            'reasoning_effort': project.get('reasoning_effort') or 'medium',
            'blocker': project.get('blocker', ''),
            'next_todo': project.get('next_todo', ''),
            'stats': {
                'turn_count': turn_count,
                'decision_count': len(decs),
                'active_decision_count': active_dec_count,
                'pending_decision_count': pending_dec_count,
                'stale_count': stale_count,
                'conflict_count': conflict_count,
                'deliverable_count': len(deliverables),
                'estimated_tokens': est_tokens,
            },
            'recent_activity': {
                'summary': recent_summary or '尚无对话记录，点此进入开始第一轮协作',
                'updated_at': recent_at[:19],
                'source': recent_source,
                'recent_file': recent_file,
                'latest_turn_uid': latest_turn['turn_uid'] if latest_turn else '',
                'latest_session_id': latest_turn['session_id'] if latest_turn else '',
            },
        }
        return card, recent_turns, hot_candidates, decs, daily_rows

    def _build_calendar(self, daily_rows: list[tuple[str, int, str]], days: int = 56) -> dict:
        today = dt.date.today()
        # Align to complete weeks ending on this Sunday (or today's week) so columns are clean 7-row weeks
        end_date = today
        start_date = end_date - dt.timedelta(days=days - 1)
        # Shift start back to Monday for clean vertical week columns
        start_date -= dt.timedelta(days=start_date.weekday())

        by_day = collections.defaultdict(lambda: {'tokens': 0, 'turns': 0, 'sources': collections.Counter()})
        for d_str, tok, src in daily_rows:
            if not d_str:
                continue
            by_day[d_str]['tokens'] += tok
            by_day[d_str]['turns'] += 1
            by_day[d_str]['sources'][src] += 1

        # Compute quantile thresholds on non-zero days inside window
        cells = []
        nonzero_tokens = []
        cur = start_date
        while cur <= end_date:
            key = cur.isoformat()
            info = by_day.get(key)
            tok = info['tokens'] if info else 0
            if tok > 0:
                nonzero_tokens.append(tok)
            cells.append((cur, key, tok, info['turns'] if info else 0, dict(info['sources']) if info else {}))
            cur += dt.timedelta(days=1)

        max_tok = max(nonzero_tokens) if nonzero_tokens else 0
        sorted_nz = sorted(nonzero_tokens)

        def level_for(tok: int) -> int:
            if tok <= 0 or max_tok <= 0:
                return 0
            if len(sorted_nz) >= 4:
                q1 = sorted_nz[len(sorted_nz) // 4]
                q2 = sorted_nz[len(sorted_nz) // 2]
                q3 = sorted_nz[(len(sorted_nz) * 3) // 4]
                if tok <= q1:
                    return 1
                if tok <= q2:
                    return 2
                if tok <= q3:
                    return 3
                return 4
            ratio = tok / max_tok
            if ratio <= 0.25:
                return 1
            if ratio <= 0.5:
                return 2
            if ratio <= 0.75:
                return 3
            return 4

        weeks = []
        week_buf = []
        total_window_tokens = 0
        peak_day = None
        for d_obj, key, tok, turns, srcs in cells:
            total_window_tokens += tok
            cell = {
                'date': key,
                'weekday': d_obj.weekday(),
                'tokens': tok,
                'turns': turns,
                'level': level_for(tok),
                'sources': srcs,
            }
            if tok > 0 and (peak_day is None or tok > peak_day['tokens']):
                peak_day = {'date': key, 'tokens': tok, 'turns': turns}
            week_buf.append(cell)
            if len(week_buf) == 7:
                weeks.append(week_buf)
                week_buf = []
        if week_buf:
            weeks.append(week_buf)

        return {
            'start_date': start_date.isoformat(),
            'end_date': end_date.isoformat(),
            'total_tokens': total_window_tokens,
            'peak_day': peak_day,
            'mode': '估算 Token（按原文字符折算，接入 Harness 后自动切精确统计）',
            'weeks': weeks,
        }

    def _catalog_cache_key(self, st: dict) -> str:
        cfg_file = self.data_dir / 'harness_config.json'
        try:
            cfg_mtime = cfg_file.stat().st_mtime_ns
        except OSError:
            cfg_mtime = 0
        custom = st.get('custom_models') if isinstance(st.get('custom_models'), dict) else {}
        return f'{cfg_mtime}:{json.dumps(custom, sort_keys=True, ensure_ascii=False)}'

    def _build_agent_catalog(self, state: dict | None = None, *, force: bool = False) -> list[dict]:
        st = state if state is not None else self._load_state()
        cache_key = self._catalog_cache_key(st)
        now = time.monotonic()
        if not force:
            with self._catalog_lock:
                hit = self._catalog_cache
                if hit and hit[0] == cache_key:
                    cached_at, cached_items = hit[1], hit[2]
                    if now - cached_at < 60.0:
                        return [dict(item) for item in cached_items]
                    if not self._catalog_refreshing:
                        self._catalog_refreshing = True

                        def _bg_refresh() -> None:
                            try:
                                self._build_agent_catalog(force=True)
                            except Exception:
                                pass
                            finally:
                                with self._catalog_lock:
                                    self._catalog_refreshing = False

                        threading.Thread(target=_bg_refresh, daemon=True).start()
                    return [dict(item) for item in cached_items]

        custom = st.get('custom_models') if isinstance(st.get('custom_models'), dict) else {}
        codex_model, codex_effort = _detect_codex_model()
        h_pub = self.harness.get_public_config()
        ol_base = h_pub['ollama']['base_url']
        ol_default = h_pub['ollama']['default_model']
        ollama_online, ollama_models = _list_ollama_models(f'{ol_base}/api/generate')
        dsh_dir = paths.dsh_sessions_dir()
        cli_st = self.harness.cli_statuses()
        ag_cli = cli_st['Antigravity']
        cx_cli = cli_st['Codex']
        dsh_cli = cli_st['DSH']
        claude_cli = cli_st['Claude-Code']
        gemini_cli = cli_st['Gemini-CLI']
        opencode_cli = cli_st['OpenCode']
        aider_cli = cli_st['Aider']
        custom_cli = cli_st['Custom-CLI']

        oa_pub = h_pub['openai_compat']
        preset_models = list(OPENAI_PRESETS.get(oa_pub['preset'], OPENAI_PRESETS['custom'])['models'])
        oa_models = _dedupe_keep_order(
            [oa_pub['default_model']]
            + list(custom.get('OpenAI-API') or [])
            + preset_models
            + DEFAULT_AGENT_MODELS['OpenAI-API']
        )

        ag_details: dict = {}
        cx_details: dict = {}
        with self._catalog_lock:
            ag_details = dict(getattr(self, '_ag_live_details', None) or {})
            cx_details = dict(getattr(self, '_cx_live_details', None) or {})
            need_cli_probe = not getattr(self, '_cli_models_probing', False) and (
                (ag_cli.get('ok') and ag_cli.get('resolved_path') and not ag_details)
                or (cx_cli.get('ok') and cx_cli.get('resolved_path') and not cx_details)
            )
            if need_cli_probe:
                self._cli_models_probing = True

        if need_cli_probe:
            ag_path = str(ag_cli.get('resolved_path') or '')
            cx_path = str(cx_cli.get('resolved_path') or '')

            def _bg_probe_cli_models() -> None:
                from harness.adapters.cli import (
                    antigravity_catalog_details,
                    codex_catalog_details,
                    discover_antigravity_models,
                    discover_codex_models,
                )

                new_ag = None
                new_cx = None
                if ag_path:
                    try:
                        new_ag = antigravity_catalog_details(discover_antigravity_models(ag_path, timeout=12.0))
                    except Exception:
                        new_ag = None
                if cx_path:
                    try:
                        new_cx = codex_catalog_details(discover_codex_models(cx_path, timeout=12.0))
                    except Exception:
                        new_cx = None
                with self._catalog_lock:
                    if new_ag:
                        self._ag_live_details = new_ag
                    if new_cx:
                        self._cx_live_details = new_cx
                    if new_ag or new_cx:
                        self._catalog_cache = None
                    self._cli_models_probing = False

            threading.Thread(target=_bg_probe_cli_models, daemon=True).start()

        ag_models = _dedupe_keep_order(
            list(ag_details.get('models') or [])
            + list(custom.get('Antigravity') or [])
            + DEFAULT_AGENT_MODELS['Antigravity']
        )
        ag_efforts = list(ag_details.get('efforts') or ['low', 'medium', 'high', 'xhigh'])
        ag_model_efforts = {**DEFAULT_ANTIGRAVITY_MODEL_EFFORTS, **dict(ag_details.get('model_efforts') or {})}
        ag_model_labels = {**DEFAULT_ANTIGRAVITY_MODEL_LABELS, **dict(ag_details.get('model_labels') or {})}
        ag_default_efforts = {
            **{
                k: ('high' if 'high' in v else (v[0] if v else ''))
                for k, v in DEFAULT_ANTIGRAVITY_MODEL_EFFORTS.items()
            },
            **dict(ag_details.get('default_efforts') or {}),
        }

        cx_models = _dedupe_keep_order(
            ([codex_model] if codex_model else [])
            + list(cx_details.get('models') or [])
            + list(custom.get('Codex') or [])
            + DEFAULT_AGENT_MODELS['Codex']
        )
        cx_efforts = list(cx_details.get('efforts') or ['low', 'medium', 'high'])
        cx_model_efforts = dict(cx_details.get('model_efforts') or {})
        cx_model_labels = dict(cx_details.get('model_labels') or {})
        cx_default_efforts = dict(cx_details.get('default_efforts') or {})

        dsh_models = _dedupe_keep_order(list(custom.get('DSH') or []) + DEFAULT_AGENT_MODELS['DSH'])
        ol_models = _dedupe_keep_order(
            ollama_models + [ol_default] + list(custom.get('Ollama') or []) + DEFAULT_AGENT_MODELS['Ollama']
        )

        ag_hook = (self.repo_root / '.agents' / 'hooks.json').is_file()
        cx_hook = (self.repo_root / '.codex' / 'hooks.json').is_file()
        dsh_has_dir = bool(dsh_dir and dsh_dir.is_dir())

        def _cli_extra(cli_key: str, st_obj: dict) -> dict:
            spec = CLI_ONBOARDING_SPECS[cli_key]
            rpath = str(st_obj.get('resolved_path') or '')
            return {
                'category': 'cli',
                'cli_key': cli_key,
                'installed': bool(rpath),
                'resolved_path': rpath,
                'tagline': spec['tagline'],
                'can_install': spec['install_method'] in ('script', 'npm', 'pip'),
                'can_login': cli_key not in ('aider', 'custom'),
                'install_hint': spec['install_hint'],
                'login_hint': spec['login_hint'],
            }

        def _extra_cli_entry(agent_id: str, cli_key: str, st_obj: dict) -> dict:
            spec = CLI_ONBOARDING_SPECS[cli_key]
            models = _dedupe_keep_order(list(custom.get(agent_id) or []) + DEFAULT_AGENT_MODELS[agent_id])
            return {
                'id': agent_id,
                'name': spec['label'],
                'ready': bool(st_obj['ok']),
                'can_execute': bool(st_obj['ok']),
                'detail': str(st_obj.get('detail') or ''),
                'detected_model': models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': models,
                **_cli_extra(cli_key, st_obj),
            }

        result = [
            {
                'id': 'Antigravity',
                'name': 'Antigravity',
                'ready': ag_hook or bool(ag_cli['ok']),
                'can_execute': bool(ag_cli['ok']),
                'detail': (
                    '已配置钩子 · ACP/CLI 可直接执行'
                    if (ag_hook and ag_cli['ok'])
                    else ('ACP/CLI 可直接执行' if ag_cli['ok'] else (str(ag_cli.get('detail') or '') or ('已配置 .agents/hooks.json（可在设置指定 CLI 路径）' if ag_hook else '未检测到项目钩子或 CLI')))
                ),
                'detected_model': ag_models[0],
                'detected_effort': ag_default_efforts.get(ag_models[0], 'high'),
                'supports_effort': True,
                'efforts': ag_efforts,
                'model_efforts': ag_model_efforts,
                'model_labels': ag_model_labels,
                'default_efforts': ag_default_efforts,
                'models': ag_models,
                **_cli_extra('antigravity', ag_cli),
            },
            {
                'id': 'DSH',
                'name': 'DeepSeek Harness (DSH)',
                'ready': dsh_has_dir or bool(dsh_cli['ok']),
                'can_execute': bool(dsh_cli['ok']),
                'detail': (
                    f'已发现会话目录 ({dsh_dir.name}) · CLI 可直接执行'
                    if (dsh_has_dir and dsh_cli['ok'])
                    else ('CLI 可直接执行' if dsh_cli['ok'] else (str(dsh_cli.get('detail') or '') or (f'已发现会话目录 ({dsh_dir.name})' if dsh_has_dir else '未检测到 ~/.dsh/sessions 或 CLI')))
                ),
                'detected_model': dsh_models[0],
                'detected_effort': 'high',
                'supports_effort': True,
                'efforts': ['off', 'low', 'high', 'max'],
                'models': dsh_models,
                **_cli_extra('dsh', dsh_cli),
            },
            {
                'id': 'Codex',
                'name': 'Codex',
                'ready': cx_hook or bool(cx_cli['ok']),
                'can_execute': bool(cx_cli['ok']),
                'detail': (
                    '已配置钩子 · CLI 可直接执行'
                    if (cx_hook and cx_cli['ok'])
                    else ('CLI 可直接执行' if cx_cli['ok'] else (str(cx_cli.get('detail') or '') or ('已配置 .codex/hooks.json（可在设置指定 CLI 路径）' if cx_hook else '未检测到项目钩子或 CLI')))
                ),
                'detected_model': codex_model or cx_models[0],
                'detected_effort': codex_effort if codex_effort in VALID_EFFORTS else cx_default_efforts.get(cx_models[0], 'medium'),
                'supports_effort': True,
                'efforts': cx_efforts,
                'model_efforts': cx_model_efforts,
                'model_labels': cx_model_labels,
                'default_efforts': cx_default_efforts,
                'models': cx_models,
                **_cli_extra('codex', cx_cli),
            },
            _extra_cli_entry('Claude-Code', 'claude', claude_cli),
            _extra_cli_entry('Gemini-CLI', 'gemini', gemini_cli),
            _extra_cli_entry('OpenCode', 'opencode', opencode_cli),
            _extra_cli_entry('Aider', 'aider', aider_cli),
            _extra_cli_entry('Custom-CLI', 'custom', custom_cli),
            {
                'id': 'Ollama',
                'name': 'Ollama 本地',
                'category': 'local',
                'cli_key': '',
                'installed': bool(ollama_online),
                'resolved_path': ol_base if ollama_online else '',
                'tagline': '零费用离线本地模型 · 自动扫描本机已拉取模型',
                'can_install': False,
                'can_login': False,
                'install_hint': '下载安装 Ollama 后运行 `ollama pull qwen2.5:7b` 即可零费用离线对话。',
                'login_hint': '本机服务无需账号登录，启动 Ollama 后点测通即可。',
                'ready': ollama_online,
                'can_execute': bool(ollama_online),
                'detail': f'本机在线 · 可直接对话（{len(ollama_models)} 个模型）' if ollama_online else '未启动（可在设置修改地址并测试）',
                'detected_model': ol_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': ol_models,
            },
            {
                'id': 'OpenAI-API',
                'name': '云端兼容 API',
                'category': 'api',
                'cli_key': '',
                'installed': bool(oa_pub['has_api_key']),
                'resolved_path': oa_pub['base_url'],
                'tagline': '零安装填 Key 即用 · 内置 DeepSeek / Kimi / 智谱 / 百炼 / OpenAI / OpenRouter 等 9 套预设',
                'can_install': False,
                'can_login': False,
                'install_hint': '无需装任何命令行工具，选一家服务商粘入 API Key 即可开聊。',
                'login_hint': '密钥仅保存在本机被 Git 忽略的 .local-memory/harness_config.json。',
                'ready': bool(oa_pub['has_api_key']),
                'can_execute': bool(oa_pub['has_api_key']),
                'detail': (
                    f"已配置 Key ({oa_pub['api_key_preview']}) · 可直接对话"
                    if oa_pub['has_api_key']
                    else '未配置 API Key（粘入 Key 后可直接对话）'
                ),
                'detected_model': oa_models[0],
                'detected_effort': '',
                'supports_effort': False,
                'efforts': [],
                'models': oa_models,
            },
        ]
        with self._catalog_lock:
            self._catalog_cache = (cache_key, time.monotonic(), [dict(item) for item in result])
        return result

    def add_custom_model(self, agent: str, model: str) -> list[dict]:
        ag = (agent or '').strip()
        mod = (model or '').strip()
        if ag not in DEFAULT_AGENT_MODELS:
            raise ValueError(f'未知 Agent：{ag}')
        if not mod:
            raise ValueError('模型名称不能为空')
        state = self._load_state()
        custom = state.setdefault('custom_models', {})
        lst = list(custom.get(ag) or [])
        if mod not in lst:
            lst.insert(0, mod)
        custom[ag] = lst
        self._save_state(state)
        return self._build_agent_catalog(state)

    def _system_status(self, state: dict | None = None) -> dict:
        sync_meta = _safe_read_json(self.data_dir / 'sync_meta.json', {})
        last_sync = sync_meta.get('last_sync') or {}
        catalog = self._build_agent_catalog(state)
        ollama_entry = next((a for a in catalog if a['id'] == 'Ollama'), None)
        return {
            'repo_root': str(self.repo_root),
            'data_dir': str(self.data_dir),
            'sync': {
                'configured': (self.data_dir / 'sync_config.json').is_file() or bool(last_sync),
                'status': last_sync.get('status', 'not-configured'),
                'timestamp': (last_sync.get('timestamp') or '')[:19],
                'device_id': (sync_meta.get('device_id') or '')[:10],
            },
            'agents': catalog,
            'agent_catalog': catalog,
            'ollama_online': bool(ollama_entry and ollama_entry['ready']),
            'harness': self.harness.get_public_config(),
            'memory_rules': {
                'hot_min': cfg.HOT_MIN,
                'warm_min': cfg.WARM_MIN,
                'hot_hits': cfg.HOT_HITS,
                'single_hot_min': cfg.SINGLE_HOT_MIN,
                'second_hot_min': cfg.SECOND_HOT_MIN,
                'hot_periods': cfg.HOT_PERIODS,
                'warm_periods': cfg.WARM_PERIODS,
                'context_limit': cfg.CONTEXT_LIMIT,
                'primary_answer_cap': cfg.PRIMARY_ANSWER,
                'hot_answer_cap': cfg.HOT_ANSWER,
                'warm_summary_cap': cfg.WARM_SUMMARY,
                'default_memory_mode': cfg.DEFAULT_MEMORY_MODE,
                'default_budget_preset': cfg.DEFAULT_BUDGET_PRESET,
                'budget_presets': self._budget_presets_payload(),
                'available_intents': self._available_intents_payload(),
                'view_level_labels': {str(k): v for k, v in cfg.VIEW_LEVEL_LABELS.items()},
            },
        }

    def get_home(self, q: str = '', date_filter: str = '', project_filter: str = '') -> dict:
        state = self._load_state()
        q_clean = (q or '').strip()
        date_clean = (date_filter or '').strip()
        proj_clean = (project_filter or '').strip()

        main_cards = []
        sub_cards_by_parent = collections.defaultdict(list)
        all_cards_flat = []
        per_project_latest = []
        all_hot_candidates = []
        all_decisions = []
        all_daily = []
        searched_memories = []
        seen_data_dirs = set()

        for proj in state['projects']:
            is_sub = bool(proj.get('parent_id'))
            sub_tags = set() if is_sub else self._subproject_window_tags(state, proj)
            card, recent_turns, hot_cands, decs, daily_rows = self._collect_project_card(
                proj,
                sub_window_tags=sub_tags,
            )
            all_cards_flat.append(card)
            if is_sub:
                sub_cards_by_parent[proj['parent_id']].append(card)
                continue

            main_cards.append(card)
            norm_dd = str(Path(proj['data_dir']).resolve()).lower()
            is_unique_dd = norm_dd not in seen_data_dirs
            seen_data_dirs.add(norm_dd)
            if is_unique_dd:
                all_daily.extend(daily_rows)

            if not proj_clean or proj['id'] == proj_clean:
                if is_unique_dd:
                    all_hot_candidates.extend(hot_cands)
                    all_decisions.extend(decs)

                # Pick exactly ONE latest conversation turn for this Main Project
                if date_clean:
                    day_matches = [m for m in hot_cands if m.get('date') == date_clean]
                    if day_matches:
                        day_matches.sort(key=lambda x: x.get('_ts', 0.0), reverse=True)
                        chosen = dict(day_matches[0])
                        chosen.pop('_ts', None)
                        chosen['has_conversation'] = True
                        per_project_latest.append(chosen)
                else:
                    if recent_turns:
                        chosen = dict(recent_turns[0])
                        chosen['has_conversation'] = True
                        per_project_latest.append(chosen)
                    else:
                        per_project_latest.append(
                            {
                                'turn_uid': '',
                                'session_id': '',
                                'project_id': proj['id'],
                                'project_name': proj['name'],
                                'source': proj.get('active_agent') or 'Antigravity',
                                'window_tag': proj.get('template') or '新项目',
                                'created_at': (proj.get('updated_at') or proj.get('created_at') or '')[:19],
                                'date': _safe_iso_date(proj.get('updated_at') or proj.get('created_at') or ''),
                                'prompt_preview': '尚无对话记录，点此开启第一轮协作',
                                'clue': '',
                                'summary': '',
                                'answer_chars': 0,
                                'est_tokens': 0,
                                'has_conversation': False,
                            }
                        )

                if q_clean and is_unique_dd:
                    raw_dir = _raw_dir_for_project(proj)
                    if raw_dir.is_dir() or paths.db_path_for(raw_dir).is_file():
                        hits = store.search_index(q_clean, raw_dir, limit=18)
                        tokens_by_uid = {}
                        if hits:
                            turn_uids = [hit['turn_uid'] for hit in hits]
                            placeholders = ','.join('?' for _ in turn_uids)
                            with closing(store.connect(raw_dir)) as conn:
                                rows = conn.execute(
                                    f'SELECT turn_uid, prompt_clean, answer_clean FROM turns '
                                    f'WHERE turn_uid IN ({placeholders})', turn_uids,
                                )
                                tokens_by_uid = {
                                    row['turn_uid']: estimate_tokens(row['prompt_clean']) + estimate_tokens(row['answer_clean'])
                                    for row in rows
                                }
                        for idx_h, hit in enumerate(hits):
                            hit['project_id'] = proj['id']
                            hit['project_name'] = proj['name']
                            hit['date'] = _safe_iso_date(hit.get('created_at', ''))
                            hit['est_tokens'] = tokens_by_uid.get(
                                hit['turn_uid'], estimate_tokens(hit.get('prompt_preview', ''))
                            )
                            hit['memory_tier'] = 'hot' if idx_h < 3 else 'warm'
                            hit['memory_tier_label'] = '检索热命中' if idx_h < 3 else '检索温命中'
                            hit['priority'] = cfg.TIER_PRIORITY['hot' if idx_h < 3 else 'warm']
                            hit['hot_reason'] = f'关键词「{q_clean}」匹配'
                            searched_memories.append(hit)

        for mc in main_cards:
            subs = sub_cards_by_parent.get(mc['id'], [])
            subs.sort(key=lambda s: (s.get('code') or '99', s.get('name') or ''))
            mc['subprojects'] = subs
        project_cards = main_cards

        # Active projects with conversations first (newest first), then newly created projects
        per_project_latest.sort(
            key=lambda x: (1 if x.get('has_conversation') else 0, x.get('created_at') or ''),
            reverse=True,
        )
        recent_filtered = per_project_latest

        # Global rules list (applies to ALL projects & ALL conversations, searchable on Home)
        all_global_rules = list(state.get('global_rules') or [])
        if q_clean:
            q_low = q_clean.lower()
            global_rules_out = [
                r
                for r in all_global_rules
                if q_low in (r.get('title', '') + ' ' + r.get('content', '') + ' ' + r.get('id', '')).lower()
            ]
        else:
            global_rules_out = all_global_rules

        # Decisions list (kept for project-level reference / backward compatibility)
        if q_clean:
            q_low = q_clean.lower()
            decisions_out = [
                d
                for d in all_decisions
                if q_low in (d.get('topic', '') + ' ' + d.get('summary', '') + ' ' + d.get('quote', '') + ' ' + d.get('event_id', '')).lower()
            ]
        else:
            decisions_out = all_decisions

        # Memories list: prioritize most recent Hot Memories by default (not duplicating Left raw chat!)
        if q_clean:
            memories_out = searched_memories
            if date_clean:
                memories_out = [m for m in memories_out if m.get('date') == date_clean]
        else:
            pool = [m for m in all_hot_candidates if m.get('date') == date_clean] if date_clean else all_hot_candidates
            hot_only = [m for m in pool if m.get('memory_tier') == 'hot']
            warm_only = [m for m in pool if m.get('memory_tier') != 'hot']
            # Within recent hot memories, favor highest recent heat score first (recency + deliverables + decision relevance)
            hot_only.sort(key=lambda x: (x.get('hot_score', 0.0), x.get('_ts', 0.0)), reverse=True)
            warm_only.sort(key=lambda x: (x.get('hot_score', 0.0), x.get('_ts', 0.0)), reverse=True)
            memories_out = []
            for m in (hot_only + warm_only)[:18]:
                clean_m = dict(m)
                clean_m.pop('_ts', None)
                memories_out.append(clean_m)

        # Real per-Agent turn & token aggregation across all projects
        agent_usage = collections.defaultdict(lambda: {'turns': 0, 'tokens': 0})
        for _, tok, src in all_daily:
            key = src or 'Unknown'
            agent_usage[key]['turns'] += 1
            agent_usage[key]['tokens'] += tok

        total_turns_all = sum(p['stats']['turn_count'] for p in project_cards)
        total_decisions_all = len(all_decisions)
        total_deliverables_all = sum(p['stats']['deliverable_count'] for p in project_cards)
        active_projects_cnt = sum(1 for p in project_cards if p['status'] == 'active')
        attention_projects_cnt = sum(1 for p in project_cards if p['effective_status'] == 'attention')

        total_subprojects_cnt = sum(len(p.get('subprojects') or []) for p in project_cards)

        return {
            'projects': project_cards,
            'all_projects': all_cards_flat,
            'recent_conversations': recent_filtered[:12],
            'calendar': self._build_calendar(all_daily),
            'global_rules': global_rules_out,
            'decisions': decisions_out,
            'memories': memories_out,
            'overview': {
                'active_projects': active_projects_cnt,
                'attention_projects': attention_projects_cnt,
                'total_projects': len(project_cards),
                'total_subprojects': total_subprojects_cnt,
                'total_global_rules': sum(1 for r in all_global_rules if r.get('enabled', True)),
                'total_turns': total_turns_all,
                'total_decisions': total_decisions_all,
                'total_deliverables': total_deliverables_all,
                'agent_usage': dict(agent_usage),
            },
            'filters': {
                'q': q_clean,
                'date': date_clean,
                'project_id': proj_clean,
            },
            'system': self._system_status(state),
        }

    @staticmethod
    def _estimate_budget_tokens(max_chars: int) -> int:
        return estimate_tokens('中' * max(0, int(max_chars)))

    @classmethod
    def _available_intents_payload(cls) -> list[dict]:
        return [
            {'id': key, 'label': cfg.TASK_INTENT_LABELS.get(key, key)}
            for key in cfg.TASK_VIEWS
        ]

    @classmethod
    def _budget_presets_payload(cls) -> list[dict]:
        return [
            {
                'id': preset_id,
                'label': cfg.BUDGET_PRESET_LABELS.get(preset_id, preset_id),
                'max_chars': int(max_chars),
                'max_tokens': cls._estimate_budget_tokens(max_chars),
            }
            for preset_id, max_chars in cfg.BUDGET_PRESETS.items()
        ]

    @staticmethod
    def _normalize_memory_mode(memory_mode: str = '') -> str:
        mode = str(memory_mode or '').strip().lower()
        if mode == 'classic':
            return 'classic'
        return cfg.DEFAULT_MEMORY_MODE

    @staticmethod
    def _normalize_budget_preset(budget_preset: str = '') -> tuple[str, int]:
        preset = str(budget_preset or '').strip().lower()
        if preset in cfg.BUDGET_PRESETS:
            return preset, int(cfg.BUDGET_PRESETS[preset])
        default_id = cfg.DEFAULT_BUDGET_PRESET
        return default_id, int(cfg.BUDGET_PRESETS[default_id])

    @staticmethod
    def _normalize_task_intent(task_intent: str = '') -> str:
        intent = str(task_intent or '').strip()
        return intent if intent in cfg.TASK_VIEWS else ''

    @staticmethod
    def _normalize_view_overrides(raw_overrides) -> dict[str, int]:
        if isinstance(raw_overrides, str):
            raw_text = raw_overrides.strip()
            if not raw_text:
                return {}
            try:
                raw_overrides = json.loads(raw_text)
            except Exception:
                return {}
        if not isinstance(raw_overrides, dict):
            return {}
        max_level = len(cfg.VIEW_LIMITS) - 1
        cleaned: dict[str, int] = {}
        for raw_uid, raw_level in raw_overrides.items():
            uid = str(raw_uid or '').strip()
            if not uid:
                continue
            try:
                level = int(raw_level)
            except (TypeError, ValueError):
                continue
            cleaned[uid] = max(0, min(max_level, level))
        return cleaned

    @staticmethod
    def _is_wd_session(session_id: str) -> bool:
        return bool(re.fullmatch(r'wd-[a-zA-Z0-9._-]{3,80}', (session_id or '').strip()))

    def _load_session_seen_levels(self, project: dict, session_id: str) -> dict[str, int]:
        sid = (session_id or '').strip()
        if not self._is_wd_session(sid):
            return {}
        raw_dir = _raw_dir_for_project(project)
        raw_file = raw_dir / f'{sid}.json'
        seen_file = raw_dir.parent / 'cli_sessions' / f'{sid}.seen.json'
        if not raw_file.is_file() or not seen_file.is_file():
            return {}
        saved = _safe_read_json(seen_file, {})
        if not isinstance(saved, dict):
            return {}
        try:
            current_mtime = raw_file.stat().st_mtime_ns
        except OSError:
            return {}
        if (
            saved.get('session_id') != sid
            or saved.get('project_id') != project.get('id')
            or saved.get('mtime') != current_mtime
        ):
            return {}
        raw_seen = saved.get('seen')
        if not isinstance(raw_seen, dict):
            return {}
        out: dict[str, int] = {}
        for uid, level in raw_seen.items():
            key = str(uid or '').strip()
            if not key:
                continue
            try:
                out[key] = int(level)
            except (TypeError, ValueError):
                continue
        return out

    def _record_session_seen_levels(self, project: dict, session_id: str, recall: dict) -> None:
        sid = (session_id or '').strip()
        if not self._is_wd_session(sid) or not isinstance(recall, dict):
            return
        raw_dir = _raw_dir_for_project(project)
        raw_file = raw_dir / f'{sid}.json'
        if not raw_file.is_file():
            return
        seen_file = raw_dir.parent / 'cli_sessions' / f'{sid}.seen.json'
        lock_file = raw_dir.parent / '.bridge.lock'
        with paths.file_lock(lock_file):
            existing: dict[str, int] = {}
            saved = _safe_read_json(seen_file, {})
            if (
                isinstance(saved, dict)
                and saved.get('session_id') == sid
                and saved.get('project_id') == project.get('id')
                and isinstance(saved.get('seen'), dict)
            ):
                for uid, level in saved['seen'].items():
                    key = str(uid or '').strip()
                    if not key:
                        continue
                    try:
                        existing[key] = int(level)
                    except (TypeError, ValueError):
                        continue
            for item in (recall.get('hot') or []) + (recall.get('warm') or []):
                uid = str(item.get('turn_uid') or '').strip()
                if not uid:
                    continue
                try:
                    level = int(item.get('view_level'))
                except (TypeError, ValueError):
                    continue
                if level > existing.get(uid, -1):
                    existing[uid] = level
            try:
                mtime = raw_file.stat().st_mtime_ns
            except OSError:
                return
            _write_json_atomic(
                seen_file,
                {
                    'session_id': sid,
                    'project_id': project.get('id'),
                    'mtime': mtime,
                    'seen': existing,
                },
            )

    def explain_recall(
        self,
        project_id: str,
        query: str,
        current_session_id: str = '',
        use_memory: bool = True,
        *,
        memory_mode: str = '',
        budget_preset: str = '',
        task_intent: str = '',
        view_overrides: dict | str | None = None,
    ) -> dict:
        """Adapt the engine's selected turns to the desktop preview contract."""
        state, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        q_stripped = (query or '').strip()
        active_global_rules = self._active_global_rules(state)

        mode = self._normalize_memory_mode(memory_mode)
        preset_id, max_chars = self._normalize_budget_preset(budget_preset)
        intent_override = self._normalize_task_intent(task_intent)
        overrides = self._normalize_view_overrides(view_overrides)
        detected_intent = scheduler.task_type(q_stripped) if q_stripped else '通用'
        effective_intent = intent_override or detected_intent

        base_rules = self._recall_rules(mode, max_chars)

        payload = {
            'query': q_stripped,
            'query_tokens': estimate_tokens(q_stripped),
            'use_memory': use_memory,
            'memory_mode': mode,
            'budget_preset': preset_id,
            'task_intent': effective_intent,
            'detected_task_intent': detected_intent,
            'available_intents': self._available_intents_payload(),
            'budget_presets': self._budget_presets_payload(),
            'skipped_seen_count': 0,
            'priority_legend': dict(cfg.PRIORITY_LABELS),
            'view_levels': [{'level': lv, 'label': name} for lv, name in sorted(cfg.VIEW_LEVEL_LABELS.items())],
            'pull_level': cfg.RECALL_PULL_LEVEL,
            'time_profile': self._time_profile_payload(0.0, 0.0),
            'extracted_terms': {'all_keys': [], 'specific_keys': [], 'is_recent': False},
            'budget': {
                'used_chars': 0,
                'max_chars': max_chars,
                'used_tokens': 0,
                'max_tokens': self._estimate_budget_tokens(max_chars),
            },
            'pinned_global_rules': active_global_rules,
            'pinned_decisions': [],
            'hot': [],
            'warm': [],
            'injected': [],
            'cold_archive': {
                'total_cold_count': 0,
                'scanned_candidates': 0,
                'rules': base_rules,
                'samples': [],
                'candidate_samples': [],
                'skipped_seen_samples': [],
            },
        }

        if not use_memory or not q_stripped or store.is_opt_out(q_stripped):
            if not use_memory:
                payload['cold_archive']['rules'] = ['当前已关闭「带记忆」开关，本轮跳过记忆召回（0 字注入）。']
            elif store.is_opt_out(q_stripped):
                payload['cold_archive']['rules'] = ['检测到「不带记忆」指令，本轮跳过记忆召回。']
            return payload

        decs = self._project_decisions(project)
        pinned_decs = [d for d in decs if d.get('status') in ('active', 'pending', 'conflict')]
        payload['pinned_decisions'] = pinned_decs

        if not raw_dir.is_dir() and not paths.db_path_for(raw_dir).is_file():
            return payload

        seen_levels = self._load_session_seen_levels(project, current_session_id) if mode == 'dynamic' else None
        trace = store.explain_recall(
            q_stripped,
            raw_dir,
            current_session_id,
            max_chars=max_chars,
            dynamic=(mode == 'dynamic'),
            task_override=intent_override or None,
            view_overrides=overrides or None,
            seen_turn_levels=seen_levels,
        )
        payload['task_intent'] = trace.task_intent or effective_intent
        payload['detected_task_intent'] = trace.detected_task_intent or detected_intent
        payload['skipped_seen_count'] = int(trace.skipped_seen_count or 0)
        payload['time_profile'] = self._time_profile_payload(
            float(trace.time_alpha or 0.0), float(trace.time_half_life_hours or 0.0)
        )
        payload['extracted_terms'] = {
            'all_keys': trace.keys[:20],
            'specific_keys': trace.specific_keys[:16],
            'is_recent': bool(store.RECENT_CUE_RE.search(q_stripped)),
        }
        selected = set()
        context = []
        for rank, (row, origin, (title, parts), size, view) in enumerate(trace.selected):
            uid = row['turn_uid']
            selected.add(uid)
            hot = origin == '热'
            tier = 'hot' if hot else 'warm'
            items = payload[tier]
            index = len(items)
            ordinal = '一二三四'[index] if index < 4 else str(index + 1)
            _, score, matched = trace.scores.get(uid, (row, 0, []))
            context.append(title)
            context.extend(text for pair in parts for text in pair)
            label = '热' if hot else '温'
            reason = (
                '同窗或最近对话续接'
                if uid == trace.recent_uid
                else ('自动近因目录（最小权重，供模型按需回读）' if origin == cfg.AUTO_RECENT_ORIGIN else origin)
            )
            if matched:
                reason += f' · 命中词：{"、".join(matched[:6])}'
            meta = trace.entry_meta.get(uid) if isinstance(trace.entry_meta, dict) else None
            if meta:
                view_level = int(meta.get('view_level', 0))
                view_label = str(meta.get('view_label') or cfg.VIEW_LEVEL_LABELS.get(view_level, f'V{view_level}'))
                can_expand = bool(meta.get('can_expand', False))
                can_shrink = bool(meta.get('can_shrink', False))
                raw_badges = list(meta.get('evidence_badges') or [])
            else:
                view_level = 0 if origin == cfg.AUTO_RECENT_ORIGIN else (3 if hot else 2)
                view_label = cfg.VIEW_LEVEL_LABELS.get(view_level, f'V{view_level}')
                can_expand = False
                can_shrink = False
                raw_badges = []
            proj_root_posix = Path(project['root']).resolve().as_posix().rstrip('/')
            evidence_badges = []
            seen_badge_keys = set()
            for badge in raw_badges:
                b_kind = str(badge.get('kind') or '').strip()
                b_text = str(badge.get('text') or '').strip()
                if b_kind == 'path' and b_text:
                    cleaned = re.sub(r'^file:///', '', b_text, flags=re.I).replace('\\', '/')
                    cleaned = re.sub(r'#L\d+(?:-L\d+)?$', '', cleaned)
                    cleaned = re.sub(r':\d+(?::\d+)?$', '', cleaned)
                    if cleaned.lower().startswith(proj_root_posix.lower() + '/'):
                        cleaned = cleaned[len(proj_root_posix) + 1:]
                    b_text = cleaned.lstrip('/') or b_text
                key_pair = (b_kind, b_text.lower())
                if b_text and key_pair not in seen_badge_keys:
                    seen_badge_keys.add(key_pair)
                    evidence_badges.append({'kind': b_kind, 'text': b_text})
            if view:
                friendly_view = re.sub(r'\bV([0-3])\b', lambda m: cfg.VIEW_LEVEL_LABELS.get(int(m.group(1)), m.group(0)), str(view))
                reason += f' · {friendly_view}'
            item = {
                'slot_label': (f'近期目录{index + 1}' if origin == cfg.AUTO_RECENT_ORIGIN else f'{label}记忆{ordinal}'),
                'tier': tier,
                'rank': rank,
                'priority': (
                    cfg.VIEW_LEVEL_PRIORITY.get(view_level, 'blue') if mode == 'dynamic'
                    else cfg.TIER_PRIORITY.get(tier, 'blue')
                ),
                'time_weight': round(float(trace.time_weights.get(uid, 1.0)), 2),
                'turn_uid': uid,
                'session_id': row['session_id'],
                'created_at': (row['created_at'] or '')[:19],
                'source': row['source'] or 'Unknown',
                'window_tag': row['window_tag'] or '通用',
                'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:140 if hot else 120],
                'answer_chars': len(row['answer_clean'] or ''),
                'score': round(score, 2),
                'matched_terms': matched[:6],
                'used_chars': size,
                'reason': reason,
                'view_level': view_level,
                'view_label': view_label,
                'can_expand': can_expand,
                'can_shrink': can_shrink,
                'evidence_badges': evidence_badges,
            }
            excerpt = '\n'.join(
                value for key, value in parts
                if key.startswith(('AI 回复', '温记忆', '索引', '派生摘要')) or key.endswith('摘录')
            )
            if hot:
                cap = cfg.PRIMARY_ANSWER if not index else cfg.HOT_ANSWER
                item.update(
                    answer_excerpt=excerpt,
                    context_preview=excerpt[:360],
                    char_budget=view or f'≤ {cap} 字上下文',
                    demote_rule=f'未进入前 {cfg.HOT_PERIODS} 个热时期时，可能以温记忆补位',
                )
            else:
                item.update(
                    answer_excerpt=excerpt,
                    summary_preview=excerpt,
                    char_budget=view or f'≤ {cfg.WARM_SUMMARY} 字精简摘要',
                    demote_type=origin if origin != '温' else '温记忆摘要',
                    archive_rule='超出本轮召回名额或字符预算时归档',
                )
            items.append(item)
            payload['injected'].append(item)

        payload['budget'].update(used_chars=trace.used_chars, used_tokens=estimate_tokens(''.join(context)))
        cold = payload['cold_archive']
        cold['total_cold_count'] = max(0, trace.total - len(selected))
        cold['scanned_candidates'] = sum(score > 0 for _, score, _ in trace.scores.values())
        for row, score, _ in sorted(trace.scores.values(), key=lambda hit: -hit[1]):
            uid = row['turn_uid']
            if uid in selected:
                continue
            reason = trace.rejected.get(uid, '未入选本轮召回')
            is_seen = reason == cfg.RECALL_SEEN_REASON
            bucket = cold['skipped_seen_samples'] if is_seen else cold['candidate_samples']
            if len(bucket) >= cfg.RECALL_CANDIDATE_SAMPLES:
                if (len(cold['skipped_seen_samples']) >= cfg.RECALL_CANDIDATE_SAMPLES
                        and len(cold['candidate_samples']) >= cfg.RECALL_CANDIDATE_SAMPLES):
                    break
                continue
            bucket.append({
                'turn_uid': uid,
                'created_at': (row['created_at'] or '')[:19],
                'source': row['source'] or 'Unknown',
                'window_tag': row['window_tag'] or '通用',
                'prompt_preview': (row['prompt_clean'] or '').strip().replace('\n', ' ')[:95],
                'score': round(score, 2),
                'time_weight': round(float(trace.time_weights.get(uid, 1.0)), 2),
                'reason': reason,
                'priority': cfg.TIER_PRIORITY['seen' if is_seen else 'cold'],
                # Only scheduler candidates honor view_overrides; classic mode has no pull-in.
                'can_pull': mode == 'dynamic' and reason in cfg.RECALL_PULLABLE_REASONS,
            })
        cold['samples'] = cold['candidate_samples'][:4]
        return payload

    @staticmethod
    def _time_profile_payload(alpha: float, half_life_hours: float) -> dict:
        label = next(
            (name for floor, name in cfg.TIME_PROFILE_LABELS if alpha >= floor),
            cfg.TIME_PROFILE_LABELS[-1][1],
        )
        return {
            'alpha': round(alpha, 2),
            'half_life_hours': round(half_life_hours, 1),
            'label': label,
            'enabled': bool(cfg.TIME_DECAY_ENABLED and alpha > 0),
        }

    @staticmethod
    def _recall_rules(mode: str, max_chars: int) -> list:
        """Plain-language rules for the active recall path, derived from memory config."""
        if mode == 'dynamic':
            labels = cfg.VIEW_LEVEL_LABELS
            limits = cfg.VIEW_LIMITS
            ladder = ' → '.join(f'{labels[i]}（约 {limits[i]} 字）' for i in range(len(limits)))
            return [
                f'每轮从最多 {cfg.SCHEDULER_CANDIDATES} 条相关候选中挑选，最多注入 {cfg.SCHEDULER_MAX_ITEMS} 条，总量不超过 {max_chars} 字',
                f'每条记忆按清晰度分 4 档：{ladder}，按每字收益逐档放大',
                '同一会话已经读过且无法提供更多细节的记忆会跳过，计入「已读跳过」',
                '时间权重随任务意图变化：开发与接续偏重近期，追溯与核验保护早期原话；准入门槛仍按原始相关度判定',
                '未注入不等于删除：所有原件保留在本地索引，可随时回读或一键拉入本轮',
            ]
        return [
            f'得分低于温阈值（< {cfg.WARM_MIN}）或未命中任何实义关键词 → 归档至冷层，不注入上下文',
            f'超出热时期上限（前 {cfg.HOT_PERIODS} 个时期）但得分达标 → 降级为温记忆摘要（≤ {cfg.WARM_SUMMARY} 字）',
            f'超出本轮召回名额（最多 {cfg.RANKED_LIMIT} 轮精排）或超出 {max_chars} 字总预算 → 归档至冷层',
            '归档不删除任何原件：所有冷记忆均保留在 SQLite 索引中，可随时按需点击展开原文与前后时间线',
        ]

    def get_project_detail(
        self,
        project_id: str,
        session_id: str = '',
        turn_uid: str = '',
        query: str = '',
        *,
        memory_mode: str = '',
        budget_preset: str = '',
        task_intent: str = '',
        view_overrides: dict | str | None = None,
        project_history: bool = False,
    ) -> dict:
        state, project = self._find_project(project_id)
        raw_dir, conn = self._open_memory(project)
        decs = self._project_decisions(project)
        deliverables = self._project_deliverables(project, conn, decs)

        sessions_out = []
        messages_out = []
        active_sid = (session_id or '').strip()
        project_total_tokens = 0
        focus_turn_uid = (turn_uid or '').strip()
        wt_clause, wt_params = self._project_window_scope(state, project)

        if conn is not None:
            try:
                if focus_turn_uid and not active_sid:
                    row = conn.execute('SELECT session_id FROM turns WHERE turn_uid = ?', (focus_turn_uid,)).fetchone()
                    if row:
                        active_sid = row['session_id']

                sess_where = "category = 'normal' AND session_id != 'ui-user-decisions'"
                if wt_clause:
                    sess_where += f' AND {wt_clause}'
                sess_rows = conn.execute(
                    f"""
                    SELECT session_id, source, window_tag,
                           COUNT(*) AS turn_count,
                           MAX(created_at) AS last_at,
                           MAX(ts) AS last_ts
                    FROM turns
                    WHERE {sess_where}
                    GROUP BY session_id
                    ORDER BY last_ts DESC
                    LIMIT 24
                    """,
                    wt_params,
                ).fetchall()

                for sr in sess_rows:
                    first_p = conn.execute(
                        "SELECT prompt_clean FROM turns WHERE session_id = ? AND category = 'normal' ORDER BY turn_seq DESC LIMIT 1",
                        (sr['session_id'],),
                    ).fetchone()
                    title = ((first_p['prompt_clean'] if first_p else '') or sr['session_id']).strip().replace('\n', ' ')[:48]
                    sessions_out.append(
                        {
                            'session_id': sr['session_id'],
                            'title': title or sr['session_id'][-8:],
                            'source': sr['source'] or 'Unknown',
                            'window_tag': sr['window_tag'] or '通用',
                            'turn_count': sr['turn_count'],
                            'updated_at': (sr['last_at'] or '')[:19],
                        }
                    )

                if not active_sid and sessions_out:
                    active_sid = sessions_out[0]['session_id']

                measured_map = self._measured_usage_map(state)
                if active_sid or project_history:
                    if project_history:
                        scope = "session_id != 'ui-user-decisions'"
                        params = ()
                        if wt_clause:
                            scope += f' AND {wt_clause}'
                            params = wt_params
                        order = 'ts, session_id, turn_seq'
                    else:
                        scope = 'session_id = ?'
                        params = (active_sid,)
                        order = 'turn_seq'
                    t_rows = conn.execute(
                        f"""
                        SELECT turn_uid, session_id, turn_seq, created_at, source, window_tag,
                               prompt_clean, answer_clean, clue, summary
                        FROM turns
                        WHERE category = 'normal' AND {scope}
                        ORDER BY {order}
                        """,
                        params,
                    ).fetchall()
                    for tr in t_rows:
                        m_use = measured_map.get(tr['turn_uid'])
                        if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                            p_tok = int(m_use.get('input_tokens') or 0)
                            a_tok = int(m_use.get('output_tokens') or 0)
                            tot_tok = int(m_use['total_tokens'])
                            tok_exact = True
                        else:
                            p_tok = estimate_tokens(tr['prompt_clean'] or '')
                            a_tok = estimate_tokens(tr['answer_clean'] or '')
                            tot_tok = p_tok + a_tok
                            tok_exact = False
                        files = associations.files(conn, tr['turn_uid'])
                        messages_out.append(
                            {
                                'turn_uid': tr['turn_uid'],
                                'session_id': tr['session_id'],
                                'turn_seq': tr['turn_seq'],
                                'created_at': (tr['created_at'] or '')[:19],
                                'source': tr['source'] or 'Unknown',
                                'window_tag': tr['window_tag'] or '通用',
                                'prompt': tr['prompt_clean'] or '',
                                'answer': tr['answer_clean'] or '',
                                'clue': tr['clue'] or '',
                                'summary': tr['summary'] or '',
                                'prompt_tokens': p_tok,
                                'answer_tokens': a_tok,
                                'est_tokens': tot_tok,
                                'token_exact': tok_exact,
                                'files': files,
                            }
                        )

                db_file = paths.db_path_for(raw_dir)
                try:
                    db_mtime = db_file.stat().st_mtime_ns
                except OSError:
                    db_mtime = 0
                tok_cache_key = f'{db_file}|{wt_clause}|{",".join(wt_params)}'
                cached_tok = self._project_tokens_cache.get(tok_cache_key)
                if cached_tok and cached_tok[0] == db_mtime and cached_tok[1] == len(measured_map):
                    project_total_tokens = cached_tok[2]
                else:
                    tok_where = "category = 'normal' AND session_id != 'ui-user-decisions'"
                    if wt_clause:
                        tok_where += f' AND {wt_clause}'
                    project_rows = conn.execute(
                        f'SELECT turn_uid, prompt_clean, answer_clean FROM turns WHERE {tok_where}',
                        wt_params,
                    )
                    project_total_tokens = 0
                    for row in project_rows:
                        m_use = measured_map.get(row['turn_uid'])
                        if m_use and m_use.get('exact') and isinstance(m_use.get('total_tokens'), int):
                            project_total_tokens += int(m_use['total_tokens'])
                        else:
                            project_total_tokens += estimate_tokens(row['prompt_clean']) + estimate_tokens(row['answer_clean'])
                    self._project_tokens_cache[tok_cache_key] = (db_mtime, len(measured_map), project_total_tokens)
            finally:
                conn.close()

        # Resolve resources with live existence check
        root = Path(project['root'])
        resources_out = []
        for res in project.get('resources') or []:
            rel = (res.get('path') or '').replace('\\', '/').strip()
            if not rel:
                continue
            fp = root / rel
            resources_out.append(
                {
                    'path': rel,
                    'label': res.get('label') or Path(rel).name,
                    'checked': bool(res.get('checked', True)),
                    'exists': fp.is_file(),
                    'size': fp.stat().st_size if fp.is_file() else 0,
                }
            )

        # Determine initial query for right-column explainable recall
        eval_query = (query or '').strip()
        selected_turn = None
        if focus_turn_uid:
            selected_turn = next((m for m in messages_out if m['turn_uid'] == focus_turn_uid), None)
        if selected_turn is None and messages_out:
            selected_turn = messages_out[-1]
        if not eval_query and selected_turn:
            eval_query = selected_turn['prompt']

        recall = self.explain_recall(
            project['id'],
            eval_query,
            current_session_id=active_sid,
            use_memory=True,
            memory_mode=memory_mode,
            budget_preset=budget_preset,
            task_intent=task_intent,
            view_overrides=view_overrides,
        )

        stale_alerts = []
        for d in decs:
            if d.get('status') == 'conflict':
                stale_alerts.append(f"决策冲突：{d.get('topic')}（{d.get('event_id')}）待裁定")
            for dep in d.get('dependencies') or []:
                if dep.get('status') in ('stale', 'conflict'):
                    stale_alerts.append(f"稿件「{dep.get('target_ref')}」前提已变更（关联 {d.get('event_id')}）")

        base_status = project.get('status', 'active')
        effective_status = 'attention' if stale_alerts else base_status
        session_tokens = sum(m['est_tokens'] for m in messages_out if m['session_id'] == active_sid)
        turn_tokens = selected_turn['est_tokens'] if selected_turn else 0

        # Build Main <-> Sub-project hierarchy for 1-click switching inside Workspace
        parent_id = project.get('parent_id') or ''
        main_id = parent_id or project['id']
        main_obj = next((p for p in state['projects'] if p['id'] == main_id), project)
        sub_objs = [p for p in state['projects'] if p.get('parent_id') == main_id]
        sub_objs.sort(key=lambda s: (s.get('code') or '99', s.get('name') or ''))
        hierarchy = {
            'is_subproject': bool(parent_id),
            'main_project': {
                'id': main_obj['id'],
                'name': main_obj['name'],
                'code': main_obj.get('code') or '00',
            },
            'subprojects': [
                {
                    'id': s['id'],
                    'name': s['name'],
                    'code': s.get('code') or '',
                    'window_tag': s.get('window_tag') or '',
                    'status': s.get('status') or 'active',
                }
                for s in sub_objs
            ],
        }

        return {
            'project': {
                'id': project['id'],
                'parent_id': parent_id,
                'code': project.get('code') or '',
                'window_tag': project.get('window_tag') or '',
                'name': project['name'],
                'root': project['root'],
                'data_dir': project['data_dir'],
                'template': project.get('template', '通用研究'),
                'status': base_status,
                'effective_status': effective_status,
                'status_label': STATUS_LABELS.get(effective_status, '进行中'),
                'active_agent': project.get('active_agent') or 'Antigravity',
                'active_model': project.get('active_model') or DEFAULT_AGENT_MODELS['Antigravity'][0],
                'reasoning_effort': project.get('reasoning_effort') or 'medium',
                'blocker': project.get('blocker', ''),
                'next_todo': project.get('next_todo', ''),
                'stale_alerts': stale_alerts,
                'resources': resources_out,
            },
            'hierarchy': hierarchy,
            'agent_catalog': self._build_agent_catalog(),
            'sessions': sessions_out,
            'active_session_id': active_sid,
            'focus_turn_uid': selected_turn['turn_uid'] if selected_turn else '',
            'messages': messages_out,
            'token_counter': {
                'turn_tokens': turn_tokens,
                'session_tokens': session_tokens,
                'injected_memory_tokens': recall['budget']['used_tokens'],
                'project_total_tokens': project_total_tokens,
                'mode': '估算 Token',
            },
            'global_rules': self._active_global_rules(state),
            'decisions': decs,
            'recall': recall,
            'deliverables': deliverables,
        }

    def _new_workspace(self, name: str) -> Path:
        root = self.data_dir / 'workspaces' / f'{_slugify(name)[:40]}-{uuid.uuid4().hex[:10]}'
        root.mkdir(parents=True)
        return root.resolve()

    @staticmethod
    def _project_engine(state, payload, parent=None):
        source = parent or next((p for p in state['projects'] if p['id'] == 'weavedesk'), {})
        agent = (payload.get('active_agent') or source.get('active_agent') or 'Antigravity').strip()
        if agent not in DEFAULT_AGENT_MODELS:
            agent = 'Antigravity'
        if source.get('active_agent') != agent:
            source = {}
        model = (payload.get('active_model') or source.get('active_model') or DEFAULT_AGENT_MODELS[agent][0]).strip()
        effort = str(payload.get('reasoning_effort', source.get('reasoning_effort', '')) or '').strip().lower()
        return agent, model, effort if effort in VALID_EFFORTS else ''

    def create_project(self, payload: dict) -> dict:
        name = (payload.get('name') or '').strip()
        if not name:
            raise ValueError('项目名称不能为空')
        state = self._load_state()

        parent_id = (payload.get('parent_id') or '').strip()
        parent_proj = None
        if parent_id:
            parent_proj = next((p for p in state['projects'] if p['id'] == parent_id and not p.get('parent_id')), None)
            if parent_proj is None:
                raise ValueError(f'找不到所属主项目：{parent_id}')

        code = (payload.get('code') or '').strip()
        if parent_proj and not code:
            existing_subs = [p for p in state['projects'] if p.get('parent_id') == parent_id]
            code = f'{len(existing_subs) + 1:02d}'

        raw_root = (payload.get('root') or '').strip()
        if raw_root:
            proj_root = Path(raw_root).expanduser().resolve()
        elif parent_proj:
            proj_root = Path(parent_proj['root']).resolve()
        else:
            proj_root = self._new_workspace(name)

        raw_data = (payload.get('data_dir') or '').strip()
        if raw_data:
            proj_data = Path(raw_data).expanduser().resolve()
        elif parent_proj:
            proj_data = Path(parent_proj['data_dir']).resolve()
        else:
            proj_data = proj_root / '.local-memory'

        display_name = name
        if parent_proj and code and not name.startswith(code):
            display_name = f'{code} {name}'

        window_tag = (payload.get('window_tag') or '').strip()
        if parent_proj and not window_tag:
            window_tag = f'{code}{name}' if code and not name.startswith(code) else name

        base_id = f"{parent_id}-sub-{_slugify(code or name)}" if parent_proj else _slugify(name)
        existing_ids = {p['id'] for p in state['projects']}
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f'{base_id}-{suffix}'
            suffix += 1

        status = payload.get('status', 'active')
        if status not in ('active', 'paused'):
            status = 'active'

        active_agent, active_model, effort = self._project_engine(state, payload, parent_proj)

        proj = {
            'id': pid,
            'parent_id': parent_id,
            'code': code,
            'window_tag': window_tag,
            'name': display_name,
            'root': str(proj_root),
            'data_dir': str(proj_data),
            'template': (payload.get('template') or (parent_proj.get('template') if parent_proj else '通用研究')).strip(),
            'status': status,
            'active_agent': active_agent,
            'active_model': active_model,
            'reasoning_effort': effort,
            'blocker': (payload.get('blocker') or '').strip(),
            'next_todo': (payload.get('next_todo') or '').strip(),
            'resources': (parent_proj.get('resources') if parent_proj else _default_resources_for(proj_root)),
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        state['projects'].append(proj)
        self._save_state(state)
        return proj

    def draft_project_from_idea(self, payload: dict) -> dict:
        idea = (payload.get('idea') or '').strip()
        if len(idea) < 2:
            raise ValueError('请多写几个字描述你的新想法')
        return distill_idea_summary(idea)

    def create_project_from_idea(self, payload: dict) -> dict:
        """Create an idea project and archive the confirmed plan with the original idea."""
        distilled = self.draft_project_from_idea(payload)
        idea = payload['idea'].strip()
        title = (payload.get('title') or distilled['title']).strip() or distilled['title']
        template = (payload.get('template') or distilled['template']).strip() or distilled['template']
        blocker = payload.get('blocker', distilled['blocker']).strip()
        next_todo = payload.get('next_todo', distilled['next_todo']).strip()
        distilled.update(
            title=title,
            template=template,
            blocker=blocker,
            next_todo=next_todo,
            reply=(
                f"已确认创建项目「{title}」。\n\n"
                f"• 项目方向：{template}\n"
                f"• 当前卡点：{blocker or '暂无'}\n"
                f"• 下一步待办：{next_todo or '暂无'}"
            ),
        )
        state = self._load_state()
        agent, model, effort = self._project_engine(state, payload)
        base_id = _slugify(title)
        existing_ids = {p['id'] for p in state['projects']}
        pid = base_id
        suffix = 2
        while pid in existing_ids:
            pid = f'{base_id}-{suffix}'
            suffix += 1

        # Store brand-new idea project's isolated memory safely under .local-memory/projects/<pid>
        proj_data = (self.data_dir / 'projects' / pid).resolve()
        selected_root = (payload.get('root') or '').strip()
        proj_root = Path(selected_root).expanduser().resolve() if selected_root else self._new_workspace(title)
        raw_dir = proj_data / 'raw'
        raw_dir.mkdir(parents=True, exist_ok=True)

        now_utc = dt.datetime.now(dt.timezone.utc)
        t1 = now_utc.strftime('%Y-%m-%dT%H:%M:%SZ')
        t2 = (now_utc + dt.timedelta(seconds=2)).strftime('%Y-%m-%dT%H:%M:%SZ')
        session_rows = {
            '1': [t1, '用户', idea],
            '2': [t2, '助手', distilled['reply']],
        }
        raw_file = raw_dir / 'agy-idea-kickoff.json'
        _write_json_atomic(raw_file, session_rows)
        links.build(raw_file, session_rows)
        store.sync_index(raw_dir)

        proj = {
            'id': pid,
            'parent_id': '',
            'code': '00',
            'window_tag': '',
            'name': title,
            'root': str(proj_root),
            'data_dir': str(proj_data),
            'template': distilled['template'],
            'status': 'active',
            'active_agent': agent,
            'active_model': model,
            'reasoning_effort': effort,
            'blocker': distilled['blocker'],
            'next_todo': distilled['next_todo'],
            'resources': [],
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        state['projects'].append(proj)
        self._save_state(state)

        return {
            'project': proj,
            'distilled': distilled,
            'session_id': 'agy-idea-kickoff',
            'turn_uid': 'agy-idea-kickoff#1',
        }

    def update_project(self, project_id: str, payload: dict) -> dict:
        state, proj = self._find_project(project_id)
        if 'name' in payload and str(payload['name']).strip():
            proj['name'] = str(payload['name']).strip()
        if 'status' in payload and payload['status'] in ('active', 'paused'):
            proj['status'] = payload['status']
        if 'active_agent' in payload and str(payload['active_agent']).strip() in DEFAULT_AGENT_MODELS:
            proj['active_agent'] = str(payload['active_agent']).strip()
        if 'active_model' in payload and str(payload['active_model']).strip():
            proj['active_model'] = str(payload['active_model']).strip()
        if 'reasoning_effort' in payload:
            raw_eff = str(payload['reasoning_effort'] or '').strip().lower()
            if raw_eff == '' or raw_eff in VALID_EFFORTS:
                proj['reasoning_effort'] = raw_eff
        if 'blocker' in payload:
            proj['blocker'] = str(payload['blocker'] or '').strip()
        if 'next_todo' in payload:
            proj['next_todo'] = str(payload['next_todo'] or '').strip()
        if 'resources' in payload and isinstance(payload['resources'], list):
            cleaned = []
            for item in payload['resources']:
                if not isinstance(item, dict):
                    continue
                p = str(item.get('path') or '').replace('\\', '/').strip()
                if not p:
                    continue
                cleaned.append(
                    {
                        'path': p,
                        'label': str(item.get('label') or Path(p).name).strip(),
                        'checked': bool(item.get('checked', True)),
                    }
                )
            proj['resources'] = cleaned
        proj['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return proj

    def get_turn_detail(self, project_id: str, turn_uid: str) -> dict:
        _, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        entry = store.get_entry(turn_uid, raw_dir)
        timeline = store.get_timeline(turn_uid, raw_dir, before=2, after=2) if 'error' not in entry else []
        return {'entry': entry, 'timeline': timeline}

    def read_project_file(self, project_id: str, rel_path: str, max_bytes: int = 120_000) -> dict:
        """Safely read a UTF-8 text file inside the project's root for inline sidebar preview."""
        _, project = self._find_project(project_id)
        clean = (rel_path or '').replace('\\', '/').strip().lstrip('/')
        if not clean or '..' in clean.split('/'):
            raise ValueError('非法文件路径')
        blocked_top = {'.git', '.local-memory', '.memory'}
        if clean.split('/')[0] in blocked_top:
            raise ValueError('禁止通过文件预览直接读取内部数据目录')

        root = Path(project['root']).resolve()
        target = (root / clean).resolve()
        if root not in target.parents and target != root:
            raise ValueError('文件路径超出当前项目根目录范围')
        if not target.is_file():
            raise KeyError(f'文件不存在：{clean}')

        st = target.stat()
        raw_bytes = target.read_bytes()
        truncated = len(raw_bytes) > max_bytes
        sample = raw_bytes[:max_bytes]
        if b'\x00' in sample[:4096]:
            return {
                'path': clean,
                'exists': True,
                'binary': True,
                'size': st.st_size,
                'updated_at': dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds'),
                'content': '（检测到二进制文件，暂不支持文本预览）',
                'truncated': False,
                'lines': 0,
            }
        text = store.redact(sample.decode('utf-8', errors='replace'))
        return {
            'path': clean,
            'exists': True,
            'binary': False,
            'size': st.st_size,
            'updated_at': dt.datetime.fromtimestamp(st.st_mtime).isoformat(timespec='seconds'),
            'content': text,
            'truncated': truncated,
            'lines': text.count('\n') + (1 if text else 0),
        }

    def _append_ui_user_evidence(self, raw_dir: Path, text: str) -> tuple[str, str]:
        """Append verbatim user decision statement to raw/ui-user-decisions.json for V0.5 hard audit."""
        raw_dir.mkdir(parents=True, exist_ok=True)
        ev_file = raw_dir / 'ui-user-decisions.json'
        rows = _safe_read_json(ev_file, {})
        if not isinstance(rows, dict):
            rows = {}
        now_utc = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')
        seq = len(rows) + 1
        msg_id = f"u_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}_{seq}"
        while msg_id in rows:
            seq += 1
            msg_id = f"u_{dt.datetime.now().strftime('%Y%m%d%H%M%S')}_{seq}"
        rows[msg_id] = [now_utc, '用户', text]
        _write_json_atomic(ev_file, rows)
        links.build(ev_file, rows)
        return 'raw/ui-user-decisions.json', msg_id

    def _next_decision_id(self, raw_dir: Path, prefix: str = 'DEC') -> str:
        today = dt.datetime.now().strftime('%Y%m%d')
        existing = {d['event_id'] for d in decisions.compute_states(raw_dir)}
        idx = 1
        while True:
            cand = f'{prefix}-{today}-{idx:02d}'
            if cand not in existing:
                return cand
            idx += 1

    def _bind_decision_deps(self, raw_dir: Path, decision_id: str, dep_refs_raw: str) -> None:
        if not dep_refs_raw:
            return
        parts = [p.strip() for p in re.split(r'[,，\n;；]+', dep_refs_raw) if p.strip()]
        for ref in parts:
            decisions.add_dependency(raw_dir, decision_id, 'draft', ref, 'WeaveDesk-UI-User')

    def create_user_decision(self, payload: dict) -> dict:
        project_id = (payload.get('project_id') or '').strip()
        _, project = self._find_project(project_id)
        topic = (payload.get('topic') or '').strip()
        summary = (payload.get('summary') or '').strip()
        quote = (payload.get('quote') or summary).strip()
        dep_refs = (payload.get('dep_refs') or '').strip()

        if not topic:
            raise ValueError('决策主题不能为空')
        if len(summary) < 4:
            raise ValueError('决策内容至少需要 4 个字符')
        if len(quote) < 4:
            quote = summary

        raw_dir = _raw_dir_for_project(project)
        raw_dir.mkdir(parents=True, exist_ok=True)
        ev_text = f'【用户在 WeaveDesk 界面确认决策】主题：{topic}｜内容：{quote}'
        source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
        event_id = self._next_decision_id(raw_dir, 'DEC')

        res = decisions.record_decision(
            raw_dir,
            event_id=event_id,
            topic=topic,
            actor='user',
            kind='confirmed',
            summary=summary,
            source_file=source_file,
            message_id=msg_id,
            quote=quote,
            recorded_by='WeaveDesk-UI-User',
        )
        self._bind_decision_deps(raw_dir, event_id, dep_refs)
        out = next((d for d in self._project_decisions(project) if d['event_id'] == event_id), res.get('decision', {}))
        return out

    def modify_user_decision(self, event_id: str, payload: dict) -> dict:
        project_id = (payload.get('project_id') or '').strip()
        _, project = self._find_project(project_id)
        raw_dir = _raw_dir_for_project(project)
        all_decs = decisions.compute_states(raw_dir)
        target = next((d for d in all_decs if d['event_id'] == event_id), None)
        if target is None:
            raise KeyError(f'找不到决策：{event_id}')

        action = (payload.get('action') or 'edit').strip().lower()
        dep_refs = (payload.get('dep_refs') or '').strip()

        if action == 'bind_dep':
            if target.get('kind') != 'confirmed' or target.get('actor') != 'user':
                raise ValueError('只能给已确认的用户决定绑定稿件依赖')
            if not dep_refs:
                raise ValueError('请填写要绑定的项目相对路径')
            self._bind_decision_deps(raw_dir, event_id, dep_refs)
            return next(d for d in self._project_decisions(project) if d['event_id'] == event_id)

        if action == 'retract':
            if target.get('status') != 'active' or target.get('kind') != 'confirmed':
                raise ValueError('仅支持撤回当前处于「现行」状态的用户决定')
            reason = (payload.get('summary') or f"撤回决定 {event_id}（{target['topic']}）").strip()
            if len(reason) < 4:
                reason = f"撤回决定 {event_id}"
            ev_text = f"【用户在 WeaveDesk 界面撤回决策】撤回 {event_id}（{target['topic']}）：{reason}"
            source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
            new_id = self._next_decision_id(raw_dir, 'RET')
            decisions.record_decision(
                raw_dir,
                event_id=new_id,
                topic=target['topic'],
                actor='user',
                kind='retracted',
                replaces=event_id,
                summary=reason,
                source_file=source_file,
                message_id=msg_id,
                quote=reason,
                recorded_by='WeaveDesk-UI-User',
            )
            return next(d for d in self._project_decisions(project) if d['event_id'] == new_id)

        # Default action: 'edit' (supersede active decision OR confirm/refine pending proposal)
        new_summary = (payload.get('summary') or '').strip()
        if len(new_summary) < 4:
            raise ValueError('修改后的决策内容至少需要 4 个字符')
        new_quote = (payload.get('quote') or new_summary).strip()
        if len(new_quote) < 4:
            new_quote = new_summary

        if target.get('kind') == 'confirmed' and target.get('status') == 'active':
            # Same-topic superseding revision keeps full V0.5 audit trail & auto-marks old bound drafts stale
            topic = target['topic']
            replaces = event_id
            ev_text = f'【用户在 WeaveDesk 界面修订决策】替代 {event_id}（{topic}）：{new_quote}'
        elif target.get('kind') in ('proposal', 'fact_unverified'):
            # Confirming an AI proposal creates a new active confirmed user decision
            topic = (payload.get('topic') or target['topic']).strip() or target['topic']
            replaces = ''
            ev_text = f'【用户在 WeaveDesk 界面拍板确认】基于 {event_id}（{topic}）：{new_quote}'
        else:
            raise ValueError(f"当前决策状态为「{DECISION_STATUS_LABELS.get(target.get('status', ''), target.get('status', ''))}」，不可直接修订，请基于最新现行决定修改或新建决定")

        source_file, msg_id = self._append_ui_user_evidence(raw_dir, ev_text)
        new_id = self._next_decision_id(raw_dir, 'DEC')
        decisions.record_decision(
            raw_dir,
            event_id=new_id,
            topic=topic,
            actor='user',
            kind='confirmed',
            replaces=replaces,
            summary=new_summary,
            source_file=source_file,
            message_id=msg_id,
            quote=new_quote,
            recorded_by='WeaveDesk-UI-User',
        )
        self._bind_decision_deps(raw_dir, new_id, dep_refs)
        return next(d for d in self._project_decisions(project) if d['event_id'] == new_id)

    # ==================== HARNESS EXECUTION & LOCAL CONFIG ====================

    def get_harness_config(self) -> dict:
        return {
            'harness': self.harness.get_public_config(),
            'agent_catalog': self._build_agent_catalog(),
        }

    def update_harness_config(self, payload: dict) -> dict:
        pub = self.harness.update_config(payload)
        return {
            'harness': pub,
            'agent_catalog': self._build_agent_catalog(force=True),
        }

    def test_harness_connection(self, provider: str, payload: dict | None = None) -> dict:
        from harness.adapters.cli import clear_cli_probe_cache

        body = payload if isinstance(payload, dict) else {}
        clear_cli_probe_cache()
        prov = (provider or '').strip()
        if prov.lower() in ('all', 'scan', 'cli'):
            catalog = self._build_agent_catalog(force=True)
            return {
                'ok': True,
                'provider': 'all',
                'agent_catalog': catalog,
                'harness': self.harness.get_public_config(),
                'detail': f'已完成全通道本机扫描（{sum(1 for a in catalog if a.get("can_execute"))}/{len(catalog)} 已就绪）',
            }
        res = self.harness.test_connection(
            prov,
            live=bool(body.get('live')),
            model=str(body.get('model') or ''),
            reasoning_effort=str(body.get('reasoning_effort') or ''),
            workspace_root=str(body.get('workspace_root') or ''),
            timeout=body.get('timeout'),
        )
        res['agent_catalog'] = self._build_agent_catalog(force=True)
        return res

    def _collect_checked_resources(self, project_id: str, project: dict, max_per_file: int = 2000, max_total: int = 6000) -> list[dict]:
        collected = []
        used = 0
        for res in project.get('resources') or []:
            if not res.get('checked', True):
                continue
            rel = (res.get('path') or '').strip()
            if not rel:
                continue
            try:
                info = self.read_project_file(project_id, rel, max_bytes=32_000)
            except Exception:
                continue
            if info.get('binary'):
                continue
            content = (info.get('content') or '').strip()
            if not content:
                continue
            remaining = max_total - used
            if remaining <= 0:
                break
            cap = min(max_per_file, remaining)
            if len(content) > cap:
                content = content[:cap].rstrip() + '\n…（已按上下文预算截断）'
            collected.append({'path': rel, 'content': content})
            used += len(content)
        return collected

    def _recent_session_history(self, project: dict, session_id: str, limit: int = 4) -> list[dict]:
        if not session_id:
            return []
        _, conn = self._open_memory(project)
        if conn is None:
            return []
        try:
            rows = conn.execute(
                """
                SELECT prompt_clean, answer_clean
                FROM turns
                WHERE session_id = ? AND category = 'normal'
                ORDER BY turn_seq DESC
                LIMIT ?
                """,
                (session_id, limit),
            ).fetchall()
        except sqlite3.OperationalError:
            return []
        finally:
            conn.close()

        history: list[dict] = []
        for r in reversed(rows):
            q = (r['prompt_clean'] or '').strip()
            a = (r['answer_clean'] or '').strip()
            if q:
                history.append({'role': 'user', 'content': q[:1200]})
            if a:
                history.append({'role': 'assistant', 'content': a[:1800]})
        return history

    def _claim_cli_session(self, project, req, persist, use_memory):
        """Consume a binding once. Only a completed archive can publish it again."""
        if not persist or not use_memory or req.agent not in ('Codex', 'DSH', 'Antigravity'):
            return None
        raw = _raw_dir_for_project(project)
        scope = [
            req.project_id,
            req.workspace_root,
            req.agent,
            req.model,
            req.reasoning_effort,
            req.system_prompt,
            req.global_rules,
            req.pinned_decisions,
            req.resources,
        ]
        key = hashlib.sha256(json.dumps(scope, sort_keys=True).encode()).hexdigest()
        if not re.fullmatch(r'wd-[a-zA-Z0-9._-]{3,80}', req.session_id):
            return key
        transcript = raw / f'{req.session_id}.json'
        binding = raw.parent / 'cli_sessions' / transcript.name
        if not binding.is_file() or not transcript.is_file():
            return key
        with paths.file_lock(raw.parent / '.bridge.lock'):
            saved = _safe_read_json(binding, {})
            binding.unlink(missing_ok=True)
            if isinstance(saved, dict) and saved.get('scope') == key and (
                saved.get('mtime') == transcript.stat().st_mtime_ns
            ):
                native_id = saved.get('id')
                if isinstance(native_id, str) and re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{1,127}', native_id):
                    req.native_session_id = native_id
        return key

    def _archive_chat_turn(
        self,
        project: dict,
        *,
        session_id: str,
        prompt: str,
        answer: str,
        agent: str,
        model: str,
        changed_files: list[str] | None = None,
        cli_scope: str | None = None,
        native_id: str = '',
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, str] | None:
        """Safely archive a real Harness chat turn (and verified changed_files) into .local-memory."""
        raw_dir = _raw_dir_for_project(project)
        raw_dir.mkdir(parents=True, exist_ok=True)

        # Never mutate external CLI raw logs (Codex / Antigravity / DSH); write only to wd-* sessions.
        clean_sid = (session_id or '').strip()
        if not re.fullmatch(r'wd-[a-zA-Z0-9._-]{3,80}', clean_sid):
            slug = re.sub(r'[^a-zA-Z0-9_-]+', '-', project.get('id') or 'project').strip('-')[:24] or 'project'
            clean_sid = f'wd-{slug}-{uuid.uuid4().hex}'

        raw_file = raw_dir / f'{clean_sid}.json'
        lock_file = raw_dir.parent / '.bridge.lock'
        now_utc = dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')

        safe_prompt = store.redact(prompt)
        safe_answer = store.redact(answer)
        wt = (project.get('window_tag') or '').strip()
        stored_prompt = f'[{wt}] {safe_prompt}' if (wt and not safe_prompt.startswith(f'[{wt}]')) else safe_prompt

        actual_turn_uid = ''
        with paths.file_lock(lock_file):
            rows = _safe_read_json(raw_file, {})
            if not isinstance(rows, dict):
                rows = {}
            next_idx = max((int(k) for k in rows if str(k).isdigit()), default=len(rows) - 1) + 1
            while str(next_idx) in rows:
                next_idx += 1
            u_key = str(next_idx)
            next_idx += 1
            while str(next_idx) in rows:
                next_idx += 1
            a_key = str(next_idx)

            rows[u_key] = [now_utc, '用户', stored_prompt]
            rows[a_key] = [now_utc, '助手', safe_answer]
            # Cancellation may arrive while waiting for the lock. Once writing
            # begins, finish the index, file links and usage for the same turn.
            if cancel_event is not None and cancel_event.is_set():
                return None
            _write_json_atomic(raw_file, rows)
            links.build(raw_file, rows)
            store.sync_index(raw_dir)

            conn = store.connect(raw_dir)
            try:
                row = conn.execute(
                    'SELECT turn_uid FROM turns WHERE session_id = ? ORDER BY turn_seq DESC LIMIT 1',
                    (clean_sid,),
                ).fetchone()
                actual_turn_uid = row['turn_uid'] if row else f'{clean_sid}#{u_key}'
                clean_files = [
                    str(f).replace('\\', '/').strip().lstrip('/')
                    for f in (changed_files or [])
                    if str(f).strip() and '..' not in str(f).replace('\\', '/').split('/')
                ]
                if clean_files:
                    conn.executemany(
                        'INSERT OR IGNORE INTO turn_files(turn_uid, path) VALUES (?, ?)',
                        ((actual_turn_uid, rel) for rel in clean_files),
                    )
                    conn.commit()
            finally:
                conn.close()

            binding = raw_dir.parent / 'cli_sessions' / raw_file.name
            if cli_scope and native_id:
                _write_json_atomic(binding, {
                    'scope': cli_scope, 'id': native_id, 'mtime': raw_file.stat().st_mtime_ns,
                })
            else:
                binding.unlink(missing_ok=True)

        return clean_sid, actual_turn_uid or f'{clean_sid}#{u_key}'

    def _prepare_memory_reader(self, payload, agent, prompt, use_memory):
        enabled = payload.get('memory_readback') is True and use_memory and not store.is_opt_out(prompt)
        if enabled and agent != 'Ollama':
            raise ValueError('自主回读目前支持本机 Ollama')
        return enabled

    def _attach_memory_reader(self, req, project, enabled):
        if enabled:
            req.memory_reader = readback.MemoryReader(
                _raw_dir_for_project(project), [m['turn_uid'] for m in req.recalled_memories],
                query=req.prompt,
            )
            for item in req.recalled_memories:
                item['tier'] += ' · turn_uid=' + item['turn_uid']

    def run_chat_turn(self, payload: dict) -> dict:
        project_id = (payload.get('project_id') or 'weavedesk').strip()
        _, project = self._find_project(project_id)

        prompt = str(payload.get('prompt') or payload.get('query') or '').strip()
        if not prompt:
            raise ValueError('提问内容不能为空')

        agent = str(payload.get('agent') or project.get('active_agent') or 'Ollama').strip()
        model = str(payload.get('model') or project.get('active_model') or '').strip()
        effort = (
            str(payload.get('reasoning_effort') or '').strip().lower()
            if 'reasoning_effort' in payload
            else str(project.get('reasoning_effort') or '').strip().lower()
        )
        session_id = str(payload.get('session_id') or '').strip()
        use_memory = bool(payload.get('use_memory', True))
        persist = bool(payload.get('persist', True))
        memory_mode = str(payload.get('memory_mode') or '')
        budget_preset = str(payload.get('budget_preset') or '')
        task_intent = str(payload.get('task_intent') or '')
        view_overrides = payload.get('view_overrides')
        readback_enabled = self._prepare_memory_reader(payload, agent, prompt, use_memory)

        recall = self.explain_recall(
            project_id,
            prompt,
            current_session_id=session_id,
            use_memory=use_memory,
            memory_mode='dynamic' if readback_enabled else memory_mode,
            budget_preset='compact' if readback_enabled else budget_preset,
            task_intent=task_intent,
            view_overrides=view_overrides,
        )
        recalled_memories: list[dict] = []
        if use_memory:
            for item in recall.get('hot') or []:
                recalled_memories.append(dict(item, tier='热记忆'))
            for item in recall.get('warm') or []:
                recalled_memories.append(dict(item, tier='温记忆'))

        resources = self._collect_checked_resources(project_id, project)
        history = self._recent_session_history(project, session_id, limit=4)

        req = RunRequest(
            prompt=prompt,
            agent=agent,
            model=model,
            project_id=project_id,
            session_id=session_id,
            workspace_root=str(project.get('root') or ''),
            reasoning_effort=effort,
            history=history,
            global_rules=recall.get('pinned_global_rules') or [],
            pinned_decisions=recall.get('pinned_decisions') or [],
            recalled_memories=recalled_memories,
            resources=resources,
            temperature=payload.get('temperature'),
            max_tokens=payload.get('max_tokens'),
            timeout=payload.get('timeout'),
            thinking=payload.get('thinking') if isinstance(payload.get('thinking'), bool) else None,
        )
        self._attach_memory_reader(req, project, readback_enabled)
        cli_scope = self._claim_cli_session(project, req, persist, use_memory)
        result = self.harness.run(req)

        saved_session_id = session_id
        turn_uid = f'live-{int(dt.datetime.now().timestamp() * 1000)}'
        usage_dict = result.usage.to_dict()
        if persist:
            saved_session_id, turn_uid = self._archive_chat_turn(
                project,
                session_id=session_id,
                prompt=prompt,
                answer=result.answer,
                agent=result.agent,
                model=result.model,
                changed_files=result.changed_files,
                cli_scope=cli_scope,
                native_id=result.raw_meta.get('native_session_id'),
            )
            if usage_dict.get('exact'):
                self._record_measured_usage(turn_uid, usage_dict, result.agent, result.model)
            if use_memory and recall.get('memory_mode') == 'dynamic':
                self._record_session_seen_levels(project, saved_session_id, recall)

        return self._format_chat_turn_response(
            project=project,
            prompt=prompt,
            result=result,
            recall=recall,
            resources=resources,
            saved_session_id=saved_session_id,
            turn_uid=turn_uid,
            persist=persist,
        )

    def _measured_usage_map(self, state: dict | None = None) -> dict[str, dict]:
        st = state if state is not None else self._load_state()
        raw = st.get('measured_usage')
        return raw if isinstance(raw, dict) else {}

    def _record_measured_usage(self, turn_uid: str, usage_dict: dict, agent: str, model: str) -> None:
        if not turn_uid or not usage_dict.get('exact'):
            return
        state = self._load_state()
        usage_map = state.setdefault('measured_usage', {})
        usage_map[turn_uid] = {
            'input_tokens': int(usage_dict.get('input_tokens') or 0),
            'output_tokens': int(usage_dict.get('output_tokens') or 0),
            'total_tokens': int(usage_dict.get('total_tokens') or 0),
            'exact': True,
            'agent': agent,
            'model': model,
            'recorded_at': dt.datetime.now().isoformat(timespec='seconds'),
        }
        self._save_state(state)

    def _format_chat_turn_response(
        self,
        *,
        project: dict,
        prompt: str,
        result,
        recall: dict,
        resources: list[dict],
        saved_session_id: str,
        turn_uid: str,
        persist: bool,
    ) -> dict:
        usage_dict = result.usage.to_dict()
        turn_entry = {
            'turn_uid': turn_uid,
            'session_id': saved_session_id,
            'created_at': dt.datetime.now().isoformat(timespec='seconds'),
            'source': f'{result.agent} / {result.model}',
            'window_tag': project.get('window_tag') or '实时对话',
            'prompt': store.redact(prompt),
            'answer': store.redact(result.answer),
            'reasoning': store.redact(result.reasoning) if result.reasoning else '',
            'files': list(result.changed_files),
            'est_tokens': usage_dict['total_tokens'],
            'token_exact': bool(usage_dict['exact']),
            'usage': usage_dict,
            'latency_ms': result.latency_ms,
            'persisted': persist,
        }
        return {
            'turn': turn_entry,
            'result': result.to_dict(),
            'recall': recall,
            'session_id': saved_session_id,
            'changed_files': list(result.changed_files),
            'resources_used': [r['path'] for r in resources],
            'token_counter': {
                'turn_tokens': usage_dict['total_tokens'],
                'input_tokens': usage_dict['input_tokens'],
                'output_tokens': usage_dict['output_tokens'],
                'exact': usage_dict['exact'],
                'injected_memory_tokens': recall.get('budget', {}).get('used_tokens', 0),
                'cache_read_tokens': int(result.raw_meta.get('cache_read_tokens') or 0),
                'resumed': bool(result.raw_meta.get('resumed')),
            },
        }

    def run_chat_turn_stream(self, payload: dict, cancel_event: threading.Event | None = None):
        """Yield structured SSE events (meta -> delta/reasoning/status -> done/cancelled)."""
        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''}
            return
        project_id = (payload.get('project_id') or 'weavedesk').strip()
        _, project = self._find_project(project_id)

        prompt = str(payload.get('prompt') or payload.get('query') or '').strip()
        if not prompt:
            raise ValueError('提问内容不能为空')

        agent = str(payload.get('agent') or project.get('active_agent') or 'Ollama').strip()
        model = str(payload.get('model') or project.get('active_model') or '').strip()
        effort = (
            str(payload.get('reasoning_effort') or '').strip().lower()
            if 'reasoning_effort' in payload
            else str(project.get('reasoning_effort') or '').strip().lower()
        )
        session_id = str(payload.get('session_id') or '').strip()
        use_memory = bool(payload.get('use_memory', True))
        persist = bool(payload.get('persist', True))
        memory_mode = str(payload.get('memory_mode') or '')
        budget_preset = str(payload.get('budget_preset') or '')
        task_intent = str(payload.get('task_intent') or '')
        view_overrides = payload.get('view_overrides')
        readback_enabled = self._prepare_memory_reader(payload, agent, prompt, use_memory)

        recall = self.explain_recall(
            project_id,
            prompt,
            current_session_id=session_id,
            use_memory=use_memory,
            memory_mode='dynamic' if readback_enabled else memory_mode,
            budget_preset='compact' if readback_enabled else budget_preset,
            task_intent=task_intent,
            view_overrides=view_overrides,
        )
        recalled_memories: list[dict] = []
        if use_memory:
            for item in recall.get('hot') or []:
                recalled_memories.append(dict(item, tier='热记忆'))
            for item in recall.get('warm') or []:
                recalled_memories.append(dict(item, tier='温记忆'))

        resources = self._collect_checked_resources(project_id, project)
        history = self._recent_session_history(project, session_id, limit=4)

        yield {
            'type': 'meta',
            'recall': recall,
            'resources_used': [r['path'] for r in resources],
            'agent': agent,
            'model': model,
        }

        req = RunRequest(
            prompt=prompt,
            agent=agent,
            model=model,
            project_id=project_id,
            session_id=session_id,
            workspace_root=str(project.get('root') or ''),
            reasoning_effort=effort,
            history=history,
            global_rules=recall.get('pinned_global_rules') or [],
            pinned_decisions=recall.get('pinned_decisions') or [],
            recalled_memories=recalled_memories,
            resources=resources,
            temperature=payload.get('temperature'),
            max_tokens=payload.get('max_tokens'),
            timeout=payload.get('timeout'),
            thinking=payload.get('thinking') if isinstance(payload.get('thinking'), bool) else None,
        )
        self._attach_memory_reader(req, project, readback_enabled)

        if cancel_event is not None and cancel_event.is_set():
            yield {'type': 'cancelled', 'partial': ''}
            return
        cli_scope = self._claim_cli_session(project, req, persist, use_memory)
        for ev in self.harness.run_stream(req, cancel_event=cancel_event):
            ev_type = ev.get('type')
            if ev_type == 'cancelled':
                yield ev
                return
            if cancel_event is not None and cancel_event.is_set():
                yield {'type': 'cancelled', 'partial': ''}
                return
            if ev_type in ('delta', 'reasoning', 'status', 'permission_auto', 'permission_request', 'permission_resolved'):
                yield ev
            elif ev_type == 'done':
                result = ev['result']
                saved_session_id = session_id
                turn_uid = f'live-{int(dt.datetime.now().timestamp() * 1000)}'
                usage_dict = result.usage.to_dict()
                if persist:
                    archived = self._archive_chat_turn(
                        project,
                        session_id=session_id,
                        prompt=prompt,
                        answer=result.answer,
                        agent=result.agent,
                        model=result.model,
                        changed_files=result.changed_files,
                        cli_scope=cli_scope,
                        native_id=result.raw_meta.get('native_session_id'),
                        cancel_event=cancel_event,
                    )
                    if archived is None:
                        yield {'type': 'cancelled', 'partial': result.answer}
                        return
                    saved_session_id, turn_uid = archived
                    if usage_dict.get('exact'):
                        self._record_measured_usage(turn_uid, usage_dict, result.agent, result.model)
                    if use_memory and recall.get('memory_mode') == 'dynamic':
                        self._record_session_seen_levels(project, saved_session_id, recall)
                done_payload = self._format_chat_turn_response(
                    project=project,
                    prompt=prompt,
                    result=result,
                    recall=recall,
                    resources=resources,
                    saved_session_id=saved_session_id,
                    turn_uid=turn_uid,
                    persist=persist,
                )
                done_payload['type'] = 'done'
                yield done_payload
                return

    def resolve_chat_permission(self, request_id: str, option_id: str) -> dict:
        return self.harness.resolve_permission(request_id, option_id)

    # ==================== VISUAL FILE PICKER, IMPORT & ONE-CLICK HOOKS ====================

    ALLOWED_IMPORT_EXTS = {
        '.md', '.markdown', '.txt', '.json', '.py', '.csv', '.yaml', '.yml',
        '.toml', '.html', '.css', '.js', '.ts', '.sql', '.log',
    }

    def list_project_files(self, project_id: str, q: str = '', limit: int = 200) -> dict:
        """List safe relative files inside project root for the visual resource picker."""
        _, project = self._find_project(project_id)
        root = Path(project['root']).resolve()
        mounted_set = {
            str(r.get('path') or '').replace('\\', '/').strip()
            for r in (project.get('resources') or [])
            if r.get('path')
        }
        q_low = (q or '').strip().lower()
        ignore_dirs = {'.git', '.local-memory', '.memory', '.worktrees', '__pycache__', '.venv', 'node_modules'}
        items = []
        if root.is_dir():
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in ignore_dirs and not d.startswith('.'))
                for fn in sorted(filenames):
                    if fn.startswith('.') or fn.endswith(('.pyc', '.sqlite', '.sqlite-wal', '.sqlite-shm')):
                        continue
                    fp = Path(dirpath) / fn
                    try:
                        st = fp.stat()
                    except OSError:
                        continue
                    rel = fp.relative_to(root).as_posix()
                    if q_low and q_low not in rel.lower():
                        continue
                    items.append(
                        {
                            'path': rel,
                            'name': fn,
                            'size': st.st_size,
                            'mounted': rel in mounted_set,
                        }
                    )
                    if len(items) >= limit:
                        break
                if len(items) >= limit:
                    break
        return {'project_id': project['id'], 'root': str(root), 'files': items}

    def import_project_file(self, payload: dict) -> dict:
        """Save an uploaded/dropped text file into <project_root>/resources/ and mount it."""
        project_id = (payload.get('project_id') or '').strip()
        state, project = self._find_project(project_id)
        raw_name = str(payload.get('filename') or '').strip()
        content = payload.get('content')
        if not raw_name or content is None:
            raise ValueError('文件名与文件内容不能为空')
        if not isinstance(content, str):
            raise ValueError('目前仅支持导入 UTF-8 文本类资料')
        if any(c in raw_name for c in ('/', '\\', '\x00')) or '..' in raw_name:
            raise ValueError('非法文件名，禁止包含路径分隔符或上级目录引用')
        safe_name = re.sub(r'[^a-zA-Z0-9\u4e00-\u9fff._ -]+', '_', raw_name).strip(' .')
        if not safe_name:
            raise ValueError('文件名无效')
        ext = Path(safe_name).suffix.lower()
        if ext not in self.ALLOWED_IMPORT_EXTS:
            raise ValueError(f'暂不支持导入 {ext or "无后缀"} 文件，请导入 Markdown / TXT / CSV / JSON / 代码等文本资料')
        encoded = content.encode('utf-8')
        if len(encoded) > 512 * 1024:
            raise ValueError('单份导入资料不能超过 512 KB')

        root = Path(project['root']).resolve()
        dest_dir = (root / 'resources').resolve()
        dest_dir.mkdir(parents=True, exist_ok=True)
        target = (dest_dir / safe_name).resolve()
        if dest_dir not in target.parents:
            raise ValueError('目标路径超出项目 resources 目录范围')
        target.write_bytes(encoded)
        rel_path = target.relative_to(root).as_posix()

        resources = list(project.get('resources') or [])
        existing = next((r for r in resources if str(r.get('path') or '').replace('\\', '/') == rel_path), None)
        if existing is not None:
            existing['checked'] = True
        else:
            resources.append({'path': rel_path, 'label': safe_name, 'checked': True})
        project['resources'] = resources
        project['updated_at'] = dt.datetime.now().isoformat(timespec='seconds')
        self._save_state(state)
        return {
            'path': rel_path,
            'label': safe_name,
            'size': len(encoded),
            'resources': resources,
        }

    def install_project_hooks(self, project_id: str, *, dry_run: bool = False) -> dict:
        """Reuse memory/setup_hooks.py directly to install Antigravity & Codex hooks for a project."""
        _, project = self._find_project(project_id)
        root = Path(project['root']).resolve()
        data_dir = Path(project['data_dir']).resolve()
        if not root.is_dir():
            raise ValueError(f'项目目录不存在：{root}')

        mem_root = str(BUNDLE_ROOT / 'memory')
        if mem_root not in sys.path:
            sys.path.insert(0, mem_root)
        import setup_hooks  # noqa: E402

        py_exe = sys.executable
        if getattr(sys, 'frozen', False):
            import shutil

            import subprocess

            if not setup_hooks.BRIDGE_SCRIPT.is_file() or BUNDLE_ROOT.name.startswith('_MEI'):
                raise ValueError('跨端钩子需要固定的脚本目录，请使用完整解压的桌面文件夹版。')
            py_exe = shutil.which('python3') or shutil.which('python')
            if py_exe:
                try:
                    probe = subprocess.run(
                        [py_exe, '-I', '-c', 'import sys; sys.exit(sys.version_info < (3, 9))'],
                        capture_output=True, timeout=5,
                    )
                    if probe.returncode:
                        py_exe = None
                except (OSError, subprocess.TimeoutExpired):
                    py_exe = None
            if not py_exe:
                raise ValueError('跨端钩子需要 Python 3.9 或更高版本。可取消勾选，继续使用织台内置记忆。')

        buf = io.StringIO()
        with redirect_stdout(buf):
            setup_hooks.install_hooks(root, data_dir, py_exe, dry_run=bool(dry_run))

        return {
            'ok': True,
            'dry_run': bool(dry_run),
            'project_id': project['id'],
            'project_root': str(root),
            'data_dir': str(data_dir),
            'agents_hook': str(root / '.agents' / 'hooks.json'),
            'codex_hook': str(root / '.codex' / 'hooks.json'),
            'output': buf.getvalue().strip(),
            'agent_catalog': self._build_agent_catalog(),
        }

    def _resolve_cli_onboarding_key(self, agent: str) -> str:
        cli_key = self.harness._cli_key(agent)
        if cli_key and cli_key in CLI_ONBOARDING_SPECS:
            return cli_key
        raise ValueError(f'暂不支持此 Harness 标识：{agent}')

    def install_cli_agent(self, agent: str = 'antigravity', *, open_login: bool = False) -> dict:
        """One-click install and auto-configure a supported local CLI Harness."""
        cli_key = self._resolve_cli_onboarding_key(agent)
        spec = CLI_ONBOARDING_SPECS[cli_key]
        label = spec['label']

        from harness.adapters.cli import clear_cli_probe_cache, discover_cli_binary  # noqa: E402

        pub_cfg = self.harness.get_public_config()
        cfg_cmd = str((pub_cfg.get('cli') or {}).get(cli_key, {}).get('command') or '').strip()
        existing = discover_cli_binary(spec['candidates'], cfg_cmd) if spec['candidates'] else cfg_cmd
        already_installed = bool(existing)
        install_output = ''

        if not existing:
            method = spec['install_method']
            if method == 'manual':
                raise HarnessError(
                    f'未在本机检测到 {label}。{spec["install_hint"]}',
                    code='cli_not_found',
                )

            import subprocess
            import tempfile

            if method == 'script':
                is_win = os.name == 'nt'
                url = (
                    'https://antigravity.google/cli/install.ps1'
                    if is_win
                    else 'https://antigravity.google/cli/install.sh'
                )
                suffix = '.ps1' if is_win else '.sh'
                try:
                    req = urllib.request.Request(url, headers={'User-Agent': 'WeaveDesk/0.2'})
                    with urllib.request.urlopen(req, timeout=30) as resp:
                        script_text = resp.read().decode('utf-8', errors='replace')
                except Exception as exc:
                    raise HarnessError(
                        f'下载 {label} 官方安装脚本失败（请检查网络连接）：{exc}',
                        code='cli_install_download_failed',
                    ) from exc

                with tempfile.TemporaryDirectory(prefix=f'wd-{cli_key}-install-') as tmp_dir:
                    script_path = Path(tmp_dir) / f'install{suffix}'
                    script_path.write_text(script_text, encoding='utf-8')
                    if is_win:
                        cmd = ['powershell', '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', str(script_path)]
                    else:
                        cmd = ['sh', str(script_path)]
                    try:
                        proc = subprocess.run(
                            cmd,
                            capture_output=True,
                            text=True,
                            encoding='utf-8',
                            errors='replace',
                            timeout=180,
                            shell=False,
                        )
                    except subprocess.TimeoutExpired as exc:
                        raise HarnessError(f'{label} 安装超时（>180s），请检查网络后重试', code='timeout') from exc
                    except OSError as exc:
                        raise HarnessError(f'无法启动 {label} 安装脚本：{exc}', code='cli_install_failed') from exc
            elif method == 'npm':
                npm_exe = discover_cli_binary(('npm', 'npm.cmd', 'npm.exe'), '')
                if not npm_exe:
                    raise HarnessError(
                        f'一键安装 {label} 需要 Node.js / npm（命令：`npm install -g {spec["npm_package"]}`）。请先安装 Node.js 或手动安装后点「重新扫描」。',
                        code='cli_install_failed',
                    )
                pkg = spec['npm_package']
                try:
                    proc = subprocess.run(
                        [npm_exe, 'install', '-g', pkg],
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=240,
                        shell=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise HarnessError(f'npm 安装 {pkg} 超时（>240s），请检查网络后重试', code='timeout') from exc
                except OSError as exc:
                    raise HarnessError(f'无法启动 npm 安装 {pkg}：{exc}', code='cli_install_failed') from exc
            elif method == 'pip':
                pkg = spec['pip_package']
                py_exe = sys.executable
                if getattr(sys, 'frozen', False):
                    py_exe = discover_cli_binary(('python', 'python3', 'py'), '')
                if not py_exe:
                    raise HarnessError(
                        f'一键安装 {label} 需要本机 Python / pip（命令：`pip install {pkg}`）。',
                        code='cli_install_failed',
                    )
                try:
                    proc = subprocess.run(
                        [py_exe, '-m', 'pip', 'install', '-U', pkg],
                        capture_output=True,
                        text=True,
                        encoding='utf-8',
                        errors='replace',
                        timeout=240,
                        shell=False,
                    )
                except subprocess.TimeoutExpired as exc:
                    raise HarnessError(f'pip 安装 {pkg} 超时（>240s），请检查网络后重试', code='timeout') from exc
                except OSError as exc:
                    raise HarnessError(f'无法启动 pip 安装 {pkg}：{exc}', code='cli_install_failed') from exc
            else:
                raise HarnessError(f'不支持的安装方式：{method}', code='cli_install_failed')

            install_output = ((proc.stdout or '') + '\n' + (proc.stderr or '')).strip()[-1200:]
            if proc.returncode != 0:
                raise HarnessError(
                    f'{label} 安装失败（退出码 {proc.returncode}）：{install_output or "请检查网络或权限"}',
                    code='cli_install_failed',
                )

            existing = discover_cli_binary(spec['candidates'], '')
            if not existing:
                raise HarnessError(
                    f'安装已完成，但暂未自动找到 {label} 可执行文件。请点「重新扫描」或手动填入路径。',
                    code='cli_not_found',
                )

        # Persist discovered executable into harness_config.json automatically
        clear_cli_probe_cache()
        updated_cfg = self.harness.update_config({'cli': {cli_key: {'command': existing}}})
        login_launched = False
        if open_login and cli_key not in ('aider', 'custom'):
            try:
                self._spawn_interactive_cli_terminal(existing, f'{label} 登录', args=spec.get('login_args') or [])
                login_launched = True
            except OSError:
                login_launched = False

        msg = (
            f'已检测到本机 {label} 并自动配置完成：{existing}'
            if already_installed
            else f'已一键安装并自动配置 {label}：{existing}（首次使用请点击「打开终端登录」完成账号授权）'
        )
        return {
            'ok': True,
            'agent': cli_key,
            'agent_id': spec['agent_id'],
            'executable': existing,
            'already_installed': already_installed,
            'needs_login': not already_installed and cli_key not in ('aider', 'custom'),
            'login_launched': login_launched,
            'message': msg,
            'output': install_output,
            'config': updated_cfg,
            'harness': self.harness.cli_statuses(),
            'agent_catalog': self._build_agent_catalog(force=True),
        }

    def _spawn_interactive_cli_terminal(self, executable: str, title: str, args: list[str] | None = None) -> None:
        import subprocess

        extra = [str(a) for a in (args or []) if str(a)]
        if os.name == 'nt':
            comspec = os.environ.get('COMSPEC') or 'cmd.exe'
            # Use `/k` so the user can read login output/URLs even if the CLI exits quickly.
            subprocess.Popen(
                [comspec, '/c', 'start', title, comspec, '/k', executable, *extra],
                shell=False,
            )
            return
        if sys.platform == 'darwin':
            if extra:
                import shlex

                cmdline = ' '.join(shlex.quote(x) for x in [executable, *extra])
                subprocess.Popen(
                    ['osascript', '-e', f'tell application "Terminal" to do script "{cmdline.replace(chr(34), chr(92) + chr(34))}"'],
                    shell=False,
                )
            else:
                subprocess.Popen(['open', '-a', 'Terminal', executable], shell=False)
            return
        raise OSError(f'当前系统暂不支持自动弹出终端窗口，请在终端手动运行 {Path(executable).name} 完成登录')

    def open_cli_login(self, agent: str = 'antigravity') -> dict:
        """Open a local interactive terminal running the installed CLI Harness so the user can sign in once."""
        cli_key = self._resolve_cli_onboarding_key(agent)
        spec = CLI_ONBOARDING_SPECS[cli_key]
        label = spec['label']

        from harness.adapters.cli import discover_cli_binary  # noqa: E402

        pub_cfg = self.harness.get_public_config()
        cfg_cmd = str((pub_cfg.get('cli') or {}).get(cli_key, {}).get('command') or '').strip()
        exe = discover_cli_binary(spec['candidates'], cfg_cmd) if spec['candidates'] else cfg_cmd
        if not exe:
            raise HarnessError(f'尚未在本机找到 {label}，请先安装或在向导中指定命令路径。', code='cli_not_found')
        try:
            self._spawn_interactive_cli_terminal(exe, f'{label} 登录', args=spec.get('login_args') or [])
        except OSError as exc:
            raise HarnessError(f'打开 {label} 登录终端失败：{exc}', code='cli_login_launch_failed') from exc
        return {
            'ok': True,
            'agent': cli_key,
            'executable': exe,
            'message': f'已弹出本机终端运行 {Path(exe).name}，完成登录后回到织台点击「测通」即可直接使用。',
        }
