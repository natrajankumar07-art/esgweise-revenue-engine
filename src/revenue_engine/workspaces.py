"""Workspace configuration loader for the ESGweise revenue engine."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


class WorkspaceConfigError(ValueError):
    """Raised when workspace configuration is missing or invalid."""


@dataclass(frozen=True)
class Workspace:
    slug: str
    name: str
    markets: tuple[str, ...]
    services: tuple[str, ...]
    icp: dict[str, Any]
    personas: tuple[dict[str, Any], ...]
    offers: tuple[dict[str, Any], ...]
    channels: dict[str, bool]
    market_validation_required: bool = False


REQUIRED = {"slug", "name", "markets", "services", "icp", "personas", "offers", "channels"}
CHANNELS = {"email", "linkedin", "instagram", "events", "paid_media"}


def _non_empty_string(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise WorkspaceConfigError(f"{field} must be a non-empty string")
    return value.strip()


def validate_workspace(raw: Any, expected_slug: str | None = None) -> Workspace:
    if not isinstance(raw, dict):
        raise WorkspaceConfigError("workspace configuration must be a mapping")
    missing = REQUIRED - raw.keys()
    if missing:
        raise WorkspaceConfigError(f"missing required fields: {', '.join(sorted(missing))}")

    slug = _non_empty_string(raw["slug"], "slug")
    if slug != slug.lower() or not all(part.isalnum() or part == "-" for part in slug):
        raise WorkspaceConfigError("slug must be lowercase alphanumeric words separated by hyphens")
    if expected_slug is not None and slug != expected_slug:
        raise WorkspaceConfigError(f"workspace slug mismatch: expected {expected_slug!r}, got {slug!r}")

    name = _non_empty_string(raw["name"], "name")
    for field in ("markets", "services", "personas", "offers"):
        if not isinstance(raw[field], list):
            raise WorkspaceConfigError(f"{field} must be a list")
    if not raw["markets"] or not raw["services"]:
        raise WorkspaceConfigError("markets and services must not be empty")
    if not all(isinstance(x, str) and x.strip() for x in raw["markets"] + raw["services"]):
        raise WorkspaceConfigError("markets and services entries must be non-empty strings")
    if not isinstance(raw["icp"], dict):
        raise WorkspaceConfigError("icp must be a mapping")
    if not isinstance(raw["channels"], dict):
        raise WorkspaceConfigError("channels must be a mapping")
    unknown_channels = raw["channels"].keys() - CHANNELS
    if unknown_channels:
        raise WorkspaceConfigError(f"unknown channels: {', '.join(sorted(unknown_channels))}")
    channels = {channel: raw["channels"].get(channel, False) for channel in sorted(CHANNELS)}
    if not all(isinstance(value, bool) for value in channels.values()):
        raise WorkspaceConfigError("channel values must be booleans")
    for key in ("personas", "offers"):
        if not all(isinstance(item, dict) for item in raw[key]):
            raise WorkspaceConfigError(f"{key} entries must be mappings")
    if "credentials" in raw or "secrets" in raw:
        raise WorkspaceConfigError("credentials and secrets must not be stored in workspace configuration")

    return Workspace(
        slug=slug,
        name=name,
        markets=tuple(raw["markets"]),
        services=tuple(raw["services"]),
        icp=raw["icp"],
        personas=tuple(raw["personas"]),
        offers=tuple(raw["offers"]),
        channels=channels,
        market_validation_required=bool(raw.get("market_validation_required", False)),
    )


def load_workspace(slug: str, config_dir: Path | str | None = None) -> Workspace:
    """Load only the requested workspace; unknown slugs fail closed."""
    if not isinstance(slug, str) or not slug or Path(slug).name != slug or slug in {".", ".."}:
        raise WorkspaceConfigError("invalid workspace slug")

    root = Path(config_dir) if config_dir is not None else Path(__file__).resolve().parents[2] / "config" / "workspaces"
    path = root / f"{slug}.yaml"
    if not path.is_file():
        raise WorkspaceConfigError(f"unknown workspace: {slug}")

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as exc:
        raise WorkspaceConfigError(f"could not load workspace {slug}: {exc}") from exc
    workspace = validate_workspace(raw, expected_slug=slug)
    return workspace


def list_workspaces(config_dir: Path | str | None = None) -> tuple[str, ...]:
    root = Path(config_dir) if config_dir is not None else Path(__file__).resolve().parents[2] / "config" / "workspaces"
    return tuple(sorted(path.stem for path in root.glob("*.yaml")))
