from typing import Any

from pydantic import BaseModel, ConfigDict


class RecoveryRequest(BaseModel):
    """Input for simulated Phase 5 recovery."""

    model_config = ConfigDict(extra="forbid")

    input_data: dict[str, Any] | None = None
    workflow_state: dict[str, Any] | None = None