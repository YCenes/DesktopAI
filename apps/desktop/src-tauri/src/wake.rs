//! Native tray ve wake handoff. Renderer enable edemez: yalnız focused main opt-in IPC.
use crate::{backend::Supervisor, interaction::Interaction, launcher, text::TextError};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    sync::{Arc, Mutex},
    time::{Duration, Instant},
};
use tauri::{
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
    Manager,
};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Cleanup {
    pub exit_code: Option<i64>,
    pub forced: bool,
    pub shutdown_ack: bool,
    pub successful: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MemoryObservation {
    utc_ms: u64,
    available_mib: f64,
    wake_state: String,
    voice_state: String,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MemoryResources {
    sampled_utc_ms: u64,
    scope: String,
    tree_rss_mib: Option<f64>,
    backend_rss_mib: Option<f64>,
    speech_rss_mib: Option<f64>,
    wake_rss_mib: Option<f64>,
    processes: u32,
    partial_processes: u32,
    whisper: String,
    piper: String,
    speech_worker_alive: Option<bool>,
}
impl MemoryResources {
    fn valid(&self) -> bool {
        matches!(
            self.scope.as_str(),
            "desktop_tree" | "backend_tree" | "unavailable"
        ) && [&self.whisper, &self.piper]
            .iter()
            .all(|s| matches!(s.as_str(), "not_loaded" | "loading" | "loaded" | "unknown"))
            && [
                self.tree_rss_mib,
                self.backend_rss_mib,
                self.speech_rss_mib,
                self.wake_rss_mib,
            ]
            .iter()
            .flatten()
            .all(|v| v.is_finite() && *v >= 0.0)
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MemoryPressure {
    utc_ms: u64,
    trigger: String,
    measurement: String,
    available_mib: f64,
    threshold_mib: u16,
    samples_required: u8,
    previous_wake_state: String,
    current_wake_state: String,
    voice_state: String,
    tts_requested: bool,
    playback_started: bool,
    playback_finished: bool,
    microphone_owner_before: String,
    microphone_owner_after: String,
    cooldown_remaining_ms: f64,
    automatic_retry: bool,
    armed_before: bool,
    wake_worker_was_present: bool,
    resources_before: Option<MemoryResources>,
    resources_after: Option<MemoryResources>,
    cleanup: Option<Cleanup>,
    recent_samples: Vec<MemoryObservation>,
    recovery_samples: Vec<MemoryObservation>,
}
impl MemoryPressure {
    fn valid(&self) -> bool {
        matches!(self.trigger.as_str(), "explicit_enable" | "enabled_tick")
            && self.measurement == "system_available_mib"
            && matches!(self.threshold_mib, 192 | 384)
            && self.samples_required == 1
            && !self.automatic_retry
            && self.current_wake_state == "ERROR"
            && self.previous_wake_state.len() <= 32
            && self.voice_state.len() <= 16
            && [&self.microphone_owner_before, &self.microphone_owner_after]
                .iter()
                .all(|s| {
                    matches!(
                        s.as_str(),
                        "wake" | "wake_command" | "ptt" | "none" | "uncertain"
                    )
                })
            && self.available_mib.is_finite()
            && self.available_mib >= 0.0
            && self.cooldown_remaining_ms.is_finite()
            && self.cooldown_remaining_ms >= 0.0
            && self.recent_samples.len() <= 8
            && self.recovery_samples.len() <= 10
            && self
                .recent_samples
                .iter()
                .chain(&self.recovery_samples)
                .all(|s| {
                    s.available_mib.is_finite()
                        && s.available_mib >= 0.0
                        && s.wake_state.len() <= 32
                        && s.voice_state.len() <= 16
                })
            && [
                self.resources_before.as_ref(),
                self.resources_after.as_ref(),
            ]
            .into_iter()
            .flatten()
            .all(|r| r.valid())
            && self.cleanup.as_ref().is_none_or(|c| {
                !c.successful || (c.exit_code == Some(0) && c.shutdown_ack && !c.forced)
            })
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WakeView {
    pub enabled: bool,
    pub state: String,
    pub error_code: Option<String>,
    pub event_id: Option<String>,
    pub phrase: String,
    pub cleanup: Option<Cleanup>,
    pub metrics: BTreeMap<String, f64>,
    pub memory_pressure: Option<MemoryPressure>,
    pub focus_diagnostic: Option<crate::focus_diagnostics::FocusDiagnostic>,
    pub calibration: Option<crate::calibration::Calibration>,
}
impl Default for WakeView {
    fn default() -> Self {
        Self {
            enabled: false,
            state: "DISABLED".into(),
            error_code: None,
            event_id: None,
            phrase: String::new(),
            cleanup: None,
            metrics: BTreeMap::new(),
            memory_pressure: None,
            focus_diagnostic: None,
            calibration: None,
        }
    }
}
impl WakeView {
    pub fn validate(self) -> Result<Self, TextError> {
        if !matches!(
            self.state.as_str(),
            "DISABLED"
                | "IDLE"
                | "LISTENING_FOR_WAKE_WORD"
                | "PAUSED"
                | "WAKE_DETECTED"
                | "CAPTURING_COMMAND"
                | "TRANSCRIBING"
                | "REVIEWING_TRANSCRIPT"
                | "PROCESSING"
                | "SPEAKING"
                | "ERROR"
        ) || self.phrase.chars().count() > 48
            || self.error_code.as_ref().is_some_and(|s| s.len() > 64)
            || self
                .event_id
                .as_ref()
                .is_some_and(|s| crate::tasks::identifier(s).is_err())
            || self.metrics.len() > 8
            || self
                .metrics
                .iter()
                .any(|(k, v)| k.len() > 40 || !v.is_finite() || *v < 0.0)
            || (!self.enabled && !matches!(self.state.as_str(), "DISABLED" | "ERROR"))
            || (self.state == "WAKE_DETECTED") != self.event_id.is_some()
            || self.cleanup.as_ref().is_some_and(|c| {
                c.successful && (c.exit_code != Some(0) || c.forced || !c.shutdown_ack)
            })
            || self.memory_pressure.as_ref().is_some_and(|m| !m.valid())
            || self.focus_diagnostic.as_ref().is_some_and(|d| !d.valid())
            || self.calibration.as_ref().is_some_and(|d| !d.valid())
        {
            return Err(TextError::contract());
        }
        Ok(self)
    }
}
#[derive(Default)]
pub struct Host {
    local_error: Mutex<Option<String>>,
    pub(crate) focus: Mutex<Option<crate::focus_diagnostics::FocusDiagnostic>>,
    pub(crate) focus_started: Mutex<Option<Instant>>,
    pub(crate) focus_sequence: std::sync::atomic::AtomicU64,
    diagnostics_until: Mutex<Option<Instant>>,
    indicator_confirmed: std::sync::atomic::AtomicBool,
    pub view: Mutex<WakeView>,
    operation: Mutex<()>,
    pending: Mutex<Option<(String, Instant)>>,
    pub(crate) metrics: Mutex<BTreeMap<String, f64>>,
    status_item: Mutex<Option<MenuItem<tauri::Wry>>>,
}
impl Host {
    fn retain_local_error(&self, view: &mut WakeView) -> Result<(), TextError> {
        if !view.enabled && view.error_code.is_none() {
            if let Some(code) = self
                .local_error
                .lock()
                .map_err(|_| TextError::contract())?
                .as_ref()
            {
                view.state = "ERROR".into();
                view.error_code = Some(code.clone());
                view.event_id = None;
            }
        }
        Ok(())
    }
    pub(crate) fn begin_focus_attempt(&self) -> Result<u64, TextError> {
        self.metrics
            .lock()
            .map_err(|_| TextError::contract())?
            .clear();
        let mut view = self.view.lock().map_err(|_| TextError::contract())?;
        view.metrics.clear();
        view.focus_diagnostic = None;
        drop(view);
        *self
            .focus_started
            .lock()
            .map_err(|_| TextError::contract())? = Some(Instant::now());
        Ok(self
            .focus_sequence
            .fetch_add(1, std::sync::atomic::Ordering::SeqCst)
            + 1)
    }
}
pub fn category(v: &WakeView) -> &'static str {
    if v.state == "ERROR" {
        "HATA"
    } else if !v.enabled {
        "KAPALI"
    } else if matches!(
        v.state.as_str(),
        "IDLE" | "LISTENING_FOR_WAKE_WORD" | "CAPTURING_COMMAND"
    ) {
        "MİKROFON AÇIK"
    } else {
        "DURAKLATILDI"
    }
}
fn icon(category: &str) -> tauri::image::Image<'static> {
    let color = match category {
        "MİKROFON AÇIK" => [45, 210, 120, 255],
        "HATA" => [240, 70, 70, 255],
        "DURAKLATILDI" => [245, 185, 50, 255],
        _ => [130, 140, 150, 255],
    };
    let mut pixels = vec![0u8; 24 * 24 * 4];
    for y in 0i32..24 {
        for x in 0i32..24 {
            if (x - 12).pow(2) + (y - 12).pow(2) < 100 {
                let i = ((y * 24 + x) * 4) as usize;
                pixels[i..i + 4].copy_from_slice(&color);
            }
        }
    }
    tauri::image::Image::new_owned(pixels, 24, 24)
}
fn display(app: &tauri::AppHandle, mut view: WakeView) -> Result<(), TextError> {
    app.state::<Host>().retain_local_error(&mut view)?;
    {
        let host = app.state::<Host>();
        let mut focus = host.focus.lock().map_err(|_| TextError::contract())?;
        if let Some(d) = focus.as_mut().filter(|d| d.capture_requested) {
            if let Some(ms) = view.metrics.get("detection_to_capture_request_ms") {
                d.timings
                    .insert("detection_to_capture_request_ms".into(), *ms);
            }
        }
        view.focus_diagnostic = focus.clone();
    }
    let tray = app
        .tray_by_id("nova-wake")
        .ok_or_else(TextError::contract)?;
    let label = category(&view);
    let previous = app
        .state::<Host>()
        .view
        .lock()
        .map_err(|_| TextError::contract())?
        .clone();
    if view.memory_pressure.as_ref().is_some_and(|m| {
        previous
            .memory_pressure
            .as_ref()
            .is_none_or(|p| p.utc_ms != m.utc_ms)
    }) {
        *app.state::<Host>()
            .diagnostics_until
            .lock()
            .map_err(|_| TextError::contract())? = Some(Instant::now() + Duration::from_secs(12));
    }
    if category(&previous) != label {
        tray.set_icon(Some(icon(label)))
            .map_err(|_| TextError::contract())?;
    }
    if previous.state != view.state {
        tray.set_tooltip(Some(format!("CAN mikrofon: {label} — {}", view.state)))
            .map_err(|_| TextError::contract())?;
    }
    if let Some(item) = app
        .state::<Host>()
        .status_item
        .lock()
        .map_err(|_| TextError::contract())?
        .as_ref()
    {
        if category(&previous) != label {
            item.set_text(format!("Mikrofon: {label}"))
                .map_err(|_| TextError::contract())?;
        }
    }
    view.metrics.extend(
        app.state::<Host>()
            .metrics
            .lock()
            .map_err(|_| TextError::contract())?
            .clone(),
    );
    *app.state::<Host>()
        .view
        .lock()
        .map_err(|_| TextError::contract())? = view;
    Ok(())
}
fn fail(app: &tauri::AppHandle, code: &str) {
    *app.state::<Host>()
        .local_error
        .lock()
        .unwrap_or_else(|e| e.into_inner()) = Some(code.into());
    let _ = app.state::<Arc<Supervisor>>().wake_call(Some("disable"));
    let mut view = app
        .state::<Host>()
        .view
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .clone();
    view.enabled = false;
    view.state = "ERROR".into();
    view.event_id = None;
    view.error_code = Some(code.into());
    let _ = display(app, view);
}
fn configure(app: &tauri::AppHandle, enabled: bool) -> Result<WakeView, TextError> {
    let host = app.state::<Host>();
    let _guard = host.operation.lock().map_err(|_| TextError::contract())?;
    *host.local_error.lock().map_err(|_| TextError::contract())? = None;
    if enabled {
        if app
            .state::<launcher::Host>()
            .closing
            .load(std::sync::atomic::Ordering::SeqCst)
        {
            return Err(TextError::contract());
        }
        // Gösterge önce native tray'e yazılır, ancak bundan sonra mic opt-in backend'e gider.
        display(
            app,
            WakeView {
                enabled: true,
                state: "IDLE".into(),
                ..Default::default()
            },
        )?;
    }
    let result =
        app.state::<Arc<Supervisor>>()
            .wake_call(Some(if enabled { "enable" } else { "disable" }));
    match result {
        Ok(v) => {
            display(app, v.clone())?;
            Ok(v)
        }
        Err(e) => {
            fail(app, "WAKE_BACKEND_UNAVAILABLE");
            Err(e)
        }
    }
}
#[tauri::command]
pub async fn wake_status(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    refresh: Option<bool>,
) -> Result<WakeView, TextError> {
    crate::interaction::caller(window.label())?;
    if refresh == Some(true) {
        if window.label() != "main" {
            return Err(TextError::contract());
        }
        return tauri::async_runtime::spawn_blocking(move || {
            let host = app.state::<Host>();
            let _guard = host.operation.lock().map_err(|_| TextError::contract())?;
            // Yalnız GET: enable/heartbeat/arm/display/focus veya capture yok.
            let observed = app.state::<Arc<Supervisor>>().wake_call(None)?;
            let mut cached = host.view.lock().map_err(|_| TextError::contract())?;
            merge_calibration(&mut cached, observed);
            Ok(cached.clone())
        })
        .await
        .map_err(|_| TextError::contract())?;
    }
    Ok(app
        .state::<Host>()
        .view
        .lock()
        .map_err(|_| TextError::contract())?
        .clone())
}
fn merge_calibration(cached: &mut WakeView, observed: WakeView) {
    // Backend snapshot'ı yerel focus/error/consent durumunu veya tray'i değiştiremez.
    cached.calibration = observed.calibration;
}
#[tauri::command]
pub async fn wake_configure(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    enabled: bool,
) -> Result<WakeView, TextError> {
    if window.label() != "main" || !window.is_focused().unwrap_or(false) {
        return Err(TextError::contract());
    }
    if enabled {
        app.state::<Host>()
            .indicator_confirmed
            .store(true, std::sync::atomic::Ordering::SeqCst);
    }
    tauri::async_runtime::spawn_blocking(move || configure(&app, enabled))
        .await
        .map_err(|_| TextError::contract())?
}
fn needs_poll(enabled: bool, diagnostics_until: Option<Instant>, now: Instant) -> bool {
    enabled || diagnostics_until.is_some_and(|until| now < until)
}
fn poll(app: &tauri::AppHandle) -> Result<(), TextError> {
    let host = app.state::<Host>();
    let Ok(_guard) = host.operation.try_lock() else {
        return Ok(());
    };
    let enabled = host.view.lock().map_err(|_| TextError::contract())?.enabled;
    // OFF idle hiçbir backend polling/model/mic çalıştırmaz.
    let monitoring = host
        .diagnostics_until
        .lock()
        .map_err(|_| TextError::contract())?;
    if !needs_poll(enabled, *monitoring, Instant::now()) {
        return Ok(());
    }
    drop(monitoring);
    // Host askıda/sleep kaldıysa eski lease yenilenmeden önce fail closed.
    let mut view = app.state::<Arc<Supervisor>>().wake_call(None)?;
    display(app, view.clone())?;
    if !view.enabled {
        return Ok(());
    }
    view = app
        .state::<Arc<Supervisor>>()
        .wake_heartbeat(category(&view) == "MİKROFON AÇIK")?;
    if let Some(event) = view.event_id.clone() {
        let mut pending = host.pending.lock().map_err(|_| TextError::contract())?;
        if pending.as_ref().is_none_or(|(id, _)| id != &event) {
            crate::focus_diagnostics::begin(app, &event)?;
            let (draft, chat, review) = app
                .state::<launcher::Host>()
                .model
                .lock()
                .map(|m| {
                    (
                        !m.draft.is_empty(),
                        m.pending.is_some(),
                        m.review_id.is_some(),
                    )
                })
                .map_err(|_| TextError::contract())?;
            let policy = launcher::focus_check(app);
            let reason = crate::focus_diagnostics::preflight_reason(draft, chat, review, &policy);
            crate::focus_diagnostics::record(app, "pre_open", reason, Some(policy.clone()), None)?;
            if reason != "clear" {
                crate::focus_diagnostics::record(
                    app,
                    "pre_open",
                    reason,
                    Some(policy),
                    Some((false, None, None)),
                )?;
                fail(app, "WAKE_FOCUS_PROTECTED");
                return Ok(());
            }
            *pending = Some((event.clone(), Instant::now()));
            launcher::request_show(app.clone());
            crate::focus_diagnostics::record(app, "show_requested", "clear", None, None)?;
        }
        if pending
            .as_ref()
            .is_some_and(|(_, at)| at.elapsed() > Duration::from_secs(5))
        {
            crate::focus_diagnostics::record(
                app,
                "rejected",
                "launcher_timeout",
                None,
                Some((false, None, None)),
            )?;
            fail(app, "WAKE_LAUNCHER_TIMEOUT");
            return Ok(());
        }
        let (ready, status) = app
            .state::<launcher::Host>()
            .model
            .lock()
            .map(|m| (m.show_ready(), m.show_status))
            .map_err(|_| TextError::contract())?;
        let window = app.get_webview_window("launcher");
        let reason = crate::focus_diagnostics::ready_reason(
            status,
            ready,
            window.is_some(),
            window
                .as_ref()
                .is_some_and(|w| w.is_visible().unwrap_or(false)),
            window
                .as_ref()
                .is_some_and(|w| w.is_focused().unwrap_or(false)),
        );
        if matches!(
            reason,
            "focus_request_failed" | "show_protected" | "show_failed"
        ) {
            crate::focus_diagnostics::record(
                app,
                "rejected",
                reason,
                None,
                Some((false, None, None)),
            )?;
            fail(
                app,
                if reason == "show_failed" {
                    "WAKE_LAUNCHER_OPEN_FAILED"
                } else {
                    "WAKE_FOCUS_PROTECTED"
                },
            );
            return Ok(());
        }
        if reason != "clear" {
            crate::focus_diagnostics::record(app, "waiting_ready", reason, None, None)?;
            return Ok(());
        }
        if let Some(window) = window {
            let policy = launcher::focus_check(app);
            if !policy.allowed() {
                crate::focus_diagnostics::record(
                    app,
                    "pre_capture",
                    policy.reason(),
                    Some(policy.clone()),
                    Some((false, None, None)),
                )?;
                fail(app, "WAKE_FOCUS_PROTECTED");
                return Ok(());
            }
            crate::focus_diagnostics::record(
                app,
                "pre_capture",
                "clear",
                Some(policy),
                Some((false, None, None)),
            )?;
            display(
                app,
                WakeView {
                    state: "CAPTURING_COMMAND".into(),
                    event_id: None,
                    ..view.clone()
                },
            )?;
            let launcher_ms = pending
                .as_ref()
                .map(|(_, at)| at.elapsed().as_secs_f64() * 1000.0)
                .unwrap_or(0.0);
            host.metrics
                .lock()
                .map_err(|_| TextError::contract())?
                .insert("wake_event_to_launcher_ms".into(), launcher_ms);
            let sup = app.state::<Arc<Supervisor>>();
            crate::focus_diagnostics::record(
                app,
                "pre_capture",
                "clear",
                None,
                Some((true, None, None)),
            )?;
            let capture_at = Instant::now();
            let capture =
                app.state::<Arc<Interaction>>()
                    .wake_start(sup.inner().as_ref(), &event, || {
                        window.is_focused().unwrap_or(false)
                    });
            host.metrics
                .lock()
                .map_err(|_| TextError::contract())?
                .insert(
                    "wake_capture_ipc_ms".into(),
                    capture_at.elapsed().as_secs_f64() * 1000.0,
                );
            match capture {
                Ok(v) if v.microphone_active => crate::focus_diagnostics::record(
                    app,
                    "capture_returned",
                    "capture_started",
                    None,
                    Some((true, Some(true), Some(true))),
                )?,
                Ok(v) => {
                    let lost = v.metrics.get("host_focus_cancelled") == Some(&1.0);
                    crate::focus_diagnostics::record(
                        app,
                        "capture_returned",
                        if lost {
                            "focus_lost_during_capture"
                        } else {
                            "cancelled_or_not_started"
                        },
                        None,
                        Some((true, Some(false), Some(false))),
                    )?;
                    fail(
                        app,
                        if lost {
                            "WAKE_FOCUS_PROTECTED"
                        } else {
                            "WAKE_CAPTURE_NOT_STARTED"
                        },
                    );
                    return Ok(());
                }
                Err(e) => {
                    let rejected = matches!(
                        e.error_code.as_str(),
                        "VOICE_BUSY"
                            | "VOICE_WORKER_BUSY"
                            | "VOICE_SESSION_STALE"
                            | "VOICE_SESSION_USED"
                    );
                    crate::focus_diagnostics::record(
                        app,
                        "capture_returned",
                        if rejected {
                            "capture_rejected"
                        } else {
                            "capture_uncertain"
                        },
                        None,
                        Some((true, if rejected { Some(false) } else { None }, None)),
                    )?;
                    fail(
                        app,
                        if rejected {
                            "WAKE_CAPTURE_REJECTED"
                        } else {
                            "WAKE_CAPTURE_UNCONFIRMED"
                        },
                    );
                    return Ok(());
                }
            }
            *pending = None;
        }
    } else {
        *host.pending.lock().map_err(|_| TextError::contract())? = None;
    }
    Ok(())
}
pub fn setup(app: &tauri::AppHandle) -> Result<(), Box<dyn std::error::Error>> {
    let status = MenuItem::with_id(app, "wake-state", "Mikrofon: KAPALI", false, None::<&str>)?;
    let start = MenuItem::with_id(
        app,
        "wake-start",
        "Dinlemeyi başlat (bu oturum)",
        true,
        None::<&str>,
    )?;
    let stop = MenuItem::with_id(app, "wake-stop", "Dinlemeyi durdur", true, None::<&str>)?;
    let main = MenuItem::with_id(app, "wake-main", "CAN ana pencere", true, None::<&str>)?;
    let launcher = MenuItem::with_id(app, "wake-launcher", "Launcher'ı aç", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "wake-exit", "CAN'dan çık", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&status, &start, &stop, &main, &launcher, &quit])?;
    TrayIconBuilder::with_id("nova-wake")
        .icon(icon("KAPALI"))
        .tooltip("CAN mikrofon: KAPALI")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "wake-start" | "wake-stop" => {
                let a = app.clone();
                let enabled = event.id.as_ref() == "wake-start";
                tauri::async_runtime::spawn_blocking(move || {
                    if enabled
                        && !a
                            .state::<Host>()
                            .indicator_confirmed
                            .load(std::sync::atomic::Ordering::SeqCst)
                    {
                        fail(&a, "WAKE_INDICATOR_CONFIRMATION");
                        if let Some(w) = a.get_webview_window("main") {
                            let _ = w.show();
                            let _ = w.set_focus();
                        }
                        return;
                    }
                    let _ = configure(&a, enabled);
                });
            }
            "wake-main" => {
                if let Some(w) = app.get_webview_window("main") {
                    let _ = w.unminimize();
                    let _ = w.show();
                    let _ = w.set_focus();
                }
            }
            "wake-launcher" => launcher::request_show(app.clone()),
            "wake-exit" => exit(app.clone()),
            _ => {}
        })
        .build(app)?;
    *app.state::<Host>()
        .status_item
        .lock()
        .unwrap_or_else(|e| e.into_inner()) = Some(status);
    let a = app.clone();
    std::thread::spawn(move || {
        while !a
            .state::<launcher::Host>()
            .closing
            .load(std::sync::atomic::Ordering::SeqCst)
        {
            std::thread::sleep(Duration::from_millis(250));
            if poll(&a).is_err() {
                fail(&a, "WAKE_HOST_ERROR");
            }
        }
    });
    Ok(())
}

fn shutdown_failed(result: Result<WakeView, TextError>, required: bool) -> bool {
    match result {
        Ok(view) => view.cleanup.as_ref().is_some_and(|c| !c.successful),
        Err(_) => required,
    }
}
pub fn exit(app: tauri::AppHandle) {
    if app
        .state::<launcher::Host>()
        .closing
        .swap(true, std::sync::atomic::Ordering::SeqCst)
    {
        return;
    }
    tauri::async_runtime::spawn_blocking(move || {
        let required = app
            .state::<Host>()
            .view
            .lock()
            .map(|v| v.enabled)
            .unwrap_or(true);
        let supervisor = app.state::<Arc<Supervisor>>();
        let failed = shutdown_failed(supervisor.wake_call(Some("disable")), required);
        supervisor.stop();
        if failed {
            eprintln!("WAKE_SHUTDOWN_FAILED: wake cleanup doğrulanamadı; uygulama exit 1.");
        }
        app.exit(if failed { 1 } else { 0 });
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn off_calibration_refresh_preserves_error_metrics_and_does_not_enable() {
        let mut cached = WakeView {
            state: "ERROR".into(),
            error_code: Some("WAKE_FOCUS_PROTECTED".into()),
            ..Default::default()
        };
        cached.metrics.insert("existing_ms".into(), 3.0);
        let observed = WakeView {
            enabled: true,
            state: "LISTENING_FOR_WAKE_WORD".into(),
            calibration: Some(
                serde_json::from_value(
                    serde_json::json!({"version":1,"dropped":0,"failures":0,"events":[]}),
                )
                .unwrap(),
            ),
            ..Default::default()
        };
        merge_calibration(&mut cached, observed);
        assert!(!cached.enabled);
        assert_eq!(cached.state, "ERROR");
        assert_eq!(cached.error_code.as_deref(), Some("WAKE_FOCUS_PROTECTED"));
        assert_eq!(cached.metrics["existing_ms"], 3.0);
        assert!(cached.calibration.is_some());
    }
    #[test]
    fn readonly_backend_refresh_cannot_erase_local_focus_failure() {
        let host = Host::default();
        *host.local_error.lock().unwrap() = Some("WAKE_FOCUS_PROTECTED".into());
        let mut view = WakeView::default();
        host.retain_local_error(&mut view).unwrap();
        assert_eq!(view.error_code.as_deref(), Some("WAKE_FOCUS_PROTECTED"));
        assert!(!view.enabled);
        view.error_code = Some("WAKE_MEMORY_PRESSURE".into());
        host.retain_local_error(&mut view).unwrap();
        assert_eq!(view.error_code.as_deref(), Some("WAKE_MEMORY_PRESSURE"));
    }
    fn pressure_fixture() -> serde_json::Value {
        serde_json::json!({"utc_ms":1,"trigger":"enabled_tick","measurement":"system_available_mib",
            "available_mib":180.0,"threshold_mib":192,"samples_required":1,"previous_wake_state":"PROCESSING",
            "current_wake_state":"ERROR","voice_state":"processing","tts_requested":true,
            "playback_started":false,"playback_finished":false,"microphone_owner_before":"none","microphone_owner_after":"none",
            "cooldown_remaining_ms":800.0,"automatic_retry":false,"armed_before":false,"wake_worker_was_present":false,
            "resources_before":null,"resources_after":null,"cleanup":null,"recent_samples":[],"recovery_samples":[]})
    }
    #[test]
    fn bounded_memory_diagnostic_has_no_arbitrary_payload_or_auto_retry() {
        let v = pressure_fixture();
        let diagnostic: MemoryPressure = serde_json::from_value(v.clone()).unwrap();
        assert!(diagnostic.valid());
        let mut bad = v.clone();
        bad["transcript"] = "private".into();
        assert!(serde_json::from_value::<MemoryPressure>(bad).is_err());
        let mut bad = v.clone();
        bad["automatic_retry"] = true.into();
        assert!(!serde_json::from_value::<MemoryPressure>(bad)
            .unwrap()
            .valid());
        let mut bad = v;
        bad["recovery_samples"]=serde_json::json!((0..11).map(|_|serde_json::json!({"utc_ms":1,"available_mib":1000.0,"wake_state":"ERROR","voice_state":"idle"})).collect::<Vec<_>>());
        assert!(!serde_json::from_value::<MemoryPressure>(bad)
            .unwrap()
            .valid());
    }
    #[test]
    fn off_memory_monitoring_expires_without_rearming_capture() {
        let now = Instant::now();
        assert!(!needs_poll(false, None, now));
        assert!(needs_poll(false, Some(now + Duration::from_secs(12)), now));
        assert!(!needs_poll(false, Some(now), now));
        assert!(needs_poll(true, None, now));
    }
    #[test]
    fn default_off_and_distinct_indicators() {
        let mut v = WakeView::default();
        assert_eq!(category(&v), "KAPALI");
        v.enabled = true;
        v.state = "LISTENING_FOR_WAKE_WORD".into();
        assert_eq!(category(&v), "MİKROFON AÇIK");
        v.state = "SPEAKING".into();
        assert_eq!(category(&v), "DURAKLATILDI");
        v.enabled = false;
        v.state = "ERROR".into();
        assert_eq!(category(&v), "HATA");
    }
    #[test]
    fn invalid_cleanup_and_event_rejected() {
        let v = WakeView {
            cleanup: Some(Cleanup {
                exit_code: Some(3221225477),
                forced: false,
                shutdown_ack: true,
                successful: true,
            }),
            ..Default::default()
        };
        assert!(v.validate().is_err());
        let v = WakeView {
            event_id: Some("invalid".into()),
            ..Default::default()
        };
        assert!(v.validate().is_err());
    }
    #[test]
    fn renderer_capability_does_not_grant_wake_handoff_or_tray_control() {
        let main: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/main.json")).unwrap();
        let launcher: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/launcher.json")).unwrap();
        assert!(main["permissions"]
            .as_array()
            .unwrap()
            .iter()
            .any(|p| p == "allow-wake-configure"));
        assert!(!launcher["permissions"]
            .as_array()
            .unwrap()
            .iter()
            .any(|p| p == "allow-wake-configure"));
        for p in launcher["permissions"].as_array().unwrap() {
            let s = p.as_str().unwrap();
            assert!(
                !s.starts_with("core:tray")
                    && !s.starts_with("core:menu")
                    && s != "allow-wake-capture"
            );
        }
    }
    #[test]
    fn app_exit_does_not_label_failed_cleanup_success() {
        assert!(!shutdown_failed(Ok(WakeView::default()), false));
        assert!(shutdown_failed(Err(TextError::contract()), true));
        let v = WakeView {
            cleanup: Some(Cleanup {
                exit_code: Some(3221225477),
                forced: false,
                shutdown_ack: false,
                successful: false,
            }),
            ..Default::default()
        };
        assert!(shutdown_failed(Ok(v), true));
    }
}
