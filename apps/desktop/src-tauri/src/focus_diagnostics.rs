//! Yalnız CAN pencere/guard metadata'sı; dış uygulama başlığı, metin veya UUID yok.
use crate::{
    interaction::{Interaction, OwnerSnapshot},
    launcher::{self, FocusCheck, ShowStatus},
    text::TextError,
    wake,
};
use serde::{Deserialize, Serialize};
use std::{
    collections::BTreeMap,
    sync::Arc,
    time::{SystemTime, UNIX_EPOCH},
};
use tauri::Manager;

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WindowState {
    pub label: String,
    pub exists: bool,
    pub visible: Option<bool>,
    pub focused: Option<bool>,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Trace {
    utc_ms: u64,
    stage: String,
    reason: String,
    elapsed_ms: f64,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FocusDiagnostic {
    pub attempt: u64,
    pub utc_ms: u64,
    pub stage: String,
    pub reason: String,
    pub event_valid: bool,
    pub windows: Vec<WindowState>,
    pub policy: Option<FocusCheck>,
    pub policy_stage: Option<String>,
    pub owner: OwnerSnapshot,
    pub creating: bool,
    pub request_pending: bool,
    pub handshake_ready: bool,
    pub show_status: ShowStatus,
    pub draft_present: bool,
    pub review_pending: bool,
    pub chat_pending: bool,
    pub capture_requested: bool,
    pub capture_accepted: Option<bool>,
    pub microphone_active_after: Option<bool>,
    pub timings: BTreeMap<String, f64>,
    pub trace: Vec<Trace>,
}
const STAGES: &[&str] = &[
    "native_show",
    "renderer_ready",
    "pre_open",
    "show_requested",
    "waiting_ready",
    "pre_capture",
    "capture_returned",
    "rejected",
];
const REASONS: &[&str] = &[
    "clear",
    "draft_present",
    "chat_pending",
    "review_pending",
    "voice_capture_active",
    "approval_pending",
    "approval_unknown",
    "ready_pending",
    "window_missing",
    "window_hidden",
    "window_not_focused",
    "focus_request_failed",
    "show_failed",
    "show_protected",
    "launcher_timeout",
    "capture_rejected",
    "capture_uncertain",
    "focus_lost_during_capture",
    "capture_started",
    "cancelled_or_not_started",
];
impl FocusDiagnostic {
    pub fn valid(&self) -> bool {
        STAGES.contains(&self.stage.as_str())
            && REASONS.contains(&self.reason.as_str())
            && self
                .policy_stage
                .as_ref()
                .is_none_or(|s| STAGES.contains(&s.as_str()))
            && self.windows.len() == 2
            && self
                .windows
                .iter()
                .enumerate()
                .all(|(i, w)| w.label == ["main", "launcher"][i])
            && self
                .owner
                .window
                .as_ref()
                .is_none_or(|s| matches!(s.as_str(), "main" | "launcher"))
            && self.owner.phase.as_ref().is_none_or(|s| {
                matches!(
                    s.as_str(),
                    "starting"
                        | "idle"
                        | "listening"
                        | "transcribing"
                        | "reviewing"
                        | "processing"
                        | "speaking"
                        | "error"
                        | "cancelled"
                )
            })
            && self.timings.len() <= 3
            && self.timings.iter().all(|(k, v)| {
                [
                    "wake_event_to_launcher_ms",
                    "wake_capture_ipc_ms",
                    "detection_to_capture_request_ms",
                ]
                .contains(&k.as_str())
                    && v.is_finite()
                    && *v >= 0.
            })
            && self.trace.len() <= 12
            && self.trace.iter().all(|t| {
                STAGES.contains(&t.stage.as_str())
                    && REASONS.contains(&t.reason.as_str())
                    && t.elapsed_ms.is_finite()
                    && t.elapsed_ms >= 0.
            })
    }
}
fn utc() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap_or_default()
        .as_millis() as u64
}
pub fn preflight_reason(
    draft: bool,
    chat: bool,
    review: bool,
    policy: &FocusCheck,
) -> &'static str {
    if draft {
        "draft_present"
    } else if chat {
        "chat_pending"
    } else if review {
        "review_pending"
    } else {
        policy.reason()
    }
}
pub fn ready_reason(
    status: ShowStatus,
    ready: bool,
    exists: bool,
    visible: bool,
    focused: bool,
) -> &'static str {
    match status {
        ShowStatus::FocusFailed => "focus_request_failed",
        ShowStatus::ShowFailed => "show_failed",
        ShowStatus::Protected => "show_protected",
        _ if !exists => "window_missing",
        _ if !ready => "ready_pending",
        _ if !visible => "window_hidden",
        _ if !focused => "window_not_focused",
        _ => "clear",
    }
}
pub fn begin(app: &tauri::AppHandle, event: &str) -> Result<(), TextError> {
    let host = app.state::<wake::Host>();
    let sequence = host.begin_focus_attempt()?;
    *host.focus.lock().map_err(|_| TextError::contract())? = Some(FocusDiagnostic {
        attempt: sequence,
        utc_ms: utc(),
        stage: "pre_open".into(),
        reason: "clear".into(),
        event_valid: crate::tasks::identifier(event).is_ok(),
        windows: Vec::new(),
        policy: None,
        policy_stage: None,
        owner: app.state::<Arc<Interaction>>().owner_snapshot(),
        creating: false,
        request_pending: false,
        handshake_ready: false,
        show_status: ShowStatus::Idle,
        draft_present: false,
        review_pending: false,
        chat_pending: false,
        capture_requested: false,
        capture_accepted: None,
        microphone_active_after: None,
        timings: BTreeMap::new(),
        trace: Vec::new(),
    });
    record(app, "pre_open", "clear", None, None)
}
pub fn record(
    app: &tauri::AppHandle,
    stage: &str,
    reason: &str,
    policy: Option<FocusCheck>,
    capture: Option<(bool, Option<bool>, Option<bool>)>,
) -> Result<(), TextError> {
    let windows = ["main", "launcher"]
        .into_iter()
        .map(|label| match app.get_webview_window(label) {
            Some(w) => WindowState {
                label: label.into(),
                exists: true,
                visible: w.is_visible().ok(),
                focused: w.is_focused().ok(),
            },
            None => WindowState {
                label: label.into(),
                exists: false,
                visible: None,
                focused: None,
            },
        })
        .collect();
    let owner = app.state::<Arc<Interaction>>().owner_snapshot();
    let (creating, requested, ready, status, draft, review, chat, stored_policy, stored_stage) = {
        let state = app.state::<launcher::Host>();
        let m = state.model.lock().map_err(|_| TextError::contract())?;
        (
            m.creating,
            m.requested.is_some(),
            m.show_ready(),
            m.show_status,
            !m.draft.is_empty(),
            m.review_id.is_some(),
            m.pending.is_some(),
            m.last_focus_check.clone(),
            m.last_focus_stage,
        )
    };
    let host = app.state::<wake::Host>();
    let reason = if reason == "show_protected" {
        stored_policy
            .as_ref()
            .filter(|p| !p.allowed())
            .map(|p| p.reason())
            .unwrap_or(reason)
    } else {
        reason
    };
    let elapsed = host
        .focus_started
        .lock()
        .map_err(|_| TextError::contract())?
        .map(|t| t.elapsed().as_secs_f64() * 1000.)
        .unwrap_or(0.);
    let timings = host
        .metrics
        .lock()
        .map_err(|_| TextError::contract())?
        .clone();
    let mut current = host.focus.lock().map_err(|_| TextError::contract())?;
    if let Some(d) = current.as_mut() {
        d.utc_ms = utc();
        d.stage = stage.into();
        d.reason = reason.into();
        d.windows = windows;
        d.owner = owner;
        d.creating = creating;
        d.request_pending = requested;
        d.handshake_ready = ready;
        d.show_status = status;
        d.draft_present = draft;
        d.review_pending = review;
        d.chat_pending = chat;
        d.timings = timings;
        if policy.is_some() {
            d.policy = policy;
            d.policy_stage = Some(stage.into());
        } else if status == ShowStatus::Protected {
            d.policy = stored_policy;
            d.policy_stage = stored_stage.map(String::from);
        }
        if let Some((requested, accepted, active)) = capture {
            d.capture_requested = requested;
            d.capture_accepted = accepted;
            d.microphone_active_after = active;
        }
        if d.trace
            .last()
            .is_none_or(|t| t.stage != stage || t.reason != reason)
        {
            if d.trace.len() == 12 {
                d.trace.remove(0);
            }
            d.trace.push(Trace {
                utc_ms: d.utc_ms,
                stage: stage.into(),
                reason: reason.into(),
                elapsed_ms: elapsed,
            });
        }
        host.view
            .lock()
            .map_err(|_| TextError::contract())?
            .focus_diagnostic = Some(d.clone());
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn another_normal_app_is_not_itself_a_security_rejection() {
        let policy = FocusCheck {
            capture_active: false,
            approval_checked: true,
            approval_pending: Some(false),
        };
        assert_eq!(preflight_reason(false, false, false, &policy), "clear");
        assert_eq!(
            ready_reason(ShowStatus::FocusRequested, false, true, true, false),
            "ready_pending"
        );
        assert_eq!(
            ready_reason(ShowStatus::Ready, true, true, true, false),
            "window_not_focused"
        );
        assert_eq!(
            ready_reason(ShowStatus::Ready, true, true, true, true),
            "clear"
        );
    }
    #[test]
    fn approvals_unknown_capture_and_pending_user_data_stay_protected() {
        for (pending, reason) in [(Some(true), "approval_pending"), (None, "approval_unknown")] {
            let p = FocusCheck {
                capture_active: false,
                approval_checked: true,
                approval_pending: pending,
            };
            assert!(!p.allowed());
            assert_eq!(preflight_reason(false, false, false, &p), reason);
        }
        let p = FocusCheck {
            capture_active: true,
            approval_checked: false,
            approval_pending: None,
        };
        assert!(!p.allowed());
        assert_eq!(p.reason(), "voice_capture_active");
        assert_eq!(preflight_reason(true, false, false, &p), "draft_present");
        assert_eq!(preflight_reason(false, true, false, &p), "chat_pending");
        assert_eq!(preflight_reason(false, false, true, &p), "review_pending");
    }
    #[test]
    fn hidden_or_failed_windows_never_count_as_ready() {
        assert_eq!(
            ready_reason(ShowStatus::Ready, true, true, false, false),
            "window_hidden"
        );
        assert_eq!(
            ready_reason(ShowStatus::Created, false, true, false, false),
            "ready_pending"
        );
        assert_eq!(
            ready_reason(ShowStatus::FocusFailed, false, true, true, false),
            "focus_request_failed"
        );
        assert_eq!(
            ready_reason(ShowStatus::ShowFailed, false, false, false, false),
            "show_failed"
        );
    }
    #[test]
    fn fresh_attempt_clears_stale_success_metrics_even_before_preflight() {
        let host = wake::Host::default();
        host.metrics
            .lock()
            .unwrap()
            .insert("wake_capture_ipc_ms".into(), 451.7008);
        host.view
            .lock()
            .unwrap()
            .metrics
            .insert("detection_to_capture_request_ms".into(), 697.9471);
        assert_eq!(host.begin_focus_attempt().unwrap(), 1);
        assert!(
            host.metrics.lock().unwrap().is_empty() && host.view.lock().unwrap().metrics.is_empty()
        );
        assert_eq!(host.begin_focus_attempt().unwrap(), 2);
    }
    #[test]
    fn diagnostics_are_closed_and_reject_sensitive_context() {
        let value = serde_json::json!({"attempt":1,"utc_ms":1,"stage":"pre_open","reason":"review_pending","event_valid":true,
            "windows":[{"label":"main","exists":true,"visible":true,"focused":false},{"label":"launcher","exists":true,"visible":false,"focused":false}],
            "policy":{"capture_active":false,"approval_checked":true,"approval_pending":false},"policy_stage":"pre_open",
            "owner":{"known":true,"window":"launcher","phase":"idle","active":false},"creating":false,"request_pending":false,"handshake_ready":false,
            "show_status":"hidden","draft_present":false,"review_pending":true,"chat_pending":false,"capture_requested":false,"capture_accepted":null,"microphone_active_after":null,
            "timings":{},"trace":[]});
        assert!(serde_json::from_value::<FocusDiagnostic>(value.clone())
            .unwrap()
            .valid());
        let mut bad = value.clone();
        bad["transcript"] = "private".into();
        assert!(serde_json::from_value::<FocusDiagnostic>(bad).is_err());
        let mut bad = value;
        bad["windows"][0]["label"] = "private external title".into();
        assert!(!serde_json::from_value::<FocusDiagnostic>(bad)
            .unwrap()
            .valid());
    }
}
