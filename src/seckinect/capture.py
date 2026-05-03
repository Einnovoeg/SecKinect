"""Camera and microphone capture worker.

The worker runs in a Qt thread so the GUI remains responsive while frames are
read, analyzed, recorded, encrypted, and optionally uploaded.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
import wave
from threading import Lock
from typing import Any

import cv2
import numpy as np
from PySide6 import QtCore

from .cloud import BaseUploader, DisabledUploader, UploadError
from .detectors import MotionDetector, PersonDetector, SoundDetector
from .notifications import EmailNotifier, NotificationError
from .security import secure_delete
from .storage import EncryptedVault, VaultRecord


@dataclass
class CaptureSettings:
    camera_index: int
    microphone_index: int | None
    width: int
    height: int
    fps: int
    mode: str
    segment_seconds: int
    post_trigger_seconds: int
    timelapse_interval_seconds: float
    motion_threshold: int
    motion_min_area: int
    sound_threshold: float
    person_detection_enabled: bool


class CaptureWorker(QtCore.QThread):
    """Continuous capture loop with trigger-based recording decisions."""

    frame_ready = QtCore.Signal(object)
    status = QtCore.Signal(str)
    error = QtCore.Signal(str)
    record_added = QtCore.Signal(object)
    trigger_seen = QtCore.Signal(str)

    def __init__(
        self,
        settings: CaptureSettings,
        vault: EncryptedVault,
        *,
        uploader: BaseUploader | None = None,
        notifier: EmailNotifier | None = None,
    ):
        super().__init__()
        self.settings = settings
        self.vault = vault
        self.uploader = uploader or DisabledUploader()
        self.notifier = notifier
        self._running = False
        self._writer: cv2.VideoWriter | None = None
        self._video_path: Path | None = None
        self._audio_path: Path | None = None
        self._audio_wave: wave.Wave_write | None = None
        self._audio_lock = Lock()
        self._segment_started_at = 0.0
        self._segment_trigger = "manual"
        self._record_until = 0.0
        self._sound_until = 0.0
        self._last_sound_score = 0.0
        self._last_timelapse_frame = 0.0
        self._last_alarm = 0.0

    def stop(self) -> None:
        """Request a graceful shutdown and segment finalization."""
        self._running = False

    def run(self) -> None:  # noqa: D401 - Qt uses this exact method name.
        """Run capture until ``stop`` is called."""
        self._running = True
        cap = cv2.VideoCapture(self.settings.camera_index)
        if not cap.isOpened():
            self.error.emit(f"Camera {self.settings.camera_index} could not be opened.")
            return

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, self.settings.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, self.settings.height)
        cap.set(cv2.CAP_PROP_FPS, self.settings.fps)

        motion = MotionDetector(self.settings.motion_threshold, self.settings.motion_min_area)
        sound = SoundDetector(self.settings.sound_threshold)
        person = PersonDetector() if self.settings.person_detection_enabled else None
        audio_stream = self._start_audio(sound)
        self.status.emit("Capture started.")

        try:
            while self._running:
                ok, frame = cap.read()
                if not ok:
                    self.error.emit("Camera frame read failed.")
                    time.sleep(0.2)
                    continue

                now = time.time()
                trigger = self._detect_trigger(frame, motion, person, now)
                if trigger:
                    self._record_until = max(self._record_until, now + self.settings.post_trigger_seconds)
                    self._emit_alarm(trigger)

                should_record = self._should_record(now)
                if should_record:
                    self._ensure_segment(frame, trigger or self._segment_trigger or self.settings.mode)
                    if self._should_write_frame(now):
                        self._writer.write(frame)  # type: ignore[union-attr]
                    if now - self._segment_started_at >= self.settings.segment_seconds:
                        self._finalize_segment()
                elif self._writer is not None:
                    self._finalize_segment()

                self.frame_ready.emit(frame)
                self.msleep(max(1, int(1000 / max(self.settings.fps, 1))))
        finally:
            if self._writer is not None:
                self._finalize_segment()
            if audio_stream is not None:
                audio_stream.stop()
                audio_stream.close()
            cap.release()
            self.status.emit("Capture stopped.")

    def _start_audio(self, detector: SoundDetector):
        if self.settings.microphone_index is None or self.settings.microphone_index < 0:
            return None
        try:
            import sounddevice as sd
        except Exception as exc:
            self.error.emit(f"Audio disabled: {exc}")
            return None

        def callback(indata, frames, time_info, status):  # noqa: ANN001 - sounddevice callback signature.
            if status:
                self.status.emit(str(status))
            result = detector.analyze(indata)
            self._last_sound_score = result.score
            if result.triggered:
                self._sound_until = time.time() + 2.0
                self.trigger_seen.emit(f"sound score {result.score:.3f}")
            self._write_audio(indata)

        try:
            stream = sd.InputStream(
                device=self.settings.microphone_index,
                channels=1,
                samplerate=44100,
                dtype="float32",
                callback=callback,
            )
            stream.start()
            return stream
        except Exception as exc:
            self.error.emit(f"Microphone could not be opened: {exc}")
            return None

    def _write_audio(self, samples: np.ndarray) -> None:
        """Append microphone samples to the active WAV segment, if any."""
        with self._audio_lock:
            if self._audio_wave is None:
                return
            clipped = np.clip(samples[:, 0], -1.0, 1.0)
            pcm = (clipped * 32767.0).astype(np.int16)
            self._audio_wave.writeframes(pcm.tobytes())

    def _detect_trigger(
        self,
        frame: np.ndarray,
        motion: MotionDetector,
        person: PersonDetector | None,
        now: float,
    ) -> str:
        mode = self.settings.mode
        triggers: list[str] = []
        if mode in {"motion", "motion_or_sound"}:
            result = motion.analyze(frame)
            if result.triggered:
                triggers.append(f"motion area {result.score:.0f}")
        if mode in {"sound", "motion_or_sound"} and now <= self._sound_until:
            triggers.append(f"sound rms {self._last_sound_score:.3f}")
        if person is not None:
            result = person.analyze(frame)
            if result.triggered:
                triggers.append(f"person {result.details}")

        if triggers:
            label = ", ".join(triggers)
            self.trigger_seen.emit(label)
            return label
        return ""

    def _should_record(self, now: float) -> bool:
        if self.settings.mode in {"constant", "timelapse"}:
            return True
        return now <= self._record_until

    def _should_write_frame(self, now: float) -> bool:
        if self.settings.mode != "timelapse":
            return True
        if now - self._last_timelapse_frame >= self.settings.timelapse_interval_seconds:
            self._last_timelapse_frame = now
            return True
        return False

    def _ensure_segment(self, frame: np.ndarray, trigger: str) -> None:
        if self._writer is not None:
            return

        height, width = frame.shape[:2]
        self._video_path = self.vault.make_staging_path(".mp4")
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        self._writer = cv2.VideoWriter(str(self._video_path), fourcc, self.settings.fps, (width, height))
        if not self._writer.isOpened():
            self._writer = None
            self.error.emit("Video writer could not be opened.")
            return

        self._segment_started_at = time.time()
        self._segment_trigger = trigger
        self._start_audio_file()
        self.status.emit(f"Recording segment started: {trigger}")

    def _start_audio_file(self) -> None:
        if self.settings.microphone_index is None or self.settings.microphone_index < 0:
            return
        self._audio_path = self.vault.make_staging_path(".wav")
        with self._audio_lock:
            self._audio_wave = wave.open(str(self._audio_path), "wb")
            self._audio_wave.setnchannels(1)
            self._audio_wave.setsampwidth(2)
            self._audio_wave.setframerate(44100)

    def _finalize_segment(self) -> None:
        writer = self._writer
        video_path = self._video_path
        audio_path = self._audio_path
        started = self._segment_started_at
        trigger = self._segment_trigger

        self._writer = None
        self._video_path = None
        self._audio_path = None
        self._segment_started_at = 0.0
        self._segment_trigger = "manual"

        if writer is not None:
            writer.release()
        with self._audio_lock:
            if self._audio_wave is not None:
                self._audio_wave.close()
                self._audio_wave = None

        duration = max(0.0, time.time() - started)
        for path, kind in ((video_path, "video"), (audio_path, "audio")):
            if path is None or not path.exists() or path.stat().st_size == 0:
                continue
            try:
                record = self.vault.add_artifact(path, kind=kind, trigger=trigger, duration_seconds=duration)
                self.record_added.emit(record)
                self._upload_record(record)
            except Exception as exc:
                self.error.emit(f"Failed to encrypt {kind} segment: {exc}")
            finally:
                secure_delete(path)
        self.status.emit("Recording segment encrypted.")

    def _upload_record(self, record: VaultRecord) -> None:
        if isinstance(self.uploader, DisabledUploader):
            return
        try:
            uploaded = self.uploader.upload(self.vault.record_path(record), record.encrypted_name)
            self.status.emit(f"Uploaded {record.kind} to {uploaded.provider}: {uploaded.remote_name}")
        except UploadError as exc:
            self.error.emit(f"Upload failed: {exc}")

    def _emit_alarm(self, trigger: str) -> None:
        now = time.time()
        if now - self._last_alarm < 60:
            return
        self._last_alarm = now
        if self.notifier is None:
            return
        try:
            self.notifier.send_alarm(
                "SecKinect alarm trigger",
                f"SecKinect detected {trigger} at {time.strftime('%Y-%m-%d %H:%M:%S')}.",
            )
        except NotificationError as exc:
            self.error.emit(f"Email notification failed: {exc}")
