import re
from typing import Tuple, Optional
from dataclasses import dataclass
import logging

logger = logging.getLogger(__name__)


@dataclass
class GSTINValidationResult:
    """Result of GSTIN validation."""
    is_valid: bool
    gstin: str
    state_code: Optional[str] = None
    state_name: Optional[str] = None
    pan: Optional[str] = None
    entity_code: Optional[str] = None
    checksum: Optional[str] = None
    error: Optional[str] = None


# GST State codes
GST_STATES = {
    '01': 'Jammu & Kashmir',
    '02': 'Himachal Pradesh',
    '03': 'Punjab',
    '04': 'Chandigarh',
    '05': 'Uttarakhand',
    '06': 'Haryana',
    '07': 'Delhi',
    '08': 'Rajasthan',
    '09': 'Uttar Pradesh',
    '10': 'Bihar',
    '11': 'Sikkim',
    '12': 'Arunachal Pradesh',
    '13': 'Nagaland',
    '14': 'Manipur',
    '15': 'Mizoram',
    '16': 'Tripura',
    '17': 'Meghalaya',
    '18': 'Assam',
    '19': 'West Bengal',
    '20': 'Jharkhand',
    '21': 'Odisha',
    '22': 'Chhattisgarh',
    '23': 'Madhya Pradesh',
    '24': 'Gujarat',
    '25': 'Daman & Diu',
    '26': 'Dadra & Nagar Haveli',
    '27': 'Maharashtra',
    '28': 'Andhra Pradesh (old)',
    '29': 'Karnataka',
    '30': 'Goa',
    '31': 'Lakshadweep',
    '32': 'Kerala',
    '33': 'Tamil Nadu',
    '34': 'Puducherry',
    '35': 'Andaman & Nicobar Islands',
    '36': 'Telangana',
    '37': 'Andhra Pradesh (new)',
    '38': 'Ladakh',
    '97': 'Other Territory',
    '98': 'Center Jurisdiction',
}


# GSTIN checksum calculation weights
GSTIN_WEIGHTS = [1, 3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 3, 1, 3]
GSTIN_CHARS = '0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ'


def validate_gstin(gstin: str) -> GSTINValidationResult:
    """
    Validate a GSTIN (Goods and Services Tax Identification Number).

    Format: 22AAAAA0000A1Z5
    - 2 digits: State code
    - 10 chars: PAN
    - 1 char: Entity code
    - 1 char: 'Z' (default)
    - 1 char: Checksum
    """
    if not gstin:
        return GSTINValidationResult(
            is_valid=False,
            gstin=gstin or "",
            error="GSTIN is empty"
        )

    gstin = gstin.strip().upper()

    # Check length
    if len(gstin) != 15:
        return GSTINValidationResult(
            is_valid=False,
            gstin=gstin,
            error=f"GSTIN must be 15 characters, got {len(gstin)}"
        )

    # Check format with regex
    pattern = r'^\d{2}[A-Z]{5}\d{4}[A-Z]{1}[A-Z\d]{1}Z[A-Z\d]{1}$'
    if not re.match(pattern, gstin):
        return GSTINValidationResult(
            is_valid=False,
            gstin=gstin,
            error="GSTIN format invalid (expected: 22AAAAA0000A1Z5)"
        )

    # Extract components
    state_code = gstin[:2]
    pan = gstin[2:12]
    entity_code = gstin[12]
    checksum_char = gstin[14]

    # Validate state code
    state_name = GST_STATES.get(state_code)
    if not state_name:
        return GSTINValidationResult(
            is_valid=False,
            gstin=gstin,
            state_code=state_code,
            pan=pan,
            entity_code=entity_code,
            error=f"Invalid state code: {state_code}"
        )

    # Validate checksum
    computed_checksum = _compute_gstin_checksum(gstin[:14])
    if computed_checksum != checksum_char:
        return GSTINValidationResult(
            is_valid=False,
            gstin=gstin,
            state_code=state_code,
            state_name=state_name,
            pan=pan,
            entity_code=entity_code,
            checksum=checksum_char,
            error=f"Invalid checksum: expected {computed_checksum}, got {checksum_char}"
        )

    return GSTINValidationResult(
        is_valid=True,
        gstin=gstin,
        state_code=state_code,
        state_name=state_name,
        pan=pan,
        entity_code=entity_code,
        checksum=checksum_char,
    )


def _compute_gstin_checksum(gstin_14: str) -> str:
    """Compute the GSTIN checksum character."""
    total = 0
    for i, char in enumerate(gstin_14):
        if char.isdigit():
            value = int(char)
        else:
            value = ord(char) - ord('A') + 10
        total += value * GSTIN_WEIGHTS[i]

    remainder = total % 36
    if remainder < 10:
        return str(remainder)
    else:
        return chr(ord('A') + remainder - 10)


def validate_gstin_batch(gstins: list) -> dict:
    """Validate multiple GSTINs at once."""
    results = {}
    for gstin in gstins:
        results[gstin] = validate_gstin(gstin)
    return results


def get_state_from_gstin(gstin: str) -> Optional[str]:
    """Get state name from GSTIN."""
    result = validate_gstin(gstin)
    return result.state_name if result.is_valid else None


def is_interstate(gstin1: str, gstin2: str) -> bool:
    """Check if two GSTINs are from different states (interstate supply)."""
    state1 = get_state_from_gstin(gstin1)
    state2 = get_state_from_gstin(gstin2)
    return state1 and state2 and state1 != state2