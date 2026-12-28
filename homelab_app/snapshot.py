from datetime import datetime, timedelta, timezone
from pathlib import Path

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field


def parse_timestamp(value):
    if isinstance(value, str):
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                return stamp
        except ValueError:
            pass
    return None


def reading_status(stamp, now, maximum_age):
    if stamp is None:
        return 'missing'
    age = now - stamp
    if age < -timedelta(minutes=1):
        return 'invalid'
    return 'stale' if age > maximum_age else 'current'


class ResourceMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    disk_used_percent: float = Field(ge=0, le=100)
    disk_free_gib: float = Field(ge=0)
    inodes_used_percent: float = Field(ge=0, le=100)
    memory_available_percent: float = Field(ge=0, le=100)
    cpu_pressure_percent: float = Field(ge=0, le=100)
    memory_pressure_percent: float = Field(ge=0, le=100)
    io_pressure_percent: float = Field(ge=0, le=100)


class Snapshot(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    collected_at: AwareDatetime
    metrics: ResourceMetrics
    alerts: dict[str, str]

    @classmethod
    def read(cls, path: Path):
        return cls.model_validate_json(path.read_bytes())

    def is_current(self):
        age = datetime.now(timezone.utc) - self.collected_at
        return -timedelta(minutes=1) <= age <= timedelta(minutes=15)
