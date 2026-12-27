from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, StrictBool

from backend import MAX_PICKS
from backend.collectors.lcu_client import State

Tier = Literal["all", "casual", "mid", "high", "top"]
Rarity = Literal["Silver", "Gold", "Prismatic"]


class Thresholds(BaseModel):
    ad: float = Field(0.65, ge=0, le=1)
    ap: float = Field(0.65, ge=0, le=1)
    crit: int = Field(50, ge=0, le=100)
    shield: int = Field(50, ge=0, le=100)
    heal: int = Field(50, ge=0, le=100)
    tank: int = Field(50, ge=0, le=100)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    host: Literal["127.0.0.1"] = "127.0.0.1"
    port: int = Field(8765, ge=1024, le=65535)
    default_tier: Tier = "high"
    live_interval: float = Field(2, ge=0.5, le=30)
    live_timeout: float = Field(1, ge=0.1, le=5)
    lcu_interval: float = Field(2, ge=0.5, le=30)
    lcu_lockfile: str = ""
    thresholds: Thresholds = Field(default_factory=Thresholds)
    enable_icon_matcher: bool = False
    show_card_scores: StrictBool = True  # Only while desktop card recognition is active.
    windows_ocr_fallback: StrictBool = True  # Inert until the user enables the vision worker.
    enable_auto_record: StrictBool = False
    enable_death_recap: StrictBool = False
    enable_auto_accept: StrictBool = False
    enable_quick_swap: StrictBool = False
    enable_ai: bool = False


class TierChange(BaseModel):
    tier: Tier


class PlaystyleChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")
    champion_id: int = Field(gt=0, le=99999, strict=True)
    style: str = Field(min_length=1, max_length=32, pattern=r"^[a-z_]+$")
    ticket: str = Field(min_length=12, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class AugmentLock(BaseModel):
    id: int = Field(gt=0, le=1000000)


class MockPhase(BaseModel):
    phase: State
    opening: StrictBool = False


class TieBreak(BaseModel):
    ids: list[int] = Field(min_length=2, max_length=4)


class CoachInput(BaseModel):
    """A blank password retains the key only for the exact same provider URL."""

    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    enabled: StrictBool
    base_url: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=128)
    api_key: SecretStr = Field(default=SecretStr(""), max_length=4096, exclude=True)
    clear_key: StrictBool = False


class ClientOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    auto_accept: StrictBool
    quick_swap: StrictBool


class UpdateOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool


class BenchSwap(BaseModel):
    model_config = ConfigDict(extra="forbid")
    champion_id: int = Field(gt=0, le=99999, strict=True)
    ticket: str = Field(min_length=12, max_length=64, pattern=r"^[A-Za-z0-9_-]+$")


class Calibration(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    width: int = Field(ge=256, le=16384, strict=True)
    height: int = Field(ge=128, le=8640, strict=True)
    points: list[tuple[float, float]] = Field(min_length=4, max_length=MAX_PICKS + 1)


class VisionOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    enabled: StrictBool
    show_card_scores: StrictBool = True
    windows_ocr: StrictBool = True
    auto_record: StrictBool
    death_recap: StrictBool = False
    monitor: int = Field(ge=1, le=16, strict=True)
    cards: Calibration | None = None
    hud: Calibration | None = None
    reset_cards: StrictBool = False
    reset_hud: StrictBool = False
