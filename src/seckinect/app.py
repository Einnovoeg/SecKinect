"""PySide6 desktop GUI for SecKinect."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
import sys

import cv2
from PySide6 import QtCore, QtGui, QtWidgets

from .capture import CaptureSettings, CaptureWorker
from .cloud import build_uploader, UploadError
from .config import AppConfig, CloudSettings, EmailSettings, load_config, save_config
from .devices import adb_devices, kinect_probe, scan_cameras, scan_microphones
from .notifications import EmailConfig, EmailNotifier
from .security import VaultError
from .storage import EncryptedVault, VaultRecord


def _tip(widget: QtWidgets.QWidget, text: str) -> QtWidgets.QWidget:
    """Apply a tooltip and return the widget for compact form construction."""
    widget.setToolTip(text)
    return widget


class MainWindow(QtWidgets.QMainWindow):
    """Main security camera control surface."""

    def __init__(self):
        super().__init__()
        self.config = load_config()
        self.vault: EncryptedVault | None = None
        self.worker: CaptureWorker | None = None
        self.records: dict[str, VaultRecord] = {}

        self.setWindowTitle("SecKinect")
        self.setMinimumSize(1180, 760)
        self.setWindowIcon(QtGui.QIcon(str(Path(__file__).parent / "resources" / "icon.svg")))

        self._build_ui()
        self._propagate_tooltips()
        self._apply_style()
        self.populate_default_devices()

    def _build_ui(self) -> None:
        tabs = QtWidgets.QTabWidget()
        _tip(tabs, "Switch between live monitoring, encrypted storage, cloud settings, devices, and project information.")
        tabs.addTab(self._live_tab(), "Live")
        tabs.addTab(self._storage_tab(), "Storage")
        tabs.addTab(self._cloud_tab(), "Cloud & Alerts")
        tabs.addTab(self._devices_tab(), "Devices")
        tabs.addTab(self._about_tab(), "About")
        self.setCentralWidget(tabs)

    def _live_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(page)

        self.preview = QtWidgets.QLabel("Camera preview")
        self.preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.preview.setMinimumSize(720, 480)
        self.preview.setStyleSheet("background:#0b1116;color:#9fb3c8;border:1px solid #263646;")
        _tip(self.preview, "Live camera preview from the selected video source.")
        layout.addWidget(self.preview, 1)

        controls = QtWidgets.QWidget()
        controls.setFixedWidth(380)
        form = QtWidgets.QFormLayout(controls)
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)

        self.camera_combo = QtWidgets.QComboBox()
        _tip(self.camera_combo, "Choose any camera OpenCV can open on this system.")
        form.addRow("Camera", self.camera_combo)

        self.microphone_combo = QtWidgets.QComboBox()
        _tip(self.microphone_combo, "Choose a microphone for sound detection and audio recording.")
        form.addRow("Microphone", self.microphone_combo)

        self.mode_combo = QtWidgets.QComboBox()
        self.mode_combo.addItem("Constant", "constant")
        self.mode_combo.addItem("Motion", "motion")
        self.mode_combo.addItem("Sound", "sound")
        self.mode_combo.addItem("Motion or Sound", "motion_or_sound")
        self.mode_combo.addItem("Time-lapse", "timelapse")
        self._set_combo_data(self.mode_combo, self.config.mode)
        _tip(self.mode_combo, "Select when SecKinect should record.")
        form.addRow("Mode", self.mode_combo)

        self.width_spin = QtWidgets.QSpinBox()
        self.width_spin.setRange(320, 7680)
        self.width_spin.setValue(self.config.width)
        _tip(self.width_spin, "Requested capture width. The camera may choose the closest supported size.")
        form.addRow("Width", self.width_spin)

        self.height_spin = QtWidgets.QSpinBox()
        self.height_spin.setRange(240, 4320)
        self.height_spin.setValue(self.config.height)
        _tip(self.height_spin, "Requested capture height. The camera may choose the closest supported size.")
        form.addRow("Height", self.height_spin)

        self.fps_spin = QtWidgets.QSpinBox()
        self.fps_spin.setRange(1, 120)
        self.fps_spin.setValue(self.config.fps)
        _tip(self.fps_spin, "Requested frames per second.")
        form.addRow("FPS", self.fps_spin)

        self.segment_spin = QtWidgets.QSpinBox()
        self.segment_spin.setRange(5, 3600)
        self.segment_spin.setValue(self.config.segment_seconds)
        _tip(self.segment_spin, "Maximum seconds per encrypted recording segment.")
        form.addRow("Segment seconds", self.segment_spin)

        self.motion_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.motion_slider.setRange(5, 80)
        self.motion_slider.setValue(self.config.motion_threshold)
        _tip(self.motion_slider, "Higher values ignore smaller lighting and pixel changes.")
        form.addRow("Motion threshold", self.motion_slider)

        self.sound_slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        self.sound_slider.setRange(1, 100)
        self.sound_slider.setValue(int(self.config.sound_threshold * 100))
        _tip(self.sound_slider, "Higher values require louder sounds before recording.")
        form.addRow("Sound threshold", self.sound_slider)

        self.person_check = QtWidgets.QCheckBox("OpenCV person detector")
        self.person_check.setChecked(self.config.person_detection_enabled)
        _tip(self.person_check, "Run the optional local HOG person detector. This can use significant CPU.")
        form.addRow("AI", self.person_check)

        self.password_edit = QtWidgets.QLineEdit()
        self.password_edit.setEchoMode(QtWidgets.QLineEdit.EchoMode.Password)
        _tip(self.password_edit, "Vault password used to encrypt and decrypt recordings. It is not saved.")
        form.addRow("Vault password", self.password_edit)

        self.storage_edit = QtWidgets.QLineEdit(self.config.storage_dir)
        _tip(self.storage_edit, "Folder that contains only SecKinect encrypted vault files and staging data.")
        browse = QtWidgets.QPushButton("Browse")
        _tip(browse, "Choose a vault storage folder.")
        browse.clicked.connect(self.choose_storage)
        storage_row = QtWidgets.QHBoxLayout()
        storage_row.addWidget(self.storage_edit, 1)
        storage_row.addWidget(browse)
        form.addRow("Storage", storage_row)

        self.quota_spin = QtWidgets.QDoubleSpinBox()
        self.quota_spin.setRange(0.1, 4096.0)
        self.quota_spin.setValue(self.config.quota_gb)
        self.quota_spin.setSuffix(" GB")
        _tip(self.quota_spin, "Maximum encrypted vault size before old recordings are deleted.")
        form.addRow("Quota", self.quota_spin)

        self.start_button = QtWidgets.QPushButton("Start")
        _tip(self.start_button, "Start monitoring with the selected camera, microphone, and vault settings.")
        self.start_button.clicked.connect(self.start_capture)
        self.stop_button = QtWidgets.QPushButton("Stop")
        self.stop_button.setEnabled(False)
        _tip(self.stop_button, "Stop monitoring and finish encrypting the active segment.")
        self.stop_button.clicked.connect(self.stop_capture)
        buttons = QtWidgets.QHBoxLayout()
        buttons.addWidget(self.start_button)
        buttons.addWidget(self.stop_button)
        form.addRow(buttons)

        self.log = QtWidgets.QTextEdit()
        self.log.setReadOnly(True)
        self.log.setMinimumHeight(150)
        _tip(self.log, "Runtime status, trigger, upload, and error messages.")
        form.addRow("Log", self.log)

        layout.addWidget(controls)
        return page

    def _storage_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        self.storage_table = QtWidgets.QTableWidget(0, 6)
        self.storage_table.setHorizontalHeaderLabels(["ID", "Kind", "Created", "Trigger", "Duration", "Encrypted bytes"])
        self.storage_table.horizontalHeader().setStretchLastSection(True)
        self.storage_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.storage_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        _tip(self.storage_table, "Encrypted recordings in the unlocked vault.")
        layout.addWidget(self.storage_table)

        row = QtWidgets.QHBoxLayout()
        self.unlock_button = QtWidgets.QPushButton("Unlock / Refresh")
        _tip(self.unlock_button, "Unlock the vault with the password from the Live tab and refresh this list.")
        self.unlock_button.clicked.connect(self.unlock_vault)
        self.export_button = QtWidgets.QPushButton("Export Selected")
        _tip(self.export_button, "Decrypt the selected recording to a destination you choose.")
        self.export_button.clicked.connect(self.export_selected)
        self.delete_button = QtWidgets.QPushButton("Delete Selected")
        _tip(self.delete_button, "Delete the selected encrypted recording from the vault.")
        self.delete_button.clicked.connect(self.delete_selected)
        row.addWidget(self.unlock_button)
        row.addWidget(self.export_button)
        row.addWidget(self.delete_button)
        row.addStretch(1)
        layout.addLayout(row)
        return page

    def _cloud_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QFormLayout(page)
        self.provider_combo = QtWidgets.QComboBox()
        for label, value in [
            ("Disabled", "disabled"),
            ("Dropbox", "dropbox"),
            ("Google Drive", "google-drive"),
            ("Local sync folder", "local-folder"),
            ("Google Photos (blocked for encrypted blobs)", "google-photos"),
        ]:
            self.provider_combo.addItem(label, value)
        self._set_combo_data(self.provider_combo, self.config.cloud.provider)
        _tip(self.provider_combo, "Choose where encrypted vault files should be uploaded after recording.")
        layout.addRow("Upload provider", self.provider_combo)

        self.local_sync_edit = QtWidgets.QLineEdit(self.config.cloud.local_sync_dir)
        _tip(self.local_sync_edit, "Folder copied to when Local sync folder is selected.")
        layout.addRow("Local sync folder", self.local_sync_edit)

        self.dropbox_env_edit = QtWidgets.QLineEdit(self.config.cloud.dropbox_token_env)
        _tip(self.dropbox_env_edit, "Environment variable containing the Dropbox access token.")
        layout.addRow("Dropbox token env", self.dropbox_env_edit)

        self.google_secret_edit = QtWidgets.QLineEdit(self.config.cloud.google_client_secret)
        _tip(self.google_secret_edit, "Path to a Google OAuth client_secret JSON file outside the repository.")
        layout.addRow("Google client secret", self.google_secret_edit)

        self.google_token_edit = QtWidgets.QLineEdit(self.config.cloud.google_token_file)
        _tip(self.google_token_edit, "Path where the local Google OAuth token will be stored.")
        layout.addRow("Google token file", self.google_token_edit)

        self.google_folder_edit = QtWidgets.QLineEdit(self.config.cloud.google_drive_folder_id)
        _tip(self.google_folder_edit, "Optional Google Drive folder ID for encrypted uploads.")
        layout.addRow("Google folder ID", self.google_folder_edit)

        self.email_enabled = QtWidgets.QCheckBox("Send email alarms")
        self.email_enabled.setChecked(self.config.email.enabled)
        _tip(self.email_enabled, "Enable SMTP email notifications for motion or sound triggers.")
        layout.addRow("Email", self.email_enabled)

        self.smtp_host_edit = QtWidgets.QLineEdit(self.config.email.smtp_host)
        _tip(self.smtp_host_edit, "SMTP server hostname.")
        layout.addRow("SMTP host", self.smtp_host_edit)

        self.smtp_port_spin = QtWidgets.QSpinBox()
        self.smtp_port_spin.setRange(1, 65535)
        self.smtp_port_spin.setValue(self.config.email.smtp_port)
        _tip(self.smtp_port_spin, "SMTP server port, commonly 587 for STARTTLS.")
        layout.addRow("SMTP port", self.smtp_port_spin)

        self.smtp_user_edit = QtWidgets.QLineEdit(self.config.email.username)
        _tip(self.smtp_user_edit, "SMTP username.")
        layout.addRow("SMTP user", self.smtp_user_edit)

        self.smtp_sender_edit = QtWidgets.QLineEdit(self.config.email.sender)
        _tip(self.smtp_sender_edit, "Email address used as the sender.")
        layout.addRow("Sender", self.smtp_sender_edit)

        self.smtp_recipient_edit = QtWidgets.QLineEdit(self.config.email.recipient)
        _tip(self.smtp_recipient_edit, "Email address that receives alarm notifications.")
        layout.addRow("Recipient", self.smtp_recipient_edit)

        self.smtp_password_env_edit = QtWidgets.QLineEdit(self.config.email.password_env)
        _tip(self.smtp_password_env_edit, "Environment variable containing the SMTP password.")
        layout.addRow("Password env", self.smtp_password_env_edit)

        save_button = QtWidgets.QPushButton("Save Settings")
        _tip(save_button, "Save non-secret cloud and email settings.")
        save_button.clicked.connect(self.save_settings)
        layout.addRow(save_button)
        return page

    def _devices_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        refresh = QtWidgets.QPushButton("Rescan Devices")
        _tip(refresh, "Rescan cameras, microphones, ADB devices, and Kinect driver probes.")
        refresh.clicked.connect(self.refresh_devices)
        layout.addWidget(refresh)
        self.devices_text = QtWidgets.QTextEdit()
        self.devices_text.setReadOnly(True)
        _tip(self.devices_text, "Detected device and optional driver status.")
        layout.addWidget(self.devices_text)
        return page

    def _about_tab(self) -> QtWidgets.QWidget:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        text = QtWidgets.QTextBrowser()
        text.setOpenExternalLinks(True)
        text.setMarkdown(
            """
## SecKinect 1.0

Consumer-focused encrypted security camera software for standard webcams,
microphones, Android-assisted camera workflows, and future Kinect adapters.

Funding: [buymeacoffee.com/einnovoeg](https://buymeacoffee.com/einnovoeg)

License: MIT. See THIRD_PARTY_NOTICES.md for dependency credits.
"""
        )
        _tip(text, "Project summary, license, and funding link.")
        layout.addWidget(text)
        return page

    def _apply_style(self) -> None:
        self.setStyleSheet(
            """
            QMainWindow, QWidget { background: #f4f7f9; color: #16212b; }
            QTabWidget::pane { border: 1px solid #c9d4df; }
            QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QTextEdit, QTextBrowser, QTableWidget {
                background: #ffffff; border: 1px solid #b9c7d3; border-radius: 4px; padding: 4px;
            }
            QPushButton {
                background: #195b63; color: #ffffff; border: none; border-radius: 4px; padding: 7px 12px;
            }
            QPushButton:hover { background: #24727b; }
            QPushButton:disabled { background: #9aabb6; }
            QHeaderView::section { background: #dfe8ee; padding: 5px; border: 1px solid #c9d4df; }
            """
        )

    def _propagate_tooltips(self) -> None:
        """Copy parent tooltips to Qt-created child controls such as spinbox editors."""
        for widget in self.findChildren(QtWidgets.QWidget):
            if widget.toolTip():
                continue
            parent = widget.parent()
            while isinstance(parent, QtWidgets.QWidget):
                if parent.toolTip():
                    widget.setToolTip(parent.toolTip())
                    break
                parent = parent.parent()

    def choose_storage(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Choose SecKinect vault folder", self.storage_edit.text())
        if folder:
            self.storage_edit.setText(folder)

    def refresh_devices(self) -> None:
        self.camera_combo.clear()
        cameras = scan_cameras()
        for camera in cameras:
            label = f"{camera.name} ({camera.width}x{camera.height}, {camera.fps:.0f} fps)"
            self.camera_combo.addItem(label, camera.index)
        if not cameras:
            self.camera_combo.addItem("No OpenCV camera found", -1)
        self._set_combo_data(self.camera_combo, self.config.camera_index)

        self.microphone_combo.clear()
        self.microphone_combo.addItem("No microphone", -1)
        for mic in scan_microphones():
            label = f"{mic.name} ({mic.channels} ch, {mic.samplerate:.0f} Hz)"
            self.microphone_combo.addItem(label, mic.index)
        self._set_combo_data(self.microphone_combo, self.config.microphone_index if self.config.microphone_index is not None else -1)

        report = ["Cameras:"]
        report.extend(f"  - {self.camera_combo.itemText(i)}" for i in range(self.camera_combo.count()))
        report.append("\nMicrophones:")
        report.extend(f"  - {self.microphone_combo.itemText(i)}" for i in range(self.microphone_combo.count()))
        report.append("\nADB devices:")
        devices = adb_devices()
        report.extend(f"  - {device}" for device in devices) if devices else report.append("  - none")
        report.append("\nKinect probes:")
        for probe in kinect_probe():
            status = "available" if probe.available else "missing"
            report.append(f"  - {probe.name}: {status} ({probe.details})")
        self.devices_text.setPlainText("\n".join(report))
        self.log_message("Device scan complete.")

    def _set_combo_data(self, combo: QtWidgets.QComboBox, value) -> None:
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def populate_default_devices(self) -> None:
        """Avoid slow hardware probing during startup; users can rescan explicitly."""
        self.camera_combo.clear()
        self.camera_combo.addItem(f"Camera {self.config.camera_index} (default)", self.config.camera_index)
        self.microphone_combo.clear()
        self.microphone_combo.addItem("No microphone", -1)
        if self.config.microphone_index is not None:
            self.microphone_combo.addItem(f"Microphone {self.config.microphone_index} (saved)", self.config.microphone_index)
            self._set_combo_data(self.microphone_combo, self.config.microphone_index)
        self.devices_text.setPlainText("Click Rescan Devices to probe cameras, microphones, ADB devices, and Kinect drivers.")
        self.log_message("Ready. Device probing is available from the Devices tab.")

    def save_settings(self) -> None:
        self.config = self._config_from_ui()
        path = save_config(self.config)
        self.log_message(f"Settings saved to {path}.")

    def _config_from_ui(self) -> AppConfig:
        cloud = CloudSettings(
            provider=self.provider_combo.currentData(),
            local_sync_dir=self.local_sync_edit.text().strip(),
            dropbox_token_env=self.dropbox_env_edit.text().strip() or "SECKINECT_DROPBOX_TOKEN",
            google_client_secret=self.google_secret_edit.text().strip(),
            google_token_file=self.google_token_edit.text().strip(),
            google_drive_folder_id=self.google_folder_edit.text().strip(),
        )
        email = EmailSettings(
            enabled=self.email_enabled.isChecked(),
            smtp_host=self.smtp_host_edit.text().strip(),
            smtp_port=self.smtp_port_spin.value(),
            username=self.smtp_user_edit.text().strip(),
            sender=self.smtp_sender_edit.text().strip(),
            recipient=self.smtp_recipient_edit.text().strip(),
            password_env=self.smtp_password_env_edit.text().strip() or "SECKINECT_SMTP_PASSWORD",
        )
        return replace(
            self.config,
            camera_index=int(self.camera_combo.currentData() or 0),
            microphone_index=self._selected_microphone(),
            storage_dir=self.storage_edit.text().strip(),
            quota_gb=float(self.quota_spin.value()),
            width=self.width_spin.value(),
            height=self.height_spin.value(),
            fps=self.fps_spin.value(),
            segment_seconds=self.segment_spin.value(),
            mode=self.mode_combo.currentData(),
            motion_threshold=self.motion_slider.value(),
            sound_threshold=self.sound_slider.value() / 100.0,
            person_detection_enabled=self.person_check.isChecked(),
            cloud=cloud,
            email=email,
        )

    def _selected_microphone(self) -> int | None:
        value = self.microphone_combo.currentData()
        if value is None or int(value) < 0:
            return None
        return int(value)

    def unlock_vault(self) -> None:
        password = self.password_edit.text()
        if not password:
            self.show_error("Enter the vault password first.")
            return
        self.config = self._config_from_ui()
        self.vault = EncryptedVault(Path(self.config.storage_dir), int(self.config.quota_gb * 1024**3))
        try:
            self.vault.unlock(password)
            self.vault.clean_staging()
        except VaultError as exc:
            self.show_error(str(exc))
            return
        self.refresh_records()
        self.log_message("Vault unlocked.")

    def start_capture(self) -> None:
        if int(self.camera_combo.currentData() or -1) < 0:
            self.show_error("Select an available camera before starting.")
            return
        if self.vault is None or not self.vault.unlocked:
            self.unlock_vault()
            if self.vault is None or not self.vault.unlocked:
                return
        self.config = self._config_from_ui()
        save_config(self.config)

        try:
            uploader = build_uploader(self.config.cloud)
        except UploadError as exc:
            self.show_error(str(exc))
            return

        notifier = EmailNotifier(
            EmailConfig(
                enabled=self.config.email.enabled,
                smtp_host=self.config.email.smtp_host,
                smtp_port=self.config.email.smtp_port,
                username=self.config.email.username,
                sender=self.config.email.sender,
                recipient=self.config.email.recipient,
                password_env=self.config.email.password_env,
            )
        )
        settings = CaptureSettings(
            camera_index=self.config.camera_index,
            microphone_index=self.config.microphone_index,
            width=self.config.width,
            height=self.config.height,
            fps=self.config.fps,
            mode=self.config.mode,
            segment_seconds=self.config.segment_seconds,
            post_trigger_seconds=self.config.post_trigger_seconds,
            timelapse_interval_seconds=self.config.timelapse_interval_seconds,
            motion_threshold=self.config.motion_threshold,
            motion_min_area=self.config.motion_min_area,
            sound_threshold=self.config.sound_threshold,
            person_detection_enabled=self.config.person_detection_enabled,
        )
        self.worker = CaptureWorker(settings, self.vault, uploader=uploader, notifier=notifier)
        self.worker.frame_ready.connect(self.show_frame)
        self.worker.status.connect(self.log_message)
        self.worker.error.connect(self.show_error)
        self.worker.trigger_seen.connect(lambda text: self.log_message(f"Trigger: {text}"))
        self.worker.record_added.connect(self.on_record_added)
        self.worker.finished.connect(self.on_worker_finished)
        self.worker.start()
        self.start_button.setEnabled(False)
        self.stop_button.setEnabled(True)

    def stop_capture(self) -> None:
        if self.worker is not None:
            self.worker.stop()
            self.worker.wait(5000)
        self.on_worker_finished()

    def on_worker_finished(self) -> None:
        self.start_button.setEnabled(True)
        self.stop_button.setEnabled(False)
        self.worker = None

    def show_frame(self, frame) -> None:
        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        height, width, channels = rgb.shape
        image = QtGui.QImage(rgb.data, width, height, channels * width, QtGui.QImage.Format.Format_RGB888)
        pixmap = QtGui.QPixmap.fromImage(image).scaled(
            self.preview.size(),
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )
        self.preview.setPixmap(pixmap)

    def on_record_added(self, record: VaultRecord) -> None:
        self.records[record.id] = record
        self.refresh_records()

    def refresh_records(self) -> None:
        if self.vault is None:
            return
        self.records = {record.id: record for record in self.vault.records}
        self.storage_table.setRowCount(0)
        for record in reversed(self.vault.records):
            row = self.storage_table.rowCount()
            self.storage_table.insertRow(row)
            values = [
                record.id,
                record.kind,
                record.created_at,
                record.trigger,
                f"{record.duration_seconds:.1f}",
                str(record.encrypted_size),
            ]
            for column, value in enumerate(values):
                self.storage_table.setItem(row, column, QtWidgets.QTableWidgetItem(value))

    def selected_record_id(self) -> str | None:
        selected = self.storage_table.selectionModel().selectedRows()
        if not selected:
            return None
        return self.storage_table.item(selected[0].row(), 0).text()

    def export_selected(self) -> None:
        record_id = self.selected_record_id()
        if not record_id or self.vault is None:
            self.show_error("Select a recording first.")
            return
        record = self.vault.get_record(record_id)
        suffix = ".mp4" if record.kind == "video" else ".wav"
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Export decrypted recording", record.original_name + suffix)
        if not path:
            return
        try:
            self.vault.export_record(record_id, Path(path))
            self.log_message(f"Exported {record.kind} recording to {path}.")
        except VaultError as exc:
            self.show_error(str(exc))

    def delete_selected(self) -> None:
        record_id = self.selected_record_id()
        if not record_id or self.vault is None:
            self.show_error("Select a recording first.")
            return
        self.vault.delete_record(record_id)
        self.refresh_records()
        self.log_message("Encrypted recording deleted.")

    def log_message(self, message: str) -> None:
        if hasattr(self, "log"):
            self.log.append(message)

    def show_error(self, message: str) -> None:
        self.log_message(f"Error: {message}")
        QtWidgets.QMessageBox.warning(self, "SecKinect", message)


def run() -> int:
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName("SecKinect")
    window = MainWindow()
    window.show()
    return app.exec()
