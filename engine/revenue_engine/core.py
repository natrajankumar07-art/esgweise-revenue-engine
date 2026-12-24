"""What Sellbird does not have: target accounts with evidence, buying-committee
roles, account ranking, Kumar's gates, and revenue by campaign.

Companies, people, emails, replies, stages, meetings and deal values stay in
Sellbird's own database. This file adds data/revenue.db next to it and never
changes Sellbird's tables' shape.
"""
from __future__ import annotations

import json
import re
import unicodedata
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import yaml

SCHEMA = """
CREATE TABLE IF NOT EXISTS accounts (
  company_id TEXT PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL, segment TEXT NOT NULL,
  target TEXT NOT NULL DEFAULT 'proposed', target_reason TEXT DEFAULT '', target_by TEXT DEFAULT '', target_at TEXT);
CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY, company_id TEXT NOT NULL, kind TEXT NOT NULL, claim TEXT NOT NULL,
  source_url TEXT NOT NULL, seen_on TEXT NOT NULL, UNIQUE(company_id, kind, claim, source_url));
CREATE TABLE IF NOT EXISTS buyers (
  prospect_id TEXT PRIMARY KEY, company_id TEXT NOT NULL, role TEXT NOT NULL,
  source_url TEXT NOT NULL, seen_on TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY, prospect_id TEXT NOT NULL, gate TEXT NOT NULL, decision TEXT NOT NULL,
  detail TEXT NOT NULL DEFAULT '{}', decided_by TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS facts (
  company_id TEXT, claim TEXT, since TEXT, gone TEXT NOT NULL DEFAULT '', PRIMARY KEY (company_id, claim));
CREATE TABLE IF NOT EXISTS offers (company_id TEXT PRIMARY KEY, service TEXT NOT NULL, offer TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS drafts (
  id INTEGER PRIMARY KEY, prospect_id TEXT NOT NULL, subject TEXT, body TEXT, at TEXT NOT NULL);
"""
# Columns added since the first version. Reading works without them; only
# `init` and `load` add them.
ADDED = {"accounts": {"workspace": "''"}, "evidence": {"service": "''", "as_of": "''", "due": "''"}, "buyers": {"as_of": "''"}}
# stated_need: the company says it is doing or planning this work itself.
# observed_gap: we inferred it. context: true but not for messages.
# unverified: never scored, never shown to the Writer. intent: a tender, a hire.
EVIDENCE_KINDS = ("profile", "trigger", "stated_need", "observed_gap", "scale", "assurer", "incumbent",
                  "intent", "context", "unverified")
ROLES = ("champion", "economic_buyer", "evaluator", "governance", "user", "blocker")
# A warm introduction: who could introduce us to this buyer, and how far it got.
INTRO = ("to_ask", "asked", "agreed", "introduced", "declined", "no_answer")
CONTACT = ("open", "hold", "blocked")
LEAD_DAYS = 30


class Refused(ValueError):
    """A rule of the engine said no; the message says which."""


def now() -> str:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0).isoformat()


def _keys(x, named=False):
    """Every setting name. What Kumar named themselves, such as a service
    'Company secretary training', is a name and not a setting."""
    if isinstance(x, dict):
        for k, v in x.items():
            if not (named and isinstance(v, dict)):
                yield str(k).lower()
            yield from _keys(v, k in ("services", "segments"))
    elif isinstance(x, list):
        for v in x:
            yield from _keys(v)


# Well-known key formats, wherever they are written. The value is never printed.
SECRET_SHAPES = re.compile(r"gh[opsu]_[A-Za-z0-9]{20}|github_pat_|(?<![A-Za-z0-9])sk-[A-Za-z0-9_-]{20}|AKIA[A-Z0-9]{16}|AIza[\w-]{30}|xox[abpr]-|-----BEGIN [A-Z ]*PRIVATE KEY")
SECRET_WORDS = ("password", "passphrase", "secret", "credential", "token", "api_key", "apikey", "cookie")


def _where(e) -> str:
    at = getattr(e, "problem_mark", None)
    return f" (line {at.line + 1})" if at else ""


def load_settings(home) -> dict:
    home = Path(home).resolve()
    try:
        s = yaml.safe_load((home / "revenue.yaml").read_text())
    except yaml.YAMLError as e:
        raise Refused(f"revenue.yaml can't be read{_where(e)}. Text that contains ': ' needs quotes around it") from None
    if not isinstance(s, dict):
        raise Refused("revenue.yaml is empty or not a list of settings")
    if s.setdefault("slug", home.name) != home.name:
        raise Refused(f"revenue.yaml belongs to workspace '{s['slug']}', but this is '{home.name}'. Settings are never shared between workspaces")
    if bad := [k for k in _keys(s) if any(w in k for w in SECRET_WORDS)]:
        raise Refused(f"revenue.yaml must not hold secrets ({bad[0]}): keys go in this workspace's .env")
    for name in ("revenue.yaml", "private.yaml", "sellbird.yaml"):
        if (home / name).is_file() and SECRET_SHAPES.search((home / name).read_text()):
            raise Refused(f"{name} seems to hold a key. Keys go in this workspace's .env")
    private = home / "private.yaml"
    if private.is_file():
        try:
            more = yaml.safe_load(private.read_text()) or {}
        except yaml.YAMLError as e:
            raise Refused(f"private.yaml can't be read{_where(e)}. Text that contains ': ' needs quotes around it") from None
        if not isinstance(more, dict):
            raise Refused("private.yaml may hold only open_questions and primary_sources, each as a list")
        if extra := set(more) - {"open_questions", "primary_sources"}:
            raise Refused(f"private.yaml may hold only open_questions and primary_sources, not {', '.join(sorted(map(str, extra)))}")
        for key in more:
            if not isinstance(more[key] or [], list) or not isinstance(s.get(key) or [], list):
                raise Refused(f"{key} must be a list, in revenue.yaml and in private.yaml")
            s[key] = (s.get(key) or []) + (more[key] or [])
    for key in ("workspace", "owner", "currency", "segments", "countries", "roles", "weights", "qualification", "services", "scale", "tiers"):
        if key not in s:
            raise Refused(f"revenue.yaml has no '{key}'")
    for key in ("segments", "countries", "roles", "weights", "services", "scale", "tiers"):
        if not isinstance(s[key], dict):
            raise Refused(f"revenue.yaml: '{key}' must be a set of named entries, as in the other workspaces")
    for code, c in s["countries"].items():
        if not isinstance(c, dict) or c.get("cold_contact") not in CONTACT:
            raise Refused(f"country {code}: cold_contact must be one of {CONTACT}")
    for name, bar in s["tiers"].items():
        if not isinstance(bar, dict) or not all(isinstance(bar.get(k), (int, float)) for k in ("total", "need")):
            raise Refused(f"tier {name} in revenue.yaml needs total and need, as numbers")
    for key in ("open_questions", "primary_sources"):       # an emptied list reads as None
        s[key] = s.get(key) or []
        if not isinstance(s[key], list):
            raise Refused(f"{key} in revenue.yaml must be a list")
    for q in s["open_questions"]:
        if not isinstance(q, dict) or q.get("who") not in ("you", "founder", "adviser") or not q.get("ask"):
            raise Refused("each of open_questions needs who (you, founder or adviser) and ask")
    if missing := {"segment", "country", "need", "scale"} - set(s["weights"]):
        raise Refused(f"weights in revenue.yaml has no '{sorted(missing)[0]}'")
    if not all(isinstance(v, (int, float)) for v in s["weights"].values()) or sum(s["weights"].values()) != 100:
        raise Refused("weights in revenue.yaml must add up to 100")
    return s


def _age(day: str) -> int:
    try:
        return (date.today() - date.fromisoformat(day)).days
    except (TypeError, ValueError):
        return 10**6


INTENT_DAYS = 90


def founder_approved(offer: dict) -> bool:
    """The founder approves words, not a name: founder_approved holds the exact
    wording they agreed to, so an offer edited later is not approved."""
    said = offer.get("founder_approved")
    return isinstance(said, str) and bool(said.strip()) and said.split() == offer_text(offer).split()


AGAIN = "they wrote again after you closed this"


def offer_text(offer: dict) -> str:
    """All an email promises: what we offer and what it gives them."""
    return f"{offer.get('consideration') or ''} What it gives them: {offer.get('outcome') or ''}"


def passed(e: dict) -> bool:
    """Too late to act on. A plan the company set itself needs time to be sold
    into, so it counts as over LEAD_DAYS before it ends."""
    if e["kind"] == "intent" and not e.get("due"):       # a tender or request nobody dated is news for a while only
        return _age(e.get("as_of") or e.get("seen_on") or "") > INTENT_DAYS
    lead = LEAD_DAYS if e["kind"] == "stated_need" else 0
    return bool(e.get("due")) and date.fromisoformat(str(e["due"])) < date.today() + timedelta(days=lead)


def _source(url: str, seen_on, what: str) -> tuple[str, str]:
    url, seen = str(url or "").strip(), str(seen_on or "")
    if not url.startswith(("https://", "http://")):
        raise Refused(f"{what}: needs the web address it was read at")
    try:
        from urllib.parse import urlsplit
        host = urlsplit(url).hostname or ""
    except ValueError:
        host = ""
    if "." not in host.strip("."):
        raise Refused(f"{what}: '{url[:60]}' is not a working web address")
    try:
        if date.fromisoformat(seen) > date.today():
            raise Refused(f"{what}: seen_on is in the future")
    except ValueError as e:
        if isinstance(e, Refused):
            raise
        raise Refused(f"{what}: needs seen_on as YYYY-MM-DD") from None
    return url, seen


# What sellbird.yaml tells the Writer to offer: the account's own offer, which
# the founder approves. Any other text there was never shown to the founder.
ENTRY = "the help named under 'Offer to make in this email' in the research notes, as a question they can answer yes or no"
SITE = re.compile(r"(?:[^\W_](?:[\w-]*[^\W_])?\.)+[^\W\d_][\w-]*")


def _site(domain: str) -> str:
    """One spelling for a website: 'https://www.X.com/' is x.com."""
    return re.sub(r"^https?://", "", str(domain).strip().lower()).split("/")[0].split("?")[0].split("#")[0].split(":")[0].rstrip(".").removeprefix("www.")


def _parents(domain: str) -> list[str]:
    """mail.x.com -> itself and x.com: an opt-out for a domain covers what is under it."""
    labels = _site(domain).split(".")
    return [".".join(labels[i:]) for i in range(len(labels) - 1)]


def _fold(*names) -> tuple:
    """Names ready to compare, in any script. SQLite's lower() knows only a-z."""
    return tuple(unicodedata.normalize("NFC", str(n or "")).strip().casefold() for n in names)


def _plain(name: str) -> str:
    """A company name without its legal ending, to notice the same firm twice."""
    words = re.sub(r"[^\w ]", "", re.sub(r"[-\u2010-\u2015/&]", " ", name.casefold())).split()         # letters of any script
    return " ".join(w for w in words if w not in ("the", "pjsc", "psc", "pjs", "llc", "ltd", "limited", "plc", "company", "co", "qpsc", "ksc", "bsc", "saog", "wll", "inc", "jsc", "sjsc", "kscp", "kscc", "saoc", "fze", "fzco", "fzc", "dmcc")) or name.strip()


class Book:
    """The workspace's account book."""

    def __init__(self, home, settings: dict | None = None):
        self.home = Path(home)
        self.settings = settings or load_settings(home)
        self.path = self.home / "data" / "revenue.db"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._db()) as db:
            db.executescript(SCHEMA)
        if "workspace" in {c["name"] for c in self.rows("PRAGMA table_info(accounts)")}:
            other = self.rows("SELECT name, workspace FROM accounts WHERE workspace NOT IN ('', ?)", (self.settings["slug"],))
            if other:
                raise Refused(f"this database holds accounts of workspace '{other[0]['workspace']}' ({other[0]['name']}), not '{self.settings['slug']}'")
        self._check_ownership()

    def _check_ownership(self) -> None:
        """Every account is in this workspace's own Sellbird database, so the two
        files belong together. Accounts saved before they carried their workspace
        must also use its segments and services. Else nothing opens."""
        accounts = self.rows("SELECT * FROM accounts")
        if not accounts:
            return
        known, sellbird = set(), self.home / "data" / "sellbird.db"
        if sellbird.is_file():
            with closing(sqlite3.connect(f"file:{sellbird}?mode=ro", uri=True, timeout=20)) as db:
                known = {i for (i,) in db.execute("SELECT id FROM companies")}
        if lost := [a["name"] for a in accounts if a["company_id"] not in known]:
            raise Refused(f"{lost[0]} is not in this workspace's Sellbird database. revenue.db or sellbird.db may belong to another workspace; nothing was changed")
        old = [a for a in accounts if not a.get("workspace")]
        used = {(e["company_id"], e.get("service")) for e in self.rows("SELECT * FROM evidence") if e["kind"] in ("stated_need", "observed_gap")}
        for a in old:
            foreign = [s for cid, s in used if cid == a["company_id"] and s and s not in self.settings["services"]]
            if a["segment"] not in self.settings["segments"] or foreign:
                raise Refused(f"{a['name']} has no workspace label and doesn't match '{self.settings['slug']}'. "
                              "This database may belong to another workspace; nothing was changed")

    def _db(self):
        db = sqlite3.connect(self.path, timeout=20)
        db.row_factory = sqlite3.Row
        return db

    def rows(self, sql: str, args=()) -> list[dict]:
        with closing(self._db()) as db:
            return [dict(r) for r in db.execute(sql, args)]

    def write(self, sql: str, args=()) -> None:
        with closing(self._db()) as db, db:
            db.execute(sql, args)

    def upgrade(self) -> None:
        for table, cols in ADDED.items():
            have = {r["name"] for r in self.rows(f"PRAGMA table_info({table})")}
            for col, default in cols.items():
                if col not in have:
                    self.write(f"ALTER TABLE {table} ADD COLUMN {col} TEXT NOT NULL DEFAULT {default}")
        # Accounts saved before accounts carried their workspace.
        self.write("UPDATE accounts SET workspace = ? WHERE workspace = ''", (self.settings["slug"],))

    def account(self, company_id: str) -> dict | None:
        got = self.rows("SELECT * FROM accounts WHERE company_id = ?", (company_id,))
        return got[0] if got else None

    def role_for(self, title: str) -> str:
        """The committee role a job title suggests ('' when none does). The
        longest matching phrase wins, so 'head of risk' beats 'head of'."""
        from sellbird.collectors.people import title_matches
        hits = [(len(p), role) for role, phrases in self.settings["roles"].items()
                for p in phrases if title_matches(title, [p])]
        return max(hits)[1] if hits else ""

    # ── loading researched accounts ──

    def check(self, a: dict) -> dict:
        """Validate one researched account before anything is stored."""
        name = str(a.get("name") or "").strip()
        if not name:
            raise Refused("an account has no name")
        if a.get("country") not in self.settings["countries"]:
            raise Refused(f"{name}: country {a.get('country')!r} is not in this workspace")
        if a.get("segment") not in self.settings["segments"]:
            raise Refused(f"{name}: segment {a.get('segment')!r} is not in this workspace")
        if not a.get("domain"):
            raise Refused(f"{name}: needs its website domain")
        if not SITE.fullmatch(_site(a["domain"])):
            raise Refused(f"{name}: '{a['domain']}' is not a website domain, such as example.com")
        if not a.get("evidence"):
            raise Refused(f"{name}: no evidence, so it can't be a target account")
        for part in ("evidence", "buyers"):
            if not isinstance(a.get(part) or [], list) or not all(isinstance(x, dict) for x in a.get(part) or []):
                raise Refused(f"{name}: {part} must be a list of entries, as in engine/examples")
        said = {}
        for e in a["evidence"]:
            if e.get("kind") not in EVIDENCE_KINDS or not isinstance(e.get("claim"), str) or not e["claim"].strip():
                raise Refused(f"{name}: evidence needs a claim in words and a kind from {EVIDENCE_KINDS}")
            if said.setdefault((e.get("kind"), e.get("claim"), str(e.get("url"))), e.get("service")) != e.get("service"):
                raise Refused(f"{name}: '{str(e.get('claim'))[:50]}' is listed for two services. Word each one for its own service")
            what = f"{name}: '{e['claim'][:50]}'"
            _source(e.get("url"), e.get("seen_on"), what)
            _source(e.get("url"), e.get("as_of"), what + " (as_of: the date the source speaks for)")
            if e["kind"] in ("stated_need", "observed_gap") and e.get("service") not in self.settings["services"]:
                raise Refused(f"{what}: name the service it maps to, one of {list(self.settings['services'])}")
            if e.get("due"):
                if e["kind"] not in ("trigger", "intent", "stated_need"):
                    raise Refused(f"{what}: only a trigger, an intent or a stated_need has a due date")
                try:
                    date.fromisoformat(str(e["due"]))
                except ValueError:
                    raise Refused(f"{what}: give due as YYYY-MM-DD") from None
            if e["kind"] == "scale" and e.get("service") not in self.settings["scale"]:
                raise Refused(f"{what}: scale needs service: one of {list(self.settings['scale'])}")
        for b in a.get("buyers") or []:
            who = f"{name}: buyer {b.get('first_name', '')} {b.get('last_name', '')}"
            if not (b.get("first_name") and b.get("last_name") and b.get("title")):
                raise Refused(f"{who}: needs first name, last name and title")
            _source(b.get("url"), b.get("seen_on"), who)
            _source(b.get("url"), b.get("as_of"), who + " (as_of: the date the source speaks for)")
            role = b.get("role") or self.role_for(b["title"])
            if role not in ROLES:
                raise Refused(f"{who}: no committee role fits '{b['title']}'; set role to one of {ROLES}")
        names = [_fold(b["first_name"], b["last_name"]) for b in a.get("buyers") or []]
        if twice := [b for b, n in zip(a.get("buyers") or [], names) if names.count(n) > 1]:
            raise Refused(f"{name}: {twice[0]['first_name']} {twice[0]['last_name']} is listed twice. Use one entry, with their main job")
        buyers = [{**b, "email": str(b.get("email") or "").strip().lower(), "linkedin": str(b.get("linkedin") or "").strip()} for b in a.get("buyers") or []]
        def dated(x):       # '20270101' is a date too, but it doesn't sort as one
            return {**x, **{k: date.fromisoformat(str(x[k])).isoformat() for k in ("seen_on", "as_of", "due") if x.get(k)}}
        return {**a, "domain": _site(a["domain"]), "buyers": [dated(b) for b in buyers], "evidence": [dated(e) for e in a["evidence"]]}

    def _check_people(self, accounts: list[dict]) -> None:
        """Before anything is written: no address or profile in the file may
        already belong to someone else, here or at another company."""
        with closing(sqlite3.connect(self.home / "data" / "sellbird.db", timeout=20)) as db:
            saved = db.execute("SELECT p.id, COALESCE(p.first_name,''), COALESCE(p.last_name,''), lower(COALESCE(p.email,'')), "
                               "COALESCE(p.linkedin_url,''), COALESCE(c.domain,''), COALESCE(c.name, p.company, ''), COALESCE(p.company_id, '') "
                               "FROM prospects p LEFT JOIN companies c ON c.id = p.company_id").fetchall()
        taken = {}
        for a in accounts:
            for b in a["buyers"]:
                me = _fold(b["first_name"], b["last_name"])
                who = f"{b['first_name']} {b['last_name']} ({a['name']})"
                known = {p[0] for p in saved if _fold(*p[1:3]) == me and (p[5] == a["domain"] or not p[7])}
                for i, value in ((3, b["email"]), (4, b["linkedin"])):
                    if not value:
                        continue
                    if taken.setdefault(value, (me, a["domain"])) != (me, a["domain"]):
                        raise Refused(f"{who}: {value} is listed for two people")
                    for p in saved:
                        if p[i] == value and not p[7] and any(q[7] and q[0] in known for q in saved):
                            raise Refused(f"{who}: Sellbird has them twice, once in this account and once without a company, with {value}. "
                                          "Leave the address and profile out; nothing was loaded")
                        if p[i] == value and p[0] not in known:
                            if _fold(*p[1:3]) == me:
                                raise Refused(f"{who}: {value} is already saved for the same name at {p[6]}. If they changed employer, "
                                              "leave the old address and profile out; nothing was loaded")
                            raise Refused(f"{who}: {value} is already saved for {p[1]} {p[2]} at {p[6] or 'no company'}. "
                                          "Use that name if it's the same person, or leave the address out; nothing was loaded")

    async def load(self, state, accounts: list[dict]) -> dict:
        from sellbird.models.company import Company
        from sellbird.models.prospect import Prospect
        accounts = [self.check(a) for a in accounts]            # all or nothing
        sites = [a["domain"] for a in accounts]
        if twice := [d for d in sites if sites.count(d) > 1]:
            raise Refused(f"{twice[0]} is in this file twice. Put its evidence and buyers in one entry")
        here = [(r["name"], self.domain(r)) for r in self.rows("SELECT company_id, name FROM accounts")]
        for a in accounts:
            for name, domain in here:
                if domain and (_plain(name) == _plain(a["name"])) != (_site(domain) == a["domain"]):
                    raise Refused(f"{a['name']} ({a['domain']}) and {name} ({domain}) share a name or a website but not both. "
                                  "Use one spelling, so a company isn't ranked twice or mixed with another")
            here.append((a["name"], a["domain"]))
        self._check_people(accounts)
        self.upgrade()
        people = 0
        for a in accounts:
            cid = await state.add_company(Company(
                name=a["name"], domain=a["domain"], website=a.get("website") or f"https://{a['domain']}",
                industry=a["segment"],
                location=self.settings["countries"][a["country"]]["name"],
                source="account_research", source_url=a["evidence"][0]["url"]))
            async with state._connect() as db:           # Sellbird keeps what it saved first
                await db.execute("UPDATE companies SET industry = ?, location = ? WHERE id = ?",
                                 (a["segment"], self.settings["countries"][a["country"]]["name"], cid))
                await db.commit()
            self.write("INSERT INTO accounts (company_id, name, country, segment, workspace) VALUES (?,?,?,?,?) "
                       "ON CONFLICT(company_id) DO UPDATE SET country=excluded.country, segment=excluded.segment, workspace=excluded.workspace",
                       (cid, a["name"], a["country"], a["segment"], self.settings["slug"]))
            buyers = []
            known = {_fold(p.first_name, p.last_name): p.id
                     for p in await state.get_contacts_for_company(cid)}
            for b in a.get("buyers") or []:
                pid = known.get(_fold(b["first_name"], b["last_name"])) or await self._link(state, cid, a["name"], b)
                if not pid:
                    # An address read somewhere is a guess until a verifier says otherwise,
                    # and Sellbird never sends to a guess.
                    pid = await state.add_prospect(Prospect(
                        company_id=cid, company=a["name"], industry=a["segment"],
                        first_name=b["first_name"], last_name=b["last_name"], title=b["title"],
                        email=b.get("email") or "", email_status="guess" if b.get("email") else "",
                        linkedin_url=b.get("linkedin") or "", source="account_research", source_url=b["url"]))
                    people += 1
                else:           # what the newer file says about them; an address that changed is a guess again
                    moved, old = False, await state.get_prospect(pid)
                    async with state._connect() as db:
                        await db.execute("UPDATE prospects SET title = ?, linkedin_url = COALESCE(NULLIF(?, ''), linkedin_url) WHERE id = ?",
                                         (b["title"], b.get("linkedin") or "", pid))
                        if b.get("email"):
                            cur = await db.execute("UPDATE prospects SET email = ?, email_status = 'guess', email_verified = 0 WHERE id = ? AND lower(COALESCE(email, '')) != lower(?)",
                                             (b["email"], pid, b["email"]))
                            moved = cur.rowcount > 0
                        await db.commit()
                    if moved:
                        await self.start_over(state, [pid], "their address changed")
                    if moved and old.email_status == "invalid" and old.status == "contacted":       # it bounced: nothing ever reached them
                        async with state._connect() as db:
                            await db.execute("UPDATE prospects SET status = 'new' WHERE id = ?", (pid,))
                            await db.commit()
                buyers.append((pid, cid, b.get("role") or self.role_for(b["title"]), b["url"], str(b["seen_on"]), str(b["as_of"])))
            # The file is the account's whole evidence: what it no longer says is gone, in one step.
            with closing(self._db()) as db, db:
                db.execute("DELETE FROM evidence WHERE company_id = ?", (cid,))
                db.execute("DELETE FROM buyers WHERE company_id = ?", (cid,))
                db.executemany("INSERT OR IGNORE INTO evidence (company_id, kind, claim, source_url, seen_on, service, as_of, due) "
                               "VALUES (?,?,?,?,?,?,?,?)", [(cid, e["kind"], e["claim"].strip(), e["url"], str(e["seen_on"]),
                                                         e.get("service") or "", str(e["as_of"]), str(e.get("due") or "")) for e in a["evidence"]])
                db.executemany("INSERT OR REPLACE INTO buyers (prospect_id, company_id, role, source_url, seen_on, as_of) VALUES (?,?,?,?,?,?)", buyers)
            await self.sync(state, cid)
        return {"accounts": len(accounts), "new_people": people}

    async def _link(self, state, cid: str, company: str, b: dict) -> str:
        """Someone Sellbird already knows with no company, such as an imported
        contact or a lead: the same name and address. They join this account."""
        async with state._connect() as db:
            async with db.execute("SELECT id, first_name, last_name FROM prospects WHERE COALESCE(company_id, '') = '' AND "
                                  "((? != '' AND lower(email) = ?) OR (? != '' AND linkedin_url = ?))",
                                  (b["email"], b["email"], b["linkedin"], b["linkedin"])) as cur:
                got = [r[0] for r in await cur.fetchall() if _fold(r[1], r[2]) == _fold(b["first_name"], b["last_name"])]
            if got:
                await db.execute("UPDATE prospects SET company_id = ?, company = ? WHERE id = ?", (cid, company, got[0]))
                await db.commit()
        return got[0] if got else ""

    async def start_over(self, state, people: list[str], why: str) -> None:
        """What was written no longer holds. Cancel what hasn't gone out, and let
        the Writer write again to anyone who never got an email."""
        from sellbird.state import MAYBE_SENT_PREFIX
        ids = ",".join("?" * len(people))
        async with state._connect() as db:
            await db.execute(f"UPDATE outbox SET status = 'cancelled', error = ? WHERE kind = 'sequence' "
                             f"AND status IN ('pending_review', 'approved') AND prospect_id IN ({ids})", (why, *people))
            await db.execute(f"UPDATE prospects SET status = 'new' WHERE status = 'queued' AND id IN ({ids}) AND NOT EXISTS "
                             "(SELECT 1 FROM outbox o WHERE o.prospect_id = prospects.id AND (o.status IN ('sent', 'sending') "
                             "OR substr(COALESCE(o.error, ''), 1, ?) = ?))", (*people, len(MAYBE_SENT_PREFIX), MAYBE_SENT_PREFIX))      # it may have reached them
            async with db.execute("SELECT id, prospect_ids_json FROM campaigns WHERE status = 'draft'") as cur:     # or its follow-ups come back
                drafts = [(i, json.loads(who or "[]")) for i, who in await cur.fetchall()]
            for i, who in drafts:
                if left := [x for x in who if x not in people]:
                    await db.execute("UPDATE campaigns SET prospect_ids_json = ? WHERE id = ?", (json.dumps(left), i))
                else:
                    await db.execute("UPDATE campaigns SET status = 'completed' WHERE id = ?", (i,))
            await db.commit()

    async def withdraw_stale(self, state) -> None:
        """Drafts written from what changed while they were being written."""
        for a in self.rows("SELECT company_id FROM accounts"):
            ids = {p.id for p in await state.get_contacts_for_company(a["company_id"])}
            old = {i["prospect_id"] for i in await state.get_outbox(status="pending_review", limit=5000)
                   if i["kind"] == "sequence" and i["prospect_id"] in ids and self.offer_changed(a["company_id"], i).startswith("REJECTED")}
            if old:
                await self.start_over(state, sorted(old), "written from an offer or a fact that has changed")

    def other_offer(self) -> bool:
        """Whether Sellbird's own offer setting (dashboard, 'Your offer') would put
        something in the emails that the founder never saw."""
        from revenue_engine.isolate import _config_guard
        _config_guard()
        f = self.config_file()
        got = yaml.safe_load(f.read_text()) if f.is_file() else {}
        return str((((got or {}).get("product") or {}).get("offer") or {}).get("entry") or "").strip() != ENTRY

    def config_file(self) -> Path:
        """The settings file Sellbird itself reads: the local one wins."""
        local = self.home / "sellbird.local.yaml"
        return local if local.is_file() else self.home / "sellbird.yaml"

    def _facts(self, acc: dict) -> list[str]:
        return [("" if self.may_state(acc, e) else "NOT CONFIRMED, only ask about it, never state it: ") + f"{e['claim']} (source: {e['source_url']})"
                for e in self.evidence(acc["company_id"]) if e["kind"] in ("stated_need", "observed_gap", "trigger")]

    def _profile(self, company_id: str) -> list[str]:
        """What the Writer may take as said by the company: recent, and from the
        company, a regulator or an exchange. A news site's words are not."""
        domain = self.domain(self.account(company_id))
        return [e["claim"] for e in self.evidence(company_id) if e["kind"] == "profile" and self.quality(domain, e["source_url"]) == 1.0]

    def _note_facts(self, company_id: str, facts: list[str]) -> bool:
        """Remember what the Writer was told and since when. True when something
        it was told no longer stands."""
        had = {r["claim"] for r in self.rows("SELECT claim FROM facts WHERE company_id = ? AND gone = ''", (company_id,))}
        with closing(self._db()) as db, db:
            db.executemany("UPDATE facts SET gone = ? WHERE company_id = ? AND claim = ?", [(now(), company_id, c) for c in had - set(facts)])
            db.executemany("INSERT INTO facts (company_id, claim, since) VALUES (?,?,?) ON CONFLICT(company_id, claim) DO UPDATE SET gone = ''",
                           [(company_id, c, now()) for c in facts if c not in had])
        return bool(had - set(facts))

    async def sync(self, state, company_id: str) -> None:
        """Give Sellbird's Writer this account's evidence and offer, and a score
        it will write for only when Kumar approved the account and the person
        is a listed buyer (min_write_score: 1)."""
        acc, score, offer = self.account(company_id), self.score(company_id), self.offer(company_id)
        facts = self._facts(acc)
        stale = self._note_facts(company_id, facts + self._profile(company_id))
        if offer and self._matched(company_id)[:2] != self._offer_words(offer):
            stale = stale or bool(self._matched(company_id)[2])
            self.write("INSERT OR REPLACE INTO offers (company_id, service, offer, at) VALUES (?,?,?,?)", (company_id, *self._offer_words(offer), now()))
        if offer.get("consideration"):
            facts.append(f"Offer to make in this email: {offer_text(offer)}")
        if stale:
            await self.start_over(state, [p.id for p in await state.get_contacts_for_company(company_id)],
                                  "written from an offer or a fact that has changed")
        value = max(1, score["total"]) if acc["target"] == "approved" and not self.other_offer() else 0
        listed = {b["prospect_id"] for b in self.rows("SELECT prospect_id FROM buyers WHERE company_id=?", (company_id,))}
        async with state._connect() as db:
            await db.execute("UPDATE companies SET description = ? WHERE id = ?", (" ".join(self._profile(company_id))[:1000], company_id))
            for p in await state.get_contacts_for_company(company_id):
                write = p.id in listed and not self.decision(p.id, "later") and not self._warm(company_id, p.id) and not self.opted_out(self.domain(acc), p.email, p.first_name, p.last_name)
                await db.execute("UPDATE prospects SET personalization_notes = ?, score = ? WHERE id = ?",
                                 (" | ".join(facts), value if write else 0, p.id))
                if facts and value and write:       # parked while nobody could write to them
                    await db.execute("UPDATE prospects SET status = 'new' WHERE id = ? AND status = 'no_tip'", (p.id,))
            await db.commit()

    def may_state(self, acc: dict, e: dict) -> bool:
        """Only what the company, a regulator or an exchange says, and for a
        training plan only when it is known to be still running."""
        return (e["kind"] in ("stated_need", "trigger", "intent") and self.quality(self.domain(acc), e["source_url"]) == 1.0
                and not (e["kind"] == "stated_need" and not e.get("due") and self.settings.get("plans_need_end_date", False)))

    @staticmethod
    def _offer_words(offer: dict) -> tuple:
        return offer["service"], offer_text(offer)

    def _matched(self, company_id: str) -> tuple:
        """The offer last given to the Writer, and since when."""
        got = self.rows("SELECT service, offer, at FROM offers WHERE company_id = ?", (company_id,))
        return tuple(got[0].values()) if got else ("", "", "")

    def offer_changed(self, company_id: str, item: dict) -> str:
        """Why this email no longer matches the offer the founder is asked about
        ('' = it does). An email makes the offer that was matched when its
        campaign was written."""
        got, offer = self._matched(company_id), self.offer(company_id)
        if not offer or got[:2] != self._offer_words(offer):
            return "the offer for this account has changed since this was written; run it again"
        with closing(sqlite3.connect(self.home / "data" / "sellbird.db", timeout=20)) as db:
            made = db.execute("SELECT created_at FROM campaigns WHERE id = ?", (item.get("campaign_id") or "",)).fetchone()
        if not made and not item.get("created_at"):
            return "nothing says when this was written"
        made = str((made and made[0]) or item.get("created_at") or "").replace(" ", "T")
        if made[:19] < got[2]:
            return "REJECTED: this was written for an earlier offer; write a new one"
        still = self._facts(self.account(company_id)) + self._profile(company_id)
        if any(f["gone"] > made[:19] or (not f["gone"] and f["claim"] not in still) for f in
               self.rows("SELECT * FROM facts WHERE company_id = ? AND since <= ?", (company_id, made[:19]))):
            return "REJECTED: a fact this was written from no longer stands; write a new one"
        return ""

    async def before_writing(self, state) -> None:
        """Just before drafting: facts and offers as they are today, and nobody
        to write to except listed buyers of approved accounts, whoever else
        Sellbird found on its own."""
        ours = [b["prospect_id"] for b in self.rows("SELECT prospect_id FROM buyers")]
        async with state._connect() as db:
            await db.execute(f"UPDATE prospects SET score = 0 WHERE id NOT IN ({','.join('?' * len(ours))})", ours)
            await db.commit()
        for a in self.rows("SELECT company_id FROM accounts"):
            await self.sync(state, a["company_id"])
        async with state._connect() as db:      # or Sellbird sees work for the Writer every cycle and never looks for companies
            await db.execute("UPDATE prospects SET status = 'no_tip' WHERE status = 'new' AND COALESCE(score, 0) < 1")
            await db.commit()

    # ── ranking: fit, intent and buyers are three separate answers ──

    def evidence(self, company_id: str) -> list[dict]:
        """Evidence still young enough to use. Age counts from the date the
        source speaks for, not the day we read it. A trigger or tender whose
        date has passed is no longer a reason to act."""
        limit = self.settings.get("evidence_max_age_days", 400)
        return [e for e in self.rows("SELECT * FROM evidence WHERE company_id = ? ORDER BY id", (company_id,))
                if _age(e.get("as_of") or e["seen_on"]) <= limit and not passed(e)]

    def quality(self, company_domain: str, url: str) -> float:
        """1 for the company itself, a regulator or an exchange; less for anyone else."""
        from urllib.parse import urlsplit
        host = (urlsplit(url).hostname or "").lower()
        own = [company_domain.lower(), *self.settings.get("primary_sources", [])]
        return 1.0 if any(host == d or host.endswith("." + d) for d in own if d) else self.settings.get("secondary_source", 0.5)

    def _needs(self, company_id: str) -> list[tuple[float, dict]]:
        acc, ev = self.account(company_id), self.evidence(company_id)
        assured = any(e["kind"] == "assurer" for e in ev)
        out = []
        for e in ev:
            strength = {"stated_need": 1.0, "observed_gap": self.settings.get("observed_gap", 0.4)}.get(e["kind"], 0)
            svc = self.settings["services"].get(e.get("service") or "")
            if strength and svc:
                f = strength * svc.get("fit", 1.0) * self.quality(self.domain(acc), e["source_url"])
                if assured:
                    f *= svc.get("if_already_assured", 1.0)
                out.append((f, e))
        dated = self.settings.get("plans_need_end_date", False)      # a plan known to be running comes before any that may be over
        return sorted(out, key=lambda x: (dated and not (x[1]["kind"] == "stated_need" and x[1].get("due")), -x[0]))

    def domain(self, acc: dict) -> str:
        with closing(sqlite3.connect(self.home / "data" / "sellbird.db", timeout=20)) as db:
            got = db.execute("SELECT domain FROM companies WHERE id = ?", (acc["company_id"],)).fetchone()
        return got[0] if got else ""

    def offer(self, company_id: str) -> dict:
        """The offer for the account's strongest need ({} when none is known)."""
        needs = self._needs(company_id)
        return {"service": needs[0][1]["service"], **self.settings["services"][needs[0][1]["service"]]} if needs else {}

    def score(self, company_id: str) -> dict:
        s, w, acc = self.settings, self.settings["weights"], self.account(company_id)
        ev, needs = self.evidence(company_id), self._needs(company_id)
        for what, key, value in (("segment", "segments", acc["segment"]), ("country", "countries", acc["country"]),
                                 *(("size", "scale", e["service"]) for e in ev if e["kind"] == "scale" and e.get("service"))):
            if value not in s[key]:
                raise Refused(f"{acc['name']} is saved with the {what} '{value}', which revenue.yaml no longer has. Put it back, or load the account again with a current one")
        seg, land = s["segments"][acc["segment"]]["fit"], s["countries"][acc["country"]]
        scales = sorted((e for e in ev if e["kind"] == "scale" and e.get("service")), key=lambda e: -s["scale"][e["service"]] * self.quality(self.domain(acc), e["source_url"]))
        parts = {"segment": round(w["segment"] * seg), "country": round(w["country"] * land["priority"]),
                 "need": round(w["need"] * needs[0][0]) if needs else 0,
                 "scale": round(w["scale"] * s["scale"][scales[0]["service"]] * self.quality(self.domain(acc), scales[0]["source_url"])) if scales else 0}
        penalty = s.get("incumbent_penalty", 0) if any(e["kind"] == "incumbent" for e in ev) else 0
        total = max(0, sum(parts.values()) - penalty)
        # No evidenced need, no tier, and a weak need caps it: size and a
        # stock listing alone don't make a prospect.
        tier = "?" if not needs else next(       # the highest bar first, in whatever order the file lists them
            (t for t, bar in sorted(s["tiers"].items(), key=lambda x: -x[1]["total"]) if total >= bar["total"] and needs[0][0] >= bar["need"]), "C")
        why = [f"Segment {parts['segment']}/{w['segment']}: {acc['segment']}", f"Country {parts['country']}/{w['country']}: {land['name']}",
               f"Need {parts['need']}/{w['need']}: " + (f"{needs[0][1]['kind'].replace('_', ' ')}, {needs[0][1]['service']}. {needs[0][1]['claim']}" if needs else "nothing verified yet"),
               f"Size {parts['scale']}/{w['scale']}: " + (scales[0]["claim"] if scales else "not known, so no points")]
        if penalty:
            why.append(f"Incumbent -{penalty}")
        if any(e["kind"] == "assurer" for e in ev):
            why.append("Already assured, so readiness work counts for less")
        return {"total": total, "tier": tier, "parts": parts, "penalty": penalty, "why": why}

    def current(self, buyer: dict) -> bool:
        return _age(buyer.get("as_of") or "") <= self.settings.get("buyer_max_age_days", 180)

    def rank(self) -> list[dict]:
        out = []
        want = self.settings.get("required_roles", ["champion", "economic_buyer", "evaluator"])
        for a in self.rows("SELECT * FROM accounts"):
            cid = a["company_id"]
            buyers, ev = self.rows("SELECT * FROM buyers WHERE company_id=?", (cid,)), self.evidence(cid)
            have, now_ = {b["role"] for b in buyers} & set(want), {b["role"] for b in buyers if self.current(b)} & set(want)
            signals = [e["claim"] for e in ev if e["kind"] == "intent"]
            out.append({**a, **self.score(cid), "closed": self.opted_out(self.domain(a)), "cold_contact": self.settings["countries"][a["country"]]["cold_contact"],
                        "intent": "; ".join(signals) or "none seen",
                        "buyers": f"{len(have)} of {len(want)} key roles found, {len(now_)} confirmed as current"
                                  + (f"; missing {', '.join(r.replace('_', ' ') for r in want if r not in have)}" if len(have) < len(want) else ""),
                        "unverified": [e["claim"] for e in ev if e["kind"] == "unverified"]})
        return sorted(out, key=lambda r: (bool(r["closed"]), r["tier"] == "?", -r["total"], r["name"]))

    # ── gates ──

    async def decide_target(self, state, company_id: str, decision: str, reason: str, by: str) -> None:
        if decision not in ("approved", "rejected"):
            raise Refused("a target is approved or rejected")
        if not reason.strip():
            raise Refused("give the reason: it feeds the next batch")
        if decision == "approved" and (told := self.opted_out(self.domain(self.account(company_id)))):
            raise Refused(f"this company asked {told} not to write, so it can't be a target")
        self.write("UPDATE accounts SET target=?, target_reason=?, target_by=?, target_at=? WHERE company_id=?",
                   (decision, reason.strip(), by, now(), company_id))
        self.log(company_id, "target", decision, {"reason": reason.strip()}, by)
        if decision == "rejected":
            await self.start_over(state, [p.id for p in await state.get_contacts_for_company(company_id)], "the account was rejected as a target")
        await self.sync(state, company_id)

    def cold_verdict(self, company_id: str, prospect_id: str = "") -> str:
        """Why a cold email to this account must wait ('' = may go)."""
        acc = self.account(company_id) if company_id else None
        if acc is None:
            return "not a target account in this workspace"
        if acc["target"] == "rejected":
            return f"REJECTED: {self.settings['owner']} rejected {acc['name']} as a target"
        if acc["target"] != "approved":
            return f"{self.settings['owner']} has not approved {acc['name']} as a target"
        for q in self.settings.get("open_questions") or []:
            if q.get("first"):
                return f"nothing may go out before this is answered: {q['first']}"
        c = self.settings["countries"].get(acc["country"]) or {}
        if c.get("cold_contact") != "open":
            return f"cold contact in {c.get('name', acc['country'])} is {c.get('cold_contact', 'unknown')}: {c.get('why', '')}"
        offer = self.offer(company_id)
        if not offer:
            return "no verified need, so there is no offer to make"
        if not founder_approved(offer):
            return f"the founder has not approved the offer for {offer['service']}"
        if self.other_offer():
            return "'Your offer' in Sellbird's settings holds an offer the founder has not approved. Put back the text from sellbird.yaml"
        if warm := self._warm(company_id, prospect_id):
            return warm
        got = self.rows("SELECT * FROM buyers WHERE prospect_id=?", (prospect_id,))
        if not got or not self.current(got[0]):
            return "this person's job is not confirmed as current; check it and load the account again"
        return ""

    def _warm(self, company_id: str, prospect_id: str) -> str:
        """Why a cold email would be wrong for someone we already talk to, or
        for their colleague ('' = nothing going on)."""
        lead, met = self.decision(prospect_id, "lead"), self.intro_of(prospect_id)
        if day := self.waiting_until(prospect_id):
            return f"this person asked us to come back on {day}"
        if lead:
            return f"this person is already a lead you {lead['decision']}, so no cold email"
        if met and met["decision"] in ("asked", "agreed", "introduced"):
            return f"an introduction via {met['detail']['via']} is at '{met['decision']}', so no cold email"
        with closing(sqlite3.connect(self.home / "data" / "sellbird.db", timeout=20)) as db:       # everyone there, listed as a buyer or not
            others = [(i, s) for i, s in db.execute("SELECT id, COALESCE(NULLIF(stage, ''), 'new') FROM prospects WHERE company_id = ? AND id != ? AND COALESCE(stage, '') != 'lost'", (company_id, prospect_id))]
        for other, stage in others:
            i, l = self.intro_of(other), self.decision(other, "lead")
            if l and l["decision"] == "rejected":
                continue
            if day := self.waiting_until(other):
                return f"a colleague asked us to come back on {day}, so no cold email to this company until then"
            if l or stage != "new" or (i and i["decision"] in ("asked", "agreed", "introduced")):
                return "a colleague is already a lead or being introduced, so no cold email to this company"
        return ""

    def opted_out(self, domain: str, email: str = "", first: str = "", last: str = "") -> str:
        """The workspace that was told not to write to this person, or to this
        whole company when no person is given ('' = none). A bounce is not an
        opt-out. Reads only."""
        from sellbird.config import do_not_contact_from_file
        from sellbird.gate import do_not_contact_match
        from revenue_engine.isolate import _config_guard
        _config_guard()
        domain, email = _site(domain), (email or "").strip().lower()
        covers = sorted({*_parents(domain), *(_parents(email.rpartition("@")[2]) if email else [])})
        for settings in sorted(self.home.parent.glob("*/revenue.yaml")):
            db_file = settings.parent / "data" / "sellbird.db"
            for name in ("sellbird.yaml", "sellbird.local.yaml"):
                f = db_file.parents[1] / name
                never = do_not_contact_from_file(f) if f.is_file() else []
                if never and any(do_not_contact_match(x, never) for x in (f"x@{domain}", email) if x):
                    return db_file.parents[1].name
            if not db_file.is_file():           # its own list counts before its first run
                continue
            with closing(sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=20)) as db:
                if db.execute(f"SELECT 1 FROM suppressions WHERE reason != 'bounced' AND ((kind = 'domain' AND lower(value) IN ({','.join('?' * len(covers))})) "
                              "OR (kind = 'address' AND lower(value) = ?))", (*covers, email)).fetchone():
                    return db_file.parents[1].name
                me = _fold(first, last)
                for to, f_, l_, site in db.execute("SELECT p.email, p.first_name, p.last_name, c.domain FROM prospects p "
                                                   "LEFT JOIN companies c ON c.id = p.company_id WHERE p.status = 'opted_out'"):
                    if (email and _fold(to) == _fold(email)) or (domain and any(me) and _site(site or "") == domain and _fold(f_, l_) == me):
                        return db_file.parents[1].name
        return ""

    def asked_to_stop(self, person: dict) -> bool:
        return person["status"] == "opted_out" or bool(self.opted_out(
            self.domain(person), person["email"], person["first_name"], person["last_name"]))

    def waiting_until(self, prospect_id: str) -> str:
        """The day they asked us to come back, while it is still ahead ('' = none)."""
        d = self.decision(prospect_id, "later")
        return d["detail"]["on"] if d and d["detail"]["on"] > date.today().isoformat() else ""

    def elsewhere(self, email: str, site: str = "") -> tuple[str, str]:
        """What the sister workspaces say about this address. The same person
        writes for all of them, so one opt-out counts everywhere, and one
        company isn't approached by two of them at once. Nothing else is read."""
        from sellbird.state import FREE_MAIL_DOMAINS, MAYBE_SENT_PREFIX
        email = email.strip().lower()
        domain = email.rpartition("@")[2]
        days = self.settings.get("sister_contact_gap_days", 90)
        for db_file in sorted(self.home.parent.glob("*/data/sellbird.db")):
            other = db_file.parents[1]
            if other.resolve() == self.home.resolve() or not (other / "revenue.yaml").is_file():
                continue
            with closing(sqlite3.connect(f"file:{db_file}?mode=ro", uri=True, timeout=20)) as db:
                if db.execute("SELECT 1 FROM suppressions WHERE reason != 'bounced' AND lower(value) IN (?, ?) UNION "
                              "SELECT 1 FROM prospects WHERE lower(email) = ? AND status = 'opted_out'", (email, domain, email)).fetchone():
                    return "stop", f"they asked {other.name} not to write again"
                ours = {d for d in (domain, _site(site)) if d and d not in FREE_MAIL_DOMAINS}
                wrote = {d for to, c in db.execute(
                    "SELECT lower(o.to_email), lower(COALESCE(c.domain, '')) FROM outbox o LEFT JOIN prospects p ON p.id = o.prospect_id "
                    "LEFT JOIN companies c ON c.id = p.company_id WHERE (o.status = 'sent' AND o.sent_at > datetime('now', ?)) "
                    "OR ((o.status = 'sending' OR substr(COALESCE(o.error, ''), 1, ?) = ?) AND COALESCE(o.updated_at, o.created_at) > datetime('now', ?))",      # it may have arrived
                    (f"-{days} days", len(MAYBE_SENT_PREFIX), MAYBE_SENT_PREFIX, f"-{days} days")).fetchall() + db.execute(          # and what was sent by hand
                    "SELECT lower(p.email), lower(COALESCE(c.domain, '')) FROM settings s JOIN prospects p ON s.key = 'manual_send:' || p.id "
                    "LEFT JOIN companies c ON c.id = p.company_id WHERE s.value != '' AND s.updated_at > datetime('now', ?)",
                    (f"-{days} days",)).fetchall() for d in (to.rpartition("@")[2], _site(c)) if d}
                if any(a == b or a.endswith("." + b) or b.endswith("." + a) for a in ours for b in wrote):
                    return "wait", f"{other.name} wrote to this company in the last {days} days"
        return "", ""

    def decision(self, prospect_id: str, gate: str) -> dict | None:
        got = self.rows("SELECT * FROM decisions WHERE prospect_id=? AND gate=? ORDER BY id DESC LIMIT 1",
                        (prospect_id, gate))
        return {**got[0], "detail": json.loads(got[0]["detail"])} if got else None

    def _introducers(self, prospect_id: str) -> dict:
        latest = {}
        for r in self.rows("SELECT * FROM decisions WHERE prospect_id = ? AND gate = 'intro' ORDER BY id", (prospect_id,)):
            r["detail"] = json.loads(r["detail"]); latest[r["detail"]["via"]] = r
        return latest

    async def standing(self, state, prospect_id: str) -> tuple[str, str]:
        """What has already happened with this person: 'in hand', 'over', or ''
        when nobody has spoken to them yet, and in words."""
        rec = await state.person_record(prospect_id)
        lead, stage = self.decision(prospect_id, "lead"), rec["person"]["stage"] or "new"
        if self.wrote_again(prospect_id, rec):
            return "in hand", AGAIN
        if stage == "lost" or (lead and lead["decision"] == "rejected"):
            return "over", "lost" if stage == "lost" else "you rejected this lead"
        if stage != "won" and (wait := self.waits_until(prospect_id, rec)):
            return "in hand", f"asked to talk again on {wait['on']}"
        if lead or stage != "new":
            return "in hand", "a lead you qualified" if stage == "new" else stage.replace("_", " ")
        return "", ""

    def intro_of(self, prospect_id: str) -> dict | None:
        """The introduction that has come furthest. Each introducer has their
        own latest step, so asking a second one doesn't hide the first."""
        latest = self._introducers(prospect_id)
        far = {"introduced": 3, "agreed": 2, "asked": 1, "to_ask": 0}
        return max(latest.values(), key=lambda r: (far.get(r["decision"], -1), r["id"]), default=None)

    def log(self, prospect_id, gate, decision, detail, by):
        self.write("INSERT INTO decisions (prospect_id, gate, decision, detail, decided_by, at) VALUES (?,?,?,?,?,?)",
                   (prospect_id, gate, decision, json.dumps(detail), by, now()))

    async def qualify(self, state, prospect_id: str, answers: dict, decision: str, by: str) -> None:
        """Kumar's lead gate. A lead passes only on a real reply and with every
        criterion answered in words, so 'qualified' always has its reasons."""
        if decision not in ("qualified", "rejected"):
            raise Refused("a lead is qualified or rejected")
        rec = await state.person_record(prospect_id)
        if rec is None:
            raise Refused("no such person")
        if decision == "qualified":
            if self.asked_to_stop(rec["person"]):
                raise Refused("this person opted out")
            met = self.intro_of(prospect_id)
            if not (met and met["decision"] == "introduced") and not any(
                    m.get("sender") == "prospect" for c in rec["conversations"] for m in c["thread"]):
                raise Refused("they haven't replied; a lead needs their own words")
            open_ = [q for q in self.settings["qualification"] if not str(answers.get(q) or "").strip()]
            if open_:
                raise Refused("not answered: " + ", ".join(open_))
        await self._stop_sequence(state, rec)
        self.log(prospect_id, "lead", decision, {**answers, "heard": self._heard(rec)} if decision == "rejected" else answers, by)
        if decision == "qualified" and rec["person"]["stage"] == "lost":
            await state.set_stage(prospect_id, "talking", by=by, reason="a lead again", manual=True)
        if self.account(rec["person"]["company_id"]):
            await self.sync(state, rec["person"]["company_id"])

    @staticmethod
    async def _stop_sequence(state, rec: dict) -> None:
        """Cancel the cold emails still queued for this person."""
        for item in rec["emails"]:
            if item["kind"] == "sequence" and item["status"] in ("pending_review", "approved"):
                await state.reject_outbox_item(item["id"])

    async def intro(self, state, prospect_id: str, status: str, via: str, outcome: str, follow_up: str, by: str) -> dict:
        """Record one step of an introduction. The buyer, company, lead, meeting
        and deal are the ones already here; nothing is sent."""
        was = self.intro_of(prospect_id) or {"decision": "", "detail": {}}
        old = was["detail"]
        rec, via = await state.person_record(prospect_id), via.strip() or old.get("via", "")
        acc = self.account(rec["person"]["company_id"]) if rec else None
        if status not in INTRO:
            raise Refused(f"status is one of {', '.join(INTRO)}")
        if acc is None:
            raise Refused("this person's company is not an account in this workspace")
        if not via:
            raise Refused("say who could introduce us: --via \"Name\"")
        if self.asked_to_stop(rec["person"]):
            raise Refused("this person opted out")
        now_at, far = self._introducers(prospect_id).get(via), {"to_ask": 0, "asked": 1, "agreed": 2}
        if now_at and now_at["decision"] in ("asked", "agreed") and far.get(status, 9) < far[now_at["decision"]]:     # never a step back
            raise Refused(f"{via} is already at '{now_at['decision']}'. Give the new status, or 'declined' or 'no_answer' if it came to nothing")
        if was["decision"] == "introduced" and status != "introduced":
            raise Refused(f"{old['via']} already introduced them")
        if status != "to_ask" and acc["target"] != "approved":
            raise Refused(f"{self.settings['owner']} has not approved {acc['name']} as a target")
        if status in ("introduced", "declined") and not outcome.strip():
            raise Refused("say what happened, in their words where you can: --outcome \"...\"")
        if status in ("asked", "agreed") and not follow_up:
            raise Refused("give a date to come back to it: --follow-up 2027-01-12")
        if follow_up:
            try:
                follow_up = date.fromisoformat(follow_up).isoformat()
            except ValueError:
                raise Refused("give --follow-up as YYYY-MM-DD") from None
        got = {"via": via, "status": status, "outcome": outcome.strip(), "follow_up": follow_up}
        if status == "introduced":
            await self._stop_sequence(state, rec)
        self.log(prospect_id, "intro", status, got, by)
        await self.sync(state, rec["person"]["company_id"])         # who may be written to there has changed
        return got

    async def later(self, state, prospect_id: str, on: str, why: str, by: str) -> None:
        """'Not now' with a date. Shown in `todo` on that day; sends nothing."""
        rec = await state.person_record(prospect_id)
        if rec is None or self.account(rec["person"]["company_id"]) is None:
            raise Refused("this person's company is not an account in this workspace")
        if self.asked_to_stop(rec["person"]):
            raise Refused("this person opted out, so there is no later")
        try:
            day = date.fromisoformat(on)
        except ValueError:
            raise Refused("give --on as YYYY-MM-DD") from None
        if not why.strip():
            raise Refused("say why then: --why, in their words where you can")
        # Whatever is still queued for them would go out before that day.
        await self._stop_sequence(state, rec)
        self.log(prospect_id, "later", "wait", {"on": day.isoformat(), "why": why.strip(), "heard": self._heard(rec)}, by)
        await self.sync(state, rec["person"]["company_id"])         # it holds, or frees, the colleagues too

    @staticmethod
    def _heard(rec: dict) -> int:
        """How many messages this person has sent us."""
        return sum(m.get("sender") == "prospect" for c in rec["conversations"] for m in c["thread"])

    def wrote_again(self, prospect_id: str, rec: dict) -> bool:
        """They wrote after Kumar rejected the lead or the deal was lost."""
        lead, deal = self.decision(prospect_id, "lead"), self.decision(prospect_id, "commercial")
        end = deal if deal and deal["decision"] == "lost" and (not lead or deal["id"] > lead["id"]) else lead if lead and lead["decision"] == "rejected" else None
        return bool(end) and "heard" in end["detail"] and self._heard(rec) > end["detail"]["heard"]

    def waits_until(self, prospect_id: str, rec: dict) -> dict | None:
        """The open 'later', unless they wrote again or anything was decided since."""
        d = self.decision(prospect_id, "later")
        if d and self._heard(rec) > d["detail"].get("heard", 0):
            return None
        newer = [x for g in ("intro", "lead", "founder", "meeting", "commercial") if (x := self.decision(prospect_id, g)) and d and x["id"] > d["id"]
                 and (g != "intro" or x["decision"] == "introduced")]           # looking for an introducer isn't talking to them
        return None if d is None or newer else d["detail"]

    # ── companies found but not researched yet ──

    async def suggest(self, state, found: list[dict]) -> int:
        """Companies found by reading, with where. They become accounts only
        through `load`, with evidence."""
        from sellbird.models.company import Company
        for f in found:                                     # all or nothing
            if not str(f.get("name") or "").strip() or "." not in str(f.get("domain") or ""):
                raise Refused("each company needs a name and a domain")
            _source(f.get("url"), f.get("seen_on"), f["name"])
        found = [{**f, "domain": _site(f["domain"])} for f in found]
        new = 0
        for f in found:
            if await state.get_company_by_domain(f["domain"]) is None:
                await state.add_company(Company(name=f["name"], domain=f["domain"], website=f"https://{f['domain']}",
                                                source="found_by_research", source_url=f["url"]))
                new += 1
        return new

    async def candidates(self, state) -> list[dict]:
        have = {a["company_id"] for a in self.rows("SELECT company_id FROM accounts")}
        async with state._connect() as db, db.execute("SELECT id, name, domain, source, source_url FROM companies ORDER BY name") as cur:
            return [dict(zip(("id", "name", "domain", "source", "url"), r)) for r in await cur.fetchall() if r[0] not in have]

    async def intros(self, state) -> list[str]:
        """Every introduction and the opportunity that came of it."""
        L = []
        for pid, p in (await self._people(state)).items():
            i = self.intro_of(pid)
            if i is None:
                continue
            d, lead, rec = i["detail"], self.decision(pid, "lead"), await state.person_record(pid)
            # Only what was recorded with the founder's words; Sellbird's own stage and value can be set by a button.
            deal, value, result = self.decision(pid, "commercial"), self.agreed_value(pid), "no qualified opportunity yet"
            if lead and lead["decision"] == "qualified":
                now_at = deal["decision"] if deal and deal["id"] > lead["id"] else "meeting booked" if self._met(pid, rec) else "qualified"
                result = now_at + (f", {value} {self.settings['currency']}" if value and now_at in ("proposal", "won") else "")
            L.append(f"{self.settings['workspace']}: {p.company}, {p.full_name()} ({p.title}), via {d['via']}: {i['decision'].replace('_', ' ')}"
                     + (f". {d['outcome']}" if d["outcome"] else "") + (f". Follow up {d['follow_up']}" if d["follow_up"] else "") + f". Result: {result}")
        return L or ["No introductions recorded."]

    def founder(self, prospect_id: str, decision: str, detail: str, by: str) -> None:
        """Record the founder's own answer about a qualified lead."""
        if decision not in ("accepted", "declined", "more_info"):
            raise Refused("the founder accepted, declined or asked for more_info")
        lead = self.decision(prospect_id, "lead")
        if not lead or lead["decision"] != "qualified":
            raise Refused("qualify the lead first")
        if decision == "accepted":
            self._not_if_stopped(prospect_id)
        if not detail.strip():
            raise Refused("write what the founder said (times offered, or the reason)")
        self.log(prospect_id, "founder", decision, {"said": detail.strip()}, by)

    def _not_if_stopped(self, prospect_id: str) -> None:
        with closing(sqlite3.connect(self.home / "data" / "sellbird.db", timeout=20)) as db:
            db.row_factory = sqlite3.Row
            p = db.execute("SELECT company_id, status, email, first_name, last_name FROM prospects WHERE id = ?", (prospect_id,)).fetchone()
        if p and self.asked_to_stop({k: p[k] or "" for k in p.keys()}):
            raise Refused("this person opted out, so no meeting is arranged with them")

    def _met(self, prospect_id: str, rec: dict) -> bool:
        """A meeting that belongs to this lead. One recorded before the lead
        was reopened is not its meeting."""
        lead, booked = self.decision(prospect_id, "lead"), self.decision(prospect_id, "meeting")
        return bool(rec["meetings"]) and not (booked and lead and booked["id"] < lead["id"])

    def accepted(self, prospect_id: str) -> dict | None:
        """The founder's yes, if it came after Kumar's latest 'qualified'."""
        lead, f = self.decision(prospect_id, "lead"), self.decision(prospect_id, "founder")
        return f if lead and lead["decision"] == "qualified" and f and f["decision"] == "accepted" and f["id"] > lead["id"] else None

    async def meeting(self, state, prospect_id: str, starts_at: str, by: str) -> dict:
        lead, f = self.decision(prospect_id, "lead"), self.accepted(prospect_id)
        if not lead or lead["decision"] != "qualified":
            raise Refused("qualify the lead first")
        if not f:
            raise Refused("the founder has not accepted this lead, so no time can be confirmed")
        self._not_if_stopped(prospect_id)
        try:
            when = datetime.fromisoformat(starts_at)
        except ValueError:
            raise Refused("give the time as YYYY-MM-DDTHH:MM+04:00") from None
        if when.tzinfo is None:
            raise Refused("say which time zone, for example +04:00 for Dubai")
        was = (await state.person_record(prospect_id) or {"person": {"stage": ""}})["person"]["stage"]
        got = await state.record_booking(prospect_id, starts_at=starts_at, note="Founder accepted: " + f["detail"]["said"], by=by)
        if got is None:
            raise Refused("they opted out, so no meeting was recorded")
        if was in ("proposal", "won"):               # a kick-off call doesn't undo the deal
            await state.set_stage(prospect_id, was, by=by, reason="another meeting", manual=True)
        self.log(prospect_id, "meeting", "booked", {"at": starts_at}, by)
        return got

    async def deal(self, state, prospect_id: str, stage: str, value: int | None, next_step: str, by: str, founder_said: str = "") -> dict:
        """Opportunity after the founder's meeting: proposal, won or lost."""
        if stage not in ("proposal", "won", "lost"):
            raise Refused("stage is proposal, won or lost")
        rec = await state.person_record(prospect_id)
        if rec is None:
            raise Refused("no such person")
        if value is not None and value < 1:
            raise Refused("give the value as a whole number above 0, or leave it out")
        if stage != "lost":
            if not self.accepted(prospect_id):
                raise Refused("the founder has not accepted this lead, or it is no longer qualified")
            if not founder_said.strip():
                raise Refused("scope and price are the founder's: give --founder-said with their words")
            if not self._met(prospect_id, rec):
                raise Refused("no meeting is recorded for this lead, so there is no opportunity yet")
            if stage == "won" and not (value or self.agreed_value(prospect_id)):
                raise Refused("a win needs its value, as the founder states it")
        self.log(prospect_id, "commercial", stage, {"value": value, "founder_said": founder_said.strip(), "next": next_step, "heard": self._heard(rec)}, by)
        out = await state.set_deal(prospect_id, value=value, next_step=next_step or None)
        await state.set_stage(prospect_id, stage, by=by, reason=next_step or stage, manual=True)
        if self.account(rec["person"]["company_id"]):
            await self.sync(state, rec["person"]["company_id"])
        return out

    # ── what needs Kumar, and what was decided ──

    async def _people(self, state) -> dict:
        return {p.id: p for a in self.rows("SELECT company_id FROM accounts")
                for p in await state.get_contacts_for_company(a["company_id"])}

    async def todo(self, state) -> list[str]:
        """Everything waiting for a decision, each with the command to make it."""
        L, me = [], f"./rev {self.home.name}"
        soon = (date.today() + timedelta(days=14)).isoformat()         # an example date that is never in the past
        for r in self.rank():
            if r["target"] == "proposed" and not r["closed"]:
                L.append(f"Approve or reject the account {r['name']} (tier {r['tier']}):  {me} target \"{r['name']}\" approved --reason \"...\"")
        from revenue_engine import approval
        from sellbird.config import load_config
        waiting = await approval.waiting(self, state, load_config(str(self.config_file())))
        if waiting:
            L.append(f"Read and approve {len(waiting)} email(s):  {me} approve")
            if not approval.approver(self.home):
                L.append(f"First choose your approval passphrase, once for all workspaces:  {me} approver")
        for pid, p in (await self._people(state)).items():
            rec = await state.person_record(pid)
            lead, f, name = self.decision(pid, "lead"), self.decision(pid, "founder"), p.full_name()
            if self.asked_to_stop(rec["person"]):
                continue
            if self.wrote_again(pid, rec):
                L.append(f"{name} ({p.company}) wrote again after you closed this. Is it a lead now?  {me} qualify \"{name}\" qualified  or  {me} qualify \"{name}\" rejected --reason \"...\"")
                continue
            if rec["person"]["stage"] in ("won", "lost"):
                continue
            met = self._met(pid, rec)
            i, wait = self.intro_of(pid), self.waits_until(pid, rec)
            if wait:
                if wait["on"] <= date.today().isoformat():
                    L.append(f"Time to go back to {name} ({p.company}): {wait['why']}. Then record it:  {me} later \"{name}\" --on YYYY-MM-DD --why \"...\"  or  {me} qualify \"{name}\" qualified")
            elif i and not lead and i["decision"] == "introduced":
                L.append(f"{name} was introduced. Is it a lead?  {me} qualify \"{name}\" qualified")
            elif not lead and self._heard(rec):
                L.append(f"{name} replied. Is it a lead?  {me} qualify \"{name}\" qualified")
            elif i and not lead and i["decision"] in ("to_ask", "asked", "agreed") and i["detail"]["follow_up"] <= date.today().isoformat():
                via = i["detail"]["via"]
                step = {"to_ask": f"asked --via \"{via}\" --follow-up {soon}", "asked": f"agreed --via \"{via}\" --follow-up {soon}",
                        "agreed": f"introduced --via \"{via}\" --outcome \"...\""}[i["decision"]]
                L.append(f"Introduction to {name} via {via} is at '{i['decision'].replace('_', ' ')}'. Record the next step:  {me} intro \"{name}\" {step}  (or declined, or no_answer)")
            elif lead and lead["decision"] == "qualified" and (not f or f["decision"] == "more_info" or f["id"] < lead["id"]):
                L.append(f"Ask the founder about {name}:  {me} brief \"{name}\"  then  {me} founder \"{name}\" accepted --said \"...\"")
            elif lead and lead["decision"] == "qualified" and f["decision"] == "declined":       # still a lead, so it holds the colleagues
                L.append(f"The founder declined {name} ({p.company}). Close it, so their colleagues are free again:  {me} qualify \"{name}\" rejected --reason \"...\"")
            elif lead and lead["decision"] == "rejected":
                continue
            elif self.accepted(pid) and not met:
                L.append(f"Agree a time with {name}, then:  {me} meeting \"{name}\" --at {soon}T10:00+04:00")
            elif met and rec["person"]["stage"] == "meeting_booked":
                L.append(f"After {name}'s meeting, record what the founder decided:  {me} deal \"{name}\" proposal --value N --founder-said \"...\"")
        posts = await state.count_social_posts("pending_review")
        if posts:
            L.append(f"Read {posts} drafted post(s):  {me} post  then  {me} social approve ID  or  {me} social skip ID")
        L = L or ["Nothing is waiting for you."]
        stop = [f"{c['name']} is {c['cold_contact']}" for c in self.settings["countries"].values() if c["cold_contact"] != "open"]
        if stop:
            L.append("Cold email is off: " + ", ".join(stop) + ".")
        for name in dict.fromkeys(self.offer(r["company_id"]).get("service") for r in self.rank() if r["target"] != "rejected" and not r["closed"]):
            if name and not founder_approved(self.settings["services"][name]):
                L.append(f"When the founder agrees to the {name} offer, put this line under it in revenue.yaml:  founder_approved: {json.dumps(offer_text(self.settings['services'][name]), ensure_ascii=False)}")
        off = [n for n, s in self.settings["services"].items() if not founder_approved(s)]
        if off:
            L.append(f"The founder has not approved these offers: {', '.join(off)}.")
        return L

    async def _waiting_for(self, state, r: dict) -> str:
        """The first thing this account still needs, in the order it's needed."""
        if r["closed"]:
            return "nothing: they asked us not to write"
        if r["target"] != "approved":
            return "your yes or no as a target" if r["target"] == "proposed" else "nothing: you rejected it"
        people = [p for p in await state.get_contacts_for_company(r["company_id"])
                  if p.status != "opted_out" and not self.opted_out(self.domain(r), p.email, p.first_name, p.last_name)]
        stands = {p.id: await self.standing(state, p.id) for p in people}
        people = [p for p in people if stands[p.id][0] != "over"]          # the others there may still be worth a call
        for p in people:
            if wait := self.waits_until(p.id, await state.person_record(p.id)):
                return f"{wait['on']}, when {p.full_name()} asked to talk again"
            if stands[p.id][1] == AGAIN:
                return f"your answer: {p.full_name()} wrote again"
            if stands[p.id][0]:
                return f"nothing new: {p.full_name()} is at '{stands[p.id][1]}'"
        for q in self.settings.get("open_questions", []):
            if q.get("first"):
                return {"you": "your answer", "founder": "the founder's answer", "adviser": "advice"}[q["who"]] + f" on: {q['first']}"
        left = {p.id for p in people}
        if not any(self.current(b) and b["prospect_id"] in left for b in self.rows("SELECT * FROM buyers WHERE company_id=?", (r["company_id"],))):
            return "a confirmed contact"
        offer = self.offer(r["company_id"])
        if not founder_approved(offer):
            return f"the founder's yes to the {offer['service']} offer" if offer else "a verified need"
        steps = [i["decision"] for p in people if (i := self.intro_of(p.id))]
        if live := [x for x in steps if x not in ("declined", "no_answer")]:
            return f"the introduction, now at '{live[-1].replace('_', ' ')}'"
        return "someone who can introduce us" if r["cold_contact"] != "open" else "your approval of a first email"

    async def summary(self, state) -> dict:
        """This workspace's part of the report across all of them."""
        ranked, asks = self.rank(), {"you": [], "founder": [], "adviser": []}
        accounts = []
        for r in ranked:
            buyers = self.rows("SELECT * FROM buyers WHERE company_id=?", (r["company_id"],))
            accounts.append({"name": r["name"], "domain": self.domain(r), "tier": r["tier"], "fit": r["total"], "target": r["target"],
                             "contacts": len(buyers), "confirmed": sum(self.current(b) for b in buyers), "waiting": await self._waiting_for(state, r)})
        new = [r["name"] for r in ranked if r["target"] == "proposed" and not r["closed"]]
        if new:
            asks["you"].append(f"Say yes or no to {len(new)} account(s): {', '.join(new)}. Commands: ./rev {self.home.name} todo")
        asks["you"] += [x for x in await self.todo(state) if "./rev " in x and not x.startswith("Approve or reject the account")]
        live = [r for r in ranked if r["target"] != "rejected" and not r["closed"]]
        for name in dict.fromkeys(o["service"] for r in live if (o := self.offer(r["company_id"])) and not founder_approved(o)):
            using = [r["name"] for r in live if self.offer(r["company_id"]).get("service") == name]
            asks["founder"].append(f"Yes or no to this offer, for {', '.join(using)}: {offer_text(self.settings['services'][name])}")
        for q in self.settings.get("open_questions", []):
            asks[q["who"]].append(q["ask"])
        for code in sorted({r["country"] for r in live}):
            c = self.settings["countries"][code]
            if c["cold_contact"] != "open":
                asks["adviser"].append(f"Cold email to {c['name']} is {c['cold_contact']}: {c.get('why', '')}")
        results, by_source = dict.fromkeys(("qualified", "meetings", "open_value", "won_value"), 0), await self.report(state)
        for row in by_source.values():
            for k in results:
                results[k] += row[k]
        proposals = []
        for pid, p in (await self._people(state)).items():
            d = self.decision(pid, "commercial")
            if d and d["decision"] == "proposal" and (await state.person_record(pid))["person"]["stage"] == "proposal":
                value = self.agreed_value(pid)
                proposals.append(f"{p.company}, {p.full_name()}: {value:,} {self.settings['currency']}, since {d['at'][:10]}. Next: {d['detail']['next'] or 'not recorded'}")
        met = await self.intros(state)
        async with state._connect() as db, db.execute("SELECT count(*) FROM outbox WHERE status='sent'") as cur:
            sent = (await cur.fetchone())[0]
        return {"workspace": self.settings["workspace"], "currency": self.settings["currency"], "accounts": accounts, "asks": asks,
                "intros": [] if met == ["No introductions recorded."] else met, "results": results, "emails_sent": sent,
                "proposals": proposals, "candidates": len(await self.candidates(state)), "by_source": by_source,
                "paused": bool(await state.get_setting("sending_paused"))}

    async def history(self, state) -> list[str]:
        names = {a["company_id"]: a["name"] for a in self.rows("SELECT company_id, name FROM accounts")}
        names.update({k: f"{p.full_name()} ({p.company})" for k, p in (await self._people(state)).items()})
        def shown(detail):
            return json.dumps({k: v for k, v in json.loads(detail).items() if k != "signature"}, ensure_ascii=False)
        L = [(d["at"], f"{d['gate']}: {d['decision']}, {names.get(d['prospect_id'], d['prospect_id'])}, by {d['decided_by']}  {shown(d['detail'])}")
             for d in self.rows("SELECT * FROM decisions")]
        L += [((o["updated_at"] or "")[:19].replace(" ", "T"), f"outbox: {o['status']}, {o['to_email']}, \"{o['subject']}\"")
              for o in await state.get_outbox(limit=100000)]
        return [f"{at}  {text}" for at, text in sorted(L)] or ["Nothing has been decided yet."]

    # ── brief and attribution ──

    async def brief(self, state, prospect_id: str) -> str:
        lead = self.decision(prospect_id, "lead")
        if not lead or lead["decision"] != "qualified":
            raise Refused("qualify the lead first")
        self._not_if_stopped(prospect_id)
        rec = await state.person_record(prospect_id)
        p = rec["person"]
        acc = self.account(p["company_id"])
        if acc is None:
            raise Refused("this person's company is not an account in this workspace")
        roles = {b["prospect_id"]: b["role"] for b in self.rows("SELECT * FROM buyers WHERE company_id=?", (p["company_id"],))}
        met = self.intro_of(prospect_id)
        said = [m["content"] for c in rec["conversations"] for m in c["thread"] if m.get("sender") == "prospect"]
        sent = [e for e in rec["emails"] if e["status"] == "sent"]
        ev = sorted((e for e in self.evidence(p["company_id"]) if e["kind"] != "context"), key=lambda e: e["kind"])
        check = [e for e in ev if e["kind"] in ("unverified", "observed_gap")]
        others = [c for c in await state.get_contacts_for_company(p["company_id"]) if c.id != prospect_id]
        L = [f"# Founder brief: {acc['name']}", "",
             f"Decision needed: accept, decline, or ask for more. No time has been promised.", "",
             f"- Account: {acc['name']}, {self.settings['countries'][acc['country']]['name']}, {acc['segment']}",
             f"- Contact: {p['first_name']} {p['last_name']}, {p['title']} ({roles.get(prospect_id, 'role unknown').replace('_', ' ')})",
             "", "## Why now", *[f"- {e['kind']}: {e['claim']} ({e['source_url']}, seen {e['seen_on']})" for e in ev if e not in check],
             *(["", "## Not confirmed", *[f"- {e['claim']}" for e in check]] if check else []),
             "", "## Their words", *[f"> {t}".replace("\n", "\n> ") for t in said],
             *(["", "## Introduction", f"- Via {met['detail']['via']}: {met['decision'].replace('_', ' ')}. {met['detail']['outcome']}"] if met else []),
             "", f"## {self.settings['owner']}'s qualification", *[f"- {k}: {v}" for k, v in lead["detail"].items()],
             "", "## What we sent", *([f"- {e['sent_at'][:10]}: {e['subject']}" for e in sent] or ["- Nothing by email"]),
             "", "## Others at the company", *([f"- {c.first_name} {c.last_name}, {c.title} ({roles.get(c.id, 'role unknown').replace('_', ' ')})" for c in others] or ["- None identified"])]
        return "\n".join(L) + "\n"

    def agreed_value(self, prospect_id: str) -> int:
        """The last value recorded through `deal`, with the founder's words. A
        value from before the deal was lost belongs to that deal: a reopened
        one needs its own."""
        lost = self.rows("SELECT COALESCE(MAX(id), 0) AS id FROM decisions WHERE prospect_id = ? AND gate = 'commercial' AND decision = 'lost'", (prospect_id,))[0]["id"]
        got = self.rows("SELECT detail FROM decisions WHERE prospect_id = ? AND gate = 'commercial' AND decision IN ('proposal', 'won') AND id > ? ORDER BY id DESC", (prospect_id, lost))
        return next((v for r in got if (v := json.loads(r["detail"]).get("value")) is not None), 0)

    async def report(self, state) -> dict:
        """Pipeline and revenue by campaign. A person is credited once, to the
        first campaign that actually reached them; anyone else is credited to
        where they came from. Won value is what was typed in, nothing modelled."""
        async def q(sql):
            import aiosqlite
            async with state._connect() as db:
                db.row_factory = aiosqlite.Row
                async with db.execute(sql) as cur:
                    return [dict(r) for r in await cur.fetchall()]
        names = {c["id"]: c["name"] for c in await q("SELECT id, name FROM campaigns")}
        first = {}
        for r in await q("SELECT prospect_id, campaign_id FROM outbox WHERE status='sent' AND kind='sequence' "
                         "AND campaign_id != '' ORDER BY sent_at, rowid"):
            first.setdefault(r["prospect_id"], r["campaign_id"])
        replied = {r["prospect_id"] for r in await q("SELECT DISTINCT prospect_id FROM conversations")}
        met = {r["prospect_id"] for r in await q("SELECT DISTINCT prospect_id FROM meetings WHERE status='booked'")}
        out = {}
        for p in await q("SELECT id, stage, deal_value, lead_source FROM prospects"):
            cid = first.get(p["id"])
            met_via = self.intro_of(p["id"])
            via = met_via["detail"]["via"] if met_via and met_via["decision"] == "introduced" else ""
            active = cid or via or p["id"] in replied or p["id"] in met or p["stage"] not in ("new", "", None)
            if not active:
                continue
            key = f"campaign: {names.get(cid, cid)} [{cid[:8]}]" if cid else f"introduction: via {via}" if via else f"no campaign: {p['lead_source'] or 'cold_email'}"
            row = out.setdefault(key, dict(reached=0, replied=0, qualified=0, founder_accepted=0, meetings=0,
                                           open_value=0, won=0, won_value=0))
            row["reached"] += bool(cid)
            row["replied"] += p["id"] in replied
            lead = self.decision(p["id"], "lead")
            row["qualified"] += bool(lead and lead["decision"] == "qualified")
            row["founder_accepted"] += bool(self.accepted(p["id"]))
            # Sellbird's own buttons and agents can set a stage, a value or a
            # booking. Only what passed the gates here is counted.
            row["meetings"] += p["id"] in met and bool(self.rows("SELECT 1 FROM decisions WHERE prospect_id=? AND gate='founder' AND decision='accepted'", (p["id"],)))
            deal, value = self.decision(p["id"], "commercial"), self.agreed_value(p["id"])
            if not deal or deal["decision"] != p["stage"]:
                pass
            elif p["stage"] == "won":
                row["won"] += 1
                row["won_value"] += value
            elif p["stage"] == "proposal":
                row["open_value"] += value
        return out
