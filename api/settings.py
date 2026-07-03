"""
Integration Settings API — lets the frontend configure the IMAP mailbox
the Email Intelligence agent polls, without editing .env and restarting.

Demo-grade only: credentials are stored in Postgres as plaintext JSONB.
Never point this at a real personal inbox — use a throwaway test account
with an app password.
"""

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel

from database.connection import get_db
from database.models import IntegrationSetting

router = APIRouter()

EMAIL_INTEGRATION_KEY = "email_integration"


class EmailIntegrationConfig(BaseModel):
    enabled: bool = False
    imap_host: str = "imap.gmail.com"
    imap_port: int = 993
    username: str = ""
    password: str = ""
    folder: str = "INBOX"


def _get_config(db: Session) -> dict:
    row = db.query(IntegrationSetting).filter(
        IntegrationSetting.key == EMAIL_INTEGRATION_KEY
    ).first()
    if not row:
        return EmailIntegrationConfig().dict()
    return row.value


def _mask(config: dict) -> dict:
    masked = dict(config)
    masked["password"] = "••••••••" if config.get("password") else ""
    return masked


@router.get("/email-integration")
async def get_email_integration(db: Session = Depends(get_db)):
    """Return the current IMAP config with the password masked."""
    config = _get_config(db)
    status = "not_configured"
    if config.get("enabled") and config.get("username") and config.get("password"):
        status = "enabled"
    elif config.get("username"):
        status = "disabled"
    return {"status": status, "config": _mask(config)}


@router.put("/email-integration")
async def update_email_integration(
    body: EmailIntegrationConfig,
    db: Session = Depends(get_db)
):
    """Create or update the IMAP config used by the email poller."""
    row = db.query(IntegrationSetting).filter(
        IntegrationSetting.key == EMAIL_INTEGRATION_KEY
    ).first()

    if row:
        row.value = body.dict()
    else:
        row = IntegrationSetting(key=EMAIL_INTEGRATION_KEY, value=body.dict())
        db.add(row)

    db.commit()
    return {"status": "saved", "config": _mask(body.dict())}


@router.post("/email-integration/poll-now")
async def poll_now(request: Request, db: Session = Depends(get_db)):
    """Trigger an immediate IMAP poll instead of waiting for the schedule."""
    from integrations.email_poller import poll_once
    result = await poll_once(db, request.app.state.orchestrator)
    return result
