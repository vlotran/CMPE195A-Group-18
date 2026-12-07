"""
Account emails: sent after sign-up and after an account is deleted.

Each builder returns (subject, plain text, HTML). The HTML uses inline styles
and a simple layout because mail apps strip <style> blocks and most modern CSS.

Sending is done by email_service.send_email, which does nothing while email is
turned off (no SMTP_USERNAME) and never raises
"""

import html

APP_NAME = "Smart Hydroponic Garden System"


def _html(heading: str, color: str, name: str, message: str) -> str:
    """Shared layout: colored heading, greeting, one paragraph."""
    return (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;color:#1f2933">'
        f'<h2 style="margin:0 0 16px;color:{color}">{html.escape(heading)}</h2>'
        f'<p style="margin:0 0 12px">Hi {html.escape(name)},</p>'
        f'<p style="margin:0">{html.escape(message)}</p>'
        '</div>'
    )


def build_welcome_email(name: str) -> tuple[str, str, str]:
    """After sign-up."""
    heading = "CONGRATULATIONS!"
    message = f"You have successfully signed up for {APP_NAME}."
    text = f"{heading}\n\nHi {name},\n\n{message}\n"
    return f"Welcome to {APP_NAME}", text, _html(heading, "#5FAD56", name, message)


def build_goodbye_email(name: str) -> tuple[str, str, str]:
    """After the account was deleted."""
    heading = "SORRY TO SEE YOU GO..."
    message = f"Your {APP_NAME} account and email have been successfully deleted."
    text = f"{heading}\n\nHi {name},\n\n{message}\n"
    return f"Your {APP_NAME} account has been deleted", text, _html(heading, "#191970", name, message)


def build_reset_code_email(name: str, code: str, minutes: int) -> tuple[str, str, str]:
    """The 6-digit code for resetting a password."""
    heading = "RESET YOUR PASSWORD"
    message = (f"Use this code to reset your {APP_NAME} password. "
                f"It expires in {minutes} minutes.")
    ignore = "If you didn't ask to reset your password, you can ignore this email."
    text = f"{heading}\n\nHi {name},\n\n{message}\n\n    {code}\n\n{ignore}\n"
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;color:#1f2933">'
        f'<h2 style="margin:0 0 16px;color:#e8650a">{heading}</h2>'
        f'<p style="margin:0 0 12px">Hi {html.escape(name)},</p>'
        f'<p style="margin:0 0 16px">{html.escape(message)}</p>'
        '<p style="margin:0 0 16px;padding:12px 0;font-size:32px;font-weight:bold;'
        'letter-spacing:8px;text-align:center;background:#f3f4f6;border-radius:8px">'
        f'{html.escape(code)}</p>'
        f'<p style="margin:0;color:#6b7280;font-size:13px">{html.escape(ignore)}</p>'
        '</div>'
    )
    return f"Your {APP_NAME} password reset code: {code}", text, html_body


def build_password_changed_email(name: str) -> tuple[str, str, str]:
    """Notice after a password was reset."""
    heading = "PASSWORD CHANGED"
    message = (f"Your {APP_NAME} password was just changed, and all devices were "
                "signed out. If this wasn't you, reset your password right away "
                "with \"Forgot password?\" on the sign-in page.")
    text = f"{heading}\n\nHi {name},\n\n{message}\n"
    return f"Your {APP_NAME} password was changed", text, _html(heading, "#5FAD56", name, message)


def build_email_change_code_email(name: str, code: str, minutes: int) -> tuple[str, str, str]:
    """Sent to the NEW address: proves the user can read it."""
    heading = "CONFIRM YOUR NEW EMAIL"
    message = (f"Use this code to make this address your {APP_NAME} email. "
                f"It expires in {minutes} minutes.")
    ignore = "If you didn't ask for this, you can ignore this email."
    text = f"{heading}\n\nHi {name},\n\n{message}\n\n    {code}\n\n{ignore}\n"
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;color:#1f2933">'
        f'<h2 style="margin:0 0 16px;color:#e8650a">{heading}</h2>'
        f'<p style="margin:0 0 12px">Hi {html.escape(name)},</p>'
        f'<p style="margin:0 0 16px">{html.escape(message)}</p>'
        '<p style="margin:0 0 16px;padding:12px 0;font-size:32px;font-weight:bold;'
        'letter-spacing:8px;text-align:center;background:#f3f4f6;border-radius:8px">'
        f'{html.escape(code)}</p>'
        f'<p style="margin:0;color:#6b7280;font-size:13px">{html.escape(ignore)}</p>'
        '</div>'
    )
    return f"Your {APP_NAME} email confirmation code: {code}", text, html_body


def build_email_changed_email(name: str, new_email_masked: str) -> tuple[str, str, str]:
    """Sent to the OLD address after the change, so the owner notices a takeover."""
    heading = "EMAIL CHANGED"
    message = (f"The email for your {APP_NAME} account was changed to {new_email_masked}. "
                "This address will no longer get alerts or password reset codes. "
                "If this wasn't you, contact your system administrator right away.")
    text = f"{heading}\n\nHi {name},\n\n{message}\n"
    return f"Your {APP_NAME} email was changed", text, _html(heading, "#191970", name, message)


def build_dosing_code_email(
    requester_name: str, requester_email: str, code: str, hours: int
) -> tuple[str, str, str]:
    """
    NEW: sent to every admin (ADMIN_EMAILS) when a user clicks "Get the code"
    on the Dosing panel. The admin passes the code on only if they know the person.
    The code works only for the account that asked for it.
    """
    heading = "DOSING ACCESS REQUEST"
    who = f"{requester_name} ({requester_email})"
    message = (f"{who} asked to unlock nutrient and pH dosing on the {APP_NAME}. "
                f"If you know this person and want them to dose the reservoir, "
                f"send them this code. It works only for their account and "
                f"expires in {hours} hours.")
    ignore = ("If you don't know who this is, don't share the code. "
                "Dosing stays locked for them.")
    text = f"{heading}\n\n{message}\n\n    {code}\n\n{ignore}\n"
    html_body = (
        '<div style="font-family:Arial,Helvetica,sans-serif;max-width:520px;color:#1f2933">'
        f'<h2 style="margin:0 0 16px;color:#e8650a">{heading}</h2>'
        f'<p style="margin:0 0 16px">{html.escape(message)}</p>'
        '<p style="margin:0 0 16px;padding:12px 0;font-size:32px;font-weight:bold;'
        'letter-spacing:8px;text-align:center;background:#f3f4f6;border-radius:8px">'
        f'{html.escape(code)}</p>'
        f'<p style="margin:0;color:#6b7280;font-size:13px">{html.escape(ignore)}</p>'
        '</div>'
    )
    return f"Dosing access request from {requester_name}", text, html_body
