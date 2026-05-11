#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! SecKinect native desktop entry point.
//!
//! The application is intentionally kept in a single Rust crate while the
//! cross-platform foundation is being stabilized. The major boundaries are:
//! GUI/state management, FFmpeg-backed recording, encrypted vault storage, and
//! device probing for OS cameras, Android ADB, and Kinect SDK/freenect tools.

use aes_gcm::aead::{Aead, KeyInit, Payload};
use aes_gcm::{Aes256Gcm, Nonce};
use base64::{engine::general_purpose, Engine as _};
use chrono::Local;
use eframe::egui;
use rand::RngCore;
use scrypt::{scrypt, Params as ScryptParams};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::env;
use std::fs;
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::time::{Duration, Instant};
use uuid::Uuid;

const MAGIC: &[u8] = b"SECKINECT-RUST-VAULT-1\n";
const APP_VERSION: &str = "1.0.0";

fn main() -> eframe::Result<()> {
    let args: Vec<String> = env::args().collect();

    // Non-GUI commands make packaged builds testable in CI or from a terminal
    // without requesting camera/microphone permissions or opening a window.
    if args.iter().any(|arg| arg == "--help" || arg == "-h") {
        println!("SecKinect {}", APP_VERSION);
        println!("Usage: seckinect [--help] [--version] [--diagnose]");
        println!("  --diagnose   print camera, microphone, Android, and Kinect probe information");
        return Ok(());
    }
    if args.iter().any(|arg| arg == "--version" || arg == "-V") {
        println!("{}", APP_VERSION);
        return Ok(());
    }
    if args.iter().any(|arg| arg == "--diagnose") {
        let config = load_config().unwrap_or_default();
        let report = scan_devices(&config);
        print_device_report(&report);
        return Ok(());
    }

    let options = eframe::NativeOptions {
        viewport: egui::ViewportBuilder::default()
            .with_inner_size([1220.0, 820.0])
            .with_min_inner_size([980.0, 680.0]),
        ..Default::default()
    };

    eframe::run_native(
        "SecKinect",
        options,
        Box::new(|_cc| Ok(Box::new(SecKinectApp::default()))),
    )
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
enum RecordingMode {
    Constant,
    Motion,
    Sound,
    MotionOrSound,
    Timelapse,
}

impl RecordingMode {
    fn label(&self) -> &'static str {
        match self {
            Self::Constant => "Constant",
            Self::Motion => "Motion",
            Self::Sound => "Sound",
            Self::MotionOrSound => "Motion or Sound",
            Self::Timelapse => "Time-lapse",
        }
    }

    fn all() -> [Self; 5] {
        [
            Self::Constant,
            Self::Motion,
            Self::Sound,
            Self::MotionOrSound,
            Self::Timelapse,
        ]
    }
}

#[derive(Clone, Debug, Serialize, Deserialize, PartialEq)]
enum CloudProvider {
    Disabled,
    LocalFolder,
    Dropbox,
    GoogleDrive,
    GooglePhotos,
}

impl CloudProvider {
    fn label(&self) -> &'static str {
        match self {
            Self::Disabled => "Disabled",
            Self::LocalFolder => "Local sync folder",
            Self::Dropbox => "Dropbox",
            Self::GoogleDrive => "Google Drive",
            Self::GooglePhotos => "Google Photos",
        }
    }

    fn all() -> [Self; 5] {
        [
            Self::Disabled,
            Self::LocalFolder,
            Self::Dropbox,
            Self::GoogleDrive,
            Self::GooglePhotos,
        ]
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct AppConfig {
    camera_source: String,
    microphone_source: String,
    kinect_version: i32,
    kinect_sdk_dir: String,
    android_remote_port: u16,
    width: u32,
    height: u32,
    fps: u32,
    segment_seconds: u64,
    post_trigger_seconds: u64,
    timelapse_interval_seconds: u32,
    mode: RecordingMode,
    motion_threshold: f32,
    sound_threshold: f32,
    person_detection_enabled: bool,
    storage_dir: String,
    quota_gb: f64,
    cloud_provider: CloudProvider,
    local_sync_dir: String,
    email_enabled: bool,
    smtp_host: String,
    smtp_recipient: String,
}

impl Default for AppConfig {
    fn default() -> Self {
        // Store vault data in the user's platform data directory by default so
        // recordings are kept outside the repository and build tree.
        let storage_dir = dirs::data_dir()
            .unwrap_or_else(|| PathBuf::from("."))
            .join("SecKinect")
            .join("Vault");

        Self {
            camera_source: default_camera_source(),
            microphone_source: "none".to_string(),
            kinect_version: 0,
            kinect_sdk_dir: default_kinect_sdk_dir(),
            android_remote_port: 8080,
            width: 1280,
            height: 720,
            fps: 30,
            segment_seconds: 60,
            post_trigger_seconds: 15,
            timelapse_interval_seconds: 2,
            mode: RecordingMode::MotionOrSound,
            motion_threshold: 0.20,
            sound_threshold: 0.08,
            person_detection_enabled: false,
            storage_dir: storage_dir.to_string_lossy().to_string(),
            quota_gb: 64.0,
            cloud_provider: CloudProvider::Disabled,
            local_sync_dir: String::new(),
            email_enabled: false,
            smtp_host: String::new(),
            smtp_recipient: String::new(),
        }
    }
}

#[derive(Clone, Debug)]
struct DeviceInfo {
    id: String,
    label: String,
    details: String,
}

#[derive(Default, Clone, Debug)]
struct DeviceReport {
    cameras: Vec<DeviceInfo>,
    microphones: Vec<DeviceInfo>,
    android: Vec<DeviceInfo>,
    kinect: Vec<DeviceInfo>,
    notes: Vec<String>,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
struct RecordingRecord {
    id: String,
    kind: String,
    encrypted_name: String,
    created_at: String,
    trigger: String,
    duration_seconds: f64,
    plain_size: u64,
    encrypted_size: u64,
    sha256: String,
}

#[derive(Default, Serialize, Deserialize)]
struct VaultManifest {
    version: u32,
    records: Vec<RecordingRecord>,
}

struct Vault {
    root: PathBuf,
    quota_bytes: u64,
    password: String,
    records: Vec<RecordingRecord>,
}

struct RecordingProcess {
    child: Child,
    temp_path: PathBuf,
    trigger: String,
    started_at: Instant,
}

struct SecKinectApp {
    config: AppConfig,
    vault: Option<Vault>,
    vault_password: String,
    selected_tab: usize,
    devices: DeviceReport,
    log_messages: Vec<String>,
    recording: Option<RecordingProcess>,
    monitoring: bool,
    armed_until: Option<Instant>,
    last_tick: Instant,
    last_device_scan: Option<Instant>,
}

impl Default for SecKinectApp {
    fn default() -> Self {
        let mut app = Self {
            config: load_config().unwrap_or_default(),
            vault: None,
            vault_password: String::new(),
            selected_tab: 0,
            devices: DeviceReport::default(),
            log_messages: Vec::new(),
            recording: None,
            monitoring: false,
            armed_until: None,
            last_tick: Instant::now(),
            last_device_scan: None,
        };
        app.log(format!("SecKinect {} native app started", APP_VERSION));
        app.log("Click Rescan Devices before choosing a hardware source.");
        app
    }
}

impl eframe::App for SecKinectApp {
    fn update(&mut self, ctx: &egui::Context, _frame: &mut eframe::Frame) {
        // Runtime polling is deliberately lightweight: FFmpeg owns capture work,
        // while the GUI checks process/segment state on a short interval.
        self.tick_runtime();
        self.apply_style(ctx);

        egui::TopBottomPanel::top("header").show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("SecKinect");
                ui.separator();
                ui.label(format!(
                    "Native cross-platform security camera {}",
                    APP_VERSION
                ));
                if self.recording.is_some() {
                    ui.colored_label(egui::Color32::from_rgb(190, 22, 34), "REC");
                } else if self.monitoring {
                    ui.colored_label(egui::Color32::from_rgb(25, 91, 99), "ARMED");
                }
                ui.with_layout(egui::Layout::right_to_left(egui::Align::Center), |ui| {
                    let vault_state = if self.vault.is_some() {
                        "Vault unlocked"
                    } else {
                        "Vault locked"
                    };
                    ui.label(vault_state)
                        .on_hover_text("The vault password is held only in memory while unlocked.");
                });
            });
        });

        egui::TopBottomPanel::top("tabs").show(ctx, |ui| {
            ui.horizontal(|ui| {
                for (label, idx, tip) in [
                    ("Live", 0, "Monitor and record the selected camera source."),
                    (
                        "Vault",
                        1,
                        "Inspect encrypted recordings and storage usage.",
                    ),
                    (
                        "Cloud & Alerts",
                        2,
                        "Configure encrypted upload and notification settings.",
                    ),
                    (
                        "Devices",
                        3,
                        "Probe cameras, microphones, Android devices, and Kinect SDKs.",
                    ),
                    ("About", 4, "Project status, license, and help links."),
                ] {
                    if ui
                        .selectable_label(self.selected_tab == idx, label)
                        .on_hover_text(tip)
                        .clicked()
                    {
                        self.selected_tab = idx;
                    }
                }
            });
        });

        match self.selected_tab {
            0 => self.show_live(ctx),
            1 => self.show_vault(ctx),
            2 => self.show_cloud(ctx),
            3 => self.show_devices(ctx),
            _ => self.show_about(ctx),
        }

        egui::TopBottomPanel::bottom("log")
            .resizable(true)
            .min_height(110.0)
            .show(ctx, |ui| {
                ui.horizontal(|ui| {
                    ui.label("Log").on_hover_text(
                        "Runtime status, recording, vault, device, and upload messages.",
                    );
                    if ui
                        .button("Clear")
                        .on_hover_text("Clear visible log messages.")
                        .clicked()
                    {
                        self.log_messages.clear();
                    }
                });
                egui::ScrollArea::vertical()
                    .stick_to_bottom(true)
                    .show(ui, |ui| {
                        for msg in &self.log_messages {
                            ui.monospace(msg);
                        }
                    });
            });

        ctx.request_repaint_after(Duration::from_millis(500));
    }
}

impl SecKinectApp {
    /// Apply a restrained desktop style that works across egui's native
    /// backends without relying on platform-specific widgets.
    fn apply_style(&self, ctx: &egui::Context) {
        let mut style = (*ctx.style()).clone();
        style.visuals.panel_fill = egui::Color32::from_rgb(244, 247, 249);
        style.visuals.window_fill = egui::Color32::from_rgb(250, 252, 253);
        style.spacing.item_spacing = egui::vec2(8.0, 7.0);
        ctx.set_style(style);
    }

    fn show_live(&mut self, ctx: &egui::Context) {
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.horizontal(|ui| {
                egui::Frame::none()
                    .fill(egui::Color32::from_rgb(10, 17, 23))
                    .stroke(egui::Stroke::new(1.0, egui::Color32::from_rgb(35, 52, 66)))
                    .show(ui, |ui| {
                        ui.set_min_size(egui::vec2(760.0, 500.0));
                        ui.vertical_centered(|ui| {
                            ui.add_space(180.0);
                            ui.heading(
                                egui::RichText::new("Live Preview")
                                    .color(egui::Color32::from_rgb(205, 221, 232)),
                            );
                            ui.label(
                                egui::RichText::new(self.preview_status())
                                    .color(egui::Color32::from_rgb(150, 172, 188)),
                            );
                            if self.recording.is_some() {
                                ui.colored_label(
                                    egui::Color32::from_rgb(255, 88, 88),
                                    "Recording encrypted segment",
                                );
                            }
                        });
                    });

                ui.separator();
                egui::ScrollArea::vertical()
                    .max_width(390.0)
                    .show(ui, |ui| {
                        self.live_controls(ui);
                    });
            });
        });
    }

    fn live_controls(&mut self, ui: &mut egui::Ui) {
        ui.heading("Source");
        egui::Grid::new("source_grid").num_columns(2).spacing([10.0, 8.0]).show(ui, |ui| {
            ui.label("Camera").on_hover_text("A numeric index on macOS, a DirectShow name on Windows, or a /dev/video path on Linux.");
            camera_combo(ui, &mut self.config.camera_source, &self.devices.cameras);
            ui.end_row();

            ui.label("Microphone").on_hover_text("Optional microphone source. Leave as none to record video only.");
            microphone_combo(ui, &mut self.config.microphone_source, &self.devices.microphones);
            ui.end_row();

            ui.label("Kinect").on_hover_text("Select Kinect v1 or v2 after installing the matching runtime or freenect driver.");
            egui::ComboBox::from_id_salt("kinect_version")
                .selected_text(match self.config.kinect_version { 1 => "Kinect v1", 2 => "Kinect v2", _ => "None" })
                .show_ui(ui, |ui| {
                    ui.selectable_value(&mut self.config.kinect_version, 0, "None");
                    ui.selectable_value(&mut self.config.kinect_version, 1, "Kinect v1");
                    ui.selectable_value(&mut self.config.kinect_version, 2, "Kinect v2");
                })
                .response
                .on_hover_text("Kinect SDK/freenect probes are shown on the Devices tab.");
            ui.end_row();

            ui.label("Mode").on_hover_text("Constant and time-lapse use FFmpeg recording now. Motion/sound modes arm the system and can be manually triggered while the native frame detector is completed.");
            egui::ComboBox::from_id_salt("mode")
                .selected_text(self.config.mode.label())
                .show_ui(ui, |ui| {
                    for mode in RecordingMode::all() {
                        ui.selectable_value(&mut self.config.mode, mode.clone(), mode.label());
                    }
                })
                .response
                .on_hover_text("Select the recording policy.");
            ui.end_row();
        });

        ui.separator();
        ui.heading("Quality");
        ui.horizontal(|ui| {
            ui.add(
                egui::DragValue::new(&mut self.config.width)
                    .range(320..=7680)
                    .speed(16),
            )
            .on_hover_text("Requested recording width.");
            ui.label("x");
            ui.add(
                egui::DragValue::new(&mut self.config.height)
                    .range(240..=4320)
                    .speed(16),
            )
            .on_hover_text("Requested recording height.");
            ui.add(
                egui::DragValue::new(&mut self.config.fps)
                    .range(1..=120)
                    .speed(1),
            )
            .on_hover_text("Requested frames per second.");
            ui.label("fps");
        });
        ui.horizontal(|ui| {
            ui.add(egui::DragValue::new(&mut self.config.segment_seconds).range(5..=3600))
                .on_hover_text("Maximum seconds per encrypted segment.");
            ui.label("segment seconds");
        });
        if self.config.mode == RecordingMode::Timelapse {
            ui.horizontal(|ui| {
                ui.add(
                    egui::DragValue::new(&mut self.config.timelapse_interval_seconds)
                        .range(1..=3600),
                )
                .on_hover_text("Seconds between frames in time-lapse mode.");
                ui.label("seconds between frames");
            });
        }

        ui.separator();
        ui.heading("Detection");
        ui.add(egui::Slider::new(&mut self.config.motion_threshold, 0.01..=1.0).text("motion"))
            .on_hover_text("Reserved for native frame-difference detection.");
        ui.add(egui::Slider::new(&mut self.config.sound_threshold, 0.01..=1.0).text("sound"))
            .on_hover_text("Reserved for native audio trigger detection.");
        ui.checkbox(&mut self.config.person_detection_enabled, "Person detector")
            .on_hover_text(
                "Reserved for an embedded local vision model in the Rust frame pipeline.",
            );

        ui.separator();
        ui.heading("Vault");
        ui.horizontal(|ui| {
            ui.label("Folder").on_hover_text(
                "All encrypted recordings and the encrypted manifest live under this folder.",
            );
            ui.text_edit_singleline(&mut self.config.storage_dir)
                .on_hover_text("Vault folder path.");
        });
        ui.horizontal(|ui| {
            ui.add(
                egui::DragValue::new(&mut self.config.quota_gb)
                    .range(0.1..=4096.0)
                    .speed(1.0),
            )
            .on_hover_text("Maximum encrypted storage before oldest records are removed.");
            ui.label("GB quota");
        });
        ui.add(egui::TextEdit::singleline(&mut self.vault_password).password(true))
            .on_hover_text("Vault password. It is not written to the config file.");

        ui.horizontal(|ui| {
            if ui
                .button("Unlock")
                .on_hover_text("Unlock or create the encrypted vault.")
                .clicked()
            {
                self.unlock_vault();
            }
            if ui
                .button("Lock")
                .on_hover_text("Forget the in-memory password and stop monitoring.")
                .clicked()
            {
                self.lock_vault();
            }
            if ui
                .button("Save Settings")
                .on_hover_text("Save non-secret settings to the user config folder.")
                .clicked()
            {
                self.save_settings();
            }
        });

        ui.separator();
        ui.horizontal(|ui| {
            if ui
                .add_enabled(!self.monitoring, egui::Button::new("Start Monitoring"))
                .on_hover_text("Start constant/time-lapse recording or arm trigger mode.")
                .clicked()
            {
                self.start_monitoring();
            }
            if ui
                .add_enabled(self.monitoring, egui::Button::new("Stop"))
                .on_hover_text("Stop monitoring and finalize the active encrypted segment.")
                .clicked()
            {
                self.stop_monitoring();
            }
        });
        if ui
            .add_enabled(self.monitoring, egui::Button::new("Trigger Now"))
            .on_hover_text("Record a post-trigger segment immediately.")
            .clicked()
        {
            self.trigger_now("manual trigger");
        }
    }

    fn show_vault(&mut self, ctx: &egui::Context) {
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("Encrypted Vault");
                if ui
                    .button("Refresh")
                    .on_hover_text("Reload storage usage and manifest records.")
                    .clicked()
                {
                    self.refresh_vault();
                }
            });

            let used_gb = self.storage_used_gb();
            let quota = self.config.quota_gb.max(0.1);
            ui.add(
                egui::ProgressBar::new((used_gb / quota).clamp(0.0, 1.0) as f32)
                    .text(format!("{:.2} GB / {:.1} GB", used_gb, quota)),
            )
            .on_hover_text("Encrypted vault storage usage.");

            ui.separator();
            if let Some(vault) = &self.vault {
                egui::ScrollArea::vertical().show(ui, |ui| {
                    egui::Grid::new("records").striped(true).show(ui, |ui| {
                        ui.strong("Created");
                        ui.strong("Kind");
                        ui.strong("Trigger");
                        ui.strong("Seconds");
                        ui.strong("Encrypted bytes");
                        ui.end_row();
                        for record in vault.records.iter().rev() {
                            ui.label(&record.created_at);
                            ui.label(&record.kind);
                            ui.label(&record.trigger);
                            ui.label(format!("{:.1}", record.duration_seconds));
                            ui.label(record.encrypted_size.to_string());
                            ui.end_row();
                        }
                    });
                });
            } else {
                ui.label("Unlock the vault to view encrypted records.")
                    .on_hover_text(
                        "The manifest is encrypted and cannot be listed without the password.",
                    );
            }
        });
    }

    fn show_cloud(&mut self, ctx: &egui::Context) {
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.heading("Cloud & Alerts");
            ui.label("Uploads always use encrypted vault files. Clear footage is not uploaded by this app.");
            ui.separator();

            ui.horizontal(|ui| {
                ui.label("Provider").on_hover_text("Local folder is implemented. Dropbox and Google Drive are reserved for OAuth-backed upload adapters.");
                egui::ComboBox::from_id_salt("cloud_provider")
                    .selected_text(self.config.cloud_provider.label())
                    .show_ui(ui, |ui| {
                        for provider in CloudProvider::all() {
                            ui.selectable_value(&mut self.config.cloud_provider, provider.clone(), provider.label());
                        }
                    })
                    .response
                    .on_hover_text("Choose encrypted upload target.");
            });
            ui.horizontal(|ui| {
                ui.label("Local folder").on_hover_text("A folder synchronized by Dropbox, Drive, Syncthing, or another cloud client.");
                ui.text_edit_singleline(&mut self.config.local_sync_dir).on_hover_text("Encrypted recordings are copied here when Local sync folder is selected.");
            });
            if ui.button("Test Provider").on_hover_text("Validate the selected upload provider configuration.").clicked() {
                self.test_cloud();
            }

            ui.separator();
            ui.checkbox(&mut self.config.email_enabled, "Email alerts").on_hover_text("SMTP sending is reserved for the native notification adapter.");
            ui.horizontal(|ui| {
                ui.label("SMTP host").on_hover_text("SMTP server host for future alert delivery.");
                ui.text_edit_singleline(&mut self.config.smtp_host).on_hover_text("SMTP hostname.");
            });
            ui.horizontal(|ui| {
                ui.label("Recipient").on_hover_text("Email address that receives alarm alerts.");
                ui.text_edit_singleline(&mut self.config.smtp_recipient).on_hover_text("Recipient email address.");
            });
        });
    }

    fn show_devices(&mut self, ctx: &egui::Context) {
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.horizontal(|ui| {
                ui.heading("Devices");
                if ui
                    .button("Rescan Devices")
                    .on_hover_text("Run OS, ADB, FFmpeg, and Kinect SDK probes.")
                    .clicked()
                {
                    self.scan_devices();
                }
                if let Some(last) = self.last_device_scan {
                    ui.label(format!(
                        "Last scan: {:.0}s ago",
                        last.elapsed().as_secs_f32()
                    ));
                }
            });

            ui.horizontal(|ui| {
                ui.label("Kinect SDK folder").on_hover_text(
                    "Set SECKINECT_KINECT_SDK_DIR or enter the SDK bundle folder here.",
                );
                ui.text_edit_singleline(&mut self.config.kinect_sdk_dir)
                    .on_hover_text(
                        "Folder containing v1.8 and/or v2.0_1409 Kinect SDK directories.",
                    );
            });
            ui.add(egui::DragValue::new(&mut self.config.android_remote_port).range(1..=65535))
                .on_hover_text("ADB-forwarded port for a phone-side MJPEG/RTSP app.");

            ui.separator();
            device_section(ui, "Cameras", &self.devices.cameras);
            device_section(ui, "Microphones", &self.devices.microphones);
            device_section(ui, "Android ADB", &self.devices.android);
            device_section(ui, "Kinect", &self.devices.kinect);
            if !self.devices.notes.is_empty() {
                ui.heading("Notes");
                for note in &self.devices.notes {
                    ui.label(note)
                        .on_hover_text("Diagnostic note from the latest device scan.");
                }
            }
        });
    }

    fn show_about(&mut self, ctx: &egui::Context) {
        egui::CentralPanel::default().show(ctx, |ui| {
            ui.heading("SecKinect");
            ui.label(format!("Version {}", APP_VERSION));
            ui.label("Rust/eGUI cross-platform foundation for Windows, Linux, and macOS.");
            ui.hyperlink_to("Buy Me a Coffee", "https://buymeacoffee.com/einnovoeg")
                .on_hover_text("Funding link requested by the project owner.");
            ui.separator();
            ui.label("Current native status:");
            ui.label("- macOS, Windows, and Linux use one Rust GUI codebase.");
            ui.label("- FFmpeg-backed constant and time-lapse recording are implemented.");
            ui.label("- Recordings are encrypted into a quota-limited vault.");
            ui.label("- Kinect SDK/freenect, ADB, camera, and microphone probes are implemented.");
            ui.label("- Native frame-level motion/person detection and cloud OAuth upload adapters remain the next implementation targets.");
        });
    }

    fn preview_status(&self) -> String {
        if let Some(recording) = &self.recording {
            format!(
                "{} recording for {:.0}s from {}",
                self.config.mode.label(),
                recording.started_at.elapsed().as_secs_f32(),
                self.config.camera_source
            )
        } else if self.monitoring {
            format!("Armed in {} mode", self.config.mode.label())
        } else {
            "No active recording. Select a source and start monitoring.".to_string()
        }
    }

    fn log(&mut self, message: impl Into<String>) {
        let stamp = Local::now().format("%H:%M:%S");
        self.log_messages
            .push(format!("[{}] {}", stamp, message.into()));
        if self.log_messages.len() > 220 {
            self.log_messages.remove(0);
        }
    }

    fn save_settings(&mut self) {
        match save_config(&self.config) {
            Ok(path) => self.log(format!("Settings saved to {}", path.display())),
            Err(err) => self.log(format!("Failed to save settings: {}", err)),
        }
    }

    fn unlock_vault(&mut self) {
        if self.vault_password.is_empty() {
            self.log("Vault password is required.");
            return;
        }
        let quota_bytes = (self.config.quota_gb.max(0.1) * 1024.0 * 1024.0 * 1024.0) as u64;
        match Vault::unlock(
            PathBuf::from(&self.config.storage_dir),
            quota_bytes,
            &self.vault_password,
        ) {
            Ok(vault) => {
                self.log(format!(
                    "Vault unlocked with {} record(s).",
                    vault.records.len()
                ));
                self.vault = Some(vault);
            }
            Err(err) => self.log(format!("Vault unlock failed: {}", err)),
        }
    }

    fn lock_vault(&mut self) {
        self.stop_monitoring();
        self.vault = None;
        self.vault_password.clear();
        self.log("Vault locked.");
    }

    fn refresh_vault(&mut self) {
        if self.vault.is_some() && !self.vault_password.is_empty() {
            self.unlock_vault();
        } else {
            self.log("Unlock the vault before refreshing records.");
        }
    }

    fn start_monitoring(&mut self) {
        if self.vault.is_none() {
            self.unlock_vault();
        }
        if self.vault.is_none() {
            return;
        }
        self.monitoring = true;
        match self.config.mode {
            RecordingMode::Constant | RecordingMode::Timelapse => {
                self.start_segment(self.config.mode.label())
            }
            RecordingMode::Motion | RecordingMode::Sound | RecordingMode::MotionOrSound => {
                // The UI keeps the trigger modes visible because they are part
                // of the product contract. Until the native frame/audio
                // pipeline lands, manual triggering records the same encrypted
                // segment format that automatic triggers will use.
                self.log("Trigger mode armed. Native frame/audio triggers are next; use Trigger Now to capture a segment.");
            }
        }
    }

    fn stop_monitoring(&mut self) {
        self.monitoring = false;
        self.armed_until = None;
        self.finalize_recording();
    }

    fn trigger_now(&mut self, trigger: &str) {
        if self.recording.is_none() {
            self.start_segment(trigger);
        }
        self.armed_until =
            Some(Instant::now() + Duration::from_secs(self.config.post_trigger_seconds));
    }

    fn start_segment(&mut self, trigger: &str) {
        if self.recording.is_some() {
            return;
        }
        let Some(vault) = &self.vault else {
            self.log("Vault must be unlocked before recording.");
            return;
        };
        let temp_path = vault.staging_path("mp4");
        match spawn_ffmpeg_recording(&self.config, &temp_path) {
            Ok(child) => {
                self.recording = Some(RecordingProcess {
                    child,
                    temp_path,
                    trigger: trigger.to_string(),
                    started_at: Instant::now(),
                });
                self.log(format!("Recording segment started: {}", trigger));
            }
            Err(err) => self.log(format!("Unable to start FFmpeg recording: {}", err)),
        }
    }

    fn tick_runtime(&mut self) {
        if self.last_tick.elapsed() < Duration::from_millis(400) {
            return;
        }
        self.last_tick = Instant::now();

        let should_finalize = if let Some(recording) = &mut self.recording {
            let process_done = recording.child.try_wait().ok().flatten().is_some();
            let segment_elapsed =
                recording.started_at.elapsed() >= Duration::from_secs(self.config.segment_seconds);
            let trigger_elapsed = self
                .armed_until
                .map(|deadline| Instant::now() >= deadline)
                .unwrap_or(false);
            process_done || segment_elapsed || trigger_elapsed
        } else {
            false
        };

        if should_finalize {
            self.finalize_recording();
            if self.monitoring
                && matches!(
                    self.config.mode,
                    RecordingMode::Constant | RecordingMode::Timelapse
                )
            {
                self.start_segment(self.config.mode.label());
            }
        }
    }

    fn finalize_recording(&mut self) {
        let Some(mut recording) = self.recording.take() else {
            return;
        };
        let duration = recording.started_at.elapsed().as_secs_f64();
        let _ = recording.child.kill();
        let _ = recording.child.wait();

        if !recording.temp_path.exists() {
            self.log("Recording process exited without producing a media file.");
            return;
        }
        if recording.temp_path.metadata().map(|m| m.len()).unwrap_or(0) == 0 {
            let _ = fs::remove_file(&recording.temp_path);
            self.log("Recording process produced an empty media file.");
            return;
        }

        // Plain FFmpeg output is immediately sealed into the vault, then the
        // temporary staging file is removed. README documents the remaining
        // SSD recovery limitation until streaming encryption is implemented.
        let record_result = {
            let vault = self.vault.as_mut().expect("vault exists while recording");
            vault.add_record_from_file(&recording.temp_path, "video", &recording.trigger, duration)
        };

        match record_result {
            Ok(record) => {
                self.log(format!(
                    "Encrypted segment stored: {}",
                    record.encrypted_name
                ));
                self.upload_record(&record);
            }
            Err(err) => self.log(format!("Failed to encrypt recording: {}", err)),
        }
        let _ = fs::remove_file(&recording.temp_path);
    }

    fn upload_record(&mut self, record: &RecordingRecord) {
        match self.config.cloud_provider {
            CloudProvider::Disabled => {}
            CloudProvider::LocalFolder => {
                let Some(vault) = &self.vault else {
                    return;
                };
                if self.config.local_sync_dir.is_empty() {
                    self.log("Local sync folder is not configured.");
                    return;
                }
                let source = vault.record_path(record);
                let target_dir = PathBuf::from(&self.config.local_sync_dir);
                if let Err(err) = fs::create_dir_all(&target_dir) {
                    self.log(format!("Could not create local sync folder: {}", err));
                    return;
                }
                let target = target_dir.join(&record.encrypted_name);
                match fs::copy(&source, &target) {
                    Ok(_) => self.log(format!(
                        "Copied encrypted recording to {}",
                        target.display()
                    )),
                    Err(err) => self.log(format!("Local sync copy failed: {}", err)),
                }
            }
            CloudProvider::Dropbox | CloudProvider::GoogleDrive => {
                self.log("OAuth cloud upload adapter is not enabled in the Rust build yet; encrypted local sync is available.");
            }
            CloudProvider::GooglePhotos => {
                self.log("Google Photos is intentionally blocked for encrypted vault blobs. Use Google Drive or local sync.");
            }
        }
    }

    fn storage_used_gb(&self) -> f64 {
        directory_size(Path::new(&self.config.storage_dir)) as f64 / (1024.0 * 1024.0 * 1024.0)
    }

    fn scan_devices(&mut self) {
        self.devices = scan_devices(&self.config);
        self.last_device_scan = Some(Instant::now());
        self.log("Device scan complete.");
    }

    fn test_cloud(&mut self) {
        match self.config.cloud_provider {
            CloudProvider::Disabled => self.log("Cloud uploads are disabled."),
            CloudProvider::LocalFolder => {
                if self.config.local_sync_dir.is_empty() {
                    self.log("Local sync folder is empty.");
                    return;
                }
                match fs::create_dir_all(&self.config.local_sync_dir) {
                    Ok(_) => self.log("Local sync folder is writable."),
                    Err(err) => self.log(format!("Local sync folder failed: {}", err)),
                }
            }
            CloudProvider::Dropbox | CloudProvider::GoogleDrive => {
                self.log("OAuth sign-in is reserved for the next native cloud adapter milestone.");
            }
            CloudProvider::GooglePhotos => {
                self.log("Google Photos is not valid for encrypted vault blobs.");
            }
        }
    }
}

impl Vault {
    /// Open an existing vault or create a new one. The encrypted manifest is
    /// authenticated with AES-GCM, so a wrong password and tampering both fail
    /// at decrypt time.
    fn unlock(root: PathBuf, quota_bytes: u64, password: &str) -> Result<Self, String> {
        if password.is_empty() {
            return Err("empty passwords are not allowed".to_string());
        }
        fs::create_dir_all(root.join("segments")).map_err(|e| e.to_string())?;
        fs::create_dir_all(root.join("staging")).map_err(|e| e.to_string())?;

        let manifest_path = root.join("manifest.skm");
        let records = if manifest_path.exists() {
            let payload = fs::read(&manifest_path).map_err(|e| e.to_string())?;
            let plain = decrypt_bytes(&payload, password)?;
            let manifest: VaultManifest =
                serde_json::from_slice(&plain).map_err(|e| e.to_string())?;
            manifest.records
        } else {
            Vec::new()
        };

        let vault = Self {
            root,
            quota_bytes,
            password: password.to_string(),
            records,
        };
        vault.save_manifest()?;
        Ok(vault)
    }

    fn staging_path(&self, extension: &str) -> PathBuf {
        self.root.join("staging").join(format!(
            "{}.{}",
            Uuid::new_v4().simple(),
            extension.trim_start_matches('.')
        ))
    }

    fn record_path(&self, record: &RecordingRecord) -> PathBuf {
        self.root.join("segments").join(&record.encrypted_name)
    }

    fn add_record_from_file(
        &mut self,
        source: &Path,
        kind: &str,
        trigger: &str,
        duration_seconds: f64,
    ) -> Result<RecordingRecord, String> {
        let id = Uuid::new_v4().simple().to_string();
        let encrypted_name = format!("{}.skv", id);
        let destination = self.root.join("segments").join(&encrypted_name);
        let summary = encrypt_file(source, &destination, &self.password, kind)?;
        let record = RecordingRecord {
            id,
            kind: kind.to_string(),
            encrypted_name,
            created_at: Local::now().to_rfc3339(),
            trigger: trigger.to_string(),
            duration_seconds,
            plain_size: summary.plain_size,
            encrypted_size: summary.encrypted_size,
            sha256: summary.sha256,
        };
        self.records.push(record.clone());
        self.enforce_quota();
        self.save_manifest()?;
        Ok(record)
    }

    fn save_manifest(&self) -> Result<(), String> {
        let manifest = VaultManifest {
            version: 1,
            records: self.records.clone(),
        };
        let plain = serde_json::to_vec(&manifest).map_err(|e| e.to_string())?;
        let encrypted = encrypt_bytes(&plain, &self.password, "manifest")?;
        let temp = self.root.join("manifest.tmp");
        fs::write(&temp, encrypted).map_err(|e| e.to_string())?;
        fs::rename(temp, self.root.join("manifest.skm")).map_err(|e| e.to_string())
    }

    fn enforce_quota(&mut self) {
        // The quota is enforced after each insert. Oldest records are removed
        // first, which keeps storage bounded without silently truncating active
        // recordings.
        self.records.sort_by(|a, b| a.created_at.cmp(&b.created_at));
        while directory_size(&self.root) > self.quota_bytes && !self.records.is_empty() {
            let record = self.records.remove(0);
            let _ = fs::remove_file(self.record_path(&record));
        }
    }
}

#[derive(Clone)]
struct CryptoSummary {
    plain_size: u64,
    encrypted_size: u64,
    sha256: String,
}

#[derive(Serialize, Deserialize)]
struct VaultHeader {
    version: u32,
    kind: String,
    cipher: String,
    nonce: String,
    salt: String,
    scrypt_log_n: u8,
    scrypt_r: u32,
    scrypt_p: u32,
}

fn encrypt_file(
    source: &Path,
    destination: &Path,
    password: &str,
    kind: &str,
) -> Result<CryptoSummary, String> {
    let plain = fs::read(source).map_err(|e| e.to_string())?;
    let encrypted = encrypt_bytes(&plain, password, kind)?;
    fs::write(destination, encrypted).map_err(|e| e.to_string())?;
    let mut hasher = Sha256::new();
    hasher.update(&plain);
    Ok(CryptoSummary {
        plain_size: plain.len() as u64,
        encrypted_size: fs::metadata(destination).map_err(|e| e.to_string())?.len(),
        sha256: format!("{:x}", hasher.finalize()),
    })
}

fn encrypt_bytes(plain: &[u8], password: &str, kind: &str) -> Result<Vec<u8>, String> {
    let mut salt = [0_u8; 16];
    let mut nonce_bytes = [0_u8; 12];
    rand::thread_rng().fill_bytes(&mut salt);
    rand::thread_rng().fill_bytes(&mut nonce_bytes);
    let header = VaultHeader {
        version: 1,
        kind: kind.to_string(),
        cipher: "AES-256-GCM".to_string(),
        nonce: general_purpose::STANDARD.encode(nonce_bytes),
        salt: general_purpose::STANDARD.encode(salt),
        scrypt_log_n: 15,
        scrypt_r: 8,
        scrypt_p: 1,
    };
    let header_bytes = serde_json::to_vec(&header).map_err(|e| e.to_string())?;
    let key = derive_key(
        password,
        &salt,
        header.scrypt_log_n,
        header.scrypt_r,
        header.scrypt_p,
    )?;
    let cipher = Aes256Gcm::new_from_slice(&key).map_err(|e| e.to_string())?;
    // The serialized header is authenticated as associated data. Attackers can
    // read non-secret metadata such as cipher name and KDF parameters, but any
    // modification invalidates the tag.
    let ciphertext = cipher
        .encrypt(
            Nonce::from_slice(&nonce_bytes),
            Payload {
                msg: plain,
                aad: &header_bytes,
            },
        )
        .map_err(|e| e.to_string())?;

    let mut out = Vec::with_capacity(MAGIC.len() + 4 + header_bytes.len() + ciphertext.len());
    out.extend_from_slice(MAGIC);
    out.extend_from_slice(&(header_bytes.len() as u32).to_be_bytes());
    out.extend_from_slice(&header_bytes);
    out.extend_from_slice(&ciphertext);
    Ok(out)
}

fn decrypt_bytes(payload: &[u8], password: &str) -> Result<Vec<u8>, String> {
    if payload.len() < MAGIC.len() + 4 || &payload[..MAGIC.len()] != MAGIC {
        return Err("not a SecKinect encrypted file".to_string());
    }
    let header_len_offset = MAGIC.len();
    let header_len = u32::from_be_bytes([
        payload[header_len_offset],
        payload[header_len_offset + 1],
        payload[header_len_offset + 2],
        payload[header_len_offset + 3],
    ]) as usize;
    let header_start = MAGIC.len() + 4;
    let header_end = header_start + header_len;
    if header_end > payload.len() {
        return Err("encrypted header is truncated".to_string());
    }
    let header_bytes = &payload[header_start..header_end];
    let header: VaultHeader = serde_json::from_slice(header_bytes).map_err(|e| e.to_string())?;
    let salt = general_purpose::STANDARD
        .decode(&header.salt)
        .map_err(|e| e.to_string())?;
    let nonce = general_purpose::STANDARD
        .decode(&header.nonce)
        .map_err(|e| e.to_string())?;
    let key = derive_key(
        password,
        &salt,
        header.scrypt_log_n,
        header.scrypt_r,
        header.scrypt_p,
    )?;
    let cipher = Aes256Gcm::new_from_slice(&key).map_err(|e| e.to_string())?;
    cipher
        .decrypt(
            Nonce::from_slice(&nonce),
            Payload {
                msg: &payload[header_end..],
                aad: header_bytes,
            },
        )
        .map_err(|_| "wrong password or encrypted file was tampered with".to_string())
}

fn derive_key(password: &str, salt: &[u8], log_n: u8, r: u32, p: u32) -> Result<[u8; 32], String> {
    let params = ScryptParams::new(log_n, r, p).map_err(|e| e.to_string())?;
    let mut key = [0_u8; 32];
    scrypt(password.as_bytes(), salt, &params, &mut key).map_err(|e| e.to_string())?;
    Ok(key)
}

fn spawn_ffmpeg_recording(config: &AppConfig, output: &Path) -> Result<Child, String> {
    let ffmpeg =
        find_executable("ffmpeg").ok_or_else(|| "ffmpeg was not found on PATH".to_string())?;
    if let Some(parent) = output.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }

    let mut args = vec![
        "-y".to_string(),
        "-hide_banner".to_string(),
        "-loglevel".to_string(),
        "error".to_string(),
    ];
    // FFmpeg is used as the cross-platform capture boundary. The app passes the
    // native input backend for each operating system and then encrypts the
    // resulting segment after the child process exits.
    match env::consts::OS {
        "macos" => {
            args.extend(
                ["-f", "avfoundation", "-framerate"]
                    .iter()
                    .map(|s| s.to_string()),
            );
            args.push(config.fps.to_string());
            args.push("-video_size".to_string());
            args.push(format!("{}x{}", config.width, config.height));
            args.push("-i".to_string());
            if config.microphone_source == "none" {
                args.push(config.camera_source.clone());
            } else {
                args.push(format!(
                    "{}:{}",
                    config.camera_source, config.microphone_source
                ));
            }
        }
        "linux" => {
            args.extend(["-f", "v4l2", "-framerate"].iter().map(|s| s.to_string()));
            args.push(config.fps.to_string());
            args.push("-video_size".to_string());
            args.push(format!("{}x{}", config.width, config.height));
            args.push("-i".to_string());
            args.push(config.camera_source.clone());
        }
        "windows" => {
            args.extend(["-f", "dshow", "-i"].iter().map(|s| s.to_string()));
            if config.microphone_source == "none" {
                args.push(format!("video={}", config.camera_source));
            } else {
                args.push(format!(
                    "video={}:audio={}",
                    config.camera_source, config.microphone_source
                ));
            }
        }
        other => {
            return Err(format!(
                "unsupported operating system for FFmpeg recording: {}",
                other
            ))
        }
    }

    args.extend(["-t".to_string(), config.segment_seconds.to_string()]);
    if config.mode == RecordingMode::Timelapse {
        args.extend([
            "-vf".to_string(),
            format!("fps=1/{}", config.timelapse_interval_seconds.max(1)),
        ]);
    }
    args.extend([
        "-c:v".to_string(),
        "libx264".to_string(),
        "-preset".to_string(),
        "veryfast".to_string(),
        "-pix_fmt".to_string(),
        "yuv420p".to_string(),
        "-c:a".to_string(),
        "aac".to_string(),
        output.to_string_lossy().to_string(),
    ]);

    Command::new(ffmpeg)
        .args(args)
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|e| e.to_string())
}

fn scan_devices(config: &AppConfig) -> DeviceReport {
    let mut report = DeviceReport::default();
    report.cameras = scan_cameras();
    report.microphones = scan_microphones();
    report.android = scan_adb_devices(config.android_remote_port);
    report.kinect = scan_kinect(&config.kinect_sdk_dir);

    if find_executable("ffmpeg").is_none() {
        report.notes.push(
            "FFmpeg is not on PATH; recording is disabled until it is installed.".to_string(),
        );
    }
    if report.cameras.is_empty() {
        report.notes.push(
            "No camera source was detected. You can still enter a source manually.".to_string(),
        );
    }
    report
}

fn scan_cameras() -> Vec<DeviceInfo> {
    match env::consts::OS {
        "macos" => scan_ffmpeg_avfoundation("video"),
        "linux" => scan_linux_video_devices(),
        "windows" => scan_ffmpeg_dshow("video"),
        _ => Vec::new(),
    }
}

fn scan_microphones() -> Vec<DeviceInfo> {
    let mut devices = match env::consts::OS {
        "macos" => scan_ffmpeg_avfoundation("audio"),
        "windows" => scan_ffmpeg_dshow("audio"),
        "linux" => scan_linux_audio_devices(),
        _ => Vec::new(),
    };
    devices.insert(
        0,
        DeviceInfo {
            id: "none".to_string(),
            label: "No microphone".to_string(),
            details: "Record video only".to_string(),
        },
    );
    devices
}

fn scan_ffmpeg_avfoundation(kind: &str) -> Vec<DeviceInfo> {
    let Some(ffmpeg) = find_executable("ffmpeg") else {
        return Vec::new();
    };
    let output = Command::new(ffmpeg)
        .args([
            "-hide_banner",
            "-f",
            "avfoundation",
            "-list_devices",
            "true",
            "-i",
            "",
        ])
        .output();
    let Ok(output) = output else {
        return Vec::new();
    };
    let text = String::from_utf8_lossy(&output.stderr);
    let mut in_section = false;
    let section = if kind == "video" {
        "AVFoundation video devices"
    } else {
        "AVFoundation audio devices"
    };
    let other = if kind == "video" {
        "AVFoundation audio devices"
    } else {
        "AVFoundation video devices"
    };
    let mut devices = Vec::new();
    for line in text.lines() {
        if line.contains(section) {
            in_section = true;
            continue;
        }
        if line.contains(other) && in_section {
            break;
        }
        if in_section {
            if let Some((id, label)) = parse_ffmpeg_indexed_device(line) {
                devices.push(DeviceInfo {
                    id,
                    label,
                    details: "FFmpeg AVFoundation".to_string(),
                });
            }
        }
    }
    devices
}

fn scan_ffmpeg_dshow(kind: &str) -> Vec<DeviceInfo> {
    let Some(ffmpeg) = find_executable("ffmpeg") else {
        return Vec::new();
    };
    let output = Command::new(ffmpeg)
        .args([
            "-hide_banner",
            "-list_devices",
            "true",
            "-f",
            "dshow",
            "-i",
            "dummy",
        ])
        .output();
    let Ok(output) = output else {
        return Vec::new();
    };
    let text = String::from_utf8_lossy(&output.stderr);
    let marker = if kind == "video" {
        "DirectShow video devices"
    } else {
        "DirectShow audio devices"
    };
    let mut in_section = false;
    let mut devices = Vec::new();
    for line in text.lines() {
        if line.contains(marker) {
            in_section = true;
            continue;
        }
        if in_section && line.contains("DirectShow") && !line.contains(marker) {
            break;
        }
        if in_section {
            if let Some(label) = parse_quoted_device(line) {
                devices.push(DeviceInfo {
                    id: label.clone(),
                    label,
                    details: "FFmpeg DirectShow".to_string(),
                });
            }
        }
    }
    devices
}

fn scan_linux_video_devices() -> Vec<DeviceInfo> {
    let mut devices = Vec::new();
    if let Ok(entries) = fs::read_dir("/dev") {
        for entry in entries.flatten() {
            let name = entry.file_name().to_string_lossy().to_string();
            if name.starts_with("video") {
                let path = format!("/dev/{}", name);
                devices.push(DeviceInfo {
                    id: path.clone(),
                    label: path,
                    details: "Video4Linux device".to_string(),
                });
            }
        }
    }
    devices.sort_by(|a, b| a.id.cmp(&b.id));
    devices
}

fn scan_linux_audio_devices() -> Vec<DeviceInfo> {
    let output = Command::new("arecord").arg("-l").output();
    let Ok(output) = output else {
        return Vec::new();
    };
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .filter(|line| line.contains("card "))
        .enumerate()
        .map(|(idx, line)| DeviceInfo {
            id: format!("hw:{}", idx),
            label: line.trim().to_string(),
            details: "ALSA capture device".to_string(),
        })
        .collect()
}

fn scan_adb_devices(remote_port: u16) -> Vec<DeviceInfo> {
    let Some(adb) = find_executable("adb") else {
        return Vec::new();
    };
    let Ok(output) = Command::new(adb).arg("devices").output() else {
        return Vec::new();
    };
    String::from_utf8_lossy(&output.stdout)
        .lines()
        .skip(1)
        .filter_map(|line| {
            let mut parts = line.split_whitespace();
            let serial = parts.next()?;
            let state = parts.next()?;
            if state == "device" {
                Some(DeviceInfo {
                    id: serial.to_string(),
                    label: format!("Android {}", serial),
                    details: format!(
                        "Use adb forward tcp:{0} tcp:{0} with a phone-side streaming app.",
                        remote_port
                    ),
                })
            } else {
                None
            }
        })
        .collect()
}

fn scan_kinect(configured: &str) -> Vec<DeviceInfo> {
    let mut devices = Vec::new();
    let root = PathBuf::from(configured);
    let root_exists = !configured.is_empty() && root.exists();
    if root_exists {
        let v1 = root.join("v1.8");
        let v2 = root.join("v2.0_1409");
        if v1.exists() {
            devices.push(DeviceInfo {
                id: "kinect-v1-sdk".to_string(),
                label: "Kinect v1 SDK 1.8".to_string(),
                details: format!("Found at {}", v1.display()),
            });
        }
        if v2.exists() {
            devices.push(DeviceInfo {
                id: "kinect-v2-sdk".to_string(),
                label: "Kinect v2 SDK 2.0".to_string(),
                details: format!("Found at {}", v2.display()),
            });
        }
    }
    // SDK folders prove that headers/runtimes are available; freenect command
    // probes prove that open-source device tooling is installed on PATH.
    for (name, executable) in [
        ("libfreenect v1", "freenect-glview"),
        ("libfreenect2 v2", "Protonect"),
    ] {
        let available = find_executable(executable).is_some();
        devices.push(DeviceInfo {
            id: executable.to_string(),
            label: name.to_string(),
            details: if available {
                "Command available on PATH".to_string()
            } else {
                "Command missing from PATH".to_string()
            },
        });
    }
    if devices.is_empty() {
        devices.push(DeviceInfo {
            id: "none".to_string(),
            label: "No Kinect SDK or freenect driver found".to_string(),
            details: "Set SECKINECT_KINECT_SDK_DIR or install libfreenect/libfreenect2."
                .to_string(),
        });
    }
    devices
}

fn parse_ffmpeg_indexed_device(line: &str) -> Option<(String, String)> {
    let start = line.find('[')?;
    let end = line[start + 1..].find(']')? + start + 1;
    let id = line[start + 1..end].trim().to_string();
    if id.parse::<u32>().is_err() {
        return None;
    }
    let label = line[end + 1..].trim();
    if label.is_empty() {
        return None;
    }
    Some((id, label.to_string()))
}

fn parse_quoted_device(line: &str) -> Option<String> {
    let start = line.find('"')?;
    let end = line[start + 1..].find('"')? + start + 1;
    Some(line[start + 1..end].to_string())
}

fn camera_combo(ui: &mut egui::Ui, selected: &mut String, devices: &[DeviceInfo]) {
    egui::ComboBox::from_id_salt("camera_source")
        .selected_text(if selected.is_empty() {
            "Manual source"
        } else {
            selected.as_str()
        })
        .show_ui(ui, |ui| {
            for device in devices {
                ui.selectable_value(selected, device.id.clone(), &device.label)
                    .on_hover_text(&device.details);
            }
        })
        .response
        .on_hover_text("Choose a detected source or type one below.");
    ui.text_edit_singleline(selected)
        .on_hover_text("Manual camera source override.");
}

fn microphone_combo(ui: &mut egui::Ui, selected: &mut String, devices: &[DeviceInfo]) {
    egui::ComboBox::from_id_salt("microphone_source")
        .selected_text(selected.as_str())
        .show_ui(ui, |ui| {
            for device in devices {
                ui.selectable_value(selected, device.id.clone(), &device.label)
                    .on_hover_text(&device.details);
            }
        })
        .response
        .on_hover_text("Choose a detected microphone or type one below.");
    ui.text_edit_singleline(selected)
        .on_hover_text("Manual microphone source override. Use none for video-only recording.");
}

fn device_section(ui: &mut egui::Ui, title: &str, devices: &[DeviceInfo]) {
    ui.collapsing(title, |ui| {
        if devices.is_empty() {
            ui.label("None detected")
                .on_hover_text("Run Rescan Devices or configure the source manually.");
        } else {
            for device in devices {
                ui.horizontal(|ui| {
                    ui.strong(&device.label).on_hover_text(&device.details);
                    ui.monospace(&device.id)
                        .on_hover_text("Source identifier used by the recorder.");
                });
            }
        }
    });
}

fn print_device_report(report: &DeviceReport) {
    println!("Cameras:");
    for device in &report.cameras {
        println!("  {} - {} ({})", device.id, device.label, device.details);
    }
    println!("Microphones:");
    for device in &report.microphones {
        println!("  {} - {} ({})", device.id, device.label, device.details);
    }
    println!("Android ADB:");
    for device in &report.android {
        println!("  {} - {} ({})", device.id, device.label, device.details);
    }
    println!("Kinect:");
    for device in &report.kinect {
        println!("  {} - {} ({})", device.id, device.label, device.details);
    }
    if !report.notes.is_empty() {
        println!("Notes:");
        for note in &report.notes {
            println!("  {}", note);
        }
    }
}

fn load_config() -> Result<AppConfig, String> {
    let path = config_path()?;
    if !path.exists() {
        return Ok(AppConfig::default());
    }
    let bytes = fs::read(path).map_err(|e| e.to_string())?;
    serde_json::from_slice(&bytes).map_err(|e| e.to_string())
}

fn save_config(config: &AppConfig) -> Result<PathBuf, String> {
    let path = config_path()?;
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent).map_err(|e| e.to_string())?;
    }
    let bytes = serde_json::to_vec_pretty(config).map_err(|e| e.to_string())?;
    fs::write(&path, bytes).map_err(|e| e.to_string())?;
    Ok(path)
}

fn config_path() -> Result<PathBuf, String> {
    let dir = dirs::config_dir()
        .ok_or_else(|| "could not resolve the user config directory".to_string())?
        .join("SecKinect");
    Ok(dir.join("config.json"))
}

fn default_camera_source() -> String {
    match env::consts::OS {
        "linux" => "/dev/video0".to_string(),
        _ => "0".to_string(),
    }
}

fn default_kinect_sdk_dir() -> String {
    if let Ok(value) = env::var("SECKINECT_KINECT_SDK_DIR") {
        return value;
    }
    // Keep the checked-in project portable by using a relative lookup for the
    // user's existing sibling SDK bundle instead of storing an absolute path.
    let sibling = PathBuf::from("../winKinect/resources/bin/Kinect");
    if sibling.exists() {
        return sibling.to_string_lossy().to_string();
    }
    String::new()
}

fn find_executable(name: &str) -> Option<PathBuf> {
    let paths = env::var_os("PATH")?;
    for dir in env::split_paths(&paths) {
        let candidate = dir.join(name);
        if candidate.exists() {
            return Some(candidate);
        }
        #[cfg(windows)]
        {
            let candidate = dir.join(format!("{}.exe", name));
            if candidate.exists() {
                return Some(candidate);
            }
        }
    }
    None
}

fn directory_size(path: &Path) -> u64 {
    let Ok(metadata) = fs::metadata(path) else {
        return 0;
    };
    if metadata.is_file() {
        return metadata.len();
    }
    let mut total = 0;
    if let Ok(entries) = fs::read_dir(path) {
        for entry in entries.flatten() {
            total += directory_size(&entry.path());
        }
    }
    total
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn encrypted_payload_round_trips_and_detects_tampering() {
        let password = "correct horse battery staple";
        let plain = b"home camera segment metadata";
        let encrypted = encrypt_bytes(plain, password, "test").expect("encryption should work");

        let decrypted = decrypt_bytes(&encrypted, password).expect("password should decrypt");
        assert_eq!(decrypted, plain);

        assert!(
            decrypt_bytes(&encrypted, "wrong password").is_err(),
            "wrong passwords must not decrypt vault payloads"
        );

        let mut tampered = encrypted;
        let last = tampered.len() - 1;
        tampered[last] ^= 0x01;
        assert!(
            decrypt_bytes(&tampered, password).is_err(),
            "AES-GCM authentication must reject modified ciphertext"
        );
    }

    #[test]
    fn vault_rejects_empty_passwords() {
        let root = env::temp_dir().join(format!("seckinect-test-{}", Uuid::new_v4().simple()));
        let result = Vault::unlock(root.clone(), 1024 * 1024, "");
        assert!(result.is_err());
        let _ = fs::remove_dir_all(root);
    }
}
