from __future__ import annotations

import os
import re
import subprocess
import tempfile
import tomllib
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.parse import urlparse

from tui.contracts import FlowBackendError, ProjectConfig

FLOW_DIR_NAME = ".flow"
CONFIG_FILE_NAME = "config"
DEFAULT_STATE = "open"
DEFAULT_PRIORITY = "p2"
DEFAULT_TYPE = "feature"

KEY_ALIASES = {
    "name": "project.name",
    "project": "project.name",
    "project.project": "project.name",
    "repo_url": "project.repo_url",
    "author": "project.author",
    "state": "defaults.state",
    "priority": "defaults.priority",
    "type": "defaults.type",
}
KNOWN_KEYS = (
    "project.name",
    "project.repo_url",
    "project.author",
    "defaults.state",
    "defaults.priority",
    "defaults.type",
)


@dataclass(frozen=True, slots=True)
class FlowDefaults:
    state: str = DEFAULT_STATE
    priority: str = DEFAULT_PRIORITY
    type: str = DEFAULT_TYPE


@dataclass(frozen=True, slots=True)
class FlowConfig:
    project: ProjectConfig
    defaults: FlowDefaults = FlowDefaults()


def config_file(root: Path) -> Path:
    return root / FLOW_DIR_NAME / CONFIG_FILE_NAME


def _toml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def normalize_repo_url(raw: str) -> str:
    value = raw.strip()
    if not value:
        return ""
    scp_match = re.fullmatch(r"(?:[^@/\s]+@)?([^:/\s]+):(.+)", value)
    if scp_match and "://" not in value:
        host, path = scp_match.group(1), scp_match.group(2).lstrip("/")
        value = f"https://{host}/{path}"
    elif value.startswith("ssh://"):
        parsed = urlparse(value)
        host = parsed.hostname or ""
        path = parsed.path.lstrip("/")
        if host and path:
            value = f"https://{host}/{path}"
    value = value.rstrip("/")
    if value.endswith(".git"):
        value = value[:-4]
    return value.rstrip("/")


def validate_repo_url(raw: str) -> str:
    value = raw.strip().rstrip("/")
    if not value:
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        raise FlowBackendError(
            f"Invalid project.repo_url '{raw}': must be an http:// or https:// URL."
        )
    return value


def _validate_non_empty(key: str, raw: str) -> str:
    value = raw.strip()
    if not value:
        raise FlowBackendError(f"Invalid {key}: value cannot be empty.")
    return value


def _git_output(root: Path, *args: str) -> str:
    try:
        completed = subprocess.run(
            ["git", "-C", str(root), *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return ""
    if completed.returncode != 0:
        return ""
    return completed.stdout.strip()


def detect_git_defaults(root: Path) -> tuple[str, str]:
    remote = _git_output(root, "remote", "get-url", "origin")
    repo_url = ""
    if remote:
        candidate = normalize_repo_url(remote)
        parsed = urlparse(candidate)
        if parsed.scheme in ("http", "https") and parsed.netloc:
            repo_url = candidate
    author = _git_output(root, "config", "user.name")
    return repo_url, author


def default_flow_config(root: Path, *, detect_git: bool = False) -> FlowConfig:
    repo_url, author = detect_git_defaults(root) if detect_git else ("", "")
    return FlowConfig(
        project=ProjectConfig(
            project=root.name,
            author=author,
            repo_url=repo_url,
        ),
        defaults=FlowDefaults(),
    )


def ensure_local_git_exclude(root: Path) -> bool:
    """Add `/.flow/` to `.git/info/exclude` if inside a git repo and not ignored."""
    try:
        inside = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    if inside.returncode != 0 or inside.stdout.strip() != "true":
        return False

    ignored = subprocess.run(
        ["git", "-C", str(root), "check-ignore", "-q", FLOW_DIR_NAME],
        capture_output=True,
        text=True,
        check=False,
    )
    if ignored.returncode == 0:
        return False

    exclude_raw = _git_output(root, "rev-parse", "--git-path", "info/exclude")
    if not exclude_raw:
        return False
    exclude_path = Path(exclude_raw)
    if not exclude_path.is_absolute():
        exclude_path = (root / exclude_path).resolve()
    exclude_path.parent.mkdir(parents=True, exist_ok=True)
    existing = exclude_path.read_text(encoding="utf-8") if exclude_path.exists() else ""
    entry = f"/{FLOW_DIR_NAME}/"
    existing_lines = {line.strip() for line in existing.splitlines()}
    if entry in existing_lines or f"/{FLOW_DIR_NAME}" in existing_lines or FLOW_DIR_NAME in existing_lines:
        return False
    prefix = "" if not existing or existing.endswith("\n") else "\n"
    exclude_path.write_text(f"{existing}{prefix}{entry}\n", encoding="utf-8")
    return True


def _expect_str(key: str, table: Mapping[str, object], field: str, default: str) -> str:
    if field not in table or table[field] is None:
        return default
    value = table[field]
    if not isinstance(value, str):
        raise FlowBackendError(f"Invalid {key}: expected a string.")
    return value


def load_flow_config(root: Path) -> FlowConfig:
    cfg_path = config_file(root)
    if not cfg_path.exists():
        return default_flow_config(root, detect_git=False)
    try:
        data = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise FlowBackendError(f"Could not read config {cfg_path}: {error}") from error

    project_raw = data.get("project", {})
    if not isinstance(project_raw, Mapping):
        raise FlowBackendError(f"Invalid [project] section in {cfg_path}.")
    defaults_raw = data.get("defaults", {})
    if not isinstance(defaults_raw, Mapping):
        raise FlowBackendError(f"Invalid [defaults] section in {cfg_path}.")

    raw_name = project_raw.get("name")
    if raw_name is None and "project" in project_raw:
        raw_name = project_raw["project"]
    if raw_name is None:
        name = root.name
    elif not isinstance(raw_name, str):
        raise FlowBackendError("Invalid project.name: expected a string.")
    else:
        name = raw_name.strip() or root.name

    repo_url = validate_repo_url(_expect_str("project.repo_url", project_raw, "repo_url", ""))
    author = _expect_str("project.author", project_raw, "author", "").strip()

    state = _validate_non_empty(
        "defaults.state",
        _expect_str("defaults.state", defaults_raw, "state", DEFAULT_STATE),
    )
    priority = _validate_non_empty(
        "defaults.priority",
        _expect_str("defaults.priority", defaults_raw, "priority", DEFAULT_PRIORITY),
    )
    issue_type = _validate_non_empty(
        "defaults.type",
        _expect_str("defaults.type", defaults_raw, "type", DEFAULT_TYPE),
    )

    return FlowConfig(
        project=ProjectConfig(project=name, author=author, repo_url=repo_url),
        defaults=FlowDefaults(state=state, priority=priority, type=issue_type),
    )


def load_config(root: Path) -> ProjectConfig:
    return load_flow_config(root).project


def serialize_flow_config(cfg: FlowConfig) -> str:
    return (
        "[project]\n"
        f"name = {_toml_quote(cfg.project.project)}\n"
        f"repo_url = {_toml_quote(cfg.project.repo_url)}\n"
        f"author = {_toml_quote(cfg.project.author)}\n"
        "\n"
        "[defaults]\n"
        f"state = {_toml_quote(cfg.defaults.state)}\n"
        f"priority = {_toml_quote(cfg.defaults.priority)}\n"
        f"type = {_toml_quote(cfg.defaults.type)}\n"
    )


def save_flow_config(root: Path, cfg: FlowConfig) -> Path:
    cfg_path = config_file(root)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    content = serialize_flow_config(cfg)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", dir=cfg_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_path, cfg_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise
    return cfg_path


def canonical_key(raw_key: str) -> str:
    key = raw_key.strip().lower()
    canonical = KEY_ALIASES.get(key, key)
    if canonical not in KNOWN_KEYS:
        allowed = ", ".join(KNOWN_KEYS)
        raise FlowBackendError(f"Unknown config key '{raw_key}'. Valid keys: {allowed}")
    return canonical


def get_config_value(cfg: FlowConfig, raw_key: str) -> str:
    key = canonical_key(raw_key)
    mapping = {
        "project.name": cfg.project.project,
        "project.repo_url": cfg.project.repo_url,
        "project.author": cfg.project.author,
        "defaults.state": cfg.defaults.state,
        "defaults.priority": cfg.defaults.priority,
        "defaults.type": cfg.defaults.type,
    }
    return mapping[key]


def set_config_value(root: Path, raw_key: str, raw_value: str) -> tuple[str, str, FlowConfig]:
    key = canonical_key(raw_key)
    cfg = load_flow_config(root)

    if key == "project.name":
        value = _validate_non_empty(key, raw_value)
        updated = replace(cfg, project=replace(cfg.project, project=value))
    elif key == "project.repo_url":
        value = validate_repo_url(raw_value)
        updated = replace(cfg, project=replace(cfg.project, repo_url=value))
    elif key == "project.author":
        value = raw_value.strip()
        updated = replace(cfg, project=replace(cfg.project, author=value))
    elif key == "defaults.state":
        value = _validate_non_empty(key, raw_value)
        updated = replace(cfg, defaults=replace(cfg.defaults, state=value))
    elif key == "defaults.priority":
        value = _validate_non_empty(key, raw_value)
        updated = replace(cfg, defaults=replace(cfg.defaults, priority=value))
    else:
        value = _validate_non_empty(key, raw_value)
        updated = replace(cfg, defaults=replace(cfg.defaults, type=value))

    save_flow_config(root, updated)
    return key, value, updated


def unset_config_value(root: Path, raw_key: str) -> tuple[str, str, FlowConfig]:
    key = canonical_key(raw_key)
    cfg = load_flow_config(root)

    if key == "project.name":
        value = root.name
        updated = replace(cfg, project=replace(cfg.project, project=value))
    elif key == "project.repo_url":
        value = ""
        updated = replace(cfg, project=replace(cfg.project, repo_url=value))
    elif key == "project.author":
        value = ""
        updated = replace(cfg, project=replace(cfg.project, author=value))
    elif key == "defaults.state":
        value = DEFAULT_STATE
        updated = replace(cfg, defaults=replace(cfg.defaults, state=value))
    elif key == "defaults.priority":
        value = DEFAULT_PRIORITY
        updated = replace(cfg, defaults=replace(cfg.defaults, priority=value))
    else:
        value = DEFAULT_TYPE
        updated = replace(cfg, defaults=replace(cfg.defaults, type=value))

    save_flow_config(root, updated)
    return key, value, updated
