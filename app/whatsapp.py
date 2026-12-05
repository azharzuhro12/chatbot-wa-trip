from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger(__name__)

UNSUPPORTED_MEDIA_REPLY = (
    "Maaf, saat ini asisten Nusantara Trip hanya dapat memproses pesan teks. "
    "Silakan ketik pertanyaan Anda mengenai paket tur, syarat visa, atau kebijakan DP & refund."
)


@dataclass(frozen=True)
class IncomingMessage:
    wa_message_id: str
    user_phone: str
    text: str
    is_text: bool = True
    inbox_id: str | None = None


def _parse_meta_payload(payload: dict[str, Any]) -> IncomingMessage | None:
    entries = payload.get("entry")
    if not isinstance(entries, list) or not entries:
        return None

    for entry in entries:
        changes = entry.get("changes") or []
        for change in changes:
            value = change.get("value") or {}
            messages = value.get("messages")
            if not isinstance(messages, list) or not messages:
                continue

            msg = messages[0]
            msg_id = str(msg.get("id") or "").strip()
            sender = str(msg.get("from") or "").strip()
            msg_type = str(msg.get("type") or "").strip().lower()

            if not sender:
                return None

            if not msg_id:
                ts = str(msg.get("timestamp") or "")
                msg_id = "meta_" + hashlib.sha256(f"{sender}:{ts}:{msg_type}".encode()).hexdigest()[:24]

            if msg_type == "text":
                body = str((msg.get("text") or {}).get("body") or "").strip()
                return IncomingMessage(
                    wa_message_id=msg_id,
                    user_phone=sender,
                    text=body,
                    is_text=bool(body),
                )

            return IncomingMessage(
                wa_message_id=msg_id,
                user_phone=sender,
                text="",
                is_text=False,
            )

    return None


def _parse_fonnte_payload(payload: dict[str, Any]) -> IncomingMessage | None:
    sender = str(payload.get("sender") or "").strip()
    if not sender:
        return None

    text = str(payload.get("message") or payload.get("text") or "").strip()
    has_media = any(bool(str(payload.get(k) or "").strip()) for k in ("url", "filename", "extension"))
    inbox_id_raw = str(payload.get("inboxid") or "").strip()
    inbox_id = inbox_id_raw or None

    raw_id = str(payload.get("id") or inbox_id_raw or "").strip()
    if not raw_id:
        ts = str(payload.get("timestamp") or "")
        seed = f"{sender}:{ts}:{text}:{payload.get('url', '')}"
        raw_id = "fonnte_" + hashlib.sha256(seed.encode()).hexdigest()[:24]

    is_text = bool(text) and not (has_media and not text)
    if has_media and not text:
        is_text = False

    return IncomingMessage(
        wa_message_id=raw_id,
        user_phone=sender,
        text=text,
        is_text=is_text,
        inbox_id=inbox_id,
    )


def parse_webhook_payload(provider: str, payload: dict[str, Any]) -> IncomingMessage | None:
    norm = (provider or "fonnte").strip().lower()
    if norm == "meta":
        return _parse_meta_payload(payload)
    if norm == "fonnte":
        return _parse_fonnte_payload(payload)
    raise ValueError(f"Unsupported WA_PROVIDER: {provider}")


def send_whatsapp_message(
    user_phone: str,
    text: str,
    *,
    inbox_id: str | None = None,
    provider: str | None = None,
) -> dict[str, Any]:
    """Send a WhatsApp text reply synchronously via Fonnte or Meta Cloud API."""
    settings = get_settings()
    active_provider = (provider or settings.wa_provider).strip().lower()

    if active_provider == "fonnte":
        if not settings.fonnte_token:
            raise RuntimeError("FONNTE_TOKEN is not configured.")
        body: dict[str, Any] = {
            "target": user_phone,
            "message": text,
        }
        if inbox_id:
            body["inboxid"] = inbox_id

        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                "https://api.fonnte.com/send",
                headers={"Authorization": settings.fonnte_token},
                json=body,
            )
            resp.raise_for_status()
            return resp.json() if resp.content else {"status": "ok"}

    if active_provider == "meta":
        if not settings.meta_wa_token or not settings.meta_phone_number_id:
            raise RuntimeError("META_WA_TOKEN or META_PHONE_NUMBER_ID is not configured.")
        url = f"https://graph.facebook.com/v21.0/{settings.meta_phone_number_id}/messages"
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": user_phone,
            "type": "text",
            "text": {"body": text},
        }
        with httpx.Client(timeout=10.0) as client:
            resp = client.post(
                url,
                headers={
                    "Authorization": f"Bearer {settings.meta_wa_token}",
                    "Content-Type": "application/json",
                },
                json=payload,
            )
            resp.raise_for_status()
            return resp.json() if resp.content else {"status": "ok"}

    raise ValueError(f"Unsupported WA_PROVIDER: {active_provider}")

