"""
IMAP email polling — feeds real inbound emails into the Email Intelligence
agent instead of requiring a manual curl to /webhooks/email-received.

Demo-grade: point this at a throwaway test inbox with an app password,
never a real personal account.
"""

import asyncio
import email
import imaplib
from email.header import decode_header
from typing import Any, Dict, List

from loguru import logger
from sqlalchemy.orm import Session

from database.models import IntegrationSetting

EMAIL_INTEGRATION_KEY = "email_integration"
POLL_INTERVAL_SECONDS = 30


def _load_config(db: Session) -> Dict[str, Any]:
    row = db.query(IntegrationSetting).filter(
        IntegrationSetting.key == EMAIL_INTEGRATION_KEY
    ).first()
    return row.value if row else {}


def _decode(value) -> str:
    if not value:
        return ""
    decoded, encoding = decode_header(value)[0]
    if isinstance(decoded, bytes):
        return decoded.decode(encoding or "utf-8", errors="ignore")
    return decoded


def _extract_body(msg) -> str:
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain" and not part.get("Content-Disposition"):
                payload = part.get_payload(decode=True)
                return payload.decode(errors="ignore") if payload else ""
        return ""
    payload = msg.get_payload(decode=True)
    return payload.decode(errors="ignore") if payload else ""


def _fetch_unseen(config: Dict[str, Any]) -> List[Dict[str, str]]:
    """Connect over IMAP and return parsed unseen messages (marks them \\Seen)."""
    messages = []
    conn = imaplib.IMAP4_SSL(config["imap_host"], config.get("imap_port", 993))
    try:
        conn.login(config["username"], config["password"])
        conn.select(config.get("folder", "INBOX"))
        status, data = conn.search(None, "UNSEEN")
        if status != "OK":
            return messages

        for msg_id in data[0].split():
            status, msg_data = conn.fetch(msg_id, "(RFC822)")
            if status != "OK":
                continue
            msg = email.message_from_bytes(msg_data[0][1])
            messages.append({
                "from": email.utils.parseaddr(msg.get("From"))[1],
                "to": email.utils.parseaddr(msg.get("To"))[1],
                "subject": _decode(msg.get("Subject")),
                "body": _extract_body(msg),
            })
    finally:
        conn.logout()

    return messages


async def poll_once(db: Session, orchestrator) -> Dict[str, Any]:
    """Fetch unseen emails from the configured mailbox and run each through the Email Intelligence agent."""
    config = _load_config(db)

    if not config.get("enabled") or not config.get("username") or not config.get("password"):
        return {"status": "skipped", "reason": "email integration not configured", "processed": 0}

    try:
        messages = await asyncio.to_thread(_fetch_unseen, config)
    except Exception as exc:
        logger.error(f"IMAP poll failed: {exc}")
        return {"status": "error", "detail": str(exc), "processed": 0}

    for message in messages:
        await orchestrator.process_email(message, db)

    return {"status": "ok", "processed": len(messages)}


async def start_background_poller(session_factory, orchestrator):
    """Background loop — polls the configured mailbox every POLL_INTERVAL_SECONDS."""
    while True:
        await asyncio.sleep(POLL_INTERVAL_SECONDS)
        db = session_factory()
        try:
            await poll_once(db, orchestrator)
        except Exception as exc:
            logger.error(f"Background email poll failed: {exc}")
        finally:
            db.close()
