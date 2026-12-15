import pdfplumber
import fitz  # PyMuPDF
import pandas as pd
from typing import List, Dict, Optional, Tuple
from dataclasses import dataclass
import re
import logging

logger = logging.getLogger(__name__)


@dataclass
class ExtractedInvoice:
    """Represents an invoice extracted from a PDF."""
    counterparty_name: Optional[str] = None
    counterparty_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    taxable_amount: Optional[float] = None
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    raw_text: str = ""
    page_number: int = 0

    # Alias for backward compatibility
    @property
    def total_tax_amount(self):
        return self.tax_amount


class PDFExtractor:
    """Extracts invoice data from PDF files using pdfplumber (text-based) and PyMuPDF (fallback)."""

    def __init__(self):
        self.gstin_pattern = re.compile(r'\b\d{2}[A-Z]{5}\d{4}[A-Z]{1}[A-Z\d]{1}[Z]{1}[A-Z\d]{1}\b')
        self.invoice_patterns = [
            re.compile(r'(?:invoice|bill)\s*(?:no|number|#)\s*[:\-]?\s*([A-Z0-9\-\/]+)', re.IGNORECASE),
            re.compile(r'(?:inv|bill)\s*(?:no|#)\s*[:\-]?\s*([A-Z0-9\-\/]+)', re.IGNORECASE),
        ]
        self.date_patterns = [
            re.compile(r'(\d{1,2}[-/]\d{1,2}[-/]\d{2,4})'),
            re.compile(r'(\d{1,2}\s+(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+\d{2,4})', re.IGNORECASE),
        ]
        self.amount_pattern = re.compile(r'(?:Rs\.?|INR|₹)\s*([\d,]+\.?\d*)', re.IGNORECASE)

    def extract_with_pdfplumber(self, file_path: str) -> List[ExtractedInvoice]:
        """Extract invoices using pdfplumber (best for text-based PDFs)."""
        invoices = []
        try:
            with pdfplumber.open(file_path) as pdf:
                for page_num, page in enumerate(pdf.pages):
                    text = page.extract_text() or ""
                    tables = page.extract_tables()

                    # Try table extraction first (structured invoices)
                    table_invoices = self._extract_from_tables(tables, page_num, text)
                    if table_invoices:
                        invoices.extend(table_invoices)
                        continue

                    # Fall back to text extraction
                    text_invoices = self._extract_from_text(text, page_num)
                    if text_invoices:
                        invoices.extend(text_invoices)

        except Exception as e:
            logger.error(f"pdfplumber extraction failed: {e}")

        return invoices

    def extract_with_pymupdf(self, file_path: str) -> List[ExtractedInvoice]:
        """Extract invoices using PyMuPDF (better for scanned/image-based PDFs)."""
        invoices = []
        try:
            doc = fitz.open(file_path)
            for page_num in range(len(doc)):
                page = doc[page_num]
                text = page.get_text()
                text_invoices = self._extract_from_text(text, page_num)
                if text_invoices:
                    invoices.extend(text_invoices)
            doc.close()
        except Exception as e:
            logger.error(f"PyMuPDF extraction failed: {e}")
        return invoices

    def _extract_from_tables(self, tables: List, page_num: int, full_text: str) -> List[ExtractedInvoice]:
        """Extract invoice data from PDF tables."""
        invoices = []
        for table in tables:
            if not table or len(table) < 2:
                continue

            # Look for header row with invoice-like columns
            header_row = None
            for i, row in enumerate(table[:5]):  # Check first 5 rows for headers
                if row and any(cell and self._is_invoice_header(cell) for cell in row if cell):
                    header_row = i
                    break

            if header_row is not None:
                # Parse data rows
                for row in table[header_row + 1:]:
                    invoice = self._parse_table_row(row, table[header_row], page_num, full_text)
                    if invoice and self._is_valid_invoice(invoice):
                        invoices.append(invoice)

        return invoices

    def _is_invoice_header(self, cell: str) -> bool:
        """Check if a cell contains invoice-related header text."""
        cell_lower = cell.lower()
        keywords = ['invoice', 'bill', 'gstin', 'tax', 'cgst', 'sgst', 'igst', 'amount', 'date', 'number', 'party', 'supplier', 'buyer']
        return any(kw in cell_lower for kw in keywords)

    def _parse_table_row(self, row: List, header: List, page_num: int, full_text: str) -> Optional[ExtractedInvoice]:
        """Parse a table row into an invoice."""
        if not row or all(not cell for cell in row):
            return None

        # Map columns by header names
        col_map = {}
        for i, h in enumerate(header):
            if h:
                h_lower = h.lower()
                if 'gstin' in h_lower:
                    col_map['gstin'] = i
                elif 'invoice' in h_lower or 'bill' in h_lower or 'number' in h_lower:
                    col_map['invoice_number'] = i
                elif 'date' in h_lower:
                    col_map['date'] = i
                elif 'party' in h_lower or 'supplier' in h_lower or 'buyer' in h_lower or 'name' in h_lower:
                    col_map['name'] = i
                elif 'taxable' in h_lower or 'value' in h_lower or 'base' in h_lower:
                    col_map['taxable'] = i
                elif 'cgst' in h_lower:
                    col_map['cgst'] = i
                elif 'sgst' in h_lower:
                    col_map['sgst'] = i
                elif 'igst' in h_lower:
                    col_map['igst'] = i
                elif 'tax' in h_lower and 'total' not in h_lower:
                    col_map['tax'] = i
                elif 'total' in h_lower or 'amount' in h_lower:
                    col_map['total'] = i

        invoice = ExtractedInvoice(page_number=page_num, raw_text=full_text)

        try:
            if 'gstin' in col_map and col_map['gstin'] < len(row):
                invoice.counterparty_gstin = self._clean_gstin(row[col_map['gstin']])
            if 'invoice_number' in col_map and col_map['invoice_number'] < len(row):
                invoice.invoice_number = self._clean_text(row[col_map['invoice_number']])
            if 'date' in col_map and col_map['date'] < len(row):
                invoice.invoice_date = self._parse_date(row[col_map['date']])
            if 'name' in col_map and col_map['name'] < len(row):
                invoice.counterparty_name = self._clean_text(row[col_map['name']])
            if 'taxable' in col_map and col_map['taxable'] < len(row):
                invoice.taxable_amount = self._parse_amount(row[col_map['taxable']])
            if 'cgst' in col_map and col_map['cgst'] < len(row):
                invoice.cgst_amount = self._parse_amount(row[col_map['cgst']])
            if 'sgst' in col_map and col_map['sgst'] < len(row):
                invoice.sgst_amount = self._parse_amount(row[col_map['sgst']])
            if 'igst' in col_map and col_map['igst'] < len(row):
                invoice.igst_amount = self._parse_amount(row[col_map['igst']])
            if 'tax' in col_map and col_map['tax'] < len(row):
                invoice.total_tax_amount = self._parse_amount(row[col_map['tax']])
            if 'total' in col_map and col_map['total'] < len(row):
                invoice.total_amount = self._parse_amount(row[col_map['total']])

            # Compute missing values
            self._compute_missing_values(invoice)

        except Exception as e:
            logger.warning(f"Failed to parse table row: {e}")
            return None

        return invoice

    def _extract_from_text(self, text: str, page_num: int) -> List[ExtractedInvoice]:
        """Extract invoice data from raw text using regex patterns."""
        invoices = []

        # Split text into potential invoice blocks
        blocks = self._split_into_invoice_blocks(text)

        for block in blocks:
            invoice = ExtractedInvoice(page_number=page_num, raw_text=block)

            # Extract GSTIN
            gstin_match = self.gstin_pattern.search(block)
            if gstin_match:
                invoice.counterparty_gstin = gstin_match.group()

            # Extract invoice number
            for pattern in self.invoice_patterns:
                match = pattern.search(block)
                if match:
                    invoice.invoice_number = match.group(1).strip()
                    break

            # Extract dates
            dates = []
            for pattern in self.date_patterns:
                dates.extend(pattern.findall(block))
            if dates:
                invoice.invoice_date = self._parse_date(dates[0])
                if len(dates) > 1:
                    invoice.due_date = self._parse_date(dates[1])

            # Extract amounts
            amounts = self.amount_pattern.findall(block)
            amounts = [float(a.replace(',', '')) for a in amounts if a]
            if amounts:
                # Heuristic: largest is total, others are taxable/tax
                amounts.sort(reverse=True)
                invoice.total_amount = amounts[0]
                if len(amounts) > 1:
                    invoice.taxable_amount = amounts[1]
                if len(amounts) > 2:
                    invoice.total_tax_amount = amounts[2]

            # Try to find tax breakdown
            cgst_match = re.search(r'CGST\s*[@%]?\s*(\d+\.?\d*)', block, re.IGNORECASE)
            if cgst_match:
                invoice.cgst_amount = float(cgst_match.group(1))

            sgst_match = re.search(r'SGST\s*[@%]?\s*(\d+\.?\d*)', block, re.IGNORECASE)
            if sgst_match:
                invoice.sgst_amount = float(sgst_match.group(1))

            igst_match = re.search(r'IGST\s*[@%]?\s*(\d+\.?\d*)', block, re.IGNORECASE)
            if igst_match:
                invoice.igst_amount = float(igst_match.group(1))

            self._compute_missing_values(invoice)

            if self._is_valid_invoice(invoice):
                invoices.append(invoice)

        return invoices

    def _split_into_invoice_blocks(self, text: str) -> List[str]:
        """Split text into potential invoice blocks."""
        # Split by common invoice separators
        separators = [
            r'\n\s*invoice\s*\n',
            r'\n\s*bill\s*\n',
            r'\n\s*tax\s*invoice\s*\n',
            r'(?=\n\s*(?:Invoice|Bill|Tax Invoice)\s+(?:No|Number|#))',
        ]

        blocks = [text]
        for sep in separators:
            new_blocks = []
            for block in blocks:
                new_blocks.extend(re.split(sep, block, flags=re.IGNORECASE))
            blocks = new_blocks

        # Filter blocks that look like invoices
        valid_blocks = []
        for block in blocks:
            if len(block) > 100 and any(kw in block.lower() for kw in ['gstin', 'invoice', 'bill', 'tax', 'cgst', 'sgst', 'igst']):
                valid_blocks.append(block.strip())

        return valid_blocks if valid_blocks else [text]

    def _compute_missing_values(self, invoice: ExtractedInvoice):
        """Compute missing financial values from available ones."""
        # Compute total tax from CGST+SGST or IGST
        if invoice.cgst_amount is not None and invoice.sgst_amount is not None:
            invoice.total_tax_amount = invoice.cgst_amount + invoice.sgst_amount
        elif invoice.igst_amount is not None:
            invoice.total_tax_amount = invoice.igst_amount

        # Compute total from taxable + tax
        if invoice.taxable_amount is not None and invoice.total_tax_amount is not None:
            invoice.total_amount = invoice.taxable_amount + invoice.total_tax_amount
        elif invoice.total_amount is not None and invoice.total_tax_amount is not None:
            invoice.taxable_amount = invoice.total_amount - invoice.total_tax_amount
        elif invoice.total_amount is not None and invoice.taxable_amount is not None:
            invoice.total_tax_amount = invoice.total_amount - invoice.taxable_amount

    def _is_valid_invoice(self, invoice: ExtractedInvoice) -> bool:
        """Check if extracted data looks like a valid invoice."""
        # Must have at least invoice number or GSTIN, and some amount
        has_identifier = invoice.invoice_number or invoice.counterparty_gstin
        has_amount = invoice.total_amount or invoice.taxable_amount or invoice.total_tax_amount
        return has_identifier and has_amount

    def _clean_gstin(self, text: str) -> Optional[str]:
        """Clean and validate GSTIN."""
        if not text:
            return None
        # Extract GSTIN pattern
        match = self.gstin_pattern.search(text)
        return match.group() if match else None

    def _clean_text(self, text: str) -> Optional[str]:
        """Clean text field."""
        if not text:
            return None
        cleaned = ' '.join(text.split())
        return cleaned if cleaned else None

    def _parse_date(self, text: str) -> Optional[str]:
        """Parse date string to YYYY-MM-DD format."""
        if not text:
            return None

        # Try various formats
        formats = [
            '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%d-%m-%y',
            '%d %b %Y', '%d %B %Y', '%d-%b-%Y', '%d-%B-%Y',
            '%Y-%m-%d',
        ]

        for fmt in formats:
            try:
                from datetime import datetime
                return datetime.strptime(text.strip(), fmt).strftime('%Y-%m-%d')
            except ValueError:
                continue

        return None

    def _parse_amount(self, text: str) -> Optional[float]:
        """Parse amount from text."""
        if not text:
            return None
        # Remove currency symbols and commas
        cleaned = re.sub(r'[₹,Rs\s]', '', text, flags=re.IGNORECASE)
        try:
            return float(cleaned)
        except ValueError:
            return None


def extract_invoices_from_pdf(file_path: str) -> List[ExtractedInvoice]:
    """Main entry point for PDF extraction."""
    extractor = PDFExtractor()

    # Try pdfplumber first (fast, deterministic for text PDFs)
    invoices = extractor.extract_with_pdfplumber(file_path)

    # If pdfplumber finds nothing or very little, try PyMuPDF
    if not invoices:
        logger.info("pdfplumber found no invoices, trying PyMuPDF...")
        invoices = extractor.extract_with_pymupdf(file_path)

    logger.info(f"Extracted {len(invoices)} invoices from {file_path}")
    return invoices