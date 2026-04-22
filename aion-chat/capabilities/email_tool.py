"""
异步 SMTP 发邮件工具
配置从 config.SETTINGS 读：
  smtp_host / smtp_port / smtp_user / smtp_password / from_addr
"""

import logging
from email.message import EmailMessage
from typing import Optional

from config import SETTINGS

log = logging.getLogger("email")


class EmailConfigError(RuntimeError):
    pass


def _get_cfg() -> dict:
    if not isinstance(SETTINGS, dict):
        raise EmailConfigError("SETTINGS not loaded")
    host = SETTINGS.get("smtp_host")
    user = SETTINGS.get("smtp_user")
    password = SETTINGS.get("smtp_password")
    if not (host and user and password):
        raise EmailConfigError("smtp_host / smtp_user / smtp_password 未配置")
    return {
        "host": host,
        "port": int(SETTINGS.get("smtp_port") or 465),
        "user": user,
        "password": password,
        "from_addr": SETTINGS.get("from_addr") or user,
        "use_tls": bool(SETTINGS.get("smtp_use_tls", True)),
    }


async def send(
    to: str,
    subject: str,
    body: str,
    html: bool = False,
    cc: Optional[str] = None,
) -> dict:
    cfg = _get_cfg()
    msg = EmailMessage()
    msg["From"] = cfg["from_addr"]
    msg["To"] = to
    if cc:
        msg["Cc"] = cc
    msg["Subject"] = subject
    if html:
        msg.add_alternative(body, subtype="html")
    else:
        msg.set_content(body)

    try:
        import aiosmtplib
    except ImportError as e:
        raise EmailConfigError(f"aiosmtplib 未安装：{e}")
    await aiosmtplib.send(
        msg,
        hostname=cfg["host"],
        port=cfg["port"],
        username=cfg["user"],
        password=cfg["password"],
        use_tls=cfg["use_tls"],
    )
    log.info("[email] sent to=%s subject=%s", to, subject)
    return {"ok": True, "to": to, "subject": subject}
