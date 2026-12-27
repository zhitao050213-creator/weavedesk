"""Fallback model catalogs and CLI onboarding settings."""
import config as cfg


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
