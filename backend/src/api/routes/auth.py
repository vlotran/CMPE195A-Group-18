## `backend/src/api/routes/auth.py`

"""
Authentication endpoints 

    POST /api/auth/register   create an account (+ copies of the example profiles)
    POST /api/auth/login      email + password -> session token
    POST /api/auth/logout     end the current session
    GET  /api/auth/me         who is logged in (used to restore a login on refresh)
    DELETE /api/auth/me       delete the logged-in account and everything it owns

Other routes protect themselves with `Depends(get_current_user)`.
The browser sends the token as:  Authorization: Bearer <token>
"""

import asyncio
import re

import aiosqlite
from email_validator import EmailNotValidError, validate_email
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator

from backend.src.config.settings import settings
from backend.src.services import auth, login_limiter
from backend.src.services.account_emails import (
    build_email_change_code_email,
    build_email_changed_email,
    build_goodbye_email,
    build_password_changed_email,
    build_reset_code_email,
    build_welcome_email,
)
from backend.src.services.email_service import send_email
from backend.src.services.data_collector import data_collector
from backend.src.storage import db_manager
from backend.src.utils.logger import logger

router = APIRouter(prefix="/api/auth", tags=["auth"])

# auto_error=False: we raise our own 401 with a clear message
_bearer = HTTPBearer(auto_error=False)

# Deliberately simple: something@something.something. Avoids an extra dependency
# (pydantic's EmailStr needs the email-validator package).
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


#  REQUEST / RESPONSE MODELS 

class RegisterRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    email: str = Field(..., max_length=254)
    password: str = Field(..., min_length=8, max_length=128)

    @field_validator("name")
    @classmethod
    def strip_name(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Name is required")
        return v

    @field_validator("email")
    @classmethod
    def check_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("Enter a valid email address")
        return v


class EmailChangeRequest(BaseModel):
    """Step 1 of changing the email: the new address + current password."""
    new_email: str = Field(..., max_length=254)
    password: str = Field(..., min_length=1)

    @field_validator("new_email")
    @classmethod
    def check_email(cls, v: str) -> str:
        v = v.strip().lower()
        if not _EMAIL_RE.match(v):
            raise ValueError("Enter a valid email address")
        return v


class EmailChangeConfirm(BaseModel):
    """Step 2: the code that was emailed to the new address."""
    code: str

    @field_validator("code")
    @classmethod
    def six_digits(cls, v: str) -> str:
        v = v.replace(" ", "").strip()
        if not re.fullmatch(r"\d{6}", v):
            raise ValueError("Enter the 6-digit code from the email")
        return v


class ResetRequest(BaseModel):
    """Step 1 of a password reset: where to send the code."""
    email: str = Field(..., max_length=254)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class ResetConfirm(BaseModel):
    """Step 2: the emailed code and the new password."""
    email: str = Field(..., max_length=254)
    code: str
    new_password: str = Field(..., min_length=8, max_length=128)  # same rule as sign-up

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()

    @field_validator("code")
    @classmethod
    def six_digits(cls, v: str) -> str:
        v = v.replace(" ", "").strip()
        if not re.fullmatch(r"\d{6}", v):
            raise ValueError("Enter the 6-digit code from the email")
        return v


class LoginRequest(BaseModel):
    email: str
    password: str

    @field_validator("email")
    @classmethod
    def normalize_email(cls, v: str) -> str:
        return v.strip().lower()


class UserOut(BaseModel):
    id: int
    name: str
    email: str


class DeleteAccountRequest(BaseModel):
    password: str = Field(min_length=1)


class LoginResponse(BaseModel):
    token: str
    expires_in_hours: int
    user: UserOut


# DEPENDENCIES 

async def get_current_user(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> dict:
    """
    Use in any route that needs a logged-in user:
        async def route(user: dict = Depends(get_current_user)): ...
    401 if the token is missing, unknown, logged out or expired.
    """
    if creds is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Not logged in",
            headers={"WWW-Authenticate": "Bearer"},
        )
    user = await db_manager.get_session_user(auth.hash_token(creds.credentials))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please sign in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


async def get_optional_user(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
) -> dict | None:
    """Like get_current_user, but None instead of 401 (for public routes)."""
    if creds is None:
        return None
    return await db_manager.get_session_user(auth.hash_token(creds.credentials))


# HELPERS

async def _require_mail_domain(email: str) -> None:
    """
    422 if the email's domain can't receive mail (typos like gmail.con, or
    example.com, which publishes "no mail here" in DNS)

    Runs in a thread because the DNS lookup blocks, and blocking the event loop
    would pause the sensor loop too. 
    
    If DNS itself is unreachable the library
    lets the address through, so an internet blip doesn't stop sign-ups
    """
    if not settings.check_email_domain:
        return
    try:
        await asyncio.to_thread(validate_email, email, check_deliverability=True)
    except EmailNotValidError:
        raise HTTPException(
            status_code=422,
            detail="This email domain can't receive mail. Please check the address.",
        )


# ROUTES 

@router.post("/register", status_code=201, response_model=UserOut)
async def register(body: RegisterRequest, background: BackgroundTasks):
    """
    Create an account. The new user starts with their own copy of every
    example threshold profile; what they add or delete later only affects them
    """
    await _require_mail_domain(body.email)

    try:
        user_id = await db_manager.create_user(
            body.name, body.email, auth.hash_password(body.password)
        )
    except aiosqlite.IntegrityError:
        raise HTTPException(
            status_code=409, detail="An account with this email already exists"
        )

    await db_manager.seed_user_profiles(user_id)
    data_collector.invalidate_config()  # new user's active profile -> start alerting

    # Welcome email, sent after the response so a slow mail server doesn't
    # delay sign-up. A failed send is only logged; the account still exists.
    background.add_task(send_email, body.email, *build_welcome_email(body.name))
    return UserOut(id=user_id, name=body.name, email=body.email)


# PASSWORD RESET: a 6-digit code is emailed, then typed into the app.
# Used by "Reset Password" on the Account page and "Forgot password?" on sign-in

# Same wording whether the code is wrong, expired, used up, or the email has
# no account, so the reply never reveals which emails are registered
_BAD_CODE = "That code is incorrect or has expired. Check the code or request a new one."


@router.post("/password-reset/request")
async def request_password_reset(body: ResetRequest, background: BackgroundTasks):
    """
    Email a reset code. Always answers the same way, so it can't be used to
    find out which emails have accounts.
    A new code replaces the old one, but not more often than once a minute,
    so nobody can flood someone's inbox.
    """
    user = await db_manager.get_user_by_email(body.email)
    if user is not None:
        current = await db_manager.get_reset_code(user["id"])
        recently_sent = current and current["age_seconds"] < auth.RESET_CODE_RESEND_SECONDS
        if not recently_sent:
            code = auth.new_reset_code()
            await db_manager.save_reset_code(
                user["id"], auth.hash_password(code), auth.RESET_CODE_MINUTES
            )
            background.add_task(
                send_email, user["email"],
                *build_reset_code_email(user["name"], code, auth.RESET_CODE_MINUTES),
            )
            logger.info(f"Password reset code sent to user {user['id']}")

    return {"status": "sent", "resend_after_seconds": auth.RESET_CODE_RESEND_SECONDS}


@router.post("/password-reset/confirm")
async def confirm_password_reset(body: ResetConfirm, background: BackgroundTasks):
    """
    Check the code and set the new password. On success every session of the
    account is signed out, so the user signs in again with the new password.
    5 wrong codes throw the code away; a new one has to be requested.
    """
    user = await db_manager.get_user_by_email(body.email)
    current = await db_manager.get_reset_code(user["id"]) if user else None

    if current is None or not current["is_valid"] or current["attempts"] >= auth.RESET_CODE_MAX_ATTEMPTS:
        auth.verify_password(body.code, auth.DUMMY_HASH)  # same time as a real check
        if current is not None:
            await db_manager.delete_reset_code(user["id"])  # expired or used up
        raise HTTPException(status_code=400, detail=_BAD_CODE)

    if not auth.verify_password(body.code, current["code_hash"]):
        await db_manager.add_reset_attempt(user["id"])
        raise HTTPException(status_code=400, detail=_BAD_CODE)

    await db_manager.reset_password(user["id"], auth.hash_password(body.new_password))
    logger.info(f"User {user['id']} reset their password")
    background.add_task(send_email, user["email"], *build_password_changed_email(user["name"]))
    return {"status": "success", "message": "Password updated. Please sign in."}


# CHANGE EMAIL: password first, then a 6-digit code sent to the new addres
# The account keeps the old email until the code is confirmed

def _mask_email(email: str) -> str:
    """'thai.nguyenasds@gmail.com' -> '***********asds@gmail.com' (same as the frontend)."""
    name, _, domain = email.rpartition("@")
    keep = 4 if len(name) > 4 else (1 if len(name) > 1 else 0)
    return "*" * (len(name) - keep) + name[len(name) - keep:] + "@" + domain


@router.post("/email-change/request")
async def request_email_change(
    body: EmailChangeRequest,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    """
    Check the password and the new email, then email a code to the new address.
    The user is signed in, so errors can be specific (unlike password reset).
    """
    record = await db_manager.get_user_by_email(user["email"])
    if record is None or not auth.verify_password(body.password, record["password_hash"]):
        # 403, not 401: the frontend treats any 401 as "logged out"
        raise HTTPException(status_code=403, detail="Incorrect password")

    if body.new_email == user["email"].lower():
        raise HTTPException(status_code=400, detail="That's already your email.")
    if await db_manager.get_user_by_email(body.new_email) is not None:
        raise HTTPException(status_code=409, detail="An account with this email already exists.")
    await _require_mail_domain(body.new_email)

    # At most one code a minute, so nobody can flood an inbox from this account
    current = await db_manager.get_email_change_code(user["id"])
    if current and current["age_seconds"] < auth.RESET_CODE_RESEND_SECONDS:
        wait = int(auth.RESET_CODE_RESEND_SECONDS - current["age_seconds"]) + 1
        raise HTTPException(status_code=429, detail=f"Please wait {wait}s before requesting another code.")

    code = auth.new_reset_code()
    await db_manager.save_email_change_code(
        user["id"], body.new_email, auth.hash_password(code), auth.RESET_CODE_MINUTES
    )
    background.add_task(
        send_email, body.new_email,
        *build_email_change_code_email(user["name"], code, auth.RESET_CODE_MINUTES),
    )
    logger.info(f"Email change code sent for user {user['id']}")
    return {"status": "sent", "resend_after_seconds": auth.RESET_CODE_RESEND_SECONDS}


@router.post("/email-change/confirm", response_model=UserOut)
async def confirm_email_change(
    body: EmailChangeConfirm,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    """
    Check the code and switch the account to the new email. The user stays
    signed in. A notice goes to the OLD address. 5 wrong codes cancel the change.
    """
    current = await db_manager.get_email_change_code(user["id"])
    if current is None or not current["is_valid"] or current["attempts"] >= auth.RESET_CODE_MAX_ATTEMPTS:
        if current is not None:
            await db_manager.delete_email_change_code(user["id"])  # expired or used up
        raise HTTPException(status_code=400, detail=_BAD_CODE)

    if not auth.verify_password(body.code, current["code_hash"]):
        await db_manager.add_email_change_attempt(user["id"])
        raise HTTPException(status_code=400, detail=_BAD_CODE)

    if not await db_manager.change_email(user["id"], current["new_email"]):
        await db_manager.delete_email_change_code(user["id"])
        raise HTTPException(status_code=409, detail="An account with this email already exists.")

    old_email = user["email"]
    logger.info(f"User {user['id']} changed their email")
    background.add_task(
        send_email, old_email,
        *build_email_changed_email(user["name"], _mask_email(current["new_email"])),
    )
    return UserOut(id=user["id"], name=user["name"], email=current["new_email"])


@router.post("/login", response_model=LoginResponse)
async def login(body: LoginRequest):
    """Check email + password and start a session."""
    # Too many wrong passwords for this email recently? Refuse BEFORE checking
    # the password, so a locked account can't keep being guessed.
    # Unknown emails are counted too, so the reply never reveals which exist.
    wait = login_limiter.seconds_until_allowed(body.email)
    if wait:
        minutes = (wait + 59) // 60
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed sign-in attempts. Try again in {minutes} min.",
            headers={"Retry-After": str(wait)},
        )

    user = await db_manager.get_user_by_email(body.email)

    # Same work and same message whether the email or the password is wrong
    stored = user["password_hash"] if user else auth.DUMMY_HASH
    if not auth.verify_password(body.password, stored) or user is None:
        login_limiter.record_failure(body.email)
        raise HTTPException(status_code=401, detail="Incorrect email or password")

    login_limiter.record_success(body.email)  # correct password: reset the count

    token = auth.new_session_token()
    await db_manager.create_session(
        auth.hash_token(token), user["id"], auth.SESSION_HOURS
    )
    logger.info(f"User {user['id']} logged in")

    return LoginResponse(
        token=token,
        expires_in_hours=auth.SESSION_HOURS,
        user=UserOut(id=user["id"], name=user["name"], email=user["email"]),
    )


@router.post("/logout")
async def logout(
    creds: HTTPAuthorizationCredentials = Depends(_bearer),
    user: dict = Depends(get_current_user),
):
    """End this session. The token stops working immediately."""
    await db_manager.delete_session(auth.hash_token(creds.credentials))
    logger.info(f"User {user['id']} logged out")
    return {"status": "success", "message": "Logged out"}


@router.delete("/me")
async def delete_account(
    body: DeleteAccountRequest,
    background: BackgroundTasks,
    user: dict = Depends(get_current_user),
):
    """
    Delete the logged-in account: the user, their profiles, alerts and sessions.
    The password is asked again, so someone at an unattended signed-in device
    can't delete the account. Afterwards the token stops working, and the email
    can be used to sign up again.
    """
    record = await db_manager.get_user_by_email(user["email"])
    if record is None or not auth.verify_password(body.password, record["password_hash"]):
        # 403, not 401: the session is still valid, only the password is wrong
        # (the frontend treats any 401 as "logged out")
        raise HTTPException(status_code=403, detail="Incorrect password")

    await db_manager.delete_user(user["id"])
    # Reload the profile list so the deleted user's alerts stop being evaluated
    data_collector.invalidate_config()
    logger.info(f"User {user['id']} deleted their account")

    # Goodbye email to the address the account had (kept in `user`, since the
    # row is gone now). Sent after the response, like the welcome email.
    background.add_task(send_email, user["email"], *build_goodbye_email(user["name"]))
    return {"status": "success", "message": "Account deleted"}


@router.get("/me", response_model=UserOut)
async def me(user: dict = Depends(get_current_user)):
    """The logged-in user. 401 means the saved token is no longer valid."""
    return UserOut(id=user["id"], name=user["name"], email=user["email"])