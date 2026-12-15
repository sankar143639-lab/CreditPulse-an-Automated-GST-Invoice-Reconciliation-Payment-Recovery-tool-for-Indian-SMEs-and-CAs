import pandas as pd
from typing import List, Dict, Optional
from dataclasses import dataclass
import logging
import re
from datetime import datetime

logger = logging.getLogger(__name__)


@dataclass
class GSTR2BEntry:
    """Represents a single entry from GSTR-2B."""
    supplier_gstin: str
    supplier_name: Optional[str] = None
    invoice_number: str = ""
    invoice_date: Optional[str] = None
    invoice_value: Optional[float] = None
    taxable_value: Optional[float] = None
    igst_amount: Optional[float] = None
    cgst_amount: Optional[float] = None
    sgst_amount: Optional[float] = None
    total_tax_amount: Optional[float] = None
    place_of_supply: Optional[str] = None
    invoice_type: Optional[str] = None  # B2B, B2BA, CDN, CDNA, etc.
    raw_data: Dict = None


class CSVExtractor:
    """Extracts data from GSTR-2B Excel/CSV files."""

    # Common column mappings for GSTR-2B formats
    COLUMN_MAPPINGS = {
        'supplier_gstin': [
            'gstin', 'supplier gstin', 'gstin of supplier', 'ctin', 'counter party gstin',
            'gstin/uIN', 'supplier_gstin'
        ],
        'supplier_name': [
            'trade name', 'legal name', 'supplier name', 'name of supplier', 'supplier',
            'party name', 'supplier_name'
        ],
        'invoice_number': [
            'invoice number', 'invoice no', 'inv no', 'document number', 'doc no',
            'invoice_number', 'inv_number'
        ],
        'invoice_date': [
            'invoice date', 'date of invoice', 'inv date', 'document date',
            'invoice_date', 'inv_date'
        ],
        'invoice_value': [
            'invoice value', 'total invoice value', 'value', 'total value',
            'invoice_value', 'total_amount'
        ],
        'taxable_value': [
            'taxable value', 'taxable amount', 'assessable value', 'base value',
            'taxable_value'
        ],
        'igst_amount': [
            'igst', 'igst amount', 'integrated tax', 'integrated tax amount',
            'igst_amount'
        ],
        'cgst_amount': [
            'cgst', 'cgst amount', 'central tax', 'central tax amount',
            'cgst_amount'
        ],
        'sgst_amount': [
            'sgst', 'sgst amount', 'state tax', 'state tax amount',
            'sgst_amount', 'utgst', 'utgst amount'
        ],
        'place_of_supply': [
            'place of supply', 'pos', 'supply place',
            'place_of_supply'
        ],
        'invoice_type': [
            'invoice type', 'type', 'doc type', 'document type',
            'invoice_type'
        ],
    }

    def __init__(self):
        self.gstin_pattern = re.compile(r'\b\d{2}[A-Z]{5}\d{4}[A-Z]{1}[A-Z\d]{1}[Z]{1}[A-Z\d]{1}\b')

    def extract_gstr2b(self, file_path: str) -> List[GSTR2BEntry]:
        """Extract GSTR-2B entries from Excel or CSV file."""
        # Detect file type and read
        if file_path.lower().endswith(('.xlsx', '.xls')):
            df = self._read_excel(file_path)
        elif file_path.lower().endswith('.csv'):
            df = self._read_csv(file_path)
        else:
            raise ValueError(f"Unsupported file format: {file_path}")

        if df.empty:
            logger.warning("GSTR-2B file is empty")
            return []

        # Normalize column names
        df.columns = [self._normalize_col(c) for c in df.columns]

        # Map columns
        col_map = self._map_columns(df.columns)

        # Extract entries
        entries = []
        for _, row in df.iterrows():
            entry = self._parse_row(row, col_map)
            if entry and self._is_valid_entry(entry):
                entries.append(entry)

        logger.info(f"Extracted {len(entries)} GSTR-2B entries from {file_path}")
        return entries

    def _read_excel(self, file_path: str) -> pd.DataFrame:
        """Read Excel file, trying multiple sheets."""
        # Try to find the right sheet
        xl = pd.ExcelFile(file_path)
        for sheet_name in xl.sheet_names:
            df = pd.read_excel(file_path, sheet_name=sheet_name)
            if not df.empty and len(df.columns) > 3:
                logger.info(f"Using sheet: {sheet_name}")
                return df
        # Fallback to first sheet
        return pd.read_excel(file_path, sheet_name=0)

    def _read_csv(self, file_path: str) -> pd.DataFrame:
        """Read CSV file with various encodings."""
        encodings = ['utf-8', 'utf-8-sig', 'latin-1', 'cp1252', 'iso-8859-1']
        for enc in encodings:
            try:
                df = pd.read_csv(file_path, encoding=enc)
                if not df.empty:
                    return df
            except UnicodeDecodeError:
                continue
        # Last resort
        return pd.read_csv(file_path, encoding='utf-8', errors='replace')

    def _normalize_col(self, col: str) -> str:
        """Normalize column name."""
        return re.sub(r'[^a-z0-9]', '', str(col).lower().strip())

    def _map_columns(self, columns: List[str]) -> Dict[str, str]:
        """Map actual columns to standard fields."""
        col_map = {}
        norm_columns = {self._normalize_col(c): c for c in columns}

        for field, possible_names in self.COLUMN_MAPPINGS.items():
            for name in possible_names:
                norm_name = self._normalize_col(name)
                if norm_name in norm_columns:
                    col_map[field] = norm_columns[norm_name]
                    break

        return col_map

    def _parse_row(self, row: pd.Series, col_map: Dict[str, str]) -> Optional[GSTR2BEntry]:
        """Parse a single row into GSTR2BEntry."""
        try:
            # Supplier GSTIN (required)
            supplier_gstin = None
            if 'supplier_gstin' in col_map:
                val = row[col_map['supplier_gstin']]
                supplier_gstin = self._clean_gstin(val)

            if not supplier_gstin:
                return None

            entry = GSTR2BEntry(
                supplier_gstin=supplier_gstin,
                raw_data=row.to_dict()
            )

            # Optional fields
            if 'supplier_name' in col_map:
                entry.supplier_name = self._clean_text(row[col_map['supplier_name']])

            if 'invoice_number' in col_map:
                entry.invoice_number = self._clean_text(row[col_map['invoice_number']])

            if 'invoice_date' in col_map:
                entry.invoice_date = self._parse_date(row[col_map['invoice_date']])

            if 'invoice_value' in col_map:
                entry.invoice_value = self._parse_amount(row[col_map['invoice_value']])

            if 'taxable_value' in col_map:
                entry.taxable_value = self._parse_amount(row[col_map['taxable_value']])

            if 'igst_amount' in col_map:
                entry.igst_amount = self._parse_amount(row[col_map['igst_amount']])

            if 'cgst_amount' in col_map:
                entry.cgst_amount = self._parse_amount(row[col_map['cgst_amount']])

            if 'sgst_amount' in col_map:
                entry.sgst_amount = self._parse_amount(row[col_map['sgst_amount']])

            if 'place_of_supply' in col_map:
                entry.place_of_supply = self._clean_text(row[col_map['place_of_supply']])

            if 'invoice_type' in col_map:
                entry.invoice_type = self._clean_text(row[col_map['invoice_type']])

            # Compute total tax
            tax_parts = [entry.igst_amount, entry.cgst_amount, entry.sgst_amount]
            entry.total_tax_amount = sum(p for p in tax_parts if p is not None)

            # If taxable missing but invoice value and tax present, compute
            if entry.taxable_value is None and entry.invoice_value is not None and entry.total_tax_amount is not None:
                entry.taxable_value = entry.invoice_value - entry.total_tax_amount

            return entry

        except Exception as e:
            logger.warning(f"Failed to parse row: {e}")
            return None

    def _is_valid_entry(self, entry: GSTR2BEntry) -> bool:
        """Validate GSTR-2B entry."""
        return bool(entry.supplier_gstin and entry.invoice_number)

    def _clean_gstin(self, val) -> Optional[str]:
        """Extract and validate GSTIN."""
        if pd.isna(val):
            return None
        text = str(val).strip()
        match = self.gstin_pattern.search(text)
        return match.group() if match else None

    def _clean_text(self, val) -> Optional[str]:
        """Clean text field."""
        if pd.isna(val):
            return None
        text = str(val).strip()
        return text if text else None

    def _parse_date(self, val) -> Optional[str]:
        """Parse date to YYYY-MM-DD."""
        if pd.isna(val):
            return None

        # If already datetime
        if isinstance(val, (pd.Timestamp, datetime)):
            return val.strftime('%Y-%m-%d')

        text = str(val).strip()
        formats = [
            '%d/%m/%Y', '%d-%m-%Y', '%d/%m/%y', '%d-%m-%y',
            '%d %b %Y', '%d %B %Y', '%d-%b-%Y', '%d-%B-%Y',
            '%Y-%m-%d', '%Y/%m/%d',
        ]

        for fmt in formats:
            try:
                return datetime.strptime(text, fmt).strftime('%Y-%m-%d')
            except ValueError:
                continue

        return None

    def _parse_amount(self, val) -> Optional[float]:
        """Parse numeric amount."""
        if pd.isna(val):
            return None

        if isinstance(val, (int, float)):
            return float(val)

        text = str(val).strip()
        # Remove currency symbols, commas
        text = re.sub(r'[₹,Rs\s]', '', text, flags=re.IGNORECASE)
        # Handle negative in parentheses
        if text.startswith('(') and text.endswith(')'):
            text = '-' + text[1:-1]

        try:
            return float(text)
        except ValueError:
            return None


def extract_gstr2b_from_file(file_path: str) -> List[GSTR2BEntry]:
    """Main entry point for GSTR-2B extraction."""
    extractor = CSVExtractor()
    return extractor.extract_gstr2b(file_path)