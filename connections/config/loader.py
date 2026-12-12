from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

from bigcode.connections.config.hook_loader import HookConfigError, load_hooks
from bigcode.connections.resources import ensure_default_resources
from bigcode.connections.config.plugin_loader import load_plugins
from bigcode.coding.sandbox.models import (
    FilesystemSandboxConfig,
    NetworkSandboxConfig,
    SandboxConfig,
    SandboxDependencyCheck,
)
from bigcode.coding.tools.permissions import PermissionRule, ToolPermissionContext, parse_permission_rule_string
from bigcode.models.ids import project_id_for_path
from bigcode.connections.storage.jsonio import read_json_file
from bigcode.engine.jsonutil import deep_merge

from bigcode.coding.config import CompactConfig, McpServerConfig, ModelCapabilities, ResolvedModel, RuntimeConfig


_NAME_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_MODEL_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]{1,128}$")
_ENV_VAR_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def find_repo_root(cwd: Path) -> Path:
    cur = cwd.resolve(strict=True)
    for path in [cur, *cur.parents]:
        if (path / ".git").exists():
            return path
    return cur


def load_runtime_config(
    cwd: Path | str,
    *,
    cli_overrides: dict[str, Any] | None = None,
    env: dict[str, str] | None = None,
) -> RuntimeConfig:
    env = env or os.environ
    cwd_path = Path(cwd).resolve(strict=True)
    team_repo_override = env.get("BIGCODE_TEAM_REPO_ROOT", "").strip()
    repo_root = Path(team_repo_override).resolve(strict=False) if team_repo_override else find_repo_root(cwd_path)
    home = Path(env.get("BIGCODE_HOME", str(Path.home() / ".bigcode"))).expanduser()
    ensure_default_resources(home)
    team_project_state_override = env.get("BIGCODE_TEAM_PROJECT_STATE_DIR", "").strip()
    project_state_dir = (
        Path(team_project_state_override).resolve(strict=False)
        if team_project_state_override
        else home / "projects" / project_id_for_path(repo_root)
    )

    roots = _dedupe_existing(
        [
            home,
            repo_root / ".bigcode",
            cwd_path / ".bigcode",
        ]
    )
    errors: list[str] = []

    settings = _load_layered_json(roots, "settings.json", errors)
    settings_local = _load_layered_json(roots, "settings.local.json", errors)
    if settings_local:
        settings = deep_merge(settings, settings_local)
    models_json = _load_layered_json(roots, "models.json", errors)
    mcp_json = _load_layered_json(roots, "mcp.json", errors)
    cli_overrides = cli_overrides or {}

    if cli_overrides:
        settings = deep_merge(settings, cli_overrides)

    plugin_roots = _dedupe_paths([root / "plugin" for root in roots])
    plugin_registry = load_plugins(plugin_roots)
    errors.extend(plugin_registry.errors)

    permission_context = _parse_permissions(settings.get("permissions") or {}, errors)
    raw_hooks = _load_layered_hooks(roots, errors)
    for plugin in plugin_registry.plugins:
        raw_hooks.extend(plugin.hooks)
    hooks = _parse_hooks(raw_hooks, errors)
    workspace_roots = _resolve_workspace_roots(cwd_path, settings.get("workspace_roots") or [], errors)
    compact_config = _parse_compact_config(settings.get("compact") or {}, errors)

    models, model_errors = _parse_models(models_json)
    errors.extend(model_errors)
    default_model_ref = (
        cli_overrides.get("default_model")
        or env.get("BIGCODE_MODEL")
        or settings.get("default_model")
        or models_json.get("default_model")
        or (models_json.get("defaults") or {}).get("model")
    )
    if default_model_ref and default_model_ref not in models:
        errors.append(f"default model {default_model_ref!r} is not present in models registry")
    elif default_model_ref and models[default_model_ref].context_window is None:
        errors.append(f"default model {default_model_ref!r} has no context_window; compact will use 128000")

    mcp_settings = deep_merge(settings.get("bigcode", {}).get("mcp", {}) or {}, mcp_json.get("bigcode", {}).get("mcp", {}) or {})
    mcp_enabled = bool(mcp_settings.get("enabled", True))
    mcp_servers = _parse_mcp_servers(mcp_json.get("mcpServers") or {}, errors)
    _merge_plugin_mcp_servers(mcp_servers, plugin_registry.plugins, errors)

    plan_dir = Path(settings.get("plan", {}).get("default_dir", ".bigcode/plans"))
    if not plan_dir.is_absolute():
        plan_dir = cwd_path / plan_dir
    plan_dir = plan_dir.resolve(strict=False)

    skill_roots = _dedupe_paths(
        [
            home / "skills",
            Path("/home/qt/.agents/skills"),
            repo_root / ".bigcode" / "skills",
            cwd_path / ".bigcode" / "skills",
        ]
    )
    agent_roots = _dedupe_paths(
        [
            home / "agents",
            repo_root / ".bigcode" / "agents",
            cwd_path / ".bigcode" / "agents",
        ]
    )
    instruction_paths = _instruction_paths(home, repo_root, cwd_path)

    task_default = env.get("BIGCODE_TASK_LIST_ID") or settings.get("tasks", {}).get("default_task_list_id")

    sandbox_config = _parse_sandbox_settings(settings.get("sandbox") or {}, errors)
    worktree_symlink_directories = _parse_worktree_symlink_directories(settings.get("worktree") or {}, errors)
    subagent_settings = settings.get("subagents") or {}
    if not isinstance(subagent_settings, dict):
        errors.append("subagents settings must be an object; using defaults")
        subagent_settings = {}
    enable_verification_agent = bool(subagent_settings.get("enable_verification_agent", False))

    return RuntimeConfig(
        cwd=cwd_path,
        repo_root=repo_root,
        bigcode_home=home,
        project_state_dir=project_state_dir,
        config_roots=roots,
        default_model_ref=default_model_ref,
        models=models,
        workspace_roots=workspace_roots,
        permission_context=permission_context,
        hooks=hooks,
        mcp_servers=mcp_servers,
        mcp_enabled=mcp_enabled,
        skill_roots=skill_roots,
        agent_roots=agent_roots,
        plugin_roots=plugin_roots,
        plugin_reports=plugin_registry.reports,
        plugin_skills=[skill for plugin in plugin_registry.plugins for skill in plugin.skills],
        plugin_agents=[agent for plugin in plugin_registry.plugins for agent in plugin.agents],
        instruction_paths=instruction_paths,
        enable_verification_agent=enable_verification_agent,
        plan_default_dir=plan_dir,
        compact=compact_config,
        sandbox_config=sandbox_config,
        worktree_symlink_directories=worktree_symlink_directories,
        task_default_list_id=task_default,
        config_errors=errors,
        team_repo_root_override=Path(team_repo_override).resolve(strict=False) if team_repo_override else None,
        team_project_state_dir_override=Path(team_project_state_override).resolve(strict=False) if team_project_state_override else None,
    )


def _load_layered_json(roots: list[Path], filename: str, errors: list[str]) -> dict[str, Any]:
    merged: dict[str, Any] = {}
    for root in roots:
        data, error = read_json_file(root / filename)
        if error:
            errors.append(error)
        if data:
            merged = deep_merge(merged, data)
    return merged


def _load_layered_hooks(roots: list[Path], errors: list[str]) -> list[dict[str, Any]]:
    hooks: list[dict[str, Any]] = []
    for root in roots:
        for filename in ("settings.json", "settings.local.json"):
            data, error = read_json_file(root / filename)
            if error:
                errors.append(error)
                continue
            if not data or "hooks" not in data:
                continue
            raw_hooks = data.get("hooks")
            if raw_hooks is None:
                continue
            if not isinstance(raw_hooks, list):
                errors.append(f"{root / filename}: hooks must be a list")
                continue
            hooks.extend(raw_hooks)
    return hooks


def _parse_hooks(raw_hooks: list[dict[str, Any]], errors: list[str]) -> list[Any]:
    try:
        return load_hooks(raw_hooks)
    except HookConfigError as exc:
        errors.append(f"hooks: {exc}")
        return []


def _dedupe_existing(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        try:
            resolved = path.expanduser().resolve(strict=False)
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        out.append(resolved)
    return out


def _dedupe_paths(paths: list[Path]) -> list[Path]:
    seen: set[Path] = set()
    out: list[Path] = []
    for path in paths:
        resolved = path.expanduser().resolve(strict=False)
        if resolved not in seen:
            seen.add(resolved)
            out.append(resolved)
    return out


def _resolve_workspace_roots(cwd: Path, configured: list[Any], errors: list[str]) -> list[Path]:
    roots = [cwd]
    for item in configured:
        try:
            roots.append(Path(str(item)).expanduser().resolve(strict=True))
        except Exception as exc:
            errors.append(f"workspace root {item!r} is invalid: {exc}")
    return _dedupe_paths(roots)


def _parse_worktree_symlink_directories(data: dict[str, Any], errors: list[str]) -> list[str]:
    if not isinstance(data, dict):
        errors.append("worktree settings must be an object; using defaults")
        return []
    raw = data.get("symlinkDirectories") or []
    if not isinstance(raw, list):
        errors.append("worktree.symlinkDirectories must be a list of strings; using []")
        return []
    out: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            errors.append(f"worktree.symlinkDirectories item {item!r} is invalid; skipping")
            continue
        value = item.strip().strip("/")
        if value in {".", ".."} or ".." in Path(value).parts:
            errors.append(f"worktree.symlinkDirectories item {item!r} must not contain '..'; skipping")
            continue
        out.append(value)
    return list(dict.fromkeys(out))


def _parse_permissions(data: dict[str, Any], errors: list[str]) -> ToolPermissionContext:
    mode = data.get("mode", "default")
    if mode not in {"default", "acceptEdits", "plan", "bypassPermissions", "dontAsk", "auto"}:
        errors.append(f"invalid permission mode {mode!r}; using default")
        mode = "default"

    def rules(key: str) -> list[PermissionRule]:
        parsed: list[PermissionRule] = []
        for raw in data.get(key) or []:
            behavior = _behavior_for_key(key)
            if isinstance(raw, str):
                parsed.append(parse_permission_rule_string(raw, behavior, source="config"))
            elif isinstance(raw, dict):
                tool_name = str(raw.get("tool_name") or raw.get("tool") or "*")
                parsed.append(
                    PermissionRule(
                        tool_name=tool_name,
                        behavior=raw.get("behavior") or behavior,
                        pattern=raw.get("pattern"),
                        source="config",
                        reason=str(raw.get("reason") or ""),
                    )
                )
        return parsed

    return ToolPermissionContext(
        mode=mode,
        always_allow=[*rules("allow"), *rules("always_allow")],
        always_deny=[*rules("deny"), *rules("always_deny")],
        always_ask=[*rules("ask"), *rules("always_ask")],
        should_avoid_permission_prompts=bool(data.get("should_avoid_permission_prompts", False)),
    )


def _parse_compact_config(data: dict[str, Any], errors: list[str]) -> CompactConfig:
    defaults = CompactConfig()
    if not isinstance(data, dict):
        errors.append("compact settings must be an object; using defaults")
        return defaults

    def boolean(name: str) -> bool:
        value = data.get(name, getattr(defaults, name))
        if isinstance(value, bool):
            return value
        errors.append(f"compact.{name} must be a boolean; using default")
        return getattr(defaults, name)

    def ratio(name: str) -> float:
        value = data.get(name, getattr(defaults, name))
        if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < float(value) < 1:
            return float(value)
        errors.append(f"compact.{name} must be between 0 and 1; using default")
        return getattr(defaults, name)

    def positive_int(name: str) -> int:
        value = data.get(name, getattr(defaults, name))
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            return value
        errors.append(f"compact.{name} must be a positive integer; using default")
        return getattr(defaults, name)

    config = CompactConfig(
        time_microcompact_enabled=boolean("time_microcompact_enabled"),
        time_microcompact_gap_minutes=positive_int("time_microcompact_gap_minutes"),
        time_microcompact_keep_recent=positive_int("time_microcompact_keep_recent"),
        snip_enabled=boolean("snip_enabled"),
        snip_trigger_ratio=ratio("snip_trigger_ratio"),
        snip_target_ratio=ratio("snip_target_ratio"),
        snip_min_messages=positive_int("snip_min_messages"),
        snip_min_tokens=positive_int("snip_min_tokens"),
        micro_trigger_ratio=ratio("micro_trigger_ratio"),
        context_collapse_enabled=boolean("context_collapse_enabled"),
        collapse_trigger_ratio=ratio("collapse_trigger_ratio"),
        collapse_target_ratio=ratio("collapse_target_ratio"),
        collapse_min_tokens_saved=positive_int("collapse_min_tokens_saved"),
        collapse_max_spans_per_pass=positive_int("collapse_max_spans_per_pass"),
        fast_trigger_ratio=ratio("fast_trigger_ratio"),
        auto_compact_enabled=boolean("auto_compact_enabled"),
        auto_keep_tokens=positive_int("auto_keep_tokens"),
        auto_min_keep_messages=positive_int("auto_min_keep_messages"),
        auto_max_failures=positive_int("auto_max_failures"),
        protected_tail_messages=positive_int("protected_tail_messages"),
        protected_tail_tokens=positive_int("protected_tail_tokens"),
        summary_max_tokens=positive_int("summary_max_tokens"),
        summary_min_tokens=positive_int("summary_min_tokens"),
        summary_output_ratio=ratio("summary_output_ratio"),
        safety_margin_min_tokens=positive_int("safety_margin_min_tokens"),
        safety_margin_max_tokens=positive_int("safety_margin_max_tokens"),
        safety_margin_ratio=ratio("safety_margin_ratio"),
        working_reserve_tokens=positive_int("working_reserve_tokens"),
        auto_keep_files=positive_int("auto_keep_files"),
        auto_keep_conversations=positive_int("auto_keep_conversations"),
    )
    if not (0 < config.snip_trigger_ratio < config.micro_trigger_ratio < config.collapse_trigger_ratio < config.fast_trigger_ratio < 1):
        errors.append("compact trigger ratios must increase: snip < micro < collapse < fast < 1.0; using defaults")
        config = CompactConfig(
            **{
                **config.__dict__,
                "snip_trigger_ratio": defaults.snip_trigger_ratio,
                "micro_trigger_ratio": defaults.micro_trigger_ratio,
                "collapse_trigger_ratio": defaults.collapse_trigger_ratio,
                "fast_trigger_ratio": defaults.fast_trigger_ratio,
            }
        )
    if config.snip_target_ratio >= config.snip_trigger_ratio:
        errors.append("compact.snip_target_ratio must be lower than snip_trigger_ratio; using defaults")
        config = CompactConfig(**{**config.__dict__, "snip_target_ratio": defaults.snip_target_ratio, "snip_trigger_ratio": defaults.snip_trigger_ratio})
    if config.collapse_target_ratio >= config.collapse_trigger_ratio:
        errors.append("compact.collapse_target_ratio must be lower than collapse_trigger_ratio; using defaults")
        config = CompactConfig(**{**config.__dict__, "collapse_target_ratio": defaults.collapse_target_ratio, "collapse_trigger_ratio": defaults.collapse_trigger_ratio})
    return config


def _behavior_for_key(key: str) -> str:
    if key.endswith("allow"):
        return "allow"
    if key.endswith("deny"):
        return "deny"
    return "ask"


def _parse_models(data: dict[str, Any]) -> tuple[dict[str, ResolvedModel], list[str]]:
    errors: list[str] = []
    out: dict[str, ResolvedModel] = {}
    providers = data.get("providers") or {}
    if not isinstance(providers, dict):
        return out, ["models.json providers must be an object"]

    provider_infos: dict[str, dict[str, Any]] = {}
    for provider_name, provider in providers.items():
        info = _parse_provider_info(str(provider_name), provider, errors)
        if info is not None:
            provider_infos[str(provider_name)] = info

    for provider_name, info in provider_infos.items():
        models = info["raw"].get("models") or {}
        if not models:
            continue
        if not isinstance(models, dict):
            errors.append(f"provider {provider_name!r}: models must be an object")
            continue
        for model_key, model in models.items():
            if not _MODEL_KEY_RE.match(str(model_key)):
                errors.append(f"provider {provider_name!r}: invalid model key {model_key!r}")
                continue
            if not isinstance(model, dict):
                errors.append(f"provider {provider_name!r}: model {model_key!r} must be an object")
                continue
            ref = f"{provider_name}:{model_key}"
            out[ref] = _resolved_model_from_parts(ref, provider_name, str(model_key), model, info)

    top_models = data.get("models") or {}
    if top_models:
        if not isinstance(top_models, dict):
            errors.append("models.json models must be an object")
        else:
            for model_ref, model in top_models.items():
                if not _MODEL_KEY_RE.match(str(model_ref)):
                    errors.append(f"invalid model ref {model_ref!r}")
                    continue
                if not isinstance(model, dict):
                    errors.append(f"model {model_ref!r} must be an object")
                    continue
                provider_name = str(model.get("provider") or "")
                if not provider_name:
                    errors.append(f"model {model_ref!r}: provider is required")
                    continue
                info = provider_infos.get(provider_name)
                if info is None:
                    errors.append(f"model {model_ref!r}: provider {provider_name!r} is not configured")
                    continue
                out[str(model_ref)] = _resolved_model_from_parts(str(model_ref), provider_name, str(model_ref), model, info)
    return out, errors


def _parse_provider_info(provider_name: str, provider: Any, errors: list[str]) -> dict[str, Any] | None:
    if not _NAME_RE.match(provider_name):
        errors.append(f"invalid provider name {provider_name!r}")
        return None
    if not isinstance(provider, dict):
        errors.append(f"provider {provider_name!r} must be an object")
        return None

    protocol = provider.get("protocol")
    provider_type = provider.get("type", "claude-compatible")
    if protocol is None:
        if provider_type == "openai-compatible":
            errors.append(f"provider {provider_name!r}: type 'openai-compatible' is deprecated; treating as anthropic protocol")
            provider_type = "claude-compatible"
        if provider_type != "claude-compatible":
            errors.append(f"provider {provider_name!r}: unsupported type {provider_type!r}")
            return None
        protocol = "anthropic"
    if protocol not in {"anthropic", "openai"}:
        errors.append(f"provider {provider_name!r}: unsupported protocol {protocol!r}")
        return None

    base_url = provider.get("base_url")
    if not isinstance(base_url, str) or not base_url.startswith(("http://", "https://")):
        errors.append(f"provider {provider_name!r}: invalid base_url")
        return None

    headers = dict(provider.get("default_headers") or {})
    anthropic_version = provider.get("anthropic_version")
    if anthropic_version and "anthropic-version" not in {key.lower() for key in headers}:
        headers["anthropic-version"] = str(anthropic_version)

    return {
        "raw": provider,
        "protocol": str(protocol),
        "provider_type": str(provider_type if protocol == "anthropic" else protocol),
        "base_url": base_url.rstrip("/"),
        "api_key_env": _parse_api_key_env(provider_name=provider_name, raw=provider.get("api_key_env"), errors=errors),
        "default_headers": headers,
    }


def _resolved_model_from_parts(
    ref: str,
    provider_name: str,
    model_key: str,
    model: dict[str, Any],
    provider_info: dict[str, Any],
) -> ResolvedModel:
    caps = model.get("capabilities") or {}
    model_id = str(model.get("id") or model.get("model") or model_key)
    max_output_tokens = model.get("max_output_tokens", model.get("max_tokens"))
    return ResolvedModel(
        ref=ref,
        provider=provider_name,
        model_key=model_key,
        model_id=model_id,
        base_url=provider_info["base_url"],
        api_key_env=provider_info["api_key_env"],
        protocol=provider_info["protocol"],
        default_headers=dict(provider_info["default_headers"]),
        capabilities=ModelCapabilities(
            supports_images=bool(caps.get("supports_images", False)),
            supports_tools=bool(caps.get("supports_tools", True)),
            supports_parallel_tool_calls=bool(caps.get("supports_parallel_tool_calls", False)),
            supports_thinking=bool(caps.get("supports_thinking", False)),
        ),
        context_window=model.get("context_window"),
        max_output_tokens=max_output_tokens if isinstance(max_output_tokens, int) else None,
        temperature=_float_or_none(model.get("temperature")),
        thinking=bool(model.get("thinking", False)),
        provider_type=provider_info["provider_type"],
    )


def _parse_api_key_env(*, provider_name: str, raw: Any, errors: list[str]) -> str | None:
    if raw is None:
        return None
    if not isinstance(raw, str):
        errors.append(f"provider {provider_name!r}: api_key_env must be an environment variable name")
        return None
    if not _ENV_VAR_RE.match(raw):
        if _looks_like_secret(raw):
            errors.append(
                f"provider {provider_name!r}: api_key_env looks like a plaintext token; "
                "store the token in the environment and put only the variable name in models.json"
            )
        else:
            errors.append(f"provider {provider_name!r}: api_key_env must be an environment variable name")
        return None
    return raw


def _looks_like_secret(value: str) -> bool:
    lowered = value.lower()
    if lowered.startswith(("sk-", "tp-", "ak-", "pk-")):
        return True
    return len(value) >= 24 and any(ch.isdigit() for ch in value) and any(ch.isalpha() for ch in value)


def _float_or_none(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return float(value)
    return None


def _parse_mcp_servers(data: dict[str, Any], errors: list[str]) -> dict[str, McpServerConfig]:
    out: dict[str, McpServerConfig] = {}
    if not isinstance(data, dict):
        errors.append("mcpServers must be an object")
        return out
    for name, cfg in data.items():
        if not _NAME_RE.match(str(name)):
            errors.append(f"invalid MCP server name {name!r}")
            continue
        if not isinstance(cfg, dict):
            errors.append(f"MCP server {name!r} must be an object")
            continue
        out[str(name)] = McpServerConfig(name=str(name), config=cfg, enabled=bool(cfg.get("enabled", True)))
    return out


def _merge_plugin_mcp_servers(mcp_servers: dict[str, McpServerConfig], plugins: list[Any], errors: list[str]) -> None:
    for plugin in plugins:
        for name, cfg in plugin.mcp_servers.items():
            if name in mcp_servers:
                errors.append(f"plugin {plugin.name!r}: MCP server {name!r} skipped because it is already configured")
                continue
            mcp_servers[name] = McpServerConfig(name=name, config=cfg, enabled=bool(cfg.get("enabled", True)))


def _instruction_paths(home: Path, repo_root: Path, cwd: Path) -> list[Path]:
    paths = [
        repo_root / "BIGCODE.md",
        repo_root / ".bigcode" / "BIGCODE.md",
        home / "BIGCODE.md",
    ]
    return _dedupe_paths(paths)




def _parse_sandbox_settings(data: dict[str, Any], errors: list[str]) -> SandboxConfig | None:
    if not isinstance(data, dict):
        return None

    enabled = _sandbox_bool(data, "enabled", True, errors)
    if not enabled:
        return SandboxConfig(enabled=False)

    auto_allow = _sandbox_bool(data, "auto_allow_bash_if_sandboxed", False, errors)
    allow_unsandboxed = _sandbox_bool(data, "allow_unsandboxed_commands", True, errors)
    fail_if_unavailable = _sandbox_bool(data, "fail_if_unavailable", False, errors)
    enable_weaker_nested = _sandbox_bool(data, "enable_weaker_nested_sandbox", False, errors)

    network_raw = data.get("network") or {}
    network = NetworkSandboxConfig(
        allowed_domains=_sandbox_str_list(network_raw, "allowed_domains", errors),
        denied_domains=_sandbox_str_list(network_raw, "denied_domains", errors),
        allow_local_binding=_sandbox_bool(network_raw, "allow_local_binding", False, errors),
        allow_all_unix_sockets=_sandbox_bool(network_raw, "allow_all_unix_sockets", False, errors),
    )

    fs_raw = data.get("filesystem") or {}
    filesystem = FilesystemSandboxConfig(
        allow_write=_sandbox_str_list(fs_raw, "allow_write", errors),
        deny_write=_sandbox_str_list(fs_raw, "deny_write", errors),
        deny_read=_sandbox_str_list(fs_raw, "deny_read", errors),
        allow_read=_sandbox_str_list(fs_raw, "allow_read", errors),
    )

    excluded = _sandbox_str_list(data, "excluded_commands", errors)

    return SandboxConfig(
        enabled=enabled,
        auto_allow_bash_if_sandboxed=auto_allow,
        allow_unsandboxed_commands=allow_unsandboxed,
        fail_if_unavailable=fail_if_unavailable,
        enable_weaker_nested_sandbox=enable_weaker_nested,
        network=network,
        filesystem=filesystem,
        excluded_commands=excluded,
    )


def _sandbox_bool(raw: dict[str, Any], key: str, default: bool, errors: list[str]) -> bool:
    value = raw.get(key, default)
    if isinstance(value, bool):
        return value
    errors.append(f"sandbox.{key} must be a boolean; using {default}")
    return default


def _sandbox_str_list(raw: dict[str, Any], key: str, errors: list[str]) -> list[str]:
    value = raw.get(key)
    if value is None:
        return []
    if isinstance(value, list) and all(isinstance(item, str) for item in value):
        return value
    errors.append(f"sandbox.{key} must be a list of strings; ignoring")
    return []
