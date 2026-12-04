"""Nutrient and pH dosing controls (shared ESP32 dosing board)."""

from typing import Literal, NoReturn

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from backend.src.api.routes.auth import get_current_user
from backend.src.services.dosing_manager import dosing_manager
from backend.src.utils.logger import logger

router = APIRouter(prefix="/api/dosing", tags=["dosing"])


class DoseRequest(BaseModel):
    # "nutrients" doses Base A, waits a minute, then the same amount of Base B
    pump: Literal["ph_down", "ph_up", "nutrient_a", "nutrient_b", "nutrients"]
    ml: float = Field(gt=0, le=20)


class AutomaticRequest(BaseModel):
    ph: bool
    nutrients: bool


def _raise(exc: Exception) -> NoReturn:
    if isinstance(exc, ValueError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, RuntimeError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    logger.error(f"Dosing request failed: {exc}")
    raise HTTPException(status_code=503, detail="Dosing is unavailable") from exc


@router.get("/")
async def get_dosing_state(user: dict = Depends(get_current_user)):
    return await dosing_manager.get_state(user["id"])


@router.post("/dose")
async def dose(request: DoseRequest, user: dict = Depends(get_current_user)):
    """Start a manual dose. Returns right away; the dose runs in the background."""
    try:
        await dosing_manager.manual_dose(request.pump, request.ml, user["id"])
    except Exception as exc:
        _raise(exc)
    return await dosing_manager.get_state(user["id"])


@router.post("/stop")
async def stop(user: dict = Depends(get_current_user)):
    """Stop any running pump right now."""
    try:
        await dosing_manager.stop_now()
    except Exception as exc:
        _raise(exc)
    return await dosing_manager.get_state(user["id"])


@router.put("/automatic")
async def set_automatic(request: AutomaticRequest, user: dict = Depends(get_current_user)):
    """Turn automatic pH and/or nutrient dosing on or off, using this user's profile."""
    try:
        await dosing_manager.set_automatic(request.ph, request.nutrients, user["id"])
    except Exception as exc:
        _raise(exc)
    return await dosing_manager.get_state(user["id"])


@router.post("/base-b-added")
async def confirm_base_b_added(user: dict = Depends(get_current_user)):
    """The user checked that Base B went in although the board never confirmed it."""
    try:
        await dosing_manager.confirm_base_b_added()
    except Exception as exc:
        _raise(exc)
    return await dosing_manager.get_state(user["id"])


@router.post("/reset")
async def reset(user: dict = Depends(get_current_user)):
    """Clear a dosing shutoff once the problem has been fixed."""
    try:
        await dosing_manager.reset_shutoff()
    except Exception as exc:
        _raise(exc)
    return await dosing_manager.get_state(user["id"])
