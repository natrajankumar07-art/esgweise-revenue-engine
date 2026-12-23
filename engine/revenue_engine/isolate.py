"""One workspace per process: its own keys, saved passwords and config.

Sellbird reads .env from beside its own code even when SELLBIRD_HOME is set,
and accepts keys already in the shell. Either would hand one business's
mailbox to another, so both are closed here."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

# In sellbird.yaml, on `persona:`. Plain `sellbird` can't read it and stops
# with this text, so a workspace can't be run without its gates by accident.
TAG = "!start-this-workspace-with-rev"

# Every key Sellbird reads starts with one of these (a test checks that).
KEY_PREFIXES = ("SMTP_", "IMAP_", "GMAIL_", "M365_", "INSTANTLY_", "LINKEDIN_", "HUNTER_", "SERPER_", "SCAVIO_",
                "TINYFISH_", "REOON_", "ZEROBOUNCE_", "DATAFORSEO_", "CLOUDFLARE_", "PRECLEARED_", "TRULYINBOX_",
                "TWILIO_", "REDDIT_", "YOUTUBE_", "CALENDLY_", "SELLBIRD_WEBHOOK_")


class RevOnly(dict):
    """A mapping that keeps its tag when Sellbird saves the file."""


def _config_guard() -> None:
    import yaml
    yaml.SafeLoader.add_constructor(TAG, lambda loader, node: RevOnly(loader.construct_mapping(node, deep=True)))
    for dumper in (yaml.SafeDumper, yaml.Dumper):
        dumper.add_representer(RevOnly, lambda d, data: d.represent_mapping(TAG, data))


def _git(source: Path, *args) -> bytes:
    got = subprocess.run(["git", "-C", str(source), *args], capture_output=True)
    if got.returncode:
        raise RuntimeError("git can't say which files Sellbird ships, so nothing was copied. Get Sellbird with git clone, not as a ZIP: "
                           + got.stderr.decode(errors="replace").strip()[:200])
    return got.stdout


def shipped_files(source) -> list[str] | None:
    """The files Sellbird ships. None: an installed package, which nobody trains."""
    if source is None or not (Path(source) / "sellbird").is_dir():
        return None
    return _git(source, "ls-tree", "-r", "--name-only", "HEAD").decode().splitlines()


def _seed_only_shipped() -> None:
    """Sellbird copies its default files into a workspace before any command
    runs. What it learned about another business, in a new file or an edited
    one, must not come along."""
    import sellbird.home as sellbird_home
    from fnmatch import fnmatch
    plain, globs = sellbird_home.seed_home, sellbird_home.SEED_GLOBS

    def seed_home(home, source):
        shipped = shipped_files(source)
        if shipped is None:
            return plain(home, source)
        home, made = Path(home), []
        (home / "data").mkdir(parents=True, exist_ok=True)
        for f in shipped:                        # each straight from git, so a stop half way leaves nothing foreign
            to = home / f
            if to.exists() or to.is_symlink() or not any(fnmatch(f, g) and f.count("/") == g.count("/") for g in globs):
                continue
            text = _git(source, "show", f"HEAD:{f}")
            to.parent.mkdir(parents=True, exist_ok=True)
            part = to.with_name(to.name + ".part"); part.write_bytes(text); os.replace(part, to)
            made.append(f)
        return made
    sellbird_home.seed_home = seed_home


def isolate(home: Path) -> None:
    home = Path(home).resolve()
    for name in ("sellbird.yaml", "sellbird.local.yaml"):
        f = home / name
        if f.is_file() and TAG not in f.read_text(encoding="utf-8"):
            raise RuntimeError(f"{f} has lost its safety mark. Write `persona: {TAG}` on its persona line.")
    for name in list(os.environ):
        if name.startswith(KEY_PREFIXES):
            del os.environ[name]
    _config_guard()
    _seed_only_shipped()

    import sellbird.config as config
    import sellbird.secrets as secrets
    from dotenv import load_dotenv

    def own_env(*_a, **_k):
        return load_dotenv(home / ".env", override=True)
    own_env()
    config.load_dotenv = own_env

    # Sellbird sends with no gate at all when an add-on is missing. Not here.
    import sellbird.extensions as extensions
    plain = extensions.registry

    def gated():
        got = plain()
        if "revenue.target" not in got.send_rules:
            raise RuntimeError("the approval gate is not loaded, so nothing may run in this workspace")
        return got
    extensions.registry = gated
    secrets.SERVICE = f"sellbird-{home.name}"      # saved mailbox passwords, per workspace
