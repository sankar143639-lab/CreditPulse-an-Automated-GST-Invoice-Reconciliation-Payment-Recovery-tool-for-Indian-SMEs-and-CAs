# CreditPulse — Automated GST & Invoice Reconciliation + Payment Recovery

An end-to-end tool for Indian SMEs and CAs to reconcile purchase/sales invoices against GSTR-2B, detect mismatches (ITC risk, tax splits, missing entries), and auto-generate payment reminders via WhatsApp/Email.

---

## Architecture

```
┌─────────────┐     ┌─────────────┐     ┌──────────────┐     ┌───────────────┐     ┌────────────┐
│   Upload    │────▶│  Extract    │────▶│  Validate    │────▶│  Reconcile    │────▶│  Recover   │
│  (PDF/XLSX) │     │  (pdfplumber│     │  (GSTIN,     │     │  (fuzzy      │     │  (WhatsApp │
│             │     │   +Gemini)  │     │   tax split) │     │   match)     │     │   / Email) │
└─────────────┘     └─────────────┘     └──────────────┘     └───────────────┘     └────────────┘
       │                   │                   │                   │                   │
       ▼                   ▼                   ▼                   ▼                   ▼
   FastAPI             Dataclasses           Validators          Engine              API Endpoints
   /upload             ExtractedInvoice      gstin_validator     match_invoices()    /reminders/*
                        GSTR2BEntry           tax_validator
```

---

## Project Structure

```
CreditPulse/
├── main.py                    # FastAPI app entrypoint
├── config.py                  # Settings (Pydantic BaseSettings)
├── database.py                # Async SQLAlchemy engine/session
├── models.py                  # SQLAlchemy models (4 tables + enums)
├── requirements.txt           # Python dependencies
├── Dockerfile                 # Container build
├── docker-compose.yml         # Multi-service orchestration
├── .env.example               # Environment template
├── streamlit_app.py           # Streamlit frontend
│
├── api/
│   ├── __init__.py
│   ├── auth.py                # JWT auth (GSTIN + business name)
│   ├── routes.py              # All REST endpoints
│   └── schemas.py             # Pydantic request/response models
│
├── extraction/
│   ├── __init__.py
│   ├── pdf_extractor.py       # pdfplumber + PyMuPDF fallback
│   ├── csv_extractor.py       # GSTR-2B Excel/CSV parser
│   └── gemini_extractor.py    # Optional Gemini for scanned PDFs
│
├── validation/
│   ├── __init__.py
│   ├── gstin_validator.py     # 15-char format + checksum
│   └── tax_validator.py       # CGST+SGST vs IGST logic
│
└── reconciliation/
    ├── __init__.py
    └── engine.py              # Fuzzy match + issue generation
```

---

## Database Schema (4 Tables)

| Table | Purpose |
|-------|---------|
| `clients` | Business profile (GSTIN, name, contact) |
| `invoices` | Purchase/sales invoices with tax breakdown (CGST/SGST/IGST) |
| `reconciliation_issues` | Mismatches: MISSING_IN_2B, UNTRACKED_IN_2B, TAX_MISMATCH, GSTIN_MISMATCH, DATE_MISMATCH, INVOICE_NUMBER_MISMATCH, OVERDUE_PAYMENT, UPCOMING_DUE |
| `reminder_logs` | WhatsApp/Email delivery audit trail |

---

## Quick Start (Docker)

```bash
# 1. Clone / unzip project
cd CreditPulse

# 2. Configure environment
cp .env.example .env
# Edit .env with your values:
#   DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/db   (Supabase/Neon)
#   SECRET_KEY=your-32-char-random-string
#   GEMINI_API_KEY=optional-for-scanned-pdfs
#   API_BASE_URL=http://localhost:8000

# 3. Launch
docker-compose up -d

# 4. Access
#   API:      http://localhost:8000/docs
#   Streamlit: http://localhost:8501
```

---

## Quick Start (Local Dev)

```bash
# Python 3.11+
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate

pip install -r requirements.txt
cp .env.example .env
# edit .env

# Run API
uvicorn main:app --reload --port 8000

# Run Streamlit (separate terminal)
streamlit run streamlit_app.py --server.port 8501
```

---

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/auth/login` | JWT login (username=GSTIN, password=business_name) |
| `GET` | `/clients/me` | Current client profile + invoices summary |
| `POST` | `/clients` | Register new client |
| `GET` | `/invoices` | List invoices (filter: `direction`, `status`, `gstr2b_matched`) |
| `POST` | `/upload/purchase-invoices` | Upload purchase PDF → extract & save |
| `POST` | `/upload/sales-invoices` | Upload sales PDF → extract & save |
| `POST` | `/upload/gstr2b` | Upload GSTR-2B Excel/CSV → parse entries |
| `POST` | `/reconcile` | Run reconciliation engine |
| `GET` | `/reconcile/issues` | List open issues |
| `POST` | `/reminders/whatsapp` | Generate WhatsApp deep-link for invoice |
| `POST` | `/reminders/email` | Generate email template for invoice |
| `GET` | `/dashboard/summary` | Aggregated metrics for UI cards |
| `GET` | `/export/invoices` | CSV export of invoices |

---

## Extraction Details

### PDF Invoices (`extraction/pdf_extractor.py`)
- **Primary**: `pdfplumber` (text-based PDFs)
- **Fallback**: `PyMuPDF` (fitz) for scanned/image PDFs
- **Optional**: Gemini 1.5 Flash (free tier) for OCR on scanned PDFs
- **Parses**: GSTIN (supplier/buyer), invoice number, date, due date, line items, HSN, tax breakdown (CGST/SGST/IGST), totals

### GSTR-2B (`extraction/csv_extractor.py`)
- Handles monthly Excel/CSV downloads from GST portal
- Normalizes columns: `GSTIN`, `Trade Name`, `Invoice Number`, `Invoice Date`, `Invoice Value`, `Taxable Value`, `IGST`, `CGST`, `SGST`, `Place of Supply`

---

## Validation Logic

### GSTIN (`validation/gstin_validator.py`)
- 15-char regex: `^\d{2}[A-Z]{5}\d{4}[A-Z]{1}[A-Z\d]{1}Z[A-Z\d]{1}$`
- **Checksum** (Mod 19 algorithm): weights `[1,2,1,2,1,2,1,2,1,2,1,2,1,2]`, map `A-Z=10-35`, `0-9=0-9`

### Tax Split (`validation/tax_validator.py`)
- **Intra-state** (same state code): CGST + SGST = IGST = 0
- **Inter-state** (different state codes): IGST > 0, CGST = SGST = 0
- Tolerance: ±₹1 rounding

---

## Reconciliation Engine (`reconciliation/engine.py`)

**Matching criteria** (all must pass):
1. Invoice number (fuzzy: strip non-alphanum, case-insensitive)
2. Date ±3 days
3. Amount ±1% or ±₹10 (whichever higher)
4. Counterparty GSTIN exact

**Issue types generated:**
| Type | Description |
|------|-------------|
| `MISSING_IN_2B` | Invoice in books, not in GSTR-2B → ITC at risk |
| `UNTRACKED_IN_2B` | Entry in GSTR-2B, not in books → phantom credit |
| `TAX_MISMATCH` | Tax amounts differ beyond tolerance |
| `GSTIN_MISMATCH` | Counterparty GSTIN mismatch |
| `DATE_MISMATCH` | Date difference >3 days |
| `INVOICE_NUMBER_MISMATCH` | Number mismatch after normalization |
| `OVERDUE_PAYMENT` | Sales invoice past due date |
| `UPCOMING_DUE` | Due within 7 days |

---

## Frontend (Streamlit)

Run: `streamlit run streamlit_app.py`

**Features:**
- Login with GSTIN + Business Name (JWT from FastAPI)
- Upload: Purchase PDF, Sales PDF, GSTR-2B Excel/CSV
- Invoice table with filters (All / Unmatched)
- One-click **Run Reconciliation**
- WhatsApp reminder buttons (opens `wa.me` deep-link with prefilled message)
- Dashboard metrics: Receivables, Payables, Overdue, ITC at Risk

---

## Environment Variables (`.env`)

```bash
# Required
DATABASE_URL=postgresql+asyncpg://user:pass@host:5432/db
SECRET_KEY=your-32-char-random-secret-key
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=60

# Optional
GEMINI_API_KEY=your-gemini-key          # For scanned PDF OCR
API_BASE_URL=http://localhost:8000      # Streamlit → API
FRONTEND_URL=http://localhost:8501      # CORS origin

# Docker
POSTGRES_USER=creditpulse
POSTGRES_PASSWORD=changeme
POSTGRES_DB=creditpulse
POSTGRES_HOST=db
POSTGRES_PORT=5432
```

---

## Free Tier Services Used

| Service | Purpose | Free Tier |
|---------|---------|-----------|
| **Supabase / Neon** | PostgreSQL | 500 MB / 0.5 GB |
| **Gemini API** | Scanned PDF OCR | 1500 req/day |
| **Streamlit Cloud** | Frontend hosting | Free |
| **Railway / Render / Fly.io** | API hosting | Free tier |

---

## Deployment Options

### 1. Docker Compose (Recommended)
```bash
docker-compose up -d --build
```

### 2. Render / Railway / Fly.io
- Connect GitHub repo
- Set env vars from `.env.example`
- Deploy `main.py` (API) + `streamlit_app.py` (separate service)

### 3. Streamlit Cloud (Frontend only)
- Deploy `streamlit_app.py` from GitHub
- Point `API_BASE_URL` to your hosted API

---

## Testing

```bash
# Syntax check
python -m py_compile main.py config.py database.py models.py api/routes.py extraction/pdf_extractor.py reconciliation/engine.py validation/gstin_validator.py validation/tax_validator.py streamlit_app.py

# Unit tests (add pytest later)
# pytest tests/
```

---

## License

MIT — Free for commercial use.

---

## Contributing

1. Fork
2. Create feature branch
3. Add tests for new validation/reconciliation rules
4. PR with clear description
