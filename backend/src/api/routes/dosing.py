"""Nutrient and pH dosing controls (shared ESP32 dosing board).

NEW (dosing access): every action that runs or changes the pumps requires
access (services/dosing_access.py). Reading the state stays open to any
signed-in user, and each state reply carries an "access" object so the panel
knows whether to show the controls or the lock.

    GET  /api/dosing/                 state + access
    POST /api/dosing/access/request   email a code to the admins ("Get the code")
    POST /api/dosing/access/verify    type in the code -> unlocked
"""

from typing import Literal, NoReturn

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel, Field, field_validator

from backend.src.api.routes.auth import get_current_user
from backend.src.config.settings import settings
from backend.src.services import auth, dosing_access
from backend.src.services.account_emails import build_dosing_code_email
from backend.src.services.dosing_access import require_dosing_access
from backend.src.services.dosing_manager import dosing_manager
from backend.src.services.email_service import send_email
from backend.src.storage import db_manager
from backend.src.utils.logger import logger

router = APIRouter(prefix="/api/dosing", tags=["dosing"])


class DoseRequest(BaseModel):
    # "nutrients" doses Base A, waits a minute, then the same amount of Base B
    pump: Literal["ph_down", "ph_up", "nutrient_a", "nutrient_b", "nutrients"]
    ml: float = Field(gt=0, le=20)


class AutomaticRequest(BaseModel):
    ph: bool
    nutrients: bool


class AccessCode(BaseModel):
    code: str

    @field_validator("code")
    @classmethod
    def strip_spaces(cls, v: str) -> str:
        # people paste "048 213" or " 048213 " from an email or a text
        return "".join(v.split())


# Same wording for wrong, expired and used-up codes
_BAD_CODE = "That code is incorrect or has expired. Check the code or get a new one"


def _raise(exc: Exception) -> NoReturn:
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, RuntimeError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    logger.error(f"Dosing request failed: {exc}")
    raise HTTPException(status_code=503, detail="Dosing is unavailable") from exc


async def _state(user: dict) -> dict:
    """Dosing state plus this user's access (the panel uses it to show the lock)"""
    state = await dosing_manager.get_state(user["id"])
    return {**state, "access": await dosing_access.access_info(user)}


@router.get("/")
async def get_dosing_state(user: dict = Depends(get_current_user)):
    return await _state(user)


# ACCESS (NEW)

@router.post("/access/request")
async def request_access_code(
    background: BackgroundTasks, user: dict = Depends(get_current_user)
):
    """
    "Get the code": email a new 6-digit code to every admin.
    A new code replaces the old one, but not more often than every
    CODE_RESEND_SECONDS, so the admins' inboxes can't be flooded.
    """
    if await dosing_access.has_access(user):
        return await _state(user)  # already unlocked: nothing to do

    admins = settings.admin_emails_list
    if not admins or not settings.smtp_username:
        raise HTTPException(
            status_code=503,
            detail="Access codes can't be sent right now (no admin email set up). Contact the team.",
        )

    current = await db_manager.get_dosing_code(user["id"])
    if current and current["age_seconds"] < dosing_access.CODE_RESEND_SECONDS:
        wait = int(dosing_access.CODE_RESEND_SECONDS - current["age_seconds"]) + 1
        raise HTTPException(
            status_code=429,
            detail=f"A code was sent recently. You can ask again in {(wait + 59) // 60} min.",
            headers={"Retry-After": str(wait)},
        )

    code = auth.new_reset_code()  # same random 6-digit generator as password resets
    await db_manager.save_dosing_code(
        user["id"], auth.hash_password(code), dosing_access.CODE_HOURS * 60
    )
    email = build_dosing_code_email(user["name"], user["email"], code, dosing_access.CODE_HOURS)
    for admin in admins:
        background.add_task(send_email, admin, *email)
    logger.info(f"Dosing access code for user {user['id']} emailed to {len(admins)} admin(s)")
    return await _state(user)


@router.post("/access/verify")
async def verify_access_code(body: AccessCode, user: dict = Depends(get_current_user)):
    """
    Check the code. Correct -> dosing unlocked for this account for good.
    CODE_MAX_ATTEMPTS wrong codes throw the code away; a new one is needed.
    """
    if await dosing_access.has_access(user):
        return await _state(user)

    current = await db_manager.get_dosing_code(user["id"])
    if (current is None or not current["is_valid"]
            or current["attempts"] >= dosing_access.CODE_MAX_ATTEMPTS):
        auth.verify_password(body.code, auth.DUMMY_HASH)  # same time as a real check
        if current is not None:
            await db_manager.delete_dosing_code(user["id"])  # expired or used up
        raise HTTPException(status_code=400, detail=_BAD_CODE)

    if not auth.verify_password(body.code, current["code_hash"]):
        await db_manager.add_dosing_code_attempt(user["id"])
        left = dosing_access.CODE_MAX_ATTEMPTS - current["attempts"] - 1
        detail = _BAD_CODE if left > 0 else "Too many wrong codes. Get a new code."
        raise HTTPException(status_code=400, detail=detail)

    await db_manager.unlock_dosing(user["id"])
    logger.info(f"User {user['id']} unlocked dosing with an admin code")
    return await _state(user)


# DOSING ACTIONS: all need access (403 while locked)

@router.post("/dose")
async def dose(request: DoseRequest, user: dict = Depends(require_dosing_access)):
    """Start a manual dose. Returns right away; the dose runs in the background."""
    try:
        await dosing_manager.manual_dose(request.pump, request.ml, user["id"])
    except Exception as exc:
        _raise(exc)
    return await _state(user)


@router.post("/stop")
async def stop(user: dict = Depends(require_dosing_access)):
    """Stop any running pump right now."""
    try:
        await dosing_manager.stop_now()
    except Exception as exc:
        _raise(exc)
    return await _state(user)


@router.put("/automatic")
async def set_automatic(request: AutomaticRequest, user: dict = Depends(require_dosing_access)):
    """Turn automatic pH and/or nutrient dosing on or off, using this user's profile."""
    try:
        await dosing_manager.set_automatic(request.ph, request.nutrients, user["id"])
    except Exception as exc:
        _raise(exc)
    return await _state(user)


@router.post("/nutrient-added")
async def confirm_nutrient_added(user: dict = Depends(require_dosing_access)):
    """The user checked that Base A / Base B went in although the board never confirmed it."""
    try:
        await dosing_manager.confirm_nutrient_added()
    except Exception as exc:
        _raise(exc)
    return await _state(user)


@router.post("/balance")
async def balance(user: dict = Depends(require_dosing_access)):
    """Add whichever of Base A / Base B is behind. The amount is worked out on the Pi."""
    try:
        await dosing_manager.balance_now(user["id"])
    except Exception as exc:
        _raise(exc)
    return await _state(user)


@router.post("/reset")
async def reset(user: dict = Depends(require_dosing_access)):
    """Clear a dosing shutoff once the problem has been fixed."""
    try:
        await dosing_manager.reset_shutoff()
    except Exception as exc:
        _raise(exc)
    return await _state(user)
