"""An approval that needs the passphrase.

Sellbird's own "approved" is a word in its database: the dashboard, a command
or any script can put it there. Here an approval is a signature over the exact
email. The signing key opens only with the approver's passphrase, which is
never stored. The gate checks the signature just before each send, so a changed
email, a changed status or a copied approval doesn't pass.

One approver for all workspaces: workspaces/approver.json.

The limit: this stops mistakes, Sellbird's own buttons and ordinary scripts. A
program that sets out to cheat under the same Mac login could replace that file,
or this code. Every approval is in `log`, and `approver` asks for a new
passphrase only when the file is gone, which is a sign someone moved it."""
from __future__ import annotations

import base64
import hashlib
import json
import os
from pathlib import Path

from revenue_engine.core import Refused, now

SIGNED = ("prospect_id", "kind", "step", "to_email", "subject", "body")
MIN_PASSPHRASE = 12
ONE_WAY = "Approve emails with:  ./rev {} approve   (it asks for your passphrase)"


def _need_cryptography() -> None:
    import importlib.util
    if importlib.util.find_spec("cryptography") is None:
        raise Refused("approvals need one more package. In the Sellbird folder run:  .venv/bin/pip install cryptography")


def _file(home) -> Path:
    return Path(home).parent / "approver.json"


def approver(home) -> dict | None:
    f = _file(home)
    return json.loads(f.read_text()) if f.is_file() else None


def create(home, name: str, passphrase: str) -> None:
    _need_cryptography()
    from cryptography.hazmat.primitives import serialization as ser
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if len(passphrase) < MIN_PASSPHRASE:
        raise Refused(f"use at least {MIN_PASSPHRASE} characters")
    key = Ed25519PrivateKey.generate()
    data = {"name": name, "created": now(),
            "public": base64.b64encode(key.public_key().public_bytes(ser.Encoding.Raw, ser.PublicFormat.Raw)).decode(),
            "locked_key": key.private_bytes(ser.Encoding.PEM, ser.PrivateFormat.PKCS8,
                                            ser.BestAvailableEncryption(passphrase.encode())).decode()}
    try:
        fd = os.open(_file(home), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        raise Refused(f"an approver already exists. To replace them, move {_file(home)} away yourself; "
                      "every open approval then lapses") from None
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1)


def _unlock(home, passphrase: str):
    _need_cryptography()
    from cryptography.hazmat.primitives import serialization as ser
    who = approver(home)
    if who is None:
        raise Refused("no approver is set up yet: run  ./rev esgweise approver")
    try:
        return who, ser.load_pem_private_key(who["locked_key"].encode(), passphrase.encode())
    except (ValueError, TypeError):
        raise Refused("wrong passphrase; nothing was approved") from None


def _message(home, item: dict, footer: str, name: str, at: str) -> bytes:
    return json.dumps({"workspace": Path(home).resolve().name, "outbox_id": item.get("id"), "approver": name, "at": at,
                       "footer": footer, **{k: str(item.get(k) or "") for k in SIGNED}}, sort_keys=True).encode()


def footer(config) -> str:
    """Added to cold email after the draft, so it is part of what is approved."""
    from sellbird.config import compliance_footer_lines
    return "\n".join(compliance_footer_lines(config))


def _history(book, outbox_id) -> list[dict]:
    got = book.rows("SELECT * FROM decisions WHERE gate IN ('approval', 'email') AND json_extract(detail, '$.outbox_id') = ? "
                    "ORDER BY id", (outbox_id,))
    return [{**r, "detail": json.loads(r["detail"])} for r in got]


def problem(book, item: dict, config) -> tuple[str, str]:
    """('', '') when this exact email has a live approval, else (cancel|hold, why)."""
    _need_cryptography()
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    owner, past = book.settings["owner"], _history(book, item.get("id"))
    if any(d["decision"] == "rejected" for d in past):
        return "cancel", "this email was rejected"
    last = next((d for d in reversed(past) if d["decision"] == "approved" and d["detail"].get("signature")), None)
    who = approver(book.home)
    if last is None or who is None or who["name"] != owner:
        return "hold", f"{owner} has not approved this email"
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(who["public"])).verify(
            base64.b64decode(last["detail"]["signature"]),
            _message(book.home, item, footer(config), owner, last["detail"].get("at") or ""))
    except (InvalidSignature, ValueError):
        return "hold", f"this is not the email {owner} approved, or the approval is not genuine"
    if any(d["decision"] == "released" and d["id"] > last["id"] for d in past):
        return "hold", "this approval was already used for one send"
    return "", ""


async def waiting(book, state, config) -> list[dict]:
    """Emails that need a decision: new drafts, and any marked approved some
    other way or changed since."""
    items = await state.get_outbox(status="pending_review", limit=500)
    items += [i for i in await state.get_outbox(status="approved", limit=500) if problem(book, i, config)[0]]
    return [i for i in items if problem(book, i, config)[0] != "cancel"]


async def approve(book, state, config, items: list[dict], passphrase: str) -> int:
    """Sign these emails as they were shown. Allows the send and nothing else:
    leads, meetings and deals have gates of their own."""
    owner = book.settings["owner"]
    try:
        who, key = _unlock(book.home, passphrase)
        if who["name"] != owner:
            raise Refused(f"the approver is {who['name']}, but this workspace names {owner}")
    except Refused as e:
        for i in items:
            book.log(i["prospect_id"], "approval", "refused", {"outbox_id": i["id"], "why": str(e)}, "unknown")
        raise
    for i in items:
        if problem(book, i, config)[0] == "cancel":
            raise Refused("a rejected email can't be approved; write a new one")
        at = now()
        book.log(i["prospect_id"], "approval", "approved", {
            "outbox_id": i["id"], "to": i["to_email"], "subject": i["subject"], "at": at,
            "text_sha256": hashlib.sha256(i["body"].encode()).hexdigest(),
            "signature": base64.b64encode(key.sign(_message(book.home, i, footer(config), owner, at))).decode()}, owner)
        await _sellbird["approve"](state, i["id"])
    return len(items)


async def reject(book, state, outbox_id: str, by: str) -> int:
    """Final, also for an email already approved. Stopping needs no passphrase."""
    item = await state.get_outbox_item(outbox_id)
    n = await _sellbird["reject"](state, outbox_id)
    if n:
        book.write("UPDATE decisions SET detail = json_remove(detail, '$.signature') WHERE gate='approval' "
                   "AND json_extract(detail, '$.outbox_id') = ?", (outbox_id,))
        book.log(item["prospect_id"], "approval", "rejected", {"outbox_id": outbox_id, "to": item["to_email"], "subject": item["subject"]}, by)
        if item["kind"] == "sequence" and item["step"] == 1:        # its follow-ups go too, and a new one may be written
            await book.start_over(state, [item["prospect_id"]], "the first email was rejected")
    return n


_sellbird: dict = {}


def close_other_ways(home) -> None:
    """Inside a workspace, Sellbird's own approve buttons and commands say no,
    its rejections are recorded, and texts and Instantly campaigns, which never
    pass the send gate, are off. `home` is a function, read at each call."""
    from sellbird.integrations.instantly import InstantlyClient
    from sellbird.integrations.twilio import TwilioClient, TwilioError
    from sellbird.state import StateManager
    from revenue_engine.core import Book
    if _sellbird:
        return
    _sellbird.update(approve=StateManager.approve_outbox, reject=StateManager.reject_outbox_item, suppress=StateManager.add_suppression)

    async def add_suppression(self, kind, value, reason="manual", source=""):
        """A person's no replaces an earlier bounce, which counts only here."""
        new = await _sellbird["suppress"](self, kind, value, reason, source)
        if not new and reason != "bounced":
            async with self._connect() as db:
                cur = await db.execute("UPDATE suppressions SET reason = ?, source = ? WHERE kind = ? AND value = ? AND reason = 'bounced'",
                                       (reason if reason in self.SUPPRESSION_REASONS else "manual", source[:200], kind, self.suppression_key(kind, value)))
                await db.commit()
                new = cur.rowcount > 0
        return new
    StateManager.add_suppression = add_suppression

    async def approve_outbox(self, item_id=None):
        book = Book(home())
        item = (await self.get_outbox_item(item_id) or {}) if item_id else {}
        book.log(item.get("prospect_id") or "", "approval", "refused",
                 {"outbox_id": item_id or "all", "why": "tried without the passphrase"}, "dashboard or command")
        raise Refused(ONE_WAY.format(book.home.name))

    async def reject_outbox_item(self, item_id):
        return await reject(Book(home()), self, item_id, "dashboard or command")

    async def no_text(self, *_a, **_k):
        raise TwilioError("texts are off in this workspace: they have no approval check")

    async def no_instantly(self, *_a, **_k):
        raise Refused("Instantly is off in this workspace: it has no approval check")

    StateManager.approve_outbox, StateManager.reject_outbox_item = approve_outbox, reject_outbox_item
    TwilioClient.send = no_text
    for name in ("create_campaign", "activate_campaign", "add_leads", "send_reply"):
        getattr(InstantlyClient, name)          # an upgrade that renames one must be noticed
        setattr(InstantlyClient, name, no_instantly)
