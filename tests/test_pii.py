from app.pii import contains_pii, mask_pii


def test_mask_phone_variants():
    text = "Hubungi saya di 0812-3456-7890 atau +62 813 9876 5432 atau 6281122334455."
    masked = mask_pii(text)
    assert "0812" not in masked
    assert "813" not in masked
    assert "6281122334455" not in masked
    assert masked.count("[PHONE]") == 3


def test_mask_email():
    text = "Kirim invoice ke budi.santoso+trip@example.co.id ya."
    masked = mask_pii(text)
    assert masked == "Kirim invoice ke [EMAIL] ya."


def test_mask_nik_before_phone():
    # Starts with 628... so it must still be detected as 16-digit NIK, not phone
    text = "NIK saya 6281234567890123 dan istri 3201-0123-4567-8901."
    masked = mask_pii(text)
    assert "6281234567890123" not in masked
    assert "3201-0123-4567-8901" not in masked
    assert masked.count("[NIK]") == 2


def test_mask_passport():
    text = "Nomor paspor saya A1234567 dan paspor no. C 7654321."
    masked = mask_pii(text)
    assert "A1234567" not in masked
    assert "7654321" not in masked
    assert masked.count("[PASSPORT]") == 2


def test_preserve_non_pii_travel_text():
    text = (
        "Berapa harga paket Bali Rp 4.850.000 untuk tanggal 2026-12-02? "
        "Apakah paspor minimal berlaku 6 bulan?"
    )
    assert mask_pii(text) == text
    assert contains_pii(text) is False


def test_contains_pii_true():
    assert contains_pii("Email saya user@domain.com") is True
    assert contains_pii("HP 081234567890") is True

