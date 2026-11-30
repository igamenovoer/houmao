"""Bounded count observations and coalescing for one CCCC chat binding."""

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict, Field

from houmao_cccc.delivery import DeliverySettings


class ChatNoticeStatus(BaseModel):
    """Represent the persisted recipient snapshot shared by push and poll."""

    model_config = ConfigDict(strict=True, extra="ignore", frozen=True)

    unread_count: int = Field(ge=0, le=9_223_372_036_854_775_807)
    watermark: int = Field(ge=0)
    revision: int = Field(ge=0)
    covered_watermark: int = Field(ge=0)
    retry_pending: bool

    @property
    def eligible(self) -> bool:
        """Return whether the provider permits considering this watermark."""

        return self.unread_count > 0 and (
            self.watermark > self.covered_watermark or self.retry_pending
        )


@dataclass
class NoticeWindow:
    """Coalesce activity while a lease waits for its next dispatch."""

    settings: DeliverySettings
    observation: ChatNoticeStatus | None = None
    deadline: float | None = None
    first_arrival: float | None = None

    def observe(self, observation: ChatNoticeStatus, now: float) -> bool:
        """Keep newer facts and move the quiet deadline only for new arrivals."""

        old = self.observation
        if old is not None and observation.revision < old.revision:
            return False
        if observation == old and (self.deadline is not None or not observation.eligible):
            return False
        self.observation = observation
        if not observation.eligible:
            self.deadline = self.first_arrival = None
        elif self.deadline is None or old is None or observation.watermark > old.watermark:
            if self.deadline is None:
                self.first_arrival = now
            elif self.deadline <= now:
                return True
            if self.settings.push_policy == "batch":
                assert self.first_arrival is not None
                assert self.settings.quiet_interval is not None
                assert self.settings.max_wait is not None
                self.deadline = min(
                    now + self.settings.quiet_interval,
                    self.first_arrival + self.settings.max_wait,
                )
            else:
                self.deadline = now
        return True

    def dispatched(self, watermark: int) -> None:
        """Close the window claimed by this attempt while preserving newer arrivals."""

        if self.observation is not None and self.observation.watermark <= watermark:
            self.deadline = self.first_arrival = None

    def reconfigure(self, settings: DeliverySettings, now: float) -> None:
        """Close work already under consideration under its previous policy."""

        if self.deadline is not None:
            self.deadline = min(self.deadline, now)
        self.settings = settings
