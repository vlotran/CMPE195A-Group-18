"""
Dosing access: who may use the nutrient and pH dosing controls.

Why: sign-up is open, and dosing adds chemicals to the reservoir. So dosing is
locked for every account except:
  - admins: emails listed in ADMIN_EMAILS (Pi .env), always unlocked
  - users who typed in a code from an admin (users.dosing_unlocked = 1)

How a user unlocks:
  1. "Get the code" -> a 6-digit code is emailed to EVERY admin, with the
     user's name and email. Only a hash of the code is stored.
  2. An admin who knows the person passes the code on (text, in person, ...).
  3. The user types it in -> unlocked for good on that account.

The code is tied to the account that asked for it, expires after
CODE_HOURS, and is thrown away after CODE_MAX_ATTEMPTS wrong guesses.
A new code can be requested every CODE_RESEND_SECONDS, so nobody can flood
the admins' inboxes.

Reading the dosing state stays open to every signed-in user (so the panel can
show what's happening); every dosing ACTION goes through require_dosing_access.
"""

from fastapi import Depends, HTTPException, status

from backend.src.api.routes.auth import get_current_user
from backend.src.config.settings import settings
from backend.src.storage import db_manager

CODE_HOURS = 24             # admins may not read email right away
CODE_MAX_ATTEMPTS = 5       # wrong guesses before the code is thrown away
CODE_RESEND_SECONDS = 300   # wait before the admins get emailed again

LOCKED_MESSAGE = (
    "Dosing is locked for your account. Click \"Get the code\" on the Dosing "
    "panel and enter the code an admin gives you."
)


def is_admin(user: dict) -> bool:
    return user["email"].strip().lower() in settings.admin_emails_list


async def has_access(user: dict) -> bool:
    return is_admin(user) or await db_manager.is_dosing_unlocked(user["id"])


async def access_info(user: dict) -> dict:
    """What the Dosing panel needs to show the lock (sent with every dosing state)"""
    admin = is_admin(user)
    unlocked = admin or await db_manager.is_dosing_unlocked(user["id"])
    info = {
        "unlocked": unlocked,
        "is_admin": admin,
        "code_requested": False,      # a valid code is waiting to be typed in
        "resend_after_seconds": 0,    # wait before "Get the code" works again
        "can_request": bool(settings.admin_emails_list and settings.smtp_username),
    }
    if not unlocked:
        code = await db_manager.get_dosing_code(user["id"])
        if code:
            # the resend wait counts from the last email, even if that code is used up
            info["resend_after_seconds"] = max(0, int(CODE_RESEND_SECONDS - code["age_seconds"]))
            info["code_requested"] = bool(code["is_valid"]) and code["attempts"] < CODE_MAX_ATTEMPTS
    return info


async def require_dosing_access(user: dict = Depends(get_current_user)) -> dict:
    """Use instead of get_current_user on routes that run the pumps (403 if locked)."""
    if not await has_access(user):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=LOCKED_MESSAGE)
    return user
