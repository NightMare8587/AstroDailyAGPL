"""The clip on the hard paywall. Its address and captions go out with `/v1/plans`, so both can change without an app update."""
import hashlib
import json
import logging
from functools import lru_cache
from pathlib import Path

from pydantic import BaseModel, Field, TypeAdapter, ValidationError

from ..config import get_settings

log = logging.getLogger(__name__)

FILE = Path(__file__).resolve().parent.parent / "content" / "paywall-20s-hi.mp4"
CAPTIONS = FILE.with_name("paywall_video.json")
PATH = f"/v1/media/{FILE.name}"


class Caption(BaseModel):
    start: float = Field(alias="from", serialization_alias="from", ge=0)  # seconds
    end: float = Field(alias="to", serialization_alias="to", gt=0)
    text: str


@lru_cache
def _fingerprint(file: Path) -> str:
    return hashlib.sha256(file.read_bytes()).hexdigest()[:8]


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
    # The app keeps the clip by its address: the fingerprint changes it when the file changes, even under the same name.
    return PaywallVideo(url=f"{PATH}?v={_fingerprint(FILE)}" if own else chosen, captions=captions)
