"""Files this server hands out itself. Public: the player sends no sign-in."""
from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from ..billing import paywall_video

router = APIRouter(tags=["media"])


@router.api_route(paywall_video.PATH, methods=["GET", "HEAD"], include_in_schema=False)
def paywall_clip() -> FileResponse:
    """The paywall's clip. FileResponse answers Range requests, which video players use."""
    if not paywall_video.FILE.is_file():
        raise HTTPException(status_code=404, detail="Not found")
    return FileResponse(paywall_video.FILE, media_type="video/mp4", headers={"Cache-Control": "public, max-age=604800"})
