"""Gemini chat model setup."""

from __future__ import annotations

from langchain_google_genai import ChatGoogleGenerativeAI

from app.config import Settings


def create_model(settings: Settings) -> ChatGoogleGenerativeAI | None:
    if not settings.gemini_enabled:
        return None

    return ChatGoogleGenerativeAI(
        model=settings.gemini_model,
        google_api_key=settings.gemini_api_key.get_secret_value(),  # type: ignore[union-attr]
        temperature=0,
        max_retries=1,
    )
