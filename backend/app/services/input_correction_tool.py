
"""Safely correct predefined input errors before simulated recovery."""

from dataclasses import dataclass
from typing import Any

from pydantic import ValidationError

from app.services.workflow_simulator import SimulatedInventoryPayload


@dataclass
class CorrectionResult:
    success: bool
    corrected_data: dict[str, Any] | None
    corrections: list[str]
    errors: list[str]


class InputCorrectionTool:
    """Correct only explicitly supported input formatting errors."""

    ALLOWED_FIELDS = {"sku", "quantity"}

    def execute(self, data: dict[str, Any]) -> CorrectionResult:
        if not isinstance(data, dict):
            return CorrectionResult(
                False, None, [], ["Input must be a dictionary."]
            )

        unknown_fields = set(data.keys()) - self.ALLOWED_FIELDS

        if unknown_fields:
            return CorrectionResult(
                False,
                None,
                [],
                [f"Unknown fields cannot be corrected: {sorted(unknown_fields)}"],
            )

        corrected = data.copy()
        corrections = []

        sku = corrected.get("sku")

        if isinstance(sku, str):
            cleaned_sku = sku.strip().upper()

            if cleaned_sku != sku:
                corrected["sku"] = cleaned_sku
                corrections.append("Removed SKU whitespace and normalized case.")

        quantity = corrected.get("quantity")

        if isinstance(quantity, str) and quantity.isdigit():
            corrected["quantity"] = int(quantity)
            corrections.append("Converted numeric quantity string to integer.")

        try:
            validated = SimulatedInventoryPayload.model_validate(corrected)

        except ValidationError as error:
            return CorrectionResult(
                False,
                None,
                corrections,
                [str(item["msg"]) for item in error.errors()],
            )

        return CorrectionResult(
            True,
            validated.model_dump(),
            corrections,
            [],
        )
