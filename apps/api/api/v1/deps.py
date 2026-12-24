"""Request dependencies shared by the routes."""

from typing import Optional

from fastapi import Header


def groq_key(x_groq_api_key: Optional[str] = Header(None, max_length=200)) -> Optional[str]:
    """The caller's own Groq key. Used for their requests only and never stored."""
    return (x_groq_api_key or "").strip() or None
