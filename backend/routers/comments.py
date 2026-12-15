"""backend/routers/comments.py — Per-title danmaku comments API."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.routers.auth import require_auth
from core.db.comments import add_comment, delete_comment, list_comments, list_comments_batch
from core.db.write_queue import db_read, db_write
from core.events import publish_event

CODE_PATTERN = r"^[A-Za-z0-9_-]+$"
COLOR_PATTERN = r"^#[0-9a-fA-F]{6}$"

router = APIRouter(
    prefix="/api/comments",
    tags=["comments"],
    dependencies=[Depends(require_auth)],
)


class CreateCommentRequest(BaseModel):
    code: str = Field(..., min_length=1, max_length=32, pattern=CODE_PATTERN)
    star_code: str | None = Field(default=None, max_length=32, pattern=CODE_PATTERN)
    content: str = Field(..., min_length=1, max_length=120)
    color: str | None = Field(default=None, pattern=COLOR_PATTERN)


@router.get("")
async def get_comments(
    code: str = Query(..., min_length=1, max_length=32, pattern=CODE_PATTERN),
    limit: int = Query(80, ge=1, le=200),
) -> dict[str, Any]:
    """List recent comments for a single title code."""
    items = await db_read(list_comments, code, limit)
    return {"code": code.upper(), "items": items}


@router.get("/batch")
async def get_comments_batch(
    codes: str = Query(..., min_length=1, max_length=2000),
    per_code: int = Query(30, ge=1, le=100),
) -> dict[str, Any]:
    """Batch-fetch comments for comma-separated title codes."""
    code_list = [c.strip().upper() for c in codes.split(",") if c.strip()][:60]
    if not code_list:
        return {"items": {}}
    grouped = await db_read(list_comments_batch, code_list, per_code)
    return {"items": grouped}


@router.post("")
async def post_comment(req: CreateCommentRequest) -> dict[str, Any]:
    """Create a comment on a title and broadcast via SSE for live danmaku."""
    text = req.content.strip()
    if not text:
        raise HTTPException(status_code=400, detail="Comment cannot be empty")
    record = await db_write(
        add_comment,
        code=req.code,
        content=text,
        star_code=req.star_code,
        color=req.color,
    )
    await publish_event("comment.added", record)
    return record


@router.delete("/{comment_id}")
async def remove_comment(comment_id: int) -> dict[str, Any]:
    """Delete a comment by id."""
    removed = await db_write(delete_comment, comment_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Comment not found")
    await publish_event("comment.deleted", removed)
    return {"id": comment_id, "deleted": True}
