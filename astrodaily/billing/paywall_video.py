"""The clip on the hard paywall. Its address and captions go out with `/v1/plans`, so both can change without an app update."""
import json
import logging
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from ..config import get_settings

log = logging.getLogger(__name__)

FILE = Path(__file__).resolve().parent.parent / "content" / "paywall-20s-hi.mp4"
CAPTIONS = FILE.with_name("paywall_video.json")
# The file's name is in the path: a new clip gets a new address, so no cache can serve the old one.
PATH = f"/v1/media/{FILE.name}"


class Caption(BaseModel):
    start: float = Field(alias="from", serialization_alias="from", ge=0)  # seconds
    end: float = Field(alias="to", serialization_alias="to", gt=0)
    text: str


class PaywallVideo(BaseModel):
    url: str  # starts with "/" when this server has the file
    captions: list[Caption]


_captions = TypeAdapter(list[Caption])


def paywall_video() -> PaywallVideo | None:
    """None: the paywall shows no video. A bad setting must never break the plans, so it only costs the video or its captions."""
    settings = get_settings()
    chosen = settings.paywall_video.strip()
    if not chosen:
        return None
    own = chosen == "builtin"
    if own and not FILE.is_file():
        log.error("paywall video file is missing")
        return None
    if not own and not chosen.startswith("https://"):
        log.error("PAYWALL_VIDEO must be 'builtin' or an https address")
        return None
    raw = settings.paywall_video_captions.strip()
    try:
        if raw:
            captions = _captions.validate_json(raw)
        else:
            captions = _captions.validate_python(json.loads(CAPTIONS.read_text(encoding="utf-8"))) if own else []
    except (OSError, ValueError, ValidationError):
        log.error("paywall video captions could not be read")
        captions = []
    return PaywallVideo(url=PATH if own else chosen, captions=captions)
