"""Runs before anything else in every Python that `rev` starts, including the
ones Sellbird starts itself. If the workspace can't be isolated, nothing runs."""
import os
import pathlib

_home = os.environ.get("SELLBIRD_HOME", "")
if _home and (pathlib.Path(_home) / "revenue.yaml").is_file():
    try:
        from revenue_engine.isolate import isolate
        isolate(pathlib.Path(_home))
    except Exception as e:           # Python would print this and carry on
        raise SystemExit(f"Workspace not started: {e}")
