import re
from typing import List, Dict, Tuple, Optional
from dataclasses import dataclass
from datetime import datetime, timedelta
import logging

from models import Client, Invoice, IssueType, PaymentStatus
from validation.gstin_validator import validate_gstin
from validation.tax_validator import validate_tax_split
from extraction.pdf_extractor import ExtractedInvoice
from extraction.csv_extractor import GSTR2BEntry

logger = logging.getLogger(__name__)


@dataclass
class ReconciliationIssue:
    """Represents a reconciliation mismatch."""
    issue_type: str
    invoice_id: Optional[int]
    financial_impact: float
    notes: str
    matched_invoice: Optional[dict] = None
    unmatched_invoice: Optional[dict] = None


@dataclass
class ReconciliationResult:
    """Result of a reconciliation run."""
    client_id: int
    total_invoices: int
    matched_count: int
    unmatched_count: int
    issues: List[ReconciliationIssue]
    risk_itc: float  # ITC at risk
    overdue_payments: float
    run_timestamp: datetime
    gstr2b_entries: int
    extracted_invoices: int


class ReconciliationEngine:
    """Engine for matching invoices against GSTR-2B entries."""

    def __init__(self, tolerance: float = 0.01, date_window_days: int = 15):
        """
        Initialize reconciliation engine.

        Args:
            tolerance: Currency tolerance for amount matching (₹)
            date_window_days: Number of days tolerance for date matching
        """
        self.tolerance = tolerance
        self.date_window_days = date_window_days

    def reconcile(
        self,
        client: Client,
        extracted_invoices: List[ExtractedInvoice],
        gstr2b_entries: List[GSTR2BEntry]
    ) -> ReconciliationResult:
        """
        Reconcile extracted invoices against GSTR-2B entries.

        Returns a comprehensive reconciliation result.
        """
        run_timestamp = datetime.utcnow()

        # Build lookup maps
        gstr2b_lookup = self._build_gstr2b_lookup(gstr2b_entries)
        matched_gstr2b_ids = set()

        all_issues = []

        # Match invoices
        matched_invoices = 0
        for inv in extracted_invoices:
            match_result = self._match_invoice(inv, gstr2b_lookup)

            if match_result:
                matched_invoices += 1
                matched_gstr2b_ids.add(match_result['gstr2b_id'])
            else:
                # Create issue for unmatched invoice
                issue = self._create_unmatched_issue(inv)
                if issue:
                    all_issues.append(issue)

        # Find GSTR-2B entries with no matching invoice
        for gstr_id, entry in gstr2b_lookup.items():
            if gstr_id not in matched_gstr2b_ids:
                issue = self._create_missing_invoice_issue(entry)
                if issue:
                    all_issues.append(issue)

        # Calculate financial metrics
        risk_itc, overdue_payments = self._calculate_risks(extracted_invoices)

        return ReconciliationResult(
            client_id=client.id,
            total_invoices=len(extracted_invoices),
            matched_count=matched_invoices,
            unmatched_count=len(extracted_invoices) - matched_invoices,
            issues=all_issues,
            risk_itc=risk_itc,
            overdue_payments=overdue_payments,
            run_timestamp=run_timestamp,
            gstr2b_entries=len(gstr2b_entries),
            extracted_invoices=len(extracted_invoices),
        )

    def _build_gstr2b_lookup(self, entries: List[GSTR2BEntry]) -> Dict[int, dict]:
        """Build a lookup dictionary from GSTR-2B entries."""
        lookup = {}
        for i, entry in enumerate(entries):
            # Create a unique key based on invoice number and GSTIN
            key = hash(f"{entry.supplier_gstin}_{entry.invoice_number}_{i}")
            lookup[key] = {
                'entry': entry,
                'gstr2b_id': key,
            }
        return lookup

    def _match_invoice(
        self,
        invoice: ExtractedInvoice,
        gstr2b_lookup: Dict[int, dict]
    ) -> Optional[dict]:
        """Attempt to match an invoice against GSTR-2B entries."""
        best_match = None
        best_score = 0

        for gstr_id, gstr_data in gstr2b_lookup.items():
            entry = gstr_data['entry']

            # Calculate match score
            score = 0
            weights = {'gstin': 10, 'inv_num': 5, 'amount': 3, 'date': 2}

            # GSTIN match (high weight)
            if invoice.counterparty_gstin and entry.supplier_gstin:
                if invoice.counterparty_gstin.upper() == entry.supplier_gstin.upper():
                    score += weights['gstin']

            # Invoice number match (high weight)
            if invoice.invoice_number and entry.invoice_number:
                if self._normalize_invoice_num(invoice.invoice_number) == \
                   self._normalize_invoice_num(entry.invoice_number):
                    score += weights['inv_num']

            # Amount match (medium weight)
            if invoice.total_amount and entry.taxable_value:
                diff = abs(float(invoice.total_amount) - float(entry.taxable_value))
                if diff <= self.tolerance:
                    score += weights['amount']
                elif diff <= 100:  # Larger tolerance for rough matches
                    score += weights['amount'] / 2

            # Date match (lower weight)
            if invoice.invoice_date and entry.invoice_date:
                inv_date = datetime.strptime(invoice.invoice_date, '%Y-%m-%d')
                gstr_date = datetime.strptime(entry.invoice_date, '%Y-%m-%d')
                days_diff = abs((inv_date - gstr_date).days)
                if days_diff <= self.date_window_days:
                    score += weights['date'] - min(days_diff, weights['date'] - 1)

            # Update best match
            if score > best_score and score >= 10:  # Minimum threshold
                best_match = {
                    'gstr2b_id': gstr_id,
                    'score': score,
                    'match_type': self._determine_match_type(score),
                    'gstr2b_data': gstr_data,
                }

        return best_match

    def _normalize_invoice_num(self, num: str) -> str:
        """Normalize invoice number for comparison."""
        return re.sub(r'[^\w\-\.]', '', str(num).upper())

    def _determine_match_type(self, score: int) -> str:
        """Determine if match is exact or fuzzy."""
        if score >= 15:
            return 'EXACT'
        elif score >= 10:
            return 'FUZZY'
        return 'NONE'

    def _create_unmatched_issue(self, invoice: ExtractedInvoice) -> Optional[ReconciliationIssue]:
        """Create issue for invoice not found in GSTR-2B."""
        impact = float(invoice.total_amount) if invoice.total_amount else 0.0

        return ReconciliationIssue(
            issue_type='MISSING_IN_2B',
            invoice_id=None,
            financial_impact=impact,
            notes=f"Invoice {invoice.invoice_number} not found in GSTR-2B. "
                  f"GSTIN: {invoice.counterparty_gstin}, Amount: ₹{impact:.2f}",
            unmatched_invoice={
                'invoice_number': invoice.invoice_number,
                'gstin': invoice.counterparty_gstin,
                'amount': float(invoice.total_amount) if invoice.total_amount else 0.0,
                'date': invoice.invoice_date,
            },
        )

    def _create_missing_invoice_issue(self, entry: dict) -> Optional[ReconciliationIssue]:
        """Create issue for GSTR-2B entry not matched to invoice."""
        entry_obj = entry['entry']

        return ReconciliationIssue(
            issue_type='UNTRACKED_IN_2B',
            invoice_id=None,
            financial_impact=float(entry_obj.taxable_value) if entry_obj.taxable_value else 0.0,
            notes=f"GSTR-2B entry from {entry_obj.supplier_name} not matched to any invoice. "
                  f"Invoice: {entry_obj.invoice_number}, GSTIN: {entry_obj.supplier_gstin}",
            unmatched_invoice={
                'invoice_number': entry_obj.invoice_number,
                'gstin': entry_obj.supplier_gstin,
                'amount': float(entry_obj.taxable_value) if entry_obj.taxable_value else 0.0,
                'date': entry_obj.invoice_date,
            },
        )

    def _calculate_risks(
        self,
        invoices: List[ExtractedInvoice]
    ) -> Tuple[float, float]:
        """Calculate ITC at risk and overdue payments."""
        itc_risk = 0.0
        overdue = 0.0
        today = datetime.utcnow().date()

        for inv in invoices:
            total = float(inv.total_amount) if inv.total_amount else 0.0

            # ITC risk: invoices not in GSTR-2B (missing entries)
            if not inv.gstr2b_matched:
                itc_risk += total

            # Overdue calculations
            if inv.due_date:
                try:
                    due = datetime.strptime(inv.due_date, '%Y-%m-%d').date()
                    if due < today:
                        days_overdue = (today - due).days
                        overdue += total  # Full amount overdue
                except ValueError:
                    pass

        return itc_risk, overdue

    def generate_issue_report(self, result: ReconciliationResult) -> str:
        """Generate a human-readable issue report."""
        lines = [
            f"\n{'=' * 60}",
            f"Reconciliation Report for Client ID: {result.client_id}",
            f"Run: {result.run_timestamp.strftime('%Y-%m-%d %H:%M:%S')}",
            f"{'=' * 60}",
            f"\nSummary:",
            f"  Total Invoices Processed: {result.extracted_invoices}",
            f"  GSTR-2B Entries: {result.gstr2b_entries}",
            f"  Matched: {result.matched_count}",
            f"  Unmatched: {result.unmatched_count}",
            f"\nFinancial Impact:",
            f"  ITC at Risk: ₹{result.risk_itc:.2f}",
            f"  Overdue Payments: ₹{result.overdue_payments:.2f}",
            f"\nIssues Found ({len(result.issues)}):",
        ]

        for i, issue in enumerate(result.issues, 1):
            lines.append(f"\n  {i}. {issue.issue_type}")
            lines.append(f"     Financial Impact: ₹{issue.financial_impact:.2f}")
            lines.append(f"     Notes: {issue.notes}")

        return "\n".join(lines)


# Import re for normalize function
import re