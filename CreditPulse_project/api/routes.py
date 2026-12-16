import os
import shutil
from datetime import date, datetime
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select, func, and_, or_
from sqlalchemy.orm import selectinload

from config import settings
from database import get_db
from models import (
    Client, Invoice, ReconciliationIssue, ReminderLog,
    InvoiceDirection, PaymentStatus, IssueType, ReminderChannel, ReminderStatus
)
from api.schemas import (
    ClientCreate, ClientUpdate, ClientOut,
    InvoiceCreate, InvoiceUpdate, InvoiceOut,
    IssueOut, ReminderLogOut, UploadResponse,
    ReconciliationRun, ClientDashboard
)
from api.auth import get_current_client, create_access_token
from extraction.pdf_extractor import extract_invoices_from_pdf
from extraction.csv_extractor import extract_gstr2b_from_file
from extraction.gemini_extractor import extract_with_gemini
from validation.gstin_validator import validate_gstin
from validation.tax_validator import validate_tax_split
from reconciliation.engine import ReconciliationEngine

router = APIRouter()

# File upload directory
os.makedirs(settings.UPLOAD_DIR, exist_ok=True)


# ============ Auth ============

@router.post("/auth/register", response_model=ClientOut)
async def register(client_data: ClientCreate, db: AsyncSession = Depends(get_db)):
    """Register a new client."""
    # Check if GSTIN already exists
    result = await db.execute(select(Client).where(Client.gstin == client_data.gstin.upper()))
    if result.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="GSTIN already registered")

    client = Client(
        business_name=client_data.business_name,
        gstin=client_data.gstin.upper(),
        contact_phone=client_data.contact_phone,
        contact_email=client_data.contact_email,
    )
    db.add(client)
    await db.commit()
    await db.refresh(client)
    return client


@router.post("/auth/token")
async def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: AsyncSession = Depends(get_db)
):
    """Login with GSTIN as username and business name as password (simplified)."""
    from api.auth import verify_password

    result = await db.execute(select(Client).where(Client.gstin == form_data.username.upper()))
    client = result.scalar_one_or_none()

    if not client or not verify_password(form_data.password, client.gstin):  # Simplified auth
        raise HTTPException(status_code=401, detail="Invalid credentials")

    access_token = create_access_token(data={"sub": client.id})
    return {"access_token": access_token, "token_type": "bearer"}


# ============ Clients ============

@router.get("/clients/me", response_model=ClientOut)
async def get_current_client_info(client: Client = Depends(get_current_client)):
    """Get current client info."""
    return client


@router.put("/clients/me", response_model=ClientOut)
async def update_client(
    client_update: ClientUpdate,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db)
):
    """Update client info."""
    for field, value in client_update.model_dump(exclude_unset=True).items():
        setattr(client, field, value)
    await db.commit()
    await db.refresh(client)
    return client


# ============ File Upload ============

@router.post("/upload/purchase-invoices", response_model=UploadResponse)
async def upload_purchase_invoices(
    file: UploadFile = File(...),
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Upload purchase invoice PDFs for extraction."""
    return await _process_invoice_upload(file, client, db, InvoiceDirection.PURCHASE)


@router.post("/upload/sales-invoices", response_model=UploadResponse)
async def upload_sales_invoices(
    file: UploadFile = File(...),
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Upload sales invoice PDFs for extraction."""
    return await _process_invoice_upload(file, client, db, InvoiceDirection.SALES)


@router.post("/upload/gstr2b", response_model=UploadResponse)
async def upload_gstr2b(
    file: UploadFile = File(...),
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Upload GSTR-2B Excel/CSV file."""
    return await _process_gstr2b_upload(file, client, db)


async def _process_invoice_upload(
    file: UploadFile,
    client: Client,
    db: AsyncSession,
    direction: InvoiceDirection
) -> UploadResponse:
    """Process invoice PDF upload."""
    # Validate file size
    content = await file.read()
    if len(content) > settings.MAX_FILE_SIZE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File too large (max {settings.MAX_FILE_SIZE_MB}MB)")

    # Save file
    file_path = os.path.join(settings.UPLOAD_DIR, f"{client.id}_{direction.value}_{file.filename}")
    with open(file_path, "wb") as f:
        f.write(content)

    # Extract invoices
    extracted = extract_invoices_from_pdf(file_path)

    # If pdfplumber finds nothing, try Gemini (if enabled)
    if not extracted:
        extracted = extract_with_gemini(file_path)

    # Save to database
    saved_count = 0
    for inv in extracted:
        # Validate GSTIN
        if inv.counterparty_gstin:
            gstin_result = validate_gstin(inv.counterparty_gstin)
            if not gstin_result.is_valid:
                continue

        # Validate tax
        tax_result = validate_tax_split(
            taxable_amount=inv.taxable_amount or 0,
            cgst=inv.cgst_amount,
            sgst=inv.sgst_amount,
            igst=inv.igst_amount,
            total_amount=inv.total_amount,
            is_interstate=False  # Will be determined from GSTIN
        )

        if not tax_result.is_valid:
            continue

        # Check for duplicate
        result = await db.execute(
            select(Invoice).where(
                and_(
                    Invoice.client_id == client.id,
                    Invoice.direction == direction,
                    Invoice.invoice_number == inv.invoice_number
                )
            )
        )
        if result.scalar_one_or_none():
            continue

        invoice = Invoice(
            client_id=client.id,
            direction=direction,
            counterparty_name=inv.counterparty_name,
            counterparty_gstin=inv.counterparty_gstin,
            invoice_number=inv.invoice_number,
            invoice_date=inv.invoice_date,
            due_date=inv.due_date,
            taxable_amount=inv.taxable_amount or 0,
            cgst_amount=inv.cgst_amount,
            sgst_amount=inv.sgst_amount,
            igst_amount=inv.igst_amount,
            tax_amount=inv.total_tax_amount or 0,
            total_amount=inv.total_amount or 0,
        )
        db.add(invoice)
        saved_count += 1

    await db.commit()

    return UploadResponse(
        file_id=0,
        file_name=file.filename,
        file_type=f"{direction.value}_INVOICE",
        status="SUCCESS",
        message=f"Extracted and saved {saved_count} invoices"
    )


async def _process_gstr2b_upload(
    file: UploadFile,
    client: Client,
    db: AsyncSession
) -> UploadResponse:
    """Process GSTR-2B upload."""
    content = await file.read()
    if len(content) > settings.MAX_FILE_SIZE_MB * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File too large")

    file_path = os.path.join(settings.UPLOAD_DIR, f"{client.id}_gstr2b_{file.filename}")
    with open(file_path, "wb") as f:
        f.write(content)

    entries = extract_gstr2b_from_file(file_path)

    # Store entries temporarily or process immediately
    # For now, we'll just return count
    return UploadResponse(
        file_id=0,
        file_name=file.filename,
        file_type="GSTR2B",
        status="SUCCESS",
        message=f"Extracted {len(entries)} GSTR-2B entries"
    )


# ============ Reconciliation ============

@router.post("/reconcile", response_model=ReconciliationRun)
async def run_reconciliation(
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Run reconciliation between invoices and GSTR-2B."""
    # Get all purchase invoices for client
    result = await db.execute(
        select(Invoice).where(
            and_(
                Invoice.client_id == client.id,
                Invoice.direction == InvoiceDirection.PURCHASE
            )
        )
    )
    invoices = result.scalars().all()

    # Convert to extracted format
    extracted = []
    for inv in invoices:
        extracted.append(type('ExtractedInvoice', (), {
            'counterparty_name': inv.counterparty_name,
            'counterparty_gstin': inv.counterparty_gstin,
            'invoice_number': inv.invoice_number,
            'invoice_date': inv.invoice_date.isoformat() if inv.invoice_date else None,
            'due_date': inv.due_date.isoformat() if inv.due_date else None,
            'taxable_amount': float(inv.taxable_amount),
            'cgst_amount': float(inv.cgst_amount) if inv.cgst_amount else None,
            'sgst_amount': float(inv.sgst_amount) if inv.sgst_amount else None,
            'igst_amount': float(inv.igst_amount) if inv.igst_amount else None,
            'total_tax_amount': float(inv.tax_amount),
            'total_amount': float(inv.total_amount),
            'gstr2b_matched': inv.gstr2b_matched,
        }))

    # Get GSTR-2B entries (would need a separate table or re-upload)
    # For now, run without GSTR-2B matching
    gstr2b_entries = []

    engine = ReconciliationEngine()
    result = engine.reconcile(client, extracted, gstr2b_entries)

    # Save issues to database
    for issue in result.issues:
        db_issue = ReconciliationIssue(
            client_id=client.id,
            invoice_id=issue.invoice_id,
            issue_type=IssueType(issue.issue_type),
            financial_impact=issue.financial_impact,
            notes=issue.notes,
        )
        db.add(db_issue)

    await db.commit()

    return ReconciliationRun(
        id=0,
        client_id=client.id,
        total_invoices=result.total_invoices,
        matched_count=result.matched_count,
        unmatched_count=result.unmatched_count,
        risk_itc=result.risk_itc,
        overdue_payments=result.overdue_payments,
        run_timestamp=result.run_timestamp,
        gstr2b_entries=result.gstr2b_entries,
        extracted_invoices=result.extracted_invoices,
        issues=[IssueOut.model_validate(issue) for issue in result.issues]
    )


# ============ Invoices ============

@router.get("/invoices", response_model=List[InvoiceOut])
async def get_invoices(
    direction: Optional[InvoiceDirection] = None,
    status: Optional[PaymentStatus] = None,
    limit: int = Query(100, le=500),
    offset: int = 0,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """List invoices with filters."""
    query = select(Invoice).where(Invoice.client_id == client.id)

    if direction:
        query = query.where(Invoice.direction == direction)
    if status:
        query = query.where(Invoice.payment_status == status)

    query = query.order_by(Invoice.invoice_date.desc()).offset(offset).limit(limit)
    result = await db.execute(query)
    invoices = result.scalars().all()

    return invoices


@router.get("/invoices/{invoice_id}", response_model=InvoiceOut)
async def get_invoice(
    invoice_id: int,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Get single invoice."""
    result = await db.execute(
        select(Invoice).where(
            and_(Invoice.id == invoice_id, Invoice.client_id == client.id)
        )
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


@router.put("/invoices/{invoice_id}", response_model=InvoiceOut)
async def update_invoice(
    invoice_id: int,
    update: InvoiceUpdate,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Update invoice (e.g., payment status)."""
    result = await db.execute(
        select(Invoice).where(
            and_(Invoice.id == invoice_id, Invoice.client_id == client.id)
        )
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    for field, value in update.model_dump(exclude_unset=True).items():
        setattr(invoice, field, value)

    await db.commit()
    await db.refresh(invoice)
    return invoice


# ============ Issues ============

@router.get("/issues", response_model=List[IssueOut])
async def get_issues(
    issue_type: Optional[IssueType] = None,
    resolved: Optional[bool] = None,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Get reconciliation issues."""
    query = select(ReconciliationIssue).where(ReconciliationIssue.client_id == client.id)

    if issue_type:
        query = query.where(ReconciliationIssue.issue_type == issue_type)
    if resolved is not None:
        query = query.where(ReconciliationIssue.resolved == resolved)

    query = query.order_by(ReconciliationIssue.created_at.desc())
    result = await db.execute(query)
    return result.scalars().all()


@router.put("/issues/{issue_id}/resolve", response_model=IssueOut)
async def resolve_issue(
    issue_id: int,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Mark issue as resolved."""
    result = await db.execute(
        select(ReconciliationIssue).where(
            and_(ReconciliationIssue.id == issue_id, ReconciliationIssue.client_id == client.id)
        )
    )
    issue = result.scalar_one_or_none()
    if not issue:
        raise HTTPException(status_code=404, detail="Issue not found")

    issue.resolved = True
    await db.commit()
    await db.refresh(issue)
    return issue


# ============ Reminders ============

@router.post("/reminders/whatsapp", response_model=ReminderLogOut)
async def generate_whatsapp_reminder(
@router.post("/reminders/whatsapp", response_model=ReminderLogOut)
async def generate_whatsapp_reminder(
    invoice_id: int,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Generate WhatsApp payment reminder link."""
    result = await db.execute(
        select(Invoice).where(
            and_(Invoice.id == invoice_id, Invoice.client_id == client.id)
        )
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    # Generate WhatsApp link
    phone = invoice.counterparty_gstin  # Would need party phone from somewhere
    message = (
        f"Dear {invoice.counterparty_name or 'Customer'},\n\n"
        f"Reminder: Invoice {invoice.invoice_number} dated {invoice.invoice_date} "
        f"for ₹{invoice.total_amount:.2f} is due on {invoice.due_date}.\n\n"
        f"Please make the payment at your earliest convenience.\n\n"
        f"Thank you,\n{client.business_name}"
    )

    # Build wa.me link (use client phone as fallback)
    phone_number = client.contact_phone or "919999999999"
    encoded_message = message.replace(' ', '%20').replace('\n', '%0A')
    wa_link = f"https://wa.me/91{phone_number}?text={encoded_message}"

    # Log reminder
    reminder = ReminderLog(
        invoice_id=invoice.id,
        channel=ReminderChannel.WHATSAPP_LINK,
        status=ReminderStatus.GENERATED,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)

    return ReminderLogOut(
        id=reminder.id,
        invoice_id=reminder.invoice_id,
        channel=reminder.channel,
        sent_at=reminder.sent_at,
        status=reminder.status,
    )    


@router.post("/reminders/email", response_model=ReminderLogOut)
async def generate_email_reminder(
    invoice_id: int,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Generate email draft for payment reminder."""
    result = await db.execute(
        select(Invoice).where(
            and_(Invoice.id == invoice_id, Invoice.client_id == client.id)
        )
    )
    invoice = result.scalar_one_or_none()
    if not invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    email_draft = f"""
Subject: Payment Reminder - Invoice {invoice.invoice_number}

Dear {invoice.counterparty_name or 'Customer'},

This is a gentle reminder that invoice {invoice.invoice_number} dated {invoice.invoice_date}
for an amount of ₹{invoice.total_amount:.2f} is due on {invoice.due_date}.

Invoice Details:
- Invoice Number: {invoice.invoice_number}
- Invoice Date: {invoice.invoice_date}
- Due Date: {invoice.due_date}
- Taxable Amount: ₹{invoice.taxable_amount:.2f}
- Tax Amount: ₹{invoice.tax_amount:.2f}
- Total Amount: ₹{invoice.total_amount:.2f}

We kindly request you to process the payment at your earliest convenience.

For any queries, please contact us at {client.contact_email or 'our office'}.

Best regards,
{client.business_name}
GSTIN: {client.gstin}
    """

    reminder = ReminderLog(
        invoice_id=invoice.id,
        channel=ReminderChannel.EMAIL,
        status=ReminderStatus.GENERATED,
    )
    db.add(reminder)
    await db.commit()
    await db.refresh(reminder)

    return ReminderLogOut(
        id=reminder.id,
        invoice_id=reminder.invoice_id,
        channel=reminder.channel,
        sent_at=reminder.sent_at,
        status=reminder.status,
    )


# ============ Dashboard ============

@router.get("/dashboard", response_model=ClientDashboard)
async def get_dashboard(
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Get client dashboard with summary stats."""
    # Get invoices
    result = await db.execute(
        select(Invoice).where(Invoice.client_id == client.id)
    )
    invoices = result.scalars().all()

    # Get issues
    result = await db.execute(
        select(ReconciliationIssue).where(
            and_(ReconciliationIssue.client_id == client.id, ReconciliationIssue.resolved == False)
        )
    )
    issues = result.scalars().all()

    # Calculate summary
    total_receivables = sum(float(i.total_amount) for i in invoices if i.direction == InvoiceDirection.SALES)
    total_payables = sum(float(i.total_amount) for i in invoices if i.direction == InvoiceDirection.PURCHASE)
    overdue = sum(float(i.total_amount) for i in invoices if i.due_date and i.due_date < date.today())
    itc_risk = sum(float(i.financial_impact) for i in issues if i.issue_type == IssueType.MISSING_IN_2B)

    summary = {
        "total_receivables": total_receivables,
        "total_payables": total_payables,
        "overdue_amount": overdue,
        "itc_at_risk": itc_risk,
        "total_invoices": len(invoices),
        "open_issues": len(issues),
    }

    return ClientDashboard(
        client=client,
        invoices=invoices,
        issues=issues,
        summary=summary,
    )


# ============ Export ============

@router.get("/export/invoices")
async def export_invoices(
    direction: Optional[InvoiceDirection] = None,
    client: Client = Depends(get_current_client),
    db: AsyncSession = Depends(get_db),
):
    """Export invoices to CSV."""
    import pandas as pd
    from io import StringIO

    query = select(Invoice).where(Invoice.client_id == client.id)
    if direction:
        query = query.where(Invoice.direction == direction)

    result = await db.execute(query)
    invoices = result.scalars().all()

    data = []
    for inv in invoices:
        data.append({
            "Direction": inv.direction.value,
            "Counterparty": inv.counterparty_name,
            "Counterparty GSTIN": inv.counterparty_gstin,
            "Invoice Number": inv.invoice_number,
            "Invoice Date": inv.invoice_date,
            "Due Date": inv.due_date,
            "Taxable Amount": float(inv.taxable_amount),
            "CGST": float(inv.cgst_amount) if inv.cgst_amount else 0,
            "SGST": float(inv.sgst_amount) if inv.sgst_amount else 0,
            "IGST": float(inv.igst_amount) if inv.igst_amount else 0,
            "Total Tax": float(inv.tax_amount),
            "Total Amount": float(inv.total_amount),
            "Payment Status": inv.payment_status.value,
            "GSTR-2B Matched": inv.gstr2b_matched,
        })

    df = pd.DataFrame(data)
    csv_buffer = StringIO()
    df.to_csv(csv_buffer, index=False)
    csv_buffer.seek(0)

    return FileResponse(
        path=csv_buffer.getvalue(),
        filename=f"invoices_{client.gstin}_{date.today()}.csv",
        media_type="text/csv",
    )


# Import for OAuth2 password form authentication
