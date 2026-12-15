from dataclasses import dataclass
from typing import Optional, List
import logging

logger = logging.getLogger(__name__)


@dataclass
class TaxValidationResult:
    """Result of tax split validation."""
    is_valid: bool
    cgst: Optional[float] = None
    sgst: Optional[float] = None
    igst: Optional[float] = None
    total_tax: Optional[float] = None
    errors: List[str] = None
    warnings: List[str] = None


def validate_tax_split(
    taxable_amount: float,
    cgst: Optional[float] = None,
    sgst: Optional[float] = None,
    igst: Optional[float] = None,
    total_amount: Optional[float] = None,
    is_interstate: bool = False,
    tolerance: float = 0.01
) -> TaxValidationResult:
    """
    Validate that the tax split is mathematically correct.

    Rules:
    - Interstate: only IGST should be present (no CGST/SGST)
    - Intra-state: CGST + SGST should be present (no IGST)
    - CGST and SGST should be equal for intra-state
    - Total tax = CGST + SGST (intra) or IGST (interstate)
    - Total amount = taxable + total tax
    """
    errors = []
    warnings = []

    # Determine tax type
    has_igst = igst is not None and igst > 0
    has_cgst = cgst is not None and cgst > 0
    has_sgst = sgst is not None and sgst > 0

    # Rule 1: Interstate vs Intra-state consistency
    if is_interstate:
        if has_cgst or has_sgst:
            errors.append("Interstate supply should not have CGST/SGST, only IGST")
        if not has_igst:
            errors.append("Interstate supply must have IGST")
    else:
        if has_igst:
            errors.append("Intra-state supply should not have IGST, only CGST+SGST")
        if not (has_cgst and has_sgst):
            errors.append("Intra-state supply must have both CGST and SGST")

    # Rule 2: CGST and SGST should be equal (intra-state)
    if has_cgst and has_sgst and not is_interstate:
        diff = abs(cgst - sgst)
        if diff > tolerance:
            errors.append(f"CGST ({cgst}) and SGST ({sgst}) should be equal for intra-state supply")

    # Rule 3: Total tax calculation
    computed_total_tax = 0.0
    if has_igst:
        computed_total_tax = igst
    elif has_cgst and has_sgst:
        computed_total_tax = cgst + sgst

    # Rule 4: Total amount check
    if total_amount is not None:
        expected_total = taxable_amount + computed_total_tax
        diff = abs(total_amount - expected_total)
        if diff > tolerance:
            errors.append(
                f"Total amount ({total_amount}) does not match "
                f"taxable ({taxable_amount}) + tax ({computed_total_tax:.2f}), "
                f"expected {expected_total:.2f}"
            )

    # Warnings for partial data
    if not (has_igst or (has_cgst and has_sgst)):
        warnings.append("No tax breakdown found (neither IGST nor CGST+SGST)")

    if taxable_amount <= 0:
        warnings.append("Taxable amount is zero or negative")

    result = TaxValidationResult(
        is_valid=len(errors) == 0,
        cgst=cgst or 0.0,
        sgst=sgst or 0.0,
        igst=igst or 0.0,
        total_tax=computed_total_tax if computed_total_tax > 0 else (igst or cgst or sgst or 0.0),
        errors=errors,
        warnings=warnings,
    )

    if result.is_valid:
        logger.debug("Tax validation passed")
    else:
        logger.warning(f"Tax validation failed: {'; '.join(errors)}")

    return result


def validate_invoice_amounts(
    taxable_amount: float,
    tax_amount: float,
    total_amount: float,
    tolerance: float = 0.01
) -> TaxValidationResult:
    """
    Simple validation: total = taxable + tax
    """
    computed_total = taxable_amount + tax_amount
    errors = []
    warnings = []

    if abs(total_amount - computed_total) > tolerance:
        errors.append(
            f"Total amount ({total_amount}) != taxable ({taxable_amount}) + tax ({tax_amount}) "
            f"= {computed_total:.2f}"
        )

    if taxable_amount < 0:
        errors.append("Taxable amount cannot be negative")

    if tax_amount < 0:
        errors.append("Tax amount cannot be negative")

    if total_amount < 0:
        errors.append("Total amount cannot be negative")

    return TaxValidationResult(
        is_valid=len(errors) == 0,
        total_tax=tax_amount,
        errors=errors,
        warnings=warnings,
    )