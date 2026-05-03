"""Cloud upload adapters.

The uploader receives encrypted vault files. This keeps the cloud provider from
seeing clear footage and avoids storing provider secrets in the repository.
"""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil


class UploadError(RuntimeError):
    """Raised when a cloud upload cannot be completed."""


@dataclass
class UploadTarget:
    provider: str
    remote_name: str


class BaseUploader:
    """Common uploader interface used by the capture worker."""

    name = "disabled"

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        raise NotImplementedError


class DisabledUploader(BaseUploader):
    name = "disabled"

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        return UploadTarget(self.name, remote_name)


class LocalFolderUploader(BaseUploader):
    name = "local-folder"

    def __init__(self, folder: Path):
        self.folder = folder

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        self.folder.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, self.folder / remote_name)
        return UploadTarget(self.name, str(self.folder / remote_name))


class DropboxUploader(BaseUploader):
    name = "dropbox"

    def __init__(self, token_env: str):
        token = os.environ.get(token_env)
        if not token:
            raise UploadError(f"Dropbox token environment variable {token_env} is not set.")
        try:
            import dropbox
        except ImportError as exc:
            raise UploadError("Install the dropbox package to use Dropbox uploads.") from exc
        self._dropbox = dropbox.Dropbox(token)

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        import dropbox

        remote_path = f"/SecKinect/{remote_name}"
        size = path.stat().st_size
        chunk_size = 8 * 1024 * 1024
        with path.open("rb") as handle:
            if size <= chunk_size:
                self._dropbox.files_upload(handle.read(), remote_path, mode=dropbox.files.WriteMode.overwrite)
            else:
                session = self._dropbox.files_upload_session_start(handle.read(chunk_size))
                cursor = dropbox.files.UploadSessionCursor(session.session_id, handle.tell())
                commit = dropbox.files.CommitInfo(path=remote_path, mode=dropbox.files.WriteMode.overwrite)
                while handle.tell() < size:
                    if size - handle.tell() <= chunk_size:
                        self._dropbox.files_upload_session_finish(handle.read(chunk_size), cursor, commit)
                    else:
                        self._dropbox.files_upload_session_append_v2(handle.read(chunk_size), cursor)
                        cursor.offset = handle.tell()
        return UploadTarget(self.name, remote_path)


class GoogleDriveUploader(BaseUploader):
    name = "google-drive"

    def __init__(self, client_secret: Path, token_file: Path, folder_id: str = ""):
        if not client_secret.exists():
            raise UploadError("Google Drive OAuth client secret file does not exist.")
        self.client_secret = client_secret
        self.token_file = token_file
        self.folder_id = folder_id
        self._service = None

    def _drive(self):
        if self._service:
            return self._service
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from googleapiclient.discovery import build
        except ImportError as exc:
            raise UploadError("Install google-api-python-client and google-auth-oauthlib for Google Drive.") from exc

        scopes = ["https://www.googleapis.com/auth/drive.file"]
        credentials = None
        if self.token_file.exists():
            credentials = Credentials.from_authorized_user_file(str(self.token_file), scopes)
        if not credentials or not credentials.valid:
            if credentials and credentials.expired and credentials.refresh_token:
                credentials.refresh(Request())
            else:
                flow = InstalledAppFlow.from_client_secrets_file(str(self.client_secret), scopes)
                credentials = flow.run_local_server(port=0)
            self.token_file.parent.mkdir(parents=True, exist_ok=True)
            self.token_file.write_text(credentials.to_json(), encoding="utf-8")
        self._service = build("drive", "v3", credentials=credentials)
        return self._service

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        from googleapiclient.http import MediaFileUpload

        metadata = {"name": remote_name}
        if self.folder_id:
            metadata["parents"] = [self.folder_id]
        media = MediaFileUpload(str(path), mimetype="application/octet-stream", resumable=True)
        created = self._drive().files().create(body=metadata, media_body=media, fields="id,name").execute()
        return UploadTarget(self.name, str(created.get("id", remote_name)))


class GooglePhotosUploader(BaseUploader):
    name = "google-photos"

    def upload(self, path: Path, remote_name: str) -> UploadTarget:
        raise UploadError(
            "Google Photos expects normal photo/video media. SecKinect stores encrypted vault blobs, "
            "so use Google Drive for end-to-end encrypted uploads."
        )


def build_uploader(settings) -> BaseUploader:
    """Create an uploader from config settings without exposing secrets."""
    provider = getattr(settings, "provider", "disabled")
    if provider == "dropbox":
        return DropboxUploader(getattr(settings, "dropbox_token_env", "SECKINECT_DROPBOX_TOKEN"))
    if provider == "google-drive":
        token_file = getattr(settings, "google_token_file", "") or str(Path.home() / ".seckinect-google-token.json")
        return GoogleDriveUploader(
            Path(getattr(settings, "google_client_secret", "")),
            Path(token_file),
            getattr(settings, "google_drive_folder_id", ""),
        )
    if provider == "local-folder":
        folder = getattr(settings, "local_sync_dir", "")
        if not folder:
            raise UploadError("Local sync folder is not set.")
        return LocalFolderUploader(Path(folder))
    if provider == "google-photos":
        return GooglePhotosUploader()
    return DisabledUploader()
