//! Pencere kimliği host'tan gelir; ses UUID'si tek başına sahiplik yetkisi değildir.
use crate::{backend::Supervisor, tasks::identifier, text::TextError, voice::VoiceView};
use serde::{Deserialize, Serialize};
use std::sync::Mutex;
use std::time::{Duration, Instant};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OwnerSnapshot {
    pub known: bool,
    pub window: Option<String>,
    pub phase: Option<String>,
    pub active: bool,
}

pub trait VoicePort {
    fn status(&self) -> Result<VoiceView, TextError>;
    fn command(&self, op: &str, id: &str) -> Result<VoiceView, TextError>;
    fn confirm(&self, id: &str, text: &str) -> Result<VoiceView, TextError>;
    fn wake_capture(&self, _event: &str) -> Result<VoiceView, TextError> {
        Err(denied())
    }
}
impl VoicePort for Supervisor {
    fn wake_capture(&self, event: &str) -> Result<VoiceView, TextError> {
        self.wake_capture(event)
    }
    fn status(&self) -> Result<VoiceView, TextError> {
        self.voice_status()
    }
    fn command(&self, op: &str, id: &str) -> Result<VoiceView, TextError> {
        self.voice_command(op, id)
    }
    fn confirm(&self, id: &str, text: &str) -> Result<VoiceView, TextError> {
        self.voice_confirm(id, text)
    }
}
fn denied() -> TextError {
    TextError::local(
        "VOICE_BUSY",
        "Ses oturumu diğer pencerede veya artık geçerli değil.",
    )
}
pub fn caller(label: &str) -> Result<(), TextError> {
    if matches!(label, "main" | "launcher") {
        Ok(())
    } else {
        Err(TextError::contract())
    }
}
pub struct Lease {
    pub owner: String,
    pub id: String,
    pub phase: String,
    pub active: bool,
    pub seen: Instant,
}
#[derive(Default)]
pub struct Interaction {
    lease: Mutex<Option<Lease>>,
}
fn busy(view: &VoiceView) -> bool {
    matches!(
        view.state.as_str(),
        "listening" | "transcribing" | "reviewing" | "processing" | "speaking"
    ) || view.metrics.get("worker_active") == Some(&1.0)
}
fn observed(lease: &mut Option<Lease>, view: &VoiceView) {
    if let Some(l) = lease {
        if view.session_id.as_deref() == Some(l.id.as_str()) {
            l.phase = view.state.clone();
            l.active = busy(view);
        }
    }
}
impl Interaction {
    pub fn with_owner_active<T>(&self, owner: &str, inspect: impl FnOnce(bool) -> T) -> T {
        let slot = self.lease.lock();
        let active = slot
            .as_ref()
            .map(|l| l.as_ref().is_some_and(|v| v.owner == owner && v.active))
            .unwrap_or(true);
        inspect(active) // Lease → Model sırası save/confirm/cleanup boyunca aynı kalır.
    }
    pub fn owner_snapshot(&self) -> OwnerSnapshot {
        self.lease
            .lock()
            .map(|l| OwnerSnapshot {
                known: true,
                window: l.as_ref().map(|v| v.owner.clone()),
                phase: l.as_ref().map(|v| v.phase.clone()),
                active: l.as_ref().is_some_and(|v| v.active),
            })
            .unwrap_or(OwnerSnapshot {
                known: false,
                window: None,
                phase: None,
                active: true,
            })
    }
    pub fn save_review(
        &self,
        owner: &str,
        id: Option<&str>,
        save: impl FnOnce(bool) -> Result<(), TextError>,
    ) -> Result<(), TextError> {
        caller(owner)?;
        let lease = self.lease.lock().map_err(|_| TextError::contract())?;
        let current = lease.as_ref().is_some_and(|l| {
            l.owner == owner && Some(l.id.as_str()) == id && l.phase == "reviewing" && l.active
        });
        save(current) // Model güncellemesiyle confirm arasında lease kilidi bırakılmaz.
    }
    pub fn wake_start(
        &self,
        port: &impl VoicePort,
        event: &str,
        focused: impl Fn() -> bool,
    ) -> Result<VoiceView, TextError> {
        identifier(event)?;
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        let current = port.status()?;
        observed(&mut slot, &current);
        if busy(&current) || slot.as_ref().is_some_and(|l| l.active) || !focused() {
            return Err(denied());
        }
        *slot = Some(Lease {
            owner: "launcher".into(),
            id: event.into(),
            phase: "starting".into(),
            active: true,
            seen: Instant::now(),
        });
        let mut view = port.wake_capture(event)?;
        if !focused() {
            view = port.command("cancel", event)?;
            view.metrics.insert("host_focus_cancelled".into(), 1.0);
        }
        observed(&mut slot, &view);
        Ok(view)
    }
    pub fn status(&self, port: &impl VoicePort, owner: &str) -> Result<VoiceView, TextError> {
        caller(owner)?;
        let mut lease = self.lease.lock().map_err(|_| TextError::contract())?;
        let mut view = port.status()?;
        observed(&mut lease, &view);
        if let Some(l) = lease.as_mut().filter(|l| l.owner == owner) {
            l.seen = Instant::now();
        } else {
            let other = lease.as_ref().is_some_and(|l| l.active);
            view.session_id = None;
            view.state = "idle".into();
            view.microphone_active = false;
            view.transcript.clear();
            view.reply.clear();
            view.routing = None;
            view.error_code = None;
            view.message = None;
            view.metrics.retain(|key, _| key.starts_with("cfg_"));
            if other {
                view.metrics.insert("other_owner".into(), 1.0);
                view.message = Some("Ses oturumu diğer NOVA penceresinde.".into());
            }
        }
        Ok(view)
    }
    #[cfg(test)]
    pub fn command(
        &self,
        port: &impl VoicePort,
        owner: &str,
        op: &str,
        id: &str,
    ) -> Result<VoiceView, TextError> {
        self.command_guarded(port, owner, op, id, || true)
    }
    pub fn command_guarded(
        &self,
        port: &impl VoicePort,
        owner: &str,
        op: &str,
        id: &str,
        focused: impl Fn() -> bool,
    ) -> Result<VoiceView, TextError> {
        caller(owner)?;
        identifier(id)?;
        if !matches!(op, "start" | "stop" | "cancel" | "interrupt" | "test")
            || (owner == "launcher" && op == "test")
        {
            return Err(TextError::contract());
        }
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        if matches!(op, "start" | "test") {
            // Backend durumu da kontrol edilir; reviewing boş/çalınabilir oturum değildir.
            let current = port.status()?;
            observed(&mut slot, &current);
            if slot
                .as_ref()
                .is_some_and(|l| l.active && (l.owner != owner || l.phase != "reviewing"))
                || (busy(&current) && slot.is_none())
            {
                return Err(denied());
            }
            if !focused() {
                return Err(denied());
            }
            *slot = Some(Lease {
                owner: owner.into(),
                id: id.into(),
                phase: "starting".into(),
                active: true,
                seen: Instant::now(),
            });
        } else if !slot
            .as_ref()
            .is_some_and(|l| l.owner == owner && l.id == id)
        {
            return Err(denied());
        }
        // Hatalı/ambiguous start'ta sahiplik korunur; başka pencere bilinmeyen capture'ı devralamaz.
        let mut view = port.command(op, id)?;
        if matches!(op, "start" | "test") && !focused() {
            view = port.command("cancel", id)?;
        }
        observed(&mut slot, &view);
        Ok(view)
    }
    pub fn confirm(
        &self,
        port: &impl VoicePort,
        owner: &str,
        id: &str,
        text: &str,
    ) -> Result<VoiceView, TextError> {
        caller(owner)?;
        identifier(id)?;
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        if !slot
            .as_ref()
            .is_some_and(|l| l.owner == owner && l.id == id)
        {
            return Err(denied());
        }
        let view = port.confirm(id, text)?;
        observed(&mut slot, &view);
        Ok(view)
    }
    pub fn active(&self, owner: Option<&str>) -> bool {
        self.lease
            .lock()
            .map(|l| {
                l.as_ref()
                    .is_some_and(|l| l.active && owner.is_none_or(|o| o == l.owner))
            })
            .unwrap_or(true)
    }
    pub fn capturing(&self) -> bool {
        self.lease
            .lock()
            .map(|l| {
                l.as_ref().is_some_and(|l| {
                    l.active && matches!(l.phase.as_str(), "starting" | "listening")
                })
            })
            .unwrap_or(true)
    }
    pub fn reset(&self) {
        if let Ok(mut l) = self.lease.lock() {
            *l = None;
        }
    }
    pub fn refresh(&self, port: &impl VoicePort) {
        if let Ok(mut l) = self.lease.lock() {
            if let Ok(v) = port.status() {
                observed(&mut l, &v);
            }
        }
    }
    pub fn recover_review(&self, port: &impl VoicePort) -> Result<Option<String>, TextError> {
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        let view = port.status()?;
        observed(&mut slot, &view);
        if let Some(l) = slot.as_mut().filter(|l| {
            l.owner == "launcher"
                && l.phase == "reviewing"
                && view.metrics.get("worker_active") != Some(&1.0)
        }) {
            l.owner = "main".into();
            l.seen = Instant::now();
            return Ok(Some(l.id.clone()));
        }
        Ok(None)
    }
    pub fn cancel_capture(
        &self,
        port: &impl VoicePort,
        owner: &str,
        expired_only: bool,
    ) -> Result<(), TextError> {
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        if let Some(l) = slot.as_ref() {
            if l.owner == owner
                && matches!(l.phase.as_str(), "starting" | "listening")
                && (!expired_only || l.seen.elapsed() > Duration::from_secs(3))
            {
                let view = port.command("cancel", &l.id)?;
                observed(&mut slot, &view);
            }
        }
        Ok(())
    }
    pub fn hide(&self, port: &impl VoicePort, owner: &str) -> Result<(), TextError> {
        let mut slot = self.lease.lock().map_err(|_| TextError::contract())?;
        if !slot.as_ref().is_some_and(|l| l.owner == owner && l.active) {
            return Ok(());
        }
        let view = port.status()?;
        observed(&mut slot, &view);
        if let Some(l) = slot.as_ref().filter(|l| l.owner == owner) {
            // İnceleme/sentetik dönüşüm korunur; gizli capture veya beklenmedik ses yok.
            let op = if view.microphone_active
                || (view.state == "processing" && view.metrics.get("tts_requested") != Some(&1.0))
            {
                Some("cancel")
            } else if matches!(view.state.as_str(), "speaking" | "processing") {
                Some("interrupt")
            } else {
                None
            };
            if let Some(op) = op {
                let next = port.command(op, &l.id)?;
                observed(&mut slot, &next);
                if next.microphone_active {
                    return Err(denied());
                }
            }
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    struct Fake {
        view: Mutex<serde_json::Value>,
        starts: AtomicUsize,
    }
    fn fake() -> Fake {
        Fake {
            view: Mutex::new(
                serde_json::json!({"routing":null,"session_id":null,"state":"idle","microphone_active":false,"transcript":"","reply":"","error_code":null,"message":null,"volume":0.7,"max_seconds":15,"metrics":{}}),
            ),
            starts: AtomicUsize::new(0),
        }
    }
    impl VoicePort for Fake {
        fn wake_capture(&self, event: &str) -> Result<VoiceView, TextError> {
            self.command("start", event)
        }
        fn status(&self) -> Result<VoiceView, TextError> {
            Ok(serde_json::from_value(self.view.lock().unwrap().clone()).unwrap())
        }
        fn command(&self, op: &str, id: &str) -> Result<VoiceView, TextError> {
            {
                let mut v = self.view.lock().unwrap();
                v["session_id"] = id.into();
                v["state"] = if op == "start" {
                    "listening"
                } else if op == "stop" {
                    "reviewing"
                } else {
                    "cancelled"
                }
                .into();
                v["microphone_active"] = (op == "start").into();
                v["transcript"] = "İki artı iki kaç?".into();
            }
            if op == "start" {
                self.starts.fetch_add(1, Ordering::SeqCst);
            }
            self.status()
        }
        fn confirm(&self, _: &str, _: &str) -> Result<VoiceView, TextError> {
            self.view.lock().unwrap()["state"] = "processing".into();
            self.status()
        }
    }
    const A: &str = "00000000-0000-0000-0000-000000000001";
    const B: &str = "00000000-0000-0000-0000-000000000002";
    #[test]
    fn late_review_save_and_confirm_are_serialized_without_resurrecting_review() {
        let gate = Interaction::default();
        let port = fake();
        let model = Mutex::new(crate::launcher::Model {
            review_id: Some(A.into()),
            ..Default::default()
        });
        gate.command(&port, "launcher", "start", A).unwrap();
        gate.command(&port, "launcher", "stop", A).unwrap();
        std::thread::scope(|s| {
            s.spawn(|| {
                gate.with_owner_active("launcher", |active| {
                    assert!(!model.lock().unwrap().disposable(active, Instant::now()));
                })
            });
            s.spawn(|| {
                gate.save_review("launcher", Some(A), |current| {
                    model.lock().unwrap().save_draft(
                        String::new(),
                        Some(A.into()),
                        "taslak".into(),
                        current,
                    );
                    Ok(())
                })
                .unwrap()
            });
            s.spawn(|| {
                gate.confirm(&port, "launcher", A, "2+2").unwrap();
                model.lock().unwrap().consume_review(A);
            });
        });
        gate.save_review("launcher", Some(A), |current| {
            assert!(!current);
            model
                .lock()
                .unwrap()
                .save_draft(String::new(), Some(A.into()), "geç".into(), current);
            Ok(())
        })
        .unwrap();
        assert!(model.lock().unwrap().review_id.is_none());
        let diagnostic = serde_json::to_string(&gate.owner_snapshot()).unwrap();
        assert!(!diagnostic.contains(A) && !diagnostic.contains("İki"));
    }
    #[test]
    fn wake_focus_loss_cancels_once_without_retry() {
        use std::cell::Cell;
        let gate = Interaction::default();
        let port = fake();
        let first = Cell::new(true);
        let view = gate.wake_start(&port, A, || first.replace(false)).unwrap();
        assert!(!view.microphone_active && view.metrics.get("host_focus_cancelled") == Some(&1.0));
        assert_eq!(port.starts.load(Ordering::SeqCst), 1);
        assert!(!gate.capturing());
    }
    #[test]
    fn wake_requires_focus_and_cannot_steal_ptt_or_review() {
        let gate = Interaction::default();
        let port = fake();
        assert!(gate.wake_start(&port, A, || false).is_err());
        gate.command(&port, "main", "start", A).unwrap();
        assert!(gate.wake_start(&port, B, || true).is_err());
        gate.command(&port, "main", "stop", A).unwrap();
        assert!(gate.wake_start(&port, B, || true).is_err());
        gate.command(&port, "main", "cancel", A).unwrap();
        gate.wake_start(&port, B, || true).unwrap();
        assert!(gate.command(&port, "main", "cancel", B).is_err());
        assert!(gate.command(&port, "launcher", "stop", B).is_ok());
        assert!(gate.wake_start(&port, A, || true).is_err());
    }
    #[test]
    fn wake_and_ptt_race_keeps_one_capture() {
        let gate = Interaction::default();
        let port = fake();
        std::thread::scope(|s| {
            s.spawn(|| {
                let _ = gate.wake_start(&port, A, || true);
            });
            s.spawn(|| {
                let _ = gate.command(&port, "main", "start", B);
            });
        });
        assert_eq!(port.starts.load(Ordering::SeqCst), 1);
    }
    #[test]
    fn competing_windows_and_review_cannot_steal() {
        let gate = Interaction::default();
        let port = fake();
        gate.command(&port, "main", "start", A).unwrap();
        assert!(gate.command(&port, "launcher", "start", B).is_err());
        gate.command(&port, "main", "stop", A).unwrap();
        assert!(gate.command(&port, "launcher", "start", B).is_err());
        assert!(gate.confirm(&port, "launcher", A, "2+2").is_err());
        port.view.lock().unwrap()["routing"] = serde_json::json!({"schema_version":1,"kind":"tool_request","source":"rule","tool_id":"windows.open_app","arguments":{"app_id":"windows.notepad"}});
        let other = gate.status(&port, "launcher").unwrap();
        assert!(other.transcript.is_empty() && other.session_id.is_none());
        assert!(other.routing.is_none());
        gate.command(&port, "main", "cancel", A).unwrap();
        gate.command(&port, "launcher", "start", B).unwrap();
        assert!(gate.command(&port, "main", "cancel", A).is_err());
        assert_eq!(port.starts.load(Ordering::SeqCst), 2);
    }
    #[test]
    fn hide_preserves_review_and_dead_renderer_cancels_capture() {
        let gate = Interaction::default();
        let port = fake();
        gate.command(&port, "launcher", "start", A).unwrap();
        gate.cancel_capture(&port, "launcher", false).unwrap();
        assert!(!gate.active(None));
        gate.command(&port, "launcher", "start", B).unwrap();
        gate.command(&port, "launcher", "stop", B).unwrap();
        gate.hide(&port, "launcher").unwrap();
        assert_eq!(port.status().unwrap().state, "reviewing");
        assert!(gate.active(Some("launcher")));
        assert!(gate.command(&port, "unknown", "cancel", B).is_err());
        assert!(gate.command(&port, "launcher", "test", B).is_err());
    }
    #[test]
    fn simultaneous_starts_reach_capture_only_once() {
        let gate = Interaction::default();
        let port = fake();
        std::thread::scope(|s| {
            s.spawn(|| {
                let _ = gate.command(&port, "main", "start", A);
            });
            s.spawn(|| {
                let _ = gate.command(&port, "launcher", "start", B);
            });
        });
        assert_eq!(port.starts.load(Ordering::SeqCst), 1);
    }
    #[test]
    fn queued_start_rechecks_focus_before_and_after_capture() {
        use std::cell::Cell;
        let gate = Interaction::default();
        let port = fake();
        assert!(gate
            .command_guarded(&port, "main", "start", A, || false)
            .is_err());
        assert_eq!(port.starts.load(Ordering::SeqCst), 0);
        let first = Cell::new(true);
        let view = gate
            .command_guarded(&port, "main", "start", B, || first.replace(false))
            .unwrap();
        assert!(!view.microphone_active && !gate.capturing());
    }

    #[test]
    fn capture_heartbeat_expiry_and_review_recovery_are_window_scoped() {
        let gate = Interaction::default();
        let port = fake();
        gate.command(&port, "launcher", "start", A).unwrap();
        gate.lease.lock().unwrap().as_mut().unwrap().seen = Instant::now() - Duration::from_secs(4);
        gate.cancel_capture(&port, "main", true).unwrap();
        assert!(gate.capturing());
        gate.cancel_capture(&port, "launcher", true).unwrap();
        assert!(!gate.capturing());
        gate.command(&port, "launcher", "start", B).unwrap();
        gate.command(&port, "launcher", "stop", B).unwrap();
        assert_eq!(gate.recover_review(&port).unwrap().as_deref(), Some(B));
        assert_eq!(
            gate.status(&port, "main").unwrap().transcript,
            "İki artı iki kaç?"
        );
        assert!(gate.confirm(&port, "launcher", B, "2+2").is_err());
        assert!(gate.confirm(&port, "main", B, "2+2").is_ok());
        gate.reset();
        assert!(gate.command(&port, "main", "cancel", B).is_err());
    }
}
