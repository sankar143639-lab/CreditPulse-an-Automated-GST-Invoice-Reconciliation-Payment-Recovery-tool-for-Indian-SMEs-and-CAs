from pydantic import BaseModel, Field, field_validator
from typing import Optional, List
from datetime import date
from enum import Enum
import re


class InvoiceDirection(str, Enum):
    PURCHASE = "PURCHASE"
    SALES = "SALES"


class PaymentStatus(str, Enum):
    UNPAID = "UNPAID"
    PARTIAL = "PARTIAL"
    PAID = "PAID"
    OVERDUE = "OVERDUE"


class IssueType(str, Enum):
    MISSING_IN_2B = "MISSING_IN_2B"
    UNTRACKED_IN_2B = "UNTRACKED_IN_2B"
    TAX_MISMATCH = "TAX_MISMATCH"
    OVERDUE_PAYMENT = "OVERDUE_PAYMENT"
    UPCOMING_DUE = "UPCOMING_DUE"
    GSTIN_MISMATCH = "GSTIN_MISMATCH"
    INVOICE_NUMBER_MISMATCH = "INVOICE_NUMBER_MISMATCH"
    DATE_MISMATCH = "DATE_MISMATCH"


class ReminderChannel(str, Enum):
    WHATSAPP_LINK = "WHATSAPP_LINK"
    EMAIL = "EMAIL"


# GSTIN validation regex
GSTIN_PATTERN = re.compile(r'^\d{2}[A-Z]{5}\d{4}[A-Z]{1}[A-Z\d]{1}Z[A-Z\d]{1}$')


def validate_gstin_format(v: str) -> str:
    if v and not GSTIN_PATTERN.match(v.upper()):
        raise ValueError('Invalid GSTIN format')
    return v.upper() if v else v


class ClientCreate(BaseModel):
    business_name: str = Field(..., max_length=150)
    gstin: str = Field(..., max_length=15)
    contact_phone: Optional[str] = Field(None, max_length=20)
    contact_email: Optional[str] = Field(None, max_length=150)

    @field_validator('gstin')
    @classmethod
    def validate_gstin(cls, v: str) -> str:
        return validate_gstin_format(v)

    @field_validator('contact_email')
    @classmethod
    def validate_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        if '@' not in v or '.' not in v:
            raise ValueError('Invalid email format')
        return v


class ClientUpdate(BaseModel):
    business_name: Optional[str] = Field(None, max_length=150)
    contact_phone: Optional[str] = Field(None, max_length=20)
    contact_email: Optional[str] = Field(None, max_length=150)


class ClientOut(ClientCreate):
    id: int
    created_at: Optional[date] = None

    class Config:
        from_attributes = True


class InvoiceCreate(BaseModel):
    direction: InvoiceDirection
    counterparty_name: Optional[str] = Field(None, max_length=150)
    counterparty_gstin: Optional[str] = Field(None, max_length=15)
    invoice_number: str = Field(..., max_length=80)
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    taxable_amount: float = Field(..., gt=0)
    cgst_amount: Optional[float] = Field(None, ge=0)
    sgst_amount: Optional[float] = Field(None, ge=0)
    igst_amount: Optional[float] = Field(None, ge=0)
    tax_amount: Optional[float] = Field(None, ge=0)
    total_amount: Optional[float] = Field(None, gt=0)

    @field_validator('counterparty_gstin')
    @classmethod
    def validate_gstin(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return validate_gstin_format(v)

    @field_validator('total_amount')
    @classmethod
    def compute_total(cls, v: Optional[float], info) -> Optional[float]:
        if v is not None:
            return v
        taxable = info.data.get('taxable_amount', 0)
        tax = (info.data.get('cgst_amount', 0) or 0) + \
              (info.data.get('sgst_amount', 0) or 0) + \
              (info.data.get('igst_amount', 0) or 0)
        if taxable and tax:
            return taxable + tax
        return None


class InvoiceUpdate(BaseModel):
    payment_status: Optional[PaymentStatus] = None
    gstr2b_matched: Optional[bool] = None
    due_date: Optional[date] = None


class InvoiceOut(BaseModel):
    id: int
    direction: InvoiceDirection
    counterparty_name: Optional[str] = None
    counterparty_gstin: Optional[str] = None
    invoice_number: str
    invoice_date: Optional[date] = None
    due_date: Optional[date] = None
    taxable_amount: float
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    total_amount: float
    payment_status: PaymentStatus
    gstr2b_matched: bool
    days_overdue: int = 0

    class Config:
        from_attributes = True


class IssueOut(BaseModel):
    id: int
    client_id: int
    invoice_id: Optional[int] = None
    issue_type: IssueType
    financial_impact: float
    notes: Optional[str] = None
    resolved: bool
    created_at: date

    class Config:
        from_attributes = True


class ReminderLogOut(BaseModel):
    id: int
    invoice_id: int
    channel: ReminderChannel
    sent_at: date
    status: str

    class Config:
        from_attributes = True


class ReconciliationRun(BaseModel):
    id: int
    client_id: int
    total_invoices: int
    matched_count: int
    unmatched_count: int
    risk_itc: float
    overdue_payments: float
    run_timestamp: date
    gstr2b_entries: int
    extracted_invoices: int
    issues: List[IssueOut] = []

    class Config:
        from_attributes = True


class UploadResponse(BaseModel):
    file_id: int
    file_name: str
    file_type: str
    status: str
    message: Optional[str] = None


class ClientDashboard(BaseModel):
    client: ClientOut
    invoices: List[InvoiceOut] = []
    issues: List[IssueOut] = []
    summary: dict

    class Config:
        from_attributes = True