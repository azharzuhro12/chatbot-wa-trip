from fastapi.testclient import TestClient

from app import db, leads, main, rag, whatsapp

client = TestClient(main.app)


def test_health_endpoint(monkeypatch):
    monkeypatch.delenv("VERCEL", raising=False)
    monkeypatch.setattr(rag, "is_index_loaded", lambda: True)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok", "env": "local", "index_loaded": True}

    monkeypatch.setenv("VERCEL", "1")
    resp_v = client.get("/health")
    assert resp_v.status_code == 200
    assert resp_v.json()["env"] == "vercel"


def test_admin_endpoints_auth_and_success(monkeypatch):
    monkeypatch.setenv("ADMIN_API_KEY", "super-secret")
    monkeypatch.delenv("VERCEL", raising=False)

    # Missing or wrong API key -> 401
    assert client.get("/leads").status_code == 401
    assert client.get("/leads", headers={"X-API-Key": "wrong"}).status_code == 401
    assert client.get("/stats").status_code == 401
    assert client.post("/ingest").status_code == 401

    monkeypatch.setattr(
        db,
        "list_leads",
        lambda limit=50: [{"id": 1, "user_phone": "628123", "destination": "Bali", "pax": 2}],
    )
    monkeypatch.setattr(
        db,
        "get_usage_stats",
        lambda: {
            "total_calls": 5,
            "total_input_tokens": 1000,
            "total_output_tokens": 250,
            "total_cost_usd": 0.0003,
            "avg_latency_ms": 840.5,
        },
    )

    leads_resp = client.get("/leads", headers={"X-API-Key": "super-secret"})
    assert leads_resp.status_code == 200
    assert leads_resp.json()["count"] == 1

    stats_resp = client.get("/stats", headers={"X-API-Key": "super-secret"})
    assert stats_resp.status_code == 200
    assert stats_resp.json()["total_calls"] == 5

    # POST /ingest on Vercel returns 501
    monkeypatch.setenv("VERCEL", "1")
    ingest_resp = client.post("/ingest", headers={"X-API-Key": "super-secret"})
    assert ingest_resp.status_code == 501


def test_meta_webhook_verification(monkeypatch):
    monkeypatch.setenv("META_VERIFY_TOKEN", "my-verify-token")

    ok = client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "my-verify-token",
            "hub.challenge": "123456",
        },
    )
    assert ok.status_code == 200
    assert ok.text == "123456"

    bad = client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong",
            "hub.challenge": "123456",
        },
    )
    assert bad.status_code == 403


def test_webhook_deduplication(monkeypatch):
    monkeypatch.setenv("WA_PROVIDER", "fonnte")
    monkeypatch.setattr(db, "is_duplicate_message", lambda _mid: True)

    sent = []
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda **kw: sent.append(kw))

    resp = client.post(
        "/webhook",
        json={"sender": "6281234567890", "message": "Halo", "inboxid": "dup-1"},
    )
    assert resp.status_code == 200
    assert resp.json() == {"status": "duplicate"}
    assert sent == []


def test_webhook_full_flow_masks_pii_and_captures_lead(monkeypatch):
    monkeypatch.setenv("WA_PROVIDER", "fonnte")
    saved_messages = []
    saved_leads = []
    usage_rows = []
    wa_sent = []

    monkeypatch.setattr(db, "is_duplicate_message", lambda _mid: False)
    monkeypatch.setattr(db, "get_recent_messages", lambda _phone, limit=4: [])
    monkeypatch.setattr(
        db,
        "save_message",
        lambda user_phone, role, content, wa_message_id=None: (
            saved_messages.append((user_phone, role, content, wa_message_id)) or True
        ),
    )
    monkeypatch.setattr(
        db,
        "log_usage",
        lambda **kw: usage_rows.append(kw),
    )
    monkeypatch.setattr(
        db,
        "save_lead",
        lambda **kw: saved_leads.append(kw) or 1,
    )
    monkeypatch.setattr(
        whatsapp,
        "send_whatsapp_message",
        lambda **kw: wa_sent.append(kw) or {"status": "ok"},
    )
    monkeypatch.setattr(
        rag,
        "answer_question",
        lambda question, history=None: rag.RAGResult(
            answer="Paket Jepang Rp 24.500.000. Sumber: paket_tur.md",
            is_fallback=False,
            sources=["paket_tur.md"],
            top_score=0.91,
            input_tokens=200,
            output_tokens=40,
            cost_usd=0.000054,
            latency_ms=420,
            model="gemini-2.5-flash",
            llm_called=True,
        ),
    )
    monkeypatch.setattr(
        leads,
        "extract_lead",
        lambda _text: (
            {
                "destination": "Jepang",
                "pax": 2,
                "travel_date": "10 Mei 2026",
                "notes": "Mau booking paket Jepang",
            },
            {
                "model": "gemini-2.5-flash",
                "input_tokens": 100,
                "output_tokens": 25,
                "cost_usd": 0.00003,
                "latency_ms": 300,
            },
        ),
    )

    resp = client.post(
        "/webhook",
        json={
            "sender": "6281234567890",
            "message": "Saya mau booking paket Jepang 2 orang tgl 10 Mei, email saya budi@test.com HP 081234567890",
            "inboxid": "msg-booking-1",
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["lead_captured"] is True

    # Verify PII was masked before saving to messages
    user_msg = saved_messages[0][2]
    assert "budi@test.com" not in user_msg
    assert "081234567890" not in user_msg
    assert "[EMAIL]" in user_msg
    assert "[PHONE]" in user_msg

    # Verify WhatsApp reply sent synchronously and lead saved with original webhook sender
    assert len(wa_sent) == 1
    assert wa_sent[0]["user_phone"] == "6281234567890"
    assert len(saved_leads) == 1
    assert saved_leads[0]["user_phone"] == "6281234567890"
    assert saved_leads[0]["destination"] == "Jepang"
    assert len(usage_rows) == 2


def test_webhook_lead_error_does_not_fail_reply(monkeypatch):
    monkeypatch.setenv("WA_PROVIDER", "fonnte")
    monkeypatch.setattr(db, "is_duplicate_message", lambda _mid: False)
    monkeypatch.setattr(db, "get_recent_messages", lambda _phone, limit=4: [])
    monkeypatch.setattr(db, "save_message", lambda **kw: True)
    monkeypatch.setattr(db, "log_usage", lambda **kw: None)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda **kw: {"status": "ok"})
    monkeypatch.setattr(
        rag,
        "answer_question",
        lambda question, history=None: rag.RAGResult(
            answer="Siap dibantu. Sumber: paket_tur.md",
            is_fallback=False,
            llm_called=False,
        ),
    )
    monkeypatch.setattr(leads, "extract_lead", lambda _t: (_ for _ in ()).throw(RuntimeError("boom")))

    resp = client.post(
        "/webhook",
        json={"sender": "6281234567890", "message": "Saya mau daftar ke Bali", "inboxid": "msg-2"},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["lead_captured"] is False


def test_webhook_meta_status_ignored_and_non_text_handled(monkeypatch):
    monkeypatch.setenv("WA_PROVIDER", "meta")

    # Status callback without messages -> ignored
    status_resp = client.post(
        "/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [{"changes": [{"value": {"statuses": [{"id": "wamid.1", "status": "delivered"}]}}]}],
        },
    )
    assert status_resp.status_code == 200
    assert status_resp.json() == {"status": "ignored"}

    # Non-text (image) message -> polite text-only reply
    sent = []
    monkeypatch.setattr(db, "is_duplicate_message", lambda _mid: False)
    monkeypatch.setattr(db, "save_message", lambda **kw: True)
    monkeypatch.setattr(whatsapp, "send_whatsapp_message", lambda **kw: sent.append(kw))

    img_resp = client.post(
        "/webhook",
        json={
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "messages": [
                                    {"id": "wamid.img1", "from": "628999", "type": "image"}
                                ]
                            }
                        }
                    ]
                }
            ],
        },
    )
    assert img_resp.status_code == 200
    assert img_resp.json() == {"status": "unsupported_media"}
    assert len(sent) == 1
    assert "pesan teks" in sent[0]["text"].lower()

