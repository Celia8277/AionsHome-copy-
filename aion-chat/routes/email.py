"""
邮件 HTTP 接口
"""

from typing import Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from capabilities import email_tool

router = APIRouter()


class SendPayload(BaseModel):
    to: str
    subject: str
    body: str
    html: bool = False
    cc: Optional[str] = None


@router.post("/api/email/send")
async def send(payload: SendPayload):
    try:
        return await email_tool.send(
            to=payload.to,
            subject=payload.subject,
            body=payload.body,
            html=payload.html,
            cc=payload.cc,
        )
    except email_tool.EmailConfigError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"send failed: {e}")


@router.post("/api/email/test")
async def test():
    """向 from_addr 自己发一封测试邮件。"""
    try:
        cfg = email_tool._get_cfg()
        return await email_tool.send(
            to=cfg["from_addr"],
            subject="[Ember] 邮件通道测试",
            body="这是一封来自 Ember 系统的测试邮件。如果你收到了，说明 SMTP 配置正常。",
        )
    except email_tool.EmailConfigError as e:
        raise HTTPException(400, str(e))
    except Exception as e:
        raise HTTPException(500, f"test failed: {e}")
