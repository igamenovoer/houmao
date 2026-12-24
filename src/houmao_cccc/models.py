"""Typed data boundaries used by the independent CCCC protocol client."""

from __future__ import annotations

import re

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter

JSON_OBJECT = TypeAdapter(dict[str, JsonValue])
INSTANCE_PATTERN = r"[a-z][a-z0-9-]{0,62}"
MESSAGE_HANDLE = re.compile(rf"msg_(?P<instance>{INSTANCE_PATTERN})\.[A-Za-z0-9_-]{{1,128}}")
QUEUE_OPERATION_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._~-]{0,127}$"
QUEUE_TOKEN_MAX_LENGTH = 16384
QUEUE_MAX_WAIT_SECONDS = 20


class ProviderBinding(BaseModel):
    """Describe the provider-authenticated Actor registration."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)

    protocol_version: int
    group_id: str
    actor_id: str
    actor_generation: str


class ReceiverLease(BaseModel):
    """Describe an ephemeral intake lease, without persisted resume authority."""

    model_config = ConfigDict(extra="ignore", strict=True, frozen=True)

    lease_id: str = Field(min_length=1, max_length=512)
    lease_generation: int = Field(gt=0)
    expires_in_seconds: float | int = Field(gt=0)
