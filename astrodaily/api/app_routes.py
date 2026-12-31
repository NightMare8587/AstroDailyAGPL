"""Whether an installed app build should update itself through Google Play (docs/app-update.md). Public, no database."""
from typing import Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel

from ..config import get_settings
from ..ratelimit import limit

router = APIRouter(tags=["app"])


class UpdateOut(BaseModel):
    mode: Literal["none", "soft", "hard"]


@router.get("/v1/app/update", response_model=UpdateOut, dependencies=[Depends(limit("update", "rate_limit_default_per_minute"))])
def app_update(platform: str = Query(max_length=20), build: int = Query(ge=0)) -> UpdateOut:
    s = get_settings()
    if platform != "android":
        return UpdateOut(mode="none")
    if (s.update_hard_below is not None and build < s.update_hard_below) or build in s.update_hard_build_set:
        return UpdateOut(mode="hard")
    if s.update_soft_below is not None and build < s.update_soft_below:
        return UpdateOut(mode="soft")
    return UpdateOut(mode="none")
