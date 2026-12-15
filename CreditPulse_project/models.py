from sqlalchemy import (
    Column,
    Integer,
    String,
    Date,
    Numeric,
    Boolean,
    DateTime,
    ForeignKey,
    Text,
    Enum as SQLEnum,
    Index,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from database import Base
import enum


class InvoiceDirection(str, enum.Enum):
    PURCHASE = "PURCHASE"
    SALES = "SALES"


class PaymentStatus(str, enum.Enum):
    UNPAID = "UNPAID"
    PARTIAL = "PARTIAL"
    PAID = "PAID"
    OVERDUE = "OVERDUE"


class IssueType(str, enum.Enum):
    MISSING_IN_2B = "MISSING_IN_2B"
    UNTRACKED_IN_2B = "UNTRACKED_IN_2B"
    TAX_MISMATCH = "TAX_MISMATCH"
    OVERDUE_PAYMENT = "OVERDUE_PAYMENT"
    UPCOMING_DUE = "UPCOMING_DUE"
    GSTIN_MISMATCH = "GSTIN_MISMATCH"
    INVOICE_NUMBER_MISMATCH = "INVOICE_NUMBER_MISMATCH"
    DATE_MISMATCH = "DATE_MISMATCH"


class ReminderChannel(str, enum.Enum):
    WHATSAPP_LINK = "WHATSAPP_LINK"
    EMAIL = "EMAIL"


class ReminderStatus(str, enum.Enum):
    GENERATED = "GENERATED"
    SENT = "SENT"
    FAILED = "FAILED"


class Client(Base):
    __tablename__ = "clients"

    id = Column(Integer, primary_key=True, index=True)
    business_name = Column(String(150), nullable=False)
    gstin = Column(String(15), unique=True, nullable=False, index=True)
    contact_phone = Column(String(20))
    contact_email = Column(String(150))
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    invoices = relationship("Invoice", back_populates="client", cascade="all, delete-orphan")
    issues = relationship("ReconciliationIssue", back_populates="client", cascade="all, delete-orphan")

    def __repr__(self):
        return f"<Client(id={self.id}, name={self.business_name}, gstin={self.gstin})>"


class Invoice(Base):
    __tablename__ = "invoices"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    direction = Column(SQLEnum(InvoiceDirection), nullable=False, index=True)
    counterparty_name = Column(String(150))
    counterparty_gstin = Column(String(15), index=True)
    invoice_number = Column(String(80), nullable=False, index=True)
    invoice_date = Column(Date, index=True)
    due_date = Column(Date, index=True)
    taxable_amount = Column(Numeric(12, 2), nullable=False)
    tax_amount = Column(Numeric(12, 2), nullable=False)
    total_amount = Column(Numeric(12, 2), nullable=False)
    cgst_amount = Column(Numeric(12, 2), nullable=True)
    sgst_amount = Column(Numeric(12, 2), nullable=True)
    igst_amount = Column(Numeric(12, 2), nullable=True)
    payment_status = Column(SQLEnum(PaymentStatus), default=PaymentStatus.UNPAID, nullable=False, index=True)
    gstr2b_matched = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    client = relationship("Client", back_populates="invoices")
    issues = relationship("ReconciliationIssue", back_populates="invoice", cascade="all, delete-orphan")
    reminders = relationship("ReminderLog", back_populates="invoice", cascade="all, delete-orphan")

    __table_args__ = (
        UniqueConstraint("client_id", "direction", "invoice_number", name="uq_client_dir_inv"),
        Index("ix_invoice_client_gstin", "client_id", "counterparty_gstin"),
    )

    def __repr__(self):
        return f"<Invoice(id={self.id}, number={self.invoice_number}, amount={self.total_amount})>"


class ReconciliationIssue(Base):
    __tablename__ = "reconciliation_issues"

    id = Column(Integer, primary_key=True, index=True)
    client_id = Column(Integer, ForeignKey("clients.id", ondelete="CASCADE"), nullable=False, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="SET NULL"), index=True)
    issue_type = Column(SQLEnum(IssueType), nullable=False, index=True)
    financial_impact = Column(Numeric(12, 2), nullable=False)
    notes = Column(Text)
    resolved = Column(Boolean, default=False, nullable=False)
    created_at = Column(DateTime(timezone=True), server_default=func.now())

    # Relationships
    client = relationship("Client", back_populates="issues")
    invoice = relationship("Invoice", back_populates="issues")

    def __repr__(self):
        return f"<ReconciliationIssue(id={self.id}, type={self.issue_type}, impact={self.financial_impact})>"


class ReminderLog(Base):
    __tablename__ = "reminder_logs"

    id = Column(Integer, primary_key=True, index=True)
    invoice_id = Column(Integer, ForeignKey("invoices.id", ondelete="CASCADE"), nullable=False, index=True)
    channel = Column(SQLEnum(ReminderChannel), nullable=False)
    sent_at = Column(DateTime(timezone=True), server_default=func.now())
    status = Column(SQLEnum(ReminderStatus), default=ReminderStatus.GENERATED, nullable=False)

    # Relationships
    invoice = relationship("Invoice", back_populates="reminders")

    def __repr__(self):
        return f"<ReminderLog(id={self.id}, channel={self.channel}, status={self.status})>"