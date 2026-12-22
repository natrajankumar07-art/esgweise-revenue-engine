from pathlib import Path

import pytest

from revenue_engine.workspaces import WorkspaceConfigError, list_workspaces, load_workspace, validate_workspace


ROOT = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("slug", ["esgweise", "riskweise", "corporate-training"])
def test_all_registered_workspaces_load_independently(slug):
    workspace = load_workspace(slug, ROOT / "config" / "workspaces")
    assert workspace.slug == slug
    assert workspace.name
    assert workspace.markets
    assert workspace.services
    assert set(workspace.channels) == {"email", "linkedin", "instagram", "events", "paid_media"}


def test_workspace_registry_contains_exactly_three_workspaces():
    assert list_workspaces(ROOT / "config" / "workspaces") == (
        "corporate-training",
        "esgweise",
        "riskweise",
    )


@pytest.mark.parametrize("slug", ["", "../esgweise", "unknown", "ESGweise"])
def test_invalid_or_unknown_workspace_fails_closed(slug):
    with pytest.raises(WorkspaceConfigError):
        load_workspace(slug, ROOT / "config" / "workspaces")


def test_slug_mismatch_is_rejected():
    with pytest.raises(WorkspaceConfigError, match="slug mismatch"):
        validate_workspace(
            {
                "slug": "riskweise",
                "name": "Riskweise",
                "markets": ["GCC"],
                "services": ["IFRS 9"],
                "icp": {},
                "personas": [],
                "offers": [],
                "channels": {},
            },
            expected_slug="esgweise",
        )


def test_credentials_cannot_be_embedded_in_workspace_config():
    raw = {
        "slug": "test",
        "name": "Test",
        "markets": ["GCC"],
        "services": ["Testing"],
        "icp": {},
        "personas": [],
        "offers": [],
        "channels": {},
        "credentials": {"password": "must-not-be-here"},
    }
    with pytest.raises(WorkspaceConfigError, match="credentials"):
        validate_workspace(raw)
