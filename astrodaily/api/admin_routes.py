"""Hand-written push messages, behind a secret key. Off (404) until ADMIN_API_KEY is set on the server."""
import hmac

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..notify.custom import CustomPushError, send_custom
from ..notify.sender import LogSender, make_sender

router = APIRouter(prefix="/v1/admin", tags=["admin"], include_in_schema=False)


class PushIn(BaseModel):
    title: str
    body: str
    click_action: str | None = None  # today, chart, ask, sounds, me or premium
    email: str | None = None  # every active phone of this account
    token: str | None = None  # or one FCM token
    everyone: bool = False  # or every active phone ...
    confirm_everyone: bool = False  # ... which must be confirmed
    dry_run: bool = False


class PushOut(BaseModel):
    sender: str  # "fcm" really sends; "log" means no credentials are set and nothing went out
    devices: int
    sent: int
    dead: int
    failed: int
    dry_run: bool


def _require_key(key: str | None) -> None:
    secret = get_settings().admin_api_key
    if not secret:
        raise HTTPException(status_code=404)  # as if it did not exist
    if not key or not hmac.compare_digest(key.encode(), secret.encode()):
        raise HTTPException(status_code=401, detail="Wrong key")


@router.post("/push", response_model=PushOut)
def push(body: PushIn, x_admin_key: str | None = Header(default=None), db: Session = Depends(get_db)) -> PushOut:
    _require_key(x_admin_key)
    if body.everyone and not (body.confirm_everyone or body.dry_run):
        raise HTTPException(status_code=422, detail="everyone needs confirm_everyone: true")
    sender = LogSender() if body.dry_run else make_sender(get_settings().fcm_service_account_json)
    try:
        res = send_custom(db, sender, title=body.title, body=body.body, click_action=body.click_action,
                          email=body.email, token=body.token, everyone=body.everyone, dry_run=body.dry_run)
    except CustomPushError as e:
        raise HTTPException(status_code=422, detail=str(e))
    return PushOut(sender=res.sender, devices=res.devices, sent=res.sent, dead=res.dead, failed=res.failed,
                   dry_run=res.dry_run)
