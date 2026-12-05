//! Dar pencere yönetimi. Renderer URL/label/komut satırı seçemez.
use crate::{backend::Supervisor, interaction::Interaction, tasks::TaskStatus, text::TextError};
use serde::{Deserialize, Serialize};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tauri::{Emitter, Manager};
use tauri_plugin_global_shortcut::{Code, GlobalShortcutExt, Modifiers, Shortcut, ShortcutState};

#[derive(Clone, Copy, Default, Debug, Serialize, Deserialize, PartialEq, Eq)]
#[serde(rename_all = "snake_case")]
pub enum ShowStatus {
    #[default]
    Idle,
    Requested,
    Created,
    FocusRequested,
    Ready,
    Protected,
    ShowFailed,
    FocusFailed,
    Hidden,
    TimedOut,
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FocusCheck {
    pub capture_active: bool,
    pub approval_checked: bool,
    pub approval_pending: Option<bool>,
}
impl FocusCheck {
    pub fn allowed(&self) -> bool {
        focus_allowed(self.capture_active, self.approval_pending)
    }
    pub fn reason(&self) -> &'static str {
        if self.capture_active {
            "voice_capture_active"
        } else if self.approval_pending == Some(true) {
            "approval_pending"
        } else if self.approval_pending.is_none() {
            "approval_unknown"
        } else {
            "clear"
        }
    }
}

#[derive(Default)]
pub struct Model {
    pub draft: String,
    pub review_id: Option<String>,
    pub review_draft: String,
    pub pending: Option<String>,
    pub reply: Option<serde_json::Value>,
    pub submitted: String,
    pub handoff: Option<Handoff>,
    pub hidden: Option<Instant>,
    pub creating: bool,
    pub reopen_after_cleanup: bool,
    pub requested: Option<Instant>,
    pub last_show: Option<Instant>,
    pub acknowledged: Option<Instant>,
    pub show_status: ShowStatus,
    pub last_focus_check: Option<FocusCheck>,
    pub last_focus_stage: Option<&'static str>,
    pub last_open_ms: Option<f64>,
    pub lifecycle: Lifecycle,
    pub error: Option<&'static str>,
}
impl Model {
    pub fn same_show(&self, request: Option<Instant>) -> bool {
        request.is_some()
            && self.last_show == request
            && !matches!(
                self.show_status,
                ShowStatus::Hidden | ShowStatus::TimedOut | ShowStatus::Idle
            )
    }
    fn note_progress(&mut self, request: Option<Instant>, status: ShowStatus) {
        if self.same_show(request)
            && (self.acknowledged.is_none() || self.acknowledged != request)
            && matches!(
                self.show_status,
                ShowStatus::Requested | ShowStatus::Created | ShowStatus::FocusRequested
            )
        {
            self.show_status = status;
        }
    }
    pub fn show_ready(&self) -> bool {
        !self.creating
            && self.requested.is_none()
            && self.show_status == ShowStatus::Ready
            && self.last_show.is_some()
            && self.last_show == self.acknowledged
    }
    pub fn acknowledge(&mut self, request: Option<Instant>) -> bool {
        if !self.ready_for(request)
            || !matches!(
                self.show_status,
                ShowStatus::Requested | ShowStatus::Created | ShowStatus::FocusRequested
            )
        {
            return false;
        }
        self.acknowledged = request;
        self.show_status = ShowStatus::Ready;
        true
    }
    pub fn consume_review(&mut self, id: &str) {
        if self.review_id.as_deref() == Some(id) {
            self.review_id = None;
            self.review_draft.clear();
        }
    }
    pub fn save_draft(&mut self, draft: String, id: Option<String>, review: String, current: bool) {
        self.draft = draft;
        if current {
            self.review_id = id;
            self.review_draft = review;
        }
    }
    pub fn ready_for(&self, request: Option<Instant>) -> bool {
        request.is_some() && self.requested == request
    }
    pub fn backend_reset(&mut self) {
        if self.draft.is_empty() && self.review_id.is_some() {
            self.draft = self.review_draft.clone();
        }
        self.pending = None;
        self.reply = None;
        self.submitted.clear();
        self.review_id = None;
        self.review_draft.clear();
        self.handoff = None;
        self.error=Some("Backend yenilendi. Önceki yanıtın sonucu belirsiz olabilir; otomatik tekrar yapılmadı. Korunan taslağı yeniden inceleyin.");
    }
    pub fn shortcut_registration(&mut self, success: bool) {
        if !success {
            self.error=Some("Ctrl+Alt+Space kaydedilemedi; başka uygulamayla çakışabilir. Ana penceredeki düğmeyi kullanın.");
        }
    }
    pub fn begin_show(&mut self, now: Instant) -> bool {
        if self.creating {
            if self.requested.is_none() {
                self.reopen_after_cleanup = true;
            }
            return false;
        }
        if self.requested.is_some() {
            return false;
        }
        self.creating = true;
        self.requested = Some(now);
        self.last_show = Some(now);
        self.acknowledged = None;
        self.show_status = ShowStatus::Requested;
        self.last_focus_check = None;
        self.last_focus_stage = None;
        true
    }
    pub fn disposable(&self, voice: bool, now: Instant) -> bool {
        !self.creating
            && !voice
            && self.draft.is_empty()
            && self.pending.is_none()
            && self
                .hidden
                .is_some_and(|t| now.saturating_duration_since(t) >= Duration::from_secs(60))
    }
}
#[derive(Default)]
pub struct Host {
    pub model: Mutex<Model>,
    pub closing: AtomicBool,
    pub shortcut_down: AtomicBool,
}
impl Host {
    pub fn shortcut_event(&self, pressed: bool) -> bool {
        if pressed {
            !self.shortcut_down.swap(true, Ordering::SeqCst)
        } else {
            self.shortcut_down.store(false, Ordering::SeqCst);
            false
        }
    }
}
#[derive(Clone, Serialize, Deserialize)]
pub struct Handoff {
    pub text: String,
    pub routing: Option<crate::routing::RoutingDecision>,
    pub review_id: Option<String>,
    pub review_draft: String,
}
#[derive(Serialize)]
pub struct Snapshot {
    draft: String,
    review_id: Option<String>,
    review_draft: String,
    pending: Option<String>,
    reply: Option<serde_json::Value>,
    submitted: String,
    visible: bool,
    error: Option<&'static str>,
    last_open_ms: Option<f64>,
    lifecycle: Lifecycle,
}
#[derive(Default, Clone, Serialize)]
pub struct Lifecycle {
    created: u32,
    destroyed: u32,
    last_create_ms: Option<f64>,
    last_destroy_ms: Option<f64>,
}

fn destroy_launcher(app: &tauri::AppHandle) -> Result<(), TextError> {
    if let Some(window) = app.get_webview_window("launcher") {
        let start = Instant::now();
        window.destroy().map_err(|_| TextError::contract())?;
        while app.get_webview_window("launcher").is_some()
            && start.elapsed() < Duration::from_secs(1)
        {
            std::thread::sleep(Duration::from_millis(10));
        }
        if app.get_webview_window("launcher").is_some() {
            return Err(TextError::local(
                "WINDOW_BUSY",
                "Launcher penceresinin kapanışı bekleniyor.",
            ));
        }
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        m.lifecycle.destroyed = m.lifecycle.destroyed.saturating_add(1);
        m.lifecycle.last_destroy_ms = Some(start.elapsed().as_secs_f64() * 1000.0);
    }
    Ok(())
}
fn only(window: &tauri::WebviewWindow, label: &str) -> Result<(), TextError> {
    if window.label() == label {
        Ok(())
    } else {
        Err(TextError::contract())
    }
}
pub(crate) fn focus_check(app: &tauri::AppHandle) -> FocusCheck {
    if app.state::<Arc<Interaction>>().capturing() {
        return FocusCheck {
            capture_active: true,
            approval_checked: false,
            approval_pending: None,
        };
    }
    let sup = app.state::<Arc<Supervisor>>();
    // Bağlantı/onay durumu doğrulanamıyorsa fail closed; main taskbar erişimi kalır.
    let mut pending = Some(false);
    for result in [sup.list_windows_tasks(), sup.list_tasks()] {
        match result {
            Ok(list) => {
                if list
                    .tasks
                    .iter()
                    .any(|t| matches!(t.status, TaskStatus::AwaitingApproval))
                {
                    pending = Some(true);
                    break;
                }
            }
            Err(_) => {
                pending = None;
                break;
            }
        }
    }
    FocusCheck {
        capture_active: false,
        approval_checked: true,
        approval_pending: pending,
    }
}
fn focus_allowed(capturing: bool, pending: Option<bool>) -> bool {
    !capturing && pending == Some(false)
}
pub fn position(work: (i32, i32, u32, u32), size: (u32, u32), scale: f64) -> (i32, i32) {
    let (x, y, w, h) = work;
    let (ww, wh) = size;
    let gap = (48.0 * scale).round() as i64;
    let px = x as i64 + (w as i64 - ww as i64) / 2;
    let py = y as i64 + h as i64 - wh as i64 - gap;
    (
        px.clamp(x as i64, x as i64 + (w.saturating_sub(ww)) as i64) as i32,
        py.clamp(y as i64, y as i64 + (h.saturating_sub(wh)) as i64) as i32,
    )
}
fn place(app: &tauri::AppHandle, window: &tauri::WebviewWindow) -> Result<(), tauri::Error> {
    let monitor = app
        .cursor_position()
        .ok()
        .and_then(|p| app.monitor_from_point(p.x, p.y).ok().flatten())
        .or_else(|| {
            app.get_webview_window("main")
                .and_then(|w| w.current_monitor().ok().flatten())
        })
        .or(app.primary_monitor()?);
    if let Some(m) = monitor {
        let work = m.work_area();
        let scale = m.scale_factor();
        let width = (560.0 * scale)
            .min(work.size.width as f64 - 32.0 * scale)
            .max(1.0) as u32;
        let height = (410.0 * scale)
            .min(work.size.height as f64 - 64.0 * scale)
            .max(1.0) as u32;
        window.set_min_size(Some(tauri::PhysicalSize::new(
            width.min((300.0 * scale) as u32),
            height.min((180.0 * scale) as u32),
        )))?;
        window.set_max_size(Some(tauri::PhysicalSize::new(
            work.size.width.saturating_sub((32.0 * scale) as u32).max(1),
            work.size
                .height
                .saturating_sub((64.0 * scale) as u32)
                .max(1),
        )))?;
        window.set_size(tauri::PhysicalSize::new(width, height))?;
        let actual = window.outer_size()?;
        let (x, y) = position(
            (
                work.position.x,
                work.position.y,
                work.size.width,
                work.size.height,
            ),
            (actual.width, actual.height),
            scale,
        );
        window.set_position(tauri::PhysicalPosition::new(x, y))?;
    }
    Ok(())
}
pub fn request_show(app: tauri::AppHandle) {
    if app.state::<Host>().closing.load(Ordering::SeqCst) {
        return;
    }
    let request = {
        let host = app.state::<Host>();
        let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
        if !m.begin_show(Instant::now()) {
            return;
        }
        m.requested
    };
    tauri::async_runtime::spawn(async move {
        let policy = tauri::async_runtime::spawn_blocking({
            let a = app.clone();
            move || focus_check(&a)
        })
        .await
        .unwrap_or(FocusCheck {
            capture_active: false,
            approval_checked: true,
            approval_pending: None,
        });
        {
            let host = app.state::<Host>();
            let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
            if !m.same_show(request) || host.closing.load(Ordering::SeqCst) {
                return;
            }
            if matches!(
                m.show_status,
                ShowStatus::Protected | ShowStatus::ShowFailed | ShowStatus::FocusFailed
            ) {
                m.creating = false;
                return;
            }
            m.last_focus_check = Some(policy.clone());
            m.last_focus_stage = Some("native_show");
        }
        if !policy.allowed() {
            let host = app.state::<Host>();
            let mut model = host.model.lock().unwrap_or_else(|e| e.into_inner());
            model.creating = false;
            model.requested = None;
            model.show_status = ShowStatus::Protected;
            model.error = Some(
                "Odak korundu: mikrofon, onay veya bağlantı durumunu ana pencerede kontrol edin.",
            );
            return;
        }
        {
            let host = app.state::<Host>();
            let mut model = host.model.lock().unwrap_or_else(|e| e.into_inner());
            model.hidden = None;
        }
        let result = (|| -> Result<(), tauri::Error> {
            if let Some(window) = app.get_webview_window("launcher") {
                place(&app, &window)?;
                window.show()?;
                window.set_focus().inspect_err(|_| {
                    let host = app.state::<Host>();
                    let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
                    if m.same_show(request) {
                        m.show_status = ShowStatus::FocusFailed;
                    }
                })?;
                app.state::<Host>()
                    .model
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .note_progress(request, ShowStatus::FocusRequested);
                window.emit("nova-launcher-visible", true)?;
            } else {
                let start = Instant::now();
                tauri::WebviewWindowBuilder::new(
                    &app,
                    "launcher",
                    tauri::WebviewUrl::App("index.html".into()),
                )
                .title("NOVA · Hızlı erişim")
                .inner_size(560.0, 410.0)
                .min_inner_size(300.0, 180.0)
                .visible(false)
                .always_on_top(false)
                .skip_taskbar(true)
                .build()?;
                let host = app.state::<Host>();
                let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
                m.lifecycle.created = m.lifecycle.created.saturating_add(1);
                m.lifecycle.last_create_ms = Some(start.elapsed().as_secs_f64() * 1000.0);
                m.note_progress(request, ShowStatus::Created);
            }
            Ok(())
        })();
        let host = app.state::<Host>();
        let mut model = host.model.lock().unwrap_or_else(|e| e.into_inner());
        if !model.same_show(request) {
            return;
        }
        model.creating = false;
        if result.is_err() {
            if model.show_status != ShowStatus::FocusFailed {
                model.show_status = ShowStatus::ShowFailed;
            }
            model.requested = None;
            model.error = Some("Launcher açılamadı. Ana pencereyi kullanın.");
        }
    });
}
pub fn hide(app: tauri::AppHandle) {
    {
        let host = app.state::<Host>();
        let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
        if m.creating && m.requested.is_none() {
            return;
        }
        m.creating = true;
        m.requested = None;
        m.acknowledged = None;
        m.show_status = ShowStatus::Hidden;
    }
    tauri::async_runtime::spawn(async move {
        let a = app.clone();
        let cleaned = tauri::async_runtime::spawn_blocking(move || {
            a.state::<Arc<Interaction>>()
                .hide(a.state::<Arc<Supervisor>>().inner().as_ref(), "launcher")
        })
        .await;
        if !matches!(cleaned, Ok(Ok(()))) {
            let host = app.state::<Host>();
            let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
            m.creating = false;
            m.reopen_after_cleanup = false;
            m.error = Some("Mikrofonun kapandığı doğrulanamadı; pencere açık tutuldu.");
            return;
        }
        if let Some(w) = app.get_webview_window("launcher") {
            let _ = w.emit("nova-launcher-visible", false);
            if w.hide().is_ok() {
                app.state::<Host>()
                    .model
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .hidden = Some(Instant::now());
            }
        }
        let reopen = {
            let host = app.state::<Host>();
            let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
            m.creating = false;
            std::mem::take(&mut m.reopen_after_cleanup)
        };
        if reopen {
            request_show(app);
        }
    });
}
#[tauri::command]
pub fn launcher_snapshot(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
) -> Result<Snapshot, TextError> {
    crate::interaction::caller(window.label())?;
    let host = app.state::<Host>();
    let m = host.model.lock().map_err(|_| TextError::contract())?;
    let launcher = window.label() == "launcher";
    Ok(Snapshot {
        draft: if launcher {
            m.draft.clone()
        } else {
            String::new()
        },
        review_id: if launcher { m.review_id.clone() } else { None },
        review_draft: if launcher {
            m.review_draft.clone()
        } else {
            String::new()
        },
        pending: if launcher { m.pending.clone() } else { None },
        reply: if launcher { m.reply.clone() } else { None },
        submitted: if launcher {
            m.submitted.clone()
        } else {
            String::new()
        },
        visible: window.is_visible().unwrap_or(false),
        error: m.error,
        last_open_ms: m.last_open_ms,
        lifecycle: m.lifecycle.clone(),
    })
}
#[tauri::command]
pub fn launcher_show(window: tauri::WebviewWindow, app: tauri::AppHandle) -> Result<(), TextError> {
    only(&window, "main")?;
    request_show(app);
    Ok(())
}
#[tauri::command]
pub fn launcher_hide(window: tauri::WebviewWindow, app: tauri::AppHandle) -> Result<(), TextError> {
    only(&window, "launcher")?;
    hide(app);
    Ok(())
}
#[tauri::command]
pub async fn launcher_ready(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
) -> Result<(), TextError> {
    only(&window, "launcher")?;
    let request = app
        .state::<Host>()
        .model
        .lock()
        .map_err(|_| TextError::contract())?
        .requested;
    if request.is_none() {
        return Ok(());
    }
    let policy = tauri::async_runtime::spawn_blocking({
        let a = app.clone();
        move || focus_check(&a)
    })
    .await
    .unwrap_or(FocusCheck {
        capture_active: false,
        approval_checked: true,
        approval_pending: None,
    });
    {
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        if m.ready_for(request) {
            m.last_focus_check = Some(policy.clone());
            m.last_focus_stage = Some("renderer_ready");
        }
    }
    if !policy.allowed() {
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        if m.ready_for(request) {
            m.show_status = ShowStatus::Protected;
        }
        return Err(TextError::local(
            "FOCUS_PROTECTED",
            "Ana pencerenin odağı korunuyor.",
        ));
    }
    if !app
        .state::<Host>()
        .model
        .lock()
        .map_err(|_| TextError::contract())?
        .ready_for(request)
        || app.state::<Host>().closing.load(Ordering::SeqCst)
    {
        return Ok(());
    }
    // Warm show zaten host'ta yapıldı; geç ready hide'ı tersine çevirmemeli.
    if !window.is_visible().unwrap_or(false) {
        if place(&app, &window).and_then(|_| window.show()).is_err() {
            let host = app.state::<Host>();
            let mut m = host.model.lock().map_err(|_| TextError::contract())?;
            if m.ready_for(request) {
                m.show_status = ShowStatus::ShowFailed;
                m.requested = None;
            }
            return Err(TextError::local(
                "LAUNCHER_SHOW_FAILED",
                "Launcher gösterilemedi; mikrofon açılmadı.",
            ));
        }
        window.set_focus().map_err(|_| {
            app.state::<Host>()
                .model
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .show_status = ShowStatus::FocusFailed;
            TextError::contract()
        })?;
    }
    if !window.is_visible().unwrap_or(false) || !window.is_focused().unwrap_or(false) {
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        if m.ready_for(request) {
            m.show_status = ShowStatus::FocusFailed;
            m.requested = None;
        }
        return Err(TextError::local(
            "FOCUS_PROTECTED",
            "Launcher odağı doğrulanamadı; mikrofon açılmadı.",
        ));
    }
    let host = app.state::<Host>();
    let mut m = host.model.lock().map_err(|_| TextError::contract())?;
    if !m.acknowledge(request) {
        return Ok(());
    }
    if let Some(start) = m.requested.take() {
        m.last_open_ms = Some(start.elapsed().as_secs_f64() * 1000.0);
    }
    m.hidden = None;
    Ok(())
}
#[tauri::command]
pub fn launcher_save(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    draft: String,
    review_id: Option<String>,
    review_draft: String,
) -> Result<(), TextError> {
    only(&window, "launcher")?;
    if draft.chars().count() > 1024 || review_draft.chars().count() > 1024 {
        return Err(TextError::contract());
    }
    if let Some(id) = &review_id {
        crate::tasks::identifier(id)?;
    }
    app.state::<Arc<Interaction>>()
        .save_review("launcher", review_id.as_deref(), |current| {
            app.state::<Host>()
                .model
                .lock()
                .map_err(|_| TextError::contract())?
                .save_draft(draft, review_id.clone(), review_draft, current);
            Ok(())
        })
}
#[tauri::command]
pub async fn launcher_chat(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    request_id: String,
    text: String,
) -> Result<crate::chat::ChatReply, TextError> {
    only(&window, "launcher")?;
    if !window.is_visible().unwrap_or(false)
        || !window.is_focused().unwrap_or(false)
        || app.state::<Host>().closing.load(Ordering::SeqCst)
    {
        return Err(TextError::local(
            "CHAT_BUSY",
            "Mesaj göndermek için launcher'a dönün.",
        ));
    }
    crate::tasks::identifier(&request_id)?;
    crate::text::validate_input(&text)?;
    {
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        if m.pending.is_some() {
            return Err(TextError::local("CHAT_BUSY", "Önceki yanıt bekleniyor."));
        }
        m.submitted = text.clone();
        m.pending = Some(request_id.clone());
    }
    let a = app.clone();
    let id = request_id.clone();
    let result = tauri::async_runtime::spawn_blocking(move || {
        a.state::<Arc<Supervisor>>().start_chat(&id, &text)
    })
    .await
    .map_err(|_| TextError::contract())?;
    match result {
        Ok(reply) => {
            store_reply(&app, &reply)?;
            Ok(reply)
        }
        Err(e) => {
            // Belirsiz transport hatasında pending kimlik korunur, yeni ücretli istek yok.
            if matches!(
                e.error_code.as_str(),
                "CHAT_BUSY"
                    | "PROVIDER_DISABLED"
                    | "BUDGET_EXHAUSTED"
                    | "ARITHMETIC_INVALID"
                    | "ARITHMETIC_DIVISION_BY_ZERO"
                    | "ARITHMETIC_LIMIT"
                    | "TEXT_EMPTY"
                    | "TEXT_TOO_LONG"
                    | "TEXT_INVALID"
                    | "BUDGET_INVALID"
                    | "PRICING_INVALID"
                    | "CONTEXT_LIMIT"
            ) {
                app.state::<Host>()
                    .model
                    .lock()
                    .map_err(|_| TextError::contract())?
                    .pending = None;
            }
            Err(e)
        }
    }
}
fn store_reply(app: &tauri::AppHandle, reply: &crate::chat::ChatReply) -> Result<(), TextError> {
    let host = app.state::<Host>();
    let mut m = host.model.lock().map_err(|_| TextError::contract())?;
    m.reply = Some(serde_json::to_value(reply).map_err(|_| TextError::contract())?);
    if !matches!(reply.status, crate::chat::ChatStatus::Running) {
        m.pending = None;
    }
    Ok(())
}
#[tauri::command]
pub async fn launcher_poll(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    request_id: String,
) -> Result<crate::chat::ChatReply, TextError> {
    only(&window, "launcher")?;
    {
        let host = app.state::<Host>();
        let m = host.model.lock().map_err(|_| TextError::contract())?;
        if m.pending.as_deref() != Some(&request_id) {
            return Err(TextError::contract());
        }
    }
    let a = app.clone();
    let reply = tauri::async_runtime::spawn_blocking(move || {
        a.state::<Arc<Supervisor>>().poll_chat(&request_id, false)
    })
    .await
    .map_err(|_| TextError::contract())??;
    store_reply(&app, &reply)?;
    Ok(reply)
}
#[tauri::command]
pub async fn launcher_main(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    text: String,
    routing: Option<crate::routing::RoutingDecision>,
) -> Result<(), TextError> {
    only(&window, "launcher")?;
    if text.chars().count() > 1024 {
        return Err(TextError::contract());
    }
    if let Some(route) = &routing {
        route.validate()?;
        if !matches!(
            route,
            crate::routing::RoutingDecision::ToolRequest { .. }
                | crate::routing::RoutingDecision::PlanProposal { .. }
        ) {
            return Err(TextError::contract());
        }
    }
    if app.state::<Arc<Interaction>>().capturing() {
        return Err(TextError::local("VOICE_BUSY", "Önce kaydı bitirin."));
    }
    let a = app.clone();
    tauri::async_runtime::spawn_blocking(move || review_handoff_with_route(&a, text, routing))
        .await
        .map_err(|_| TextError::contract())??;
    if let Some(main) = app.get_webview_window("main") {
        let _ = main.unminimize();
        main.show().map_err(|_| TextError::contract())?;
        main.set_focus().map_err(|_| TextError::contract())?;
    }
    Ok(())
}
fn review_handoff(app: &tauri::AppHandle, text: String) -> Result<(), TextError> {
    review_handoff_with_route(app, text, None)
}
fn review_handoff_with_route(
    app: &tauri::AppHandle,
    text: String,
    routing: Option<crate::routing::RoutingDecision>,
) -> Result<(), TextError> {
    let gate = app.state::<Arc<Interaction>>();
    let sup = app.state::<Arc<Supervisor>>();
    let review_id = gate.recover_review(sup.inner().as_ref())?;
    let raw = if review_id.is_some() {
        gate.status(sup.inner().as_ref(), "main")?.transcript
    } else {
        String::new()
    };
    if !text.is_empty() || review_id.is_some() {
        let host = app.state::<Host>();
        let mut m = host.model.lock().map_err(|_| TextError::contract())?;
        let edited = if m.review_id == review_id && review_id.is_some() {
            m.review_draft.clone()
        } else {
            raw
        };
        m.handoff = Some(Handoff {
            text,
            routing,
            review_id,
            review_draft: edited,
        });
    }
    Ok(())
}
#[tauri::command]
pub fn launcher_handoff(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
) -> Result<Option<Handoff>, TextError> {
    only(&window, "main")?;
    Ok(app
        .state::<Host>()
        .model
        .lock()
        .map_err(|_| TextError::contract())?
        .handoff
        .take())
}

#[tauri::command]
pub async fn launcher_recover(
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
) -> Result<(), TextError> {
    only(&window, "main")?;
    let a = app.clone();
    tauri::async_runtime::spawn_blocking(move || -> Result<(), TextError> {
        let gate = a.state::<Arc<Interaction>>();
        let sup = a.state::<Arc<Supervisor>>();
        gate.hide(sup.inner().as_ref(), "launcher")?;
        review_handoff(&a, String::new())?;
        if gate.active(Some("launcher")) {
            return Err(TextError::local(
                "VOICE_BUSY",
                "Ses worker'ı kapanıyor; kısa süre sonra tekrar deneyin.",
            ));
        }
        {
            let host = a.state::<Host>();
            let mut m = host.model.lock().map_err(|_| TextError::contract())?;
            if m.creating {
                return Err(TextError::contract());
            }
            m.creating = true;
            m.requested = None;
        }
        let destroyed = destroy_launcher(&a);
        {
            let host = a.state::<Host>();
            let mut m = host.model.lock().map_err(|_| TextError::contract())?;
            m.creating = false;
            m.reopen_after_cleanup = false;
        }
        destroyed?;
        a.state::<Host>()
            .model
            .lock()
            .map_err(|_| TextError::contract())?
            .error = None;
        Ok(())
    })
    .await
    .map_err(|_| TextError::contract())??;
    request_show(app);
    Ok(())
}

pub fn clamp_window(window: &tauri::Window) {
    let Ok(Some(m)) = window.current_monitor() else {
        return;
    };
    let work = m.work_area();
    let (Ok(size), Ok(pos)) = (window.outer_size(), window.outer_position()) else {
        return;
    };
    let x = pos.x.clamp(
        work.position.x,
        work.position.x + work.size.width.saturating_sub(size.width) as i32,
    );
    let y = pos.y.clamp(
        work.position.y,
        work.position.y + work.size.height.saturating_sub(size.height) as i32,
    );
    if (x, y) != (pos.x, pos.y) {
        let _ = window.set_position(tauri::PhysicalPosition::new(x, y));
    }
}

pub fn setup(app: &tauri::AppHandle) {
    let shortcut = Shortcut::new(Some(Modifiers::CONTROL | Modifiers::ALT), Code::Space);
    let registered = app
        .global_shortcut()
        .on_shortcut(shortcut, |app, _, event| {
            let host = app.state::<Host>();
            if host.shortcut_event(event.state == ShortcutState::Pressed) {
                request_show(app.clone());
            }
        });
    app.state::<Host>()
        .model
        .lock()
        .unwrap_or_else(|e| e.into_inner())
        .shortcut_registration(registered.is_ok());
    let a = app.clone();
    std::thread::spawn(move || loop {
        std::thread::sleep(Duration::from_secs(1));
        if a.state::<Host>().closing.load(Ordering::SeqCst) {
            break;
        }
        let gate = a.state::<Arc<Interaction>>();
        let sup = a.state::<Arc<Supervisor>>();
        for owner in ["main", "launcher"] {
            let _ = gate.cancel_capture(sup.inner().as_ref(), owner, true);
        }
        if gate.active(None) {
            gate.refresh(sup.inner().as_ref());
        }
        let dispose = gate.with_owner_active("launcher", |active| {
            a.state::<Host>()
                .model
                .lock()
                .map(|mut m| {
                    if m.disposable(active, Instant::now()) {
                        m.creating = true;
                        m.hidden = None;
                        true
                    } else {
                        false
                    }
                })
                .unwrap_or(false)
        });
        if dispose {
            if destroy_launcher(&a).is_err() {
                a.state::<Host>()
                    .model
                    .lock()
                    .unwrap_or_else(|e| e.into_inner())
                    .error =
                    Some("Launcher kapanışı tamamlanamadı. Ana pencereden kurtarmayı deneyin.");
            }
            let reopen = {
                let host = a.state::<Host>();
                let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
                m.creating = false;
                std::mem::take(&mut m.reopen_after_cleanup)
            };
            if reopen {
                request_show(a.clone());
            }
        }
        {
            let host = a.state::<Host>();
            let mut m = host.model.lock().unwrap_or_else(|e| e.into_inner());
            if m.requested
                .is_some_and(|t| t.elapsed() > Duration::from_secs(5))
            {
                m.requested = None;
                m.show_status = ShowStatus::TimedOut;
                m.error=Some("Launcher renderer'ı yanıt vermedi. Ana pencereden Launcher'ı kurtar seçeneğini kullanın.");
            }
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn consumed_review_does_not_block_next_wake_or_reappear_from_late_save() {
        let mut m = Model {
            review_id: Some("a".into()),
            review_draft: "düzeltilmiş özel metin".into(),
            ..Default::default()
        };
        m.consume_review("other");
        assert!(m.review_id.is_some());
        m.consume_review("a");
        m.save_draft(String::new(), Some("a".into()), "geç save".into(), false);
        assert!(m.review_id.is_none() && m.review_draft.is_empty() && m.draft.is_empty());
    }
    #[test]
    fn pending_unsubmitted_review_is_preserved_by_stale_or_empty_saves() {
        let mut m = Model {
            review_id: Some("current".into()),
            review_draft: "kullanıcı düzeltmesi".into(),
            ..Default::default()
        };
        m.save_draft(String::new(), None, String::new(), false);
        m.save_draft(
            String::new(),
            Some("old".into()),
            "yanlış eski".into(),
            false,
        );
        assert_eq!(m.review_id.as_deref(), Some("current"));
        assert_eq!(m.review_draft, "kullanıcı düzeltmesi");
    }
    #[test]
    fn cold_warm_and_delayed_renderer_need_a_current_ack() {
        let mut m = Model::default();
        assert!(!m.show_ready());
        for i in 0..2 {
            let now = Instant::now() + Duration::from_secs(i);
            assert!(m.begin_show(now));
            m.creating = false;
            assert!(!m.show_ready());
            let request = m.requested;
            assert!(m.acknowledge(request));
            m.requested = None;
            assert!(m.show_ready());
            m.note_progress(request, ShowStatus::Created);
            m.note_progress(request, ShowStatus::FocusRequested);
            assert!(m.show_ready());
        }
    }
    #[test]
    fn failure_hide_and_stale_ready_are_not_readiness() {
        let mut m = Model::default();
        let now = Instant::now();
        m.begin_show(now);
        let old = m.requested;
        m.creating = false;
        m.requested = None;
        m.show_status = ShowStatus::ShowFailed;
        assert!(!m.show_ready() && !m.acknowledge(old));
        m.begin_show(now + Duration::from_secs(1));
        assert!(!m.acknowledge(old));
        let current = m.requested;
        m.show_status = ShowStatus::Protected;
        m.note_progress(current, ShowStatus::Created);
        assert_eq!(m.show_status, ShowStatus::Protected);
        assert!(!m.acknowledge(current));
        m.show_status = ShowStatus::Hidden;
        m.requested = None;
        assert!(!m.same_show(current) && !m.show_ready() && !m.acknowledge(current));
    }
    #[test]
    fn cancelled_or_stale_ready_never_reopens_hidden_window() {
        let mut model = Model::default();
        let now = Instant::now();
        model.begin_show(now);
        let old = model.requested;
        assert!(model.ready_for(old));
        model.requested = None;
        model.hidden = Some(now);
        assert!(!model.ready_for(old) && !model.ready_for(None));
        model.creating = false;
        model.begin_show(now + Duration::from_millis(1));
        assert!(!model.ready_for(old));
    }
    #[test]
    fn backend_reset_invalidates_requests_and_preserves_unsent_review_as_draft() {
        let mut m = Model {
            pending: Some("old".into()),
            review_id: Some("session".into()),
            review_draft: "İki artı iki?".into(),
            ..Default::default()
        };
        m.backend_reset();
        assert!(m.pending.is_none() && m.review_id.is_none());
        assert_eq!(m.draft, "İki artı iki?");
        assert!(m.error.is_some());
    }
    #[test]
    fn shortcut_press_release_duplicate_and_conflict_are_recoverable() {
        let host = Host::default();
        assert!(host.shortcut_event(true));
        assert!(!host.shortcut_event(true));
        assert!(!host.shortcut_event(false));
        assert!(host.shortcut_event(true));
        let mut model = Model::default();
        model.shortcut_registration(false);
        assert!(model.error.unwrap().contains("Ctrl+Alt+Space"));
        assert!(model.begin_show(Instant::now())); // main düğmesi fallback'i kullanılabilir
    }
    #[test]
    fn approval_capture_and_unknown_status_never_allow_focus() {
        assert!(focus_allowed(false, Some(false)));
        assert!(!focus_allowed(true, Some(false)));
        assert!(!focus_allowed(false, Some(true)));
        assert!(!focus_allowed(false, None));
    }
    #[test]
    fn rapid_show_requests_reserve_only_one_creation_and_allow_reopen() {
        let now = Instant::now();
        let mut model = Model::default();
        assert!(model.begin_show(now));
        for _ in 0..100 {
            assert!(!model.begin_show(now));
        }
        model.creating = false;
        assert!(!model.begin_show(now));
        model.requested = None;
        model.hidden = Some(now);
        assert!(model.begin_show(now));
    }
    #[test]
    fn launcher_capability_has_no_approval_tool_or_shortcut_mutation() {
        let raw: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/launcher.json")).unwrap();
        assert_eq!(raw["windows"], serde_json::json!(["launcher"]));
        let permissions = raw["permissions"].as_array().unwrap();
        for denied in [
            "allow-decide-windows-approval",
            "allow-create-windows-task",
            "allow-submit-windows-command",
            "allow-configure-cloud",
            "allow-backend-restart",
            "allow-cancel-chat",
            "core:default",
            "global-shortcut:default",
            "global-shortcut:allow-register",
            "core:window:allow-create",
        ] {
            assert!(
                !permissions.iter().any(|p| p.as_str() == Some(denied)),
                "{denied}"
            );
        }
        let main: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/main.json")).unwrap();
        assert_eq!(main["windows"], serde_json::json!(["main"]));
    }
    #[test]
    fn sixty_second_cleanup_preserves_data_and_review() {
        let now = Instant::now();
        let mut m = Model {
            hidden: Some(now),
            ..Default::default()
        };
        assert!(!m.disposable(false, now + Duration::from_secs(59)));
        assert!(m.disposable(false, now + Duration::from_secs(60)));
        assert!(!m.disposable(true, now + Duration::from_secs(600)));
        m.draft = "taslak".into();
        assert!(!m.disposable(false, now + Duration::from_secs(600)));
        m.draft.clear();
        m.pending = Some("id".into());
        assert!(!m.disposable(false, now + Duration::from_secs(600)));
    }
    #[test]
    fn monitor_negative_origin_and_small_bounds() {
        let (x, y) = position((-1920, 0, 1920, 1040), (560, 410), 1.0);
        assert_eq!((x, y), (-1240, 582));
        assert_eq!(
            position((-400, -300, 200, 100), (500, 400), 2.0),
            (-400, -300)
        );
    }
}
