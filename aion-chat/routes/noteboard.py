"""
留言板 HTTP 接口
"""

from typing import Literal, Optional

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from capabilities import noteboard

router = APIRouter()


class PostPayload(BaseModel):
    author: Literal["user", "ember"]
    content: str


class MarkReadPayload(BaseModel):
    viewer: Literal["user", "ember"]
    ids: Optional[list[int]] = None


@router.post("/api/board/post")
async def post(payload: PostPayload):
    if not payload.content.strip():
        raise HTTPException(400, "content is empty")
    entry = await noteboard.post(payload.author, payload.content.strip())
    return {"ok": True, "entry": entry}


@router.get("/api/board/list")
async def list_(viewer: Literal["user", "ember"] = "user", unread_only: bool = False, limit: int = 200):
    entries = await noteboard.list_entries(viewer=viewer, unread_only=unread_only, limit=limit)
    return {"entries": entries, "viewer": viewer}


@router.post("/api/board/mark_read")
async def mark_read(payload: MarkReadPayload):
    affected = await noteboard.mark_read(payload.viewer, payload.ids)
    return {"ok": True, "affected": affected}


@router.get("/api/board/unread_count")
async def unread_count(viewer: Literal["user", "ember"] = "user"):
    n = await noteboard.unread_count(viewer)
    return {"viewer": viewer, "count": n}
