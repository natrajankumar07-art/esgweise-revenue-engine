# Workspace configuration

Each workspace's settings are in `workspaces/<name>/revenue.yaml` (who to target, services, offers, countries, scoring) and `sellbird.yaml` (sender, limits). One file per workspace, never two copies. Keys go in that workspace's `.env`, which Git ignores.
