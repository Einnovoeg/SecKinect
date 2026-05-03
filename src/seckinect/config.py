"""Persistent application configuration.

The config file intentionally stores only non-secret preferences. Cloud and
SMTP secrets should be supplied through environment variables or provider token
files outside the repository, because project files are easy to accidentally
publish.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any

from platformdirs import user_config_dir, user_data_dir


APP_NAME = "SecKinect"


@dataclass
class CloudSettings:
    """Cloud upload settings that do not contain raw secrets."""

    provider: str = "disabled"
    local_sync_dir: str = ""
    dropbox_token_env: str = "SECKINECT_DROPBOX_TOKEN"
    google_client_secret: str = ""
    google_token_file: str = ""
    google_drive_folder_id: str = ""


@dataclass
class EmailSettings:
    """SMTP notification settings.

    The password is looked up from ``password_env`` at send time instead of
    being written into the config file.
    """

    enabled: bool = False
    smtp_host: str = ""
    smtp_port: int = 587
    username: str = ""
    sender: str = ""
    recipient: str = ""
    password_env: str = "SECKINECT_SMTP_PASSWORD"
    use_tls: bool = True


@dataclass
class AppConfig:
    """User-editable settings for capture, detection, storage, and uploads."""

    camera_index: int = 0
    microphone_index: int | None = None
    storage_dir: str = str(Path(user_data_dir(APP_NAME)) / "Vault")
    quota_gb: float = 64.0
    width: int = 1280
    height: int = 720
    fps: int = 30
    segment_seconds: int = 60
    post_trigger_seconds: int = 15
    mode: str = "motion_or_sound"
    timelapse_interval_seconds: float = 2.0
    motion_threshold: int = 28
    motion_min_area: int = 1200
    sound_threshold: float = 0.08
    person_detection_enabled: bool = False
    custom_onnx_model: str = ""
    cloud: CloudSettings = field(default_factory=CloudSettings)
    email: EmailSettings = field(default_factory=EmailSettings)


def config_path() -> Path:
    """Return the platform-specific config path and ensure its parent exists."""
    path = Path(user_config_dir(APP_NAME)) / "config.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def _merge_dataclass(cls: type, data: dict[str, Any]):
    """Create a dataclass while ignoring unknown keys from older/newer configs."""
    allowed = {field.name for field in cls.__dataclass_fields__.values()}  # type: ignore[attr-defined]
    filtered = {key: value for key, value in data.items() if key in allowed}
    return cls(**filtered)


def load_config() -> AppConfig:
    """Load config from disk, falling back to defaults when absent or invalid."""
    path = config_path()
    if not path.exists():
        return AppConfig()

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return AppConfig()

    cloud = _merge_dataclass(CloudSettings, raw.get("cloud", {}))
    email = _merge_dataclass(EmailSettings, raw.get("email", {}))
    raw["cloud"] = cloud
    raw["email"] = email
    return _merge_dataclass(AppConfig, raw)


def save_config(config: AppConfig) -> Path:
    """Write the non-secret configuration to the user's config directory."""
    path = config_path()
    path.write_text(json.dumps(asdict(config), indent=2, sort_keys=True), encoding="utf-8")
    return path
