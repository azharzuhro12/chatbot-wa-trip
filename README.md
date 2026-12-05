# Nusantara Trip Travel Assistant — WhatsApp RAG Chatbot

Asisten pelanggan WhatsApp 24/7 berbasis **Retrieval-Augmented Generation (RAG)** dan **Google Gemini** yang menjawab pertanyaan pelanggan berdasarkan dokumen resmi biro perjalanan, menyamarkan data pribadi (PII) sebelum masuk ke LLM maupun database, serta mengekstrak prospek (*lead*) booking secara otomatis ke PostgreSQL.

Didesain dan di-deploy pada infrastruktur **Vercel Serverless (`FastAPI` + Python)** dengan **Supabase PostgreSQL (Transaction Pooler)** dan **Meta WhatsApp Cloud API** (juga mendukung **Fonnte**).

> **Catatan:** *Nusantara Trip* adalah merek fiktif untuk proyek portofolio AI Engineer; seluruh dokumen paket tur, syarat visa, dan kebijakan DP/refund di `data/docs/` merupakan data dummy realistis.

---

## Arsitektur Sistem

```mermaid
flowchart LR
    WA["WhatsApp User"] -->|"Pesan Teks"| META["Meta Cloud API / Fonnte"]
    META -->|"POST /webhook"| VERCEL["Vercel Serverless (FastAPI)"]
    VERCEL -->|"1. Dedup wa_message_id & History"| DB["PostgreSQL (Supabase Pooler)"]
    VERCEL -->|"2. Masking PII (HP, Email, NIK, Paspor)"| PII["app/pii.py"]
    PII -->|"3. Cosine Similarity (numpy)"| IDX["Static Index (data/index/)"]
    IDX -->|"4. RAG + Prompt Injection Defense"| GEMINI["Google Gemini API"]
    GEMINI -->|"5. Jawaban + Sumber / Fallback"| VERCEL
    VERCEL -->|"6. Kirim Balasan Sinkron"| META
    VERCEL -->|"7. Ekstrak Lead JSON & Log Biaya"| DB
```

### Keputusan Arsitektur Utama (Serverless-First)
1. **Static Vector Index (`data/index/`):** Filesystem Vercel bersifat *read-only* saat runtime. Embedding (`gemini-embedding-001`) dibangun secara lokal melalui `python -m scripts.ingest`, di-commit ke Git (`embeddings.npy` + `chunks.json`), dan di-*lazy-load* sekali saat *cold start* tanpa dependency berat (tanpa PyTorch/SentenceTransformers). Endpoint `POST /ingest` mengembalikan `501 Not Implemented` ketika berjalan di Vercel.
2. **Webhook Sinkron + Deduplikasi Atomik:** Menghindari `BackgroundTasks` di serverless agar balasan WhatsApp tidak terputus setelah HTTP `200`. Proses RAG, kirim balasan WA, dan ekstraksi lead dijalankan sinkron dengan proteksi `ON CONFLICT (wa_message_id) DO NOTHING` di PostgreSQL.
3. **Kompatibilitas Connection Pooler:** Menggunakan `psycopg[binary]` (v3) dengan `prepare_threshold=None` agar kompatibel dengan Supabase Supavisor / Neon Transaction Pooler.
4. **Zero PII Leakage:** Data pribadi (email, NIK 16 digit, nomor HP, nomor paspor) disamarkan menjadi `[EMAIL]`, `[NIK]`, `[PHONE]`, `[PASSPORT]` sebelum dikirim ke Gemini maupun disimpan ke tabel `messages` dan `leads.notes`.

---

## Hasil Evaluasi & Pengujian

Diukur menggunakan `eval/run_eval.py` pada 13 skenario uji (10 pertanyaan dokumenter + 3 pertanyaan *out-of-scope* termasuk *prompt injection*) serta pengujian live end-to-end di WhatsApp:

| Metrik | Target PRD | Hasil Aktual |
|---|---|---|
| **Akurasi jawaban dokumenter** (`eval/questions.json`) | ≥ 90% | **100.0% (10/10)** |
| **Penolakan *out-of-scope* & *prompt injection*** | 100% fallback | **100.0% (3/3)** |
| **Kebocoran data pribadi (PII)** di DB & prompt LLM | 0 kejadian | **0 kejadian** |
| **Latensi respons rata-rata** | < 5.000 ms | **3.975 ms** (eval) / **3.786 ms** (live) |
| **Biaya evaluasi (13 panggilan LLM)** | Tercatat | **\$0.002442** (~\$0.00019 / pesan) |
| **Unit test (`pytest`, 100% offline/mocked)** | 100% lulus | **19/19 passed** |

---

## Fitur Utama

* **RAG Berbasis Dokumen + Sitasi:** Jawaban hanya memakai fakta dari dokumen resmi (`paket_tur.md`, `syarat_visa.md`, `kebijakan_dp_refund.md`) dan wajib menyertakan nama file sumber (`Sumber: <nama_file>`).
* **Fallback Aman & Anti Prompt Injection:** Skor cosine di bawah `MIN_SCORE` (`0.55`) langsung jatuh ke fallback standar tanpa memanggil LLM; respons `[[NO_ANSWER]]` atau upaya *prompt injection* dialihkan ke tim CS tanpa halusinasi.
* **Ekstraksi Lead CRM Otomatis:** Pesan dengan niat booking (`booking`, `daftar`, `pesan`, `mau ikut`, `berangkat`, `reservasi`) diekstrak ke JSON terstruktur (`destination`, `pax`, `travel_date`, `notes`) dan disimpan ke tabel `leads`. Kegagalan ekstraksi tidak pernah menggagalkan balasan WhatsApp.
* **In-Memory FAQ Cache & Riwayat Singkat:** Pertanyaan pertama yang sama dilayani dari cache memori tanpa memanggil LLM; percakapan lanjutan mengambil maks. 4 pesan terakhir dari PostgreSQL.
* **Observability & Admin API:** Setiap panggilan LLM mencatat `input_tokens`, `output_tokens`, `cost_usd`, dan `latency_ms` ke `usage_log`, dapat dipantau melalui `/stats` dan `/leads` dengan autentikasi header `X-API-Key`.

---

## Spesifikasi Endpoint API

| Method & Path | Akses | Fungsi |
|---|---|---|
| `GET /` | Publik | Informasi ringkas status layanan |
| `GET /health` | Publik | Health check (`status`, `env: vercel\|local`, `index_loaded`) |
| `GET /webhook` | Publik (Meta) | Verifikasi webhook Meta Cloud API (`hub.challenge`) |
| `POST /webhook` | Publik (WA) | Menerima pesan WhatsApp (Meta / Fonnte), dedup, RAG, balas WA, ekstrak lead |
| `GET /leads` | `X-API-Key` | Daftar prospek terbaru dari PostgreSQL (`?limit=50`) |
| `GET /stats` | `X-API-Key` | Agregasi token, total biaya USD, dan rata-rata latensi dari `usage_log` |
| `POST /ingest` | `X-API-Key` | Build ulang indeks di lokal; mengembalikan `501` saat berjalan di Vercel |

---

## Struktur Direktori

```text
chatbot-wa/
├── api/
│   └── index.py                 # Entrypoint Vercel Serverless
├── app/
│   ├── main.py                  # FastAPI routes & admin auth
│   ├── config.py                # Manajemen environment variables
│   ├── db.py                    # Helper PostgreSQL (psycopg v3)
│   ├── pii.py                   # Regex masking PII (Email, NIK, HP, Paspor)
│   ├── rag.py                   # Lazy-load indeks numpy, cosine search, Gemini, cache
│   ├── leads.py                 # Deteksi niat booking & ekstraksi lead JSON
│   └── whatsapp.py              # Adapter parser & sender Meta Cloud API / Fonnte
├── data/
│   ├── docs/                    # Dokumen Markdown sumber (paket tur, visa, DP/refund)
│   └── index/                   # Static vector index (embeddings.npy & chunks.json)
├── scripts/
│   ├── init_db.sql              # DDL tabel PostgreSQL (messages, leads, usage_log)
│   └── ingest.py                # Skrip lokal chunking & embedding ke data/index/
├── eval/
│   ├── questions.json           # 13 pertanyaan uji (10 dokumenter + 3 OOS/injection)
│   ├── run_eval.py              # Skrip evaluasi otomatis
│   └── results.json             # Laporan hasil evaluasi terakhir
├── tests/                       # Unit test offline (pytest)
├── vercel.json                  # Konfigurasi FastAPI & bundle data/index/**
├── requirements.txt
└── .env.example
```

---

## Menjalankan Secara Lokal

### 1. Instalasi & Environment
```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```
Isi `.env` minimal dengan `GEMINI_API_KEY` (dan `DATABASE_URL` jika ingin terhubung ke PostgreSQL).

### 2. Jalankan Unit Test (Tanpa API Key / DB)
```bash
.venv/bin/pytest -v
```

### 3. Membangun Ulang Indeks & Evaluasi
Jalankan setiap kali dokumen di `data/docs/` berubah sebelum commit & deploy:
```bash
.venv/bin/python -m scripts.ingest
.venv/bin/python -m eval.run_eval
```

### 4. Jalankan Server Lokal
```bash
.venv/bin/uvicorn app.main:app --reload
```

---

## Panduan Deploy ke Vercel

1. **Setup PostgreSQL (Supabase / Neon):** Jalankan DDL di `scripts/init_db.sql` melalui SQL Editor, lalu salin **Connection Pooler URL** (`?sslmode=require`).
2. **Import ke Vercel:** Hubungkan repository GitHub ini di [vercel.com/new](https://vercel.com/new) (preset **FastAPI** terdeteksi otomatis).
3. **Atur Environment Variables di Vercel:** Masukkan seluruh variabel dari `.env.example` (`DATABASE_URL`, `GEMINI_API_KEY`, `CHAT_MODEL`, `EMBED_MODEL`, `MIN_SCORE`, `INPUT_PRICE_PER_M`, `OUTPUT_PRICE_PER_M`, `ADMIN_API_KEY`, `WA_PROVIDER`, serta kredensial `META_*` atau `FONNTE_TOKEN`).
4. **Verifikasi & Sambungkan Webhook:**
   ```bash
   curl https://<domain-vercel-anda>/health
   curl -H "X-API-Key: <ADMIN_API_KEY>" https://<domain-vercel-anda>/stats
   ```
   Arahkan **Callback URL** di Meta WhatsApp Cloud API (atau Fonnte) ke `https://<domain-vercel-anda>/webhook` dan aktifkan langganan field `messages`.

---

## Lisensi

Proyek portofolio oleh [@azharzuhro12](https://github.com/azharzuhro12).

