"""Encrypted quota-limited recording vault."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
import tempfile
import uuid

from .security import VaultError, decrypt_bytes, decrypt_file, encrypt_bytes, encrypt_file


MANIFEST_NAME = "manifest.skm"
SEGMENTS_DIR = "segments"
STAGING_DIR = "staging"


@dataclass
class VaultRecord:
    """Metadata for one encrypted video, audio, or image artifact."""

    id: str
    kind: str
    encrypted_name: str
    original_name: str
    created_at: str
    trigger: str
    duration_seconds: float
    plain_size: int
    encrypted_size: int
    sha256: str
    notes: str = ""


class EncryptedVault:
    """Manage encrypted recordings and keep total storage below a fixed quota."""

    def __init__(self, root: Path, quota_bytes: int):
        self.root = root
        self.quota_bytes = quota_bytes
        self.segments_dir = root / SEGMENTS_DIR
        self.staging_dir = root / STAGING_DIR
        self.manifest_path = root / MANIFEST_NAME
        self._password: str | None = None
        self.records: list[VaultRecord] = []

    @property
    def unlocked(self) -> bool:
        return self._password is not None

    def unlock(self, password: str) -> None:
        """Open an existing vault or initialize a new one with ``password``."""
        if not password:
            raise VaultError("A vault password is required.")
        self.root.mkdir(parents=True, exist_ok=True)
        self.segments_dir.mkdir(parents=True, exist_ok=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        self._password = password

        if self.manifest_path.exists():
            payload = self.manifest_path.read_bytes()
            decoded = json.loads(decrypt_bytes(payload, password).decode("utf-8"))
            self.records = [VaultRecord(**item) for item in decoded.get("records", [])]
        else:
            self.records = []
            self.save_manifest()

    def lock(self) -> None:
        """Forget the password and record list held in process memory."""
        self._password = None
        self.records = []

    def require_password(self) -> str:
        if self._password is None:
            raise VaultError("Vault is locked.")
        return self._password

    def save_manifest(self) -> None:
        """Atomically rewrite the encrypted manifest."""
        password = self.require_password()
        payload = {
            "version": 1,
            "records": [asdict(record) for record in self.records],
        }
        encoded = encrypt_bytes(json.dumps(payload, separators=(",", ":")).encode("utf-8"), password)
        with tempfile.NamedTemporaryFile("wb", delete=False, dir=str(self.root), prefix="manifest-", suffix=".tmp") as handle:
            handle.write(encoded)
            temp_name = handle.name
        Path(temp_name).replace(self.manifest_path)

    def make_staging_path(self, suffix: str) -> Path:
        """Return a path inside the vault staging area for active recordings."""
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        return self.staging_dir / f"{uuid.uuid4().hex}{suffix}"

    def add_artifact(
        self,
        source: Path,
        *,
        kind: str,
        trigger: str,
        duration_seconds: float,
        notes: str = "",
    ) -> VaultRecord:
        """Encrypt a completed media artifact, update the manifest, and enforce quota."""
        password = self.require_password()
        record_id = uuid.uuid4().hex
        encrypted_name = f"{record_id}.skv"
        destination = self.segments_dir / encrypted_name
        summary = encrypt_file(source, destination, password, kind=kind)

        record = VaultRecord(
            id=record_id,
            kind=kind,
            encrypted_name=encrypted_name,
            original_name=source.name,
            created_at=datetime.now(timezone.utc).isoformat(),
            trigger=trigger,
            duration_seconds=duration_seconds,
            plain_size=summary.plain_size,
            encrypted_size=summary.encrypted_size,
            sha256=summary.sha256,
            notes=notes,
        )
        self.records.append(record)
        self.records.sort(key=lambda item: item.created_at)
        self.enforce_quota()
        self.save_manifest()
        return record

    def record_path(self, record: VaultRecord) -> Path:
        return self.segments_dir / record.encrypted_name

    def total_bytes(self) -> int:
        """Return the bytes consumed by encrypted artifacts and manifest files."""
        total = 0
        for path in self.segments_dir.glob("*.skv"):
            try:
                total += path.stat().st_size
            except OSError:
                continue
        if self.manifest_path.exists():
            total += self.manifest_path.stat().st_size
        return total

    def enforce_quota(self) -> list[VaultRecord]:
        """Delete oldest artifacts until the vault is at or below the quota."""
        removed: list[VaultRecord] = []
        self.records.sort(key=lambda item: item.created_at)
        while self.records and self.total_bytes() > self.quota_bytes:
            oldest = self.records.pop(0)
            self.record_path(oldest).unlink(missing_ok=True)
            removed.append(oldest)
        return removed

    def export_record(self, record_id: str, destination: Path) -> Path:
        """Decrypt a selected record to a destination outside the vault."""
        password = self.require_password()
        record = self.get_record(record_id)
        decrypt_file(self.record_path(record), destination, password)
        return destination

    def get_record(self, record_id: str) -> VaultRecord:
        for record in self.records:
            if record.id == record_id:
                return record
        raise VaultError(f"Recording {record_id} does not exist.")

    def delete_record(self, record_id: str) -> None:
        record = self.get_record(record_id)
        self.record_path(record).unlink(missing_ok=True)
        self.records = [item for item in self.records if item.id != record_id]
        self.save_manifest()

    def clean_staging(self) -> None:
        """Remove stale staging files left behind by an interrupted session."""
        if self.staging_dir.exists():
            shutil.rmtree(self.staging_dir, ignore_errors=True)
        self.staging_dir.mkdir(parents=True, exist_ok=True)
