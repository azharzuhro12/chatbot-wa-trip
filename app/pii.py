from __future__ import annotations

import re

# 1. Email addresses
_EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b",
    re.IGNORECASE,
)

# 2. Indonesian NIK (16 consecutive digits, allowing optional spaces/dashes between groups of 4)
_NIK_RE = re.compile(
    r"(?<!\d)(?:\d{16}|\d{4}[-\s]\d{4}[-\s]\d{4}[-\s]\d{4})(?!\d)"
)

# 3. Indonesian & international mobile phone numbers:
# Matches +62 8xx..., 628xx..., 08xx..., or +<country> with 9-14 digits total.
# Avoids matching prices (Rp 4.850.000) or dates (2026-12-02).
_PHONE_RE = re.compile(
    r"(?<!\w)(?:(?:\+62|62|0)[\s\-.]?8\d(?:[\s\-.]?\d){7,11}|\+[1-9]\d(?:[\s\-.]?\d){8,13})(?!\d)"
)

# 4. Passport numbers:
# Indonesian standard passport: 1-2 letters + 7 digits (e.g. A1234567, X 1234567, C1234567)
# Also handles explicit "paspor/passport <alphanumeric 6-9 chars>" mentions.
_PASSPORT_LABELED_RE = re.compile(
    r"\b(paspor|passport)\s*(?:no\.?|nomor|:|#)?\s*([A-Za-z]{1,2}[\s-]?\d{6,7}|(?=[A-Za-z0-9]*\d{5})[A-Za-z0-9]{7,9})\b",
    re.IGNORECASE,
)
_PASSPORT_CODE_RE = re.compile(
    r"\b[A-Za-z]{1,2}[\s-]?\d{7}\b"
)


def mask_pii(text: str) -> str:
    """Mask email, NIK, phone numbers, and passport numbers before LLM/DB usage."""
    if not text:
        return text

    masked = _EMAIL_RE.sub("[EMAIL]", text)
    masked = _NIK_RE.sub("[NIK]", masked)
    masked = _PHONE_RE.sub("[PHONE]", masked)
    masked = _PASSPORT_LABELED_RE.sub(lambda m: f"{m.group(1)} [PASSPORT]", masked)
    masked = _PASSPORT_CODE_RE.sub("[PASSPORT]", masked)
    return masked


def contains_pii(text: str) -> bool:
    """Return True if raw unmasked PII patterns are detected in text."""
    if not text:
        return False
    return mask_pii(text) != text
