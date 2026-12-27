"""Local CLI Harness adapters for Codex, DSH, and Antigravity.

Security & portability guarantees:
- Never uses shell=True (prevents command injection).
- Captures workspace file changes (changed_files) safely via before/after snapshots
  so WeaveDesk can record verified deliverables in memory.sqlite turn_files.
- Passes the selected model / reasoning effort to the real CLI invocation, validates
  it against the CLI's own catalog when available, and refuses silent fallbacks.
- Uses the least-privilege permission path for every provider (workspace-scoped
  read allowance for Antigravity, workspace-write sandbox for Codex, the shipped
  non-interactive DSH headless profile with workspace-write permissions).
"""
from __future__ import annotations

import shutil
import subprocess
from .cli_runtime import (
    IGNORED_DIRS,
    _PROBE_CACHE,
    _PROBE_LOCK,
    _PROBE_TTL_SECONDS,
    _HEALTH_TTL_SECONDS,
    clear_cli_probe_cache,
    _common_extra_dirs,
    discover_cli_binary,
    _wrap_command_for_os,
    _one_line,
    _cli_utf8_env,
    _win_creationflags,
    _run_probe,
    _cached_probe,
    CLIInvocation,
    _require_workspace,
    _snapshot_workspace,
    _diff_snapshots,
    _json_event,
    _supports_option,
    _cleanup_temp_dir,
    _safe_temp_dir,
    _windows_job,
    _stop_process,
    _read_cli,
)
from .cli_catalog import (
    ANTIGRAVITY_ALLOWED_EFFORTS,
    DSH_ALLOWED_EFFORTS,
    DSH_DEFAULT_MODEL,
    DSH_DEFAULT_EFFORT,
    DSH_MODEL_IDS,
    DSH_PROVIDER,
    CODEX_SANDBOX_MODE,
    DSH_PERMISSION_MODE,
    _parse_antigravity_models_output,
    discover_antigravity_models,
    _parse_antigravity_family,
    antigravity_model_families,
    _clean_antigravity_family_label,
    antigravity_catalog_details,
    codex_catalog_details,
    resolve_antigravity_selection,
    _parse_codex_models_payload,
    discover_codex_models,
    resolve_codex_selection,
    resolve_dsh_selection,
    _dsh_home,
    _env_file_has_deepseek_key,
    dsh_credentials_available,
)
from .cli_base import CLIAdapter
from .cli_providers.codex import CodexCLIAdapter
from .cli_providers.antigravity import _parse_agy_json, AntigravityCLIAdapter
from .cli_providers.dsh import DSHCLIAdapter
from .cli_providers.other import (
    _parse_json_object,
    _probe_version_health,
    ClaudeCodeCLIAdapter,
    GeminiCLIAdapter,
    OpenCodeCLIAdapter,
    AiderCLIAdapter,
    CustomCLIAdapter,
)
