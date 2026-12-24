"""Per-instance CCCC notice delivery settings."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class DeliverySettings(BaseModel):
    """Select the intake transport and its finite timing policy."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)

    transport: Literal["pull", "push"] = "pull"
    pull_interval: float = Field(default=1.0, gt=0)
    push_policy: Literal["asap", "batch"] | None = None
    quiet_interval: float | None = Field(default=None, gt=0)
    max_wait: float | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def _validate_policy(self) -> DeliverySettings:
        """Require a push policy and use timers only for timed push."""

        if (self.transport == "pull") != (self.push_policy is None):
            raise ValueError("Only push transport requires a push policy")
        if self.push_policy == "batch":
            if self.quiet_interval is None or self.max_wait is None:
                raise ValueError("Timed push requires quiet_interval and max_wait")
            if self.quiet_interval > self.max_wait:
                raise ValueError("quiet_interval must be at most max_wait")
        elif self.quiet_interval is not None or self.max_wait is not None:
            raise ValueError("Batch timers require the batch push policy")
        return self
