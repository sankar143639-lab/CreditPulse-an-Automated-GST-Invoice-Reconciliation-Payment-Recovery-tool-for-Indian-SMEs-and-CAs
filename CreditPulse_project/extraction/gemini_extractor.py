import os
import json
import logging
from typing import List, Optional, Dict
from dataclasses import dataclass
import google.generativeai as genai
from config import settings

logger = logging.getLogger(__name__)


@dataclass
class GeminiExtractedInvoice:
    """Invoice data extracted via Gemini."""
    counterparty_name: Optional[str] = None
    counterparty_gstin: Optional[str] = None
    invoice_number: Optional[str] = None
    invoice_date: Optional[str] = None
    due_date: Optional[str] = None
    taxable_amount: Optional[float] = None
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    igst_amount: Optional[float] = None
    total_tax_amount: Optional[float] = None
    total_amount: Optional[float] = None
    confidence: float = 0.0


class GeminiExtractor:
    """Fallback extractor using Google Gemini for scanned/low-text PDFs."""

    def __init__(self):
        self.enabled = bool(settings.GEMINI_API_KEY)
        if self.enabled:
            genai.configure(api_key=settings.GEMINI_API_KEY)
            self.model = genai.GenerativeModel('gemini-1.5-flash')
        else:
            self.model = None
            logger.warning("Gemini API key not set. Scanned PDF extraction disabled.")

    def extract_from_pdf(self, file_path: str) -> List[GeminiExtractedInvoice]:
        """Extract invoices from PDF using Gemini Vision."""
        if not self.enabled:
            logger.warning("Gemini extraction not available (no API key)")
            return []

        try:
            # Upload file to Gemini
            uploaded_file = genai.upload_file(file_path)

            prompt = """
            Extract all GST invoice data from this document. Return a JSON array of invoices with these fields:
            - counterparty_name: Supplier/buyer name
            - counterparty_gstin: 15-character GSTIN (format: 22AAAAA0000A1Z5)
            - invoice_number: Invoice/document number
            - invoice_date: Date in YYYY-MM-DD format
            - due_date: Due date in YYYY-MM-DD format (if different from invoice date)
            - taxable_amount: Taxable value (before tax)
            - cgst_amount: CGST amount
            - sgst_amount: SGST amount
            - igst_amount: IGST amount
            - total_tax_amount: Total tax (CGST+SGST or IGST)
            - total_amount: Invoice total (taxable + tax)
            - confidence: Your confidence 0-1 for this extraction

            Only include valid GST invoices. If a field is not found, use null.
            Return ONLY the JSON array, no other text.
            """

            response = self.model.generate_content([prompt, uploaded_file])

            # Parse JSON response
            text = response.text.strip()
            # Clean markdown code blocks if present
            if text.startswith('```'):
                text = text.split('```')[1]
                if text.startswith('json'):
                    text = text[4:]
                text = text.rsplit('```', 1)[0]

            invoices_data = json.loads(text)

            invoices = []
            for inv_data in invoices_data:
                invoice = GeminiExtractedInvoice(
                    counterparty_name=inv_data.get('counterparty_name'),
                    counterparty_gstin=inv_data.get('counterparty_gstin'),
                    invoice_number=inv_data.get('invoice_number'),
                    invoice_date=inv_data.get('invoice_date'),
                    due_date=inv_data.get('due_date'),
                    taxable_amount=inv_data.get('taxable_amount'),
                    cgst_amount=inv_data.get('cgst_amount'),
                    sgst_amount=inv_data.get('sgst_amount'),
                    igst_amount=inv_data.get('igst_amount'),
                    total_tax_amount=inv_data.get('total_tax_amount'),
                    total_amount=inv_data.get('total_amount'),
                    confidence=inv_data.get('confidence', 0.0),
                )
                invoices.append(invoice)

            logger.info(f"Gemini extracted {len(invoices)} invoices from {file_path}")
            return invoices

        except Exception as e:
            logger.error(f"Gemini extraction failed: {e}")
            return []


def extract_with_gemini(file_path: str) -> List[GeminiExtractedInvoice]:
    """Main entry point for Gemini extraction."""
    extractor = GeminiExtractor()
    return extractor.extract_from_pdf(file_path)