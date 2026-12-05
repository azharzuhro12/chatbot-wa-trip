from __future__ import annotations

import json
import logging
import re
import time
from typing import Any

from google.genai import types

from app.config import get_settings
from app.rag import calculate_cost_usd, get_genai_client

logger = logging.getLogger(__name__)

BOOKING_KEYWORDS: tuple[str, ...] = (
    "booking",
    "daftar",
    "pesan",
    "mau ikut",
    "berangkat",
    "reservasi",
)

_BOOKING_PATTERN = re.compile(
    r"\b(?:" + "|".join(re.escape(k) for k in BOOKING_KEYWORDS) + r")\b",
    re.IGNORECASE,
)

LEAD_EXTRACTION_PROMPT = """Ekstrak informasi minat perjalanan (lead) dari pesan pelanggan berikut ke dalam JSON valid dengan tepat 4 key:
- "destination": string atau null (nama destinasi/paket tur yang diminati)
- "pax": integer atau null (jumlah orang/peserta)
- "travel_date": string atau null (tanggal/bulan/jadwal keberangkatan yang disebut)
- "notes": string atau null (catatan tambahan singkat dari pesan pelanggan)

Aturan:
- Jika suatu field tidak disebutkan secara jelas, isi dengan null.
- Jangan mengarang informasi yang tidak ada di pesan.
- Balas HANYA objek JSON valid tanpa markdown.

Pesan pelanggan:
"""


def has_booking_intent(text: str) -> bool:
    if not text:
        return False
    return _BOOKING_PATTERN.search(text) is not None


def _coerce_int(value: Any) -> int | None:
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value > 0 else None
    if isinstance(value, float):
        return int(value) if value > 0 else None
    if isinstance(value, str):
        digits = re.search(r"\d+", value)
        if digits:
            val = int(digits.group(0))
            return val if val > 0 else None
    return None


def _coerce_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text if text else None


def extract_lead(
    text: str,
    client: Any | None = None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Extract structured booking lead JSON via Gemini.

    Returns (lead_dict, usage_dict). Never raises so WhatsApp reply is never blocked.
    """
    start_ts = time.perf_counter()
    try:
        settings = get_settings()
        genai_client = client or get_genai_client()
        response = genai_client.models.generate_content(
            model=settings.chat_model,
            contents=f"{LEAD_EXTRACTION_PROMPT}{text}",
            config=types.GenerateContentConfig(
                temperature=0.1,
                response_mime_type="application/json",
            ),
        )
        elapsed_ms = int((time.perf_counter() - start_ts) * 1000)

        raw = (getattr(response, "text", None) or "").strip()
        if raw.startswith("```"):
            raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.DOTALL).strip()

        parsed = json.loads(raw)
        if not isinstance(parsed, dict):
            return None, None

        lead = {
            "destination": _coerce_str(parsed.get("destination")),
            "pax": _coerce_int(parsed.get("pax")),
            "travel_date": _coerce_str(parsed.get("travel_date")),
            "notes": _coerce_str(parsed.get("notes")),
        }

        usage_meta = getattr(response, "usage_metadata", None)
        input_tokens = int(getattr(usage_meta, "prompt_token_count", 0) or 0)
        output_tokens = int(getattr(usage_meta, "candidates_token_count", 0) or 0)
        usage = {
            "model": settings.chat_model,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": calculate_cost_usd(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                input_price_per_m=settings.input_price_per_m,
                output_price_per_m=settings.output_price_per_m,
            ),
            "latency_ms": elapsed_ms,
        }
        return lead, usage
    except Exception:
        logger.exception("Lead extraction failed; continuing without failing webhook.")
        return None, None

