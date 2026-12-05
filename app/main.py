from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse

from app import db, leads, rag, whatsapp
from app.config import get_settings, is_vercel
from app.pii import mask_pii

logger = logging.getLogger(__name__)

app = FastAPI(
    title="Nusantara Trip Travel Assistant",
    version="1.0.0",
    description="WhatsApp RAG Travel Assistant on Vercel Serverless + PostgreSQL + Gemini",
)


def verify_admin_api_key(x_api_key: str | None = Header(default=None, alias="X-API-Key")) -> None:
    settings = get_settings()
    if not settings.admin_api_key or not x_api_key:
        raise HTTPException(status_code=401, detail="Unauthorized")
    if not secrets.compare_digest(x_api_key, settings.admin_api_key):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/")
def root() -> dict[str, str]:
    return {
        "service": "Nusantara Trip Travel Assistant",
        "status": "ok",
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "env": "vercel" if is_vercel() else "local",
        "index_loaded": rag.is_index_loaded(),
    }


@app.get("/webhook")
def verify_meta_webhook(
    hub_mode: str | None = Query(default=None, alias="hub.mode"),
    hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
    hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
) -> PlainTextResponse:
    settings = get_settings()
    if (
        hub_mode == "subscribe"
        and hub_verify_token
        and settings.meta_verify_token
        and secrets.compare_digest(hub_verify_token, settings.meta_verify_token)
        and hub_challenge is not None
    ):
        return PlainTextResponse(content=hub_challenge, status_code=200)
    raise HTTPException(status_code=403, detail="Webhook verification failed")


@app.post("/webhook")
async def receive_webhook(request: Request) -> dict[str, Any]:
    settings = get_settings()
    payload = await request.json()
    incoming = whatsapp.parse_webhook_payload(settings.wa_provider, payload)

    if incoming is None:
        return {"status": "ignored"}

    # FR-4: Deduplicate by wa_message_id before doing any LLM or WA work
    if db.is_duplicate_message(incoming.wa_message_id):
        return {"status": "duplicate"}

    # Non-text messages (image/audio/document) get a polite notice
    if not incoming.is_text:
        inserted = db.save_message(
            user_phone=incoming.user_phone,
            role="user",
            content="[NON_TEXT_MESSAGE]",
            wa_message_id=incoming.wa_message_id,
        )
        if not inserted:
            return {"status": "duplicate"}

        whatsapp.send_whatsapp_message(
            user_phone=incoming.user_phone,
            text=whatsapp.UNSUPPORTED_MEDIA_REPLY,
            inbox_id=incoming.inbox_id,
        )
        db.save_message(
            user_phone=incoming.user_phone,
            role="assistant",
            content=whatsapp.UNSUPPORTED_MEDIA_REPLY,
        )
        return {"status": "unsupported_media"}

    # FR-3: Mask PII before sending to LLM and storing in PostgreSQL messages
    masked_text = mask_pii(incoming.text)

    # FR-9: Retrieve up to 4 recent messages BEFORE inserting the new message
    history = db.get_recent_messages(incoming.user_phone, limit=4)

    inserted = db.save_message(
        user_phone=incoming.user_phone,
        role="user",
        content=masked_text,
        wa_message_id=incoming.wa_message_id,
    )
    if not inserted:
        return {"status": "duplicate"}

    # FR-1, FR-2, FR-6: Run RAG synchronously before returning 200
    result = rag.answer_question(masked_text, history=history)

    # FR-7: Log LLM usage if an LLM call was made
    if result.llm_called:
        db.log_usage(
            model=result.model,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
            cost_usd=result.cost_usd,
            latency_ms=result.latency_ms,
        )

    db.save_message(
        user_phone=incoming.user_phone,
        role="assistant",
        content=result.answer,
    )

    # FR-4: Send WhatsApp reply synchronously (no BackgroundTasks in serverless)
    whatsapp.send_whatsapp_message(
        user_phone=incoming.user_phone,
        text=result.answer,
        inbox_id=incoming.inbox_id,
    )

    # FR-5: Extract lead when booking keywords appear; errors must never fail WA reply
    lead_captured = False
    if leads.has_booking_intent(masked_text):
        try:
            lead_data, lead_usage = leads.extract_lead(masked_text)
            if lead_usage:
                db.log_usage(
                    model=lead_usage["model"],
                    input_tokens=lead_usage["input_tokens"],
                    output_tokens=lead_usage["output_tokens"],
                    cost_usd=lead_usage["cost_usd"],
                    latency_ms=lead_usage["latency_ms"],
                )
            if lead_data is not None:
                db.save_lead(
                    user_phone=incoming.user_phone,
                    destination=lead_data.get("destination"),
                    pax=lead_data.get("pax"),
                    travel_date=lead_data.get("travel_date"),
                    notes=lead_data.get("notes"),
                )
                lead_captured = True
        except Exception:
            logger.exception("Failed to save extracted lead; WA reply already sent.")

    return {
        "status": "ok",
        "is_fallback": result.is_fallback,
        "from_cache": result.from_cache,
        "lead_captured": lead_captured,
    }


@app.get("/leads", dependencies=[Depends(verify_admin_api_key)])
def get_leads(limit: int = Query(default=50, ge=1, le=500)) -> dict[str, Any]:
    items = db.list_leads(limit=limit)
    return {"count": len(items), "leads": items}


@app.get("/stats", dependencies=[Depends(verify_admin_api_key)])
def get_stats() -> dict[str, Any]:
    return db.get_usage_stats()


@app.post("/ingest", dependencies=[Depends(verify_admin_api_key)])
def trigger_ingest() -> dict[str, Any]:
    if is_vercel():
        raise HTTPException(
            status_code=501,
            detail="Runtime ingest is disabled on Vercel. Run `python -m scripts.ingest` locally and redeploy.",
        )

    from scripts.ingest import build_index

    summary = build_index()
    rag.load_index(force_reload=True)
    return {"status": "ok", **summary}

