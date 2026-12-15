"""Application configuration loaded cleanly from environment variables."""

from dataclasses import dataclass
import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = BASE_DIR / "data" / "queueless.db"
DEFAULT_SEED_PATH = BASE_DIR / "data" / "seed_data.json"


def _parse_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Immutable runtime settings for QueueLess."""

    app_name: str
    db_path: Path
    seed_path: Path
    auto_seed: bool
    seed_sample_tokens: bool
    moving_avg_window: int
    board_refresh_seconds: int


def get_settings() -> Settings:
    """Read current settings from environment variables."""
    raw_db = os.getenv("QUEUELESS_DB_PATH")
    db_path = Path(raw_db) if raw_db else DEFAULT_DB_PATH

    raw_seed = os.getenv("QUEUELESS_SEED_PATH")
    seed_path = Path(raw_seed) if raw_seed else DEFAULT_SEED_PATH

    raw_window = os.getenv("QUEUELESS_MOVING_AVG_WINDOW", "10")
    try:
        window = max(1, int(raw_window))
    except ValueError:
        window = 10

    raw_refresh = os.getenv("QUEUELESS_BOARD_REFRESH_SECONDS", "5")
    try:
        refresh_seconds = max(2, int(raw_refresh))
    except ValueError:
        refresh_seconds = 5

    return Settings(
        app_name=os.getenv("QUEUELESS_APP_NAME", "QueueLess - Smart Waiting System"),
        db_path=db_path,
        seed_path=seed_path,
        auto_seed=_parse_bool(os.getenv("QUEUELESS_AUTO_SEED"), True),
        seed_sample_tokens=_parse_bool(os.getenv("QUEUELESS_SEED_SAMPLE_TOKENS"), True),
        moving_avg_window=window,
        board_refresh_seconds=refresh_seconds,
    )
