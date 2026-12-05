use crate::text::TextError;
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct MemoryCleanup {
    status: String,
    exit_code: Option<i64>,
    forced: Option<bool>,
    ack: Option<bool>,
    duration_ms: Option<f64>,
}
#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct MemoryView {
    mode: String,
    busy: bool,
    cleanup_active: bool,
    error_code: Option<String>,
    last_cleanup: Option<MemoryCleanup>,
}
pub fn memory_access(label: &str, focused: bool, mode: Option<&str>) -> Result<(), TextError> {
    if label != "main"
        || (mode.is_some() && !focused)
        || mode.is_some_and(|v| !matches!(v, "normal" | "experimental_low_memory"))
    {
        return Err(TextError::contract());
    }
    Ok(())
}
impl MemoryView {
    pub fn validate(self) -> Result<Self, TextError> {
        if !matches!(self.mode.as_str(), "normal" | "experimental_low_memory")
            || self.error_code.as_ref().is_some_and(|s| s.len() > 64)
            || self.last_cleanup.as_ref().is_some_and(|v| {
                !matches!(
                    v.status.as_str(),
                    "recycled" | "no_worker" | "failed" | "busy" | "stale" | "in_use" | "disabled"
                ) || v.duration_ms.is_some_and(|n| !n.is_finite() || n < 0.0)
                    || (v.status == "recycled"
                        && (v.exit_code != Some(0) || v.forced != Some(false)))
            })
        {
            return Err(TextError::contract());
        }
        Ok(self)
    }
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct VoiceView {
    pub session_id: Option<String>,
    pub state: String,
    pub microphone_active: bool,
    pub transcript: String,
    pub reply: String,
    pub error_code: Option<String>,
    pub message: Option<String>,
    pub volume: f64,
    pub max_seconds: u8,
    pub metrics: BTreeMap<String, f64>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    pub routing: Option<crate::routing::RoutingDecision>,
}

impl VoiceView {
    pub fn validate(self) -> Result<Self, TextError> {
        if let Some(route) = &self.routing {
            route.validate()?;
        }
        if !matches!(
            self.state.as_str(),
            "idle"
                | "listening"
                | "transcribing"
                | "reviewing"
                | "processing"
                | "speaking"
                | "error"
                | "cancelled"
        ) || self.microphone_active != (self.state == "listening")
            || self.transcript.chars().count() > 1024
            || self.reply.chars().count() > 4096
            || !self.volume.is_finite()
            || !(0.0..=1.0).contains(&self.volume)
            || self.max_seconds != 15
            || self.metrics.len() > 40
            || (self.state == "speaking" && self.metrics.get("playback_started") != Some(&1.0))
            || self
                .metrics
                .iter()
                .any(|(k, v)| k.len() > 32 || !v.is_finite() || *v < 0.0)
            || self.error_code.as_ref().is_some_and(|s| s.len() > 64)
            || self
                .message
                .as_ref()
                .is_some_and(|s| s.chars().count() > 512)
            || self
                .session_id
                .as_ref()
                .is_some_and(|s| crate::tasks::identifier(s).is_err())
        {
            return Err(TextError::contract());
        }
        Ok(self)
    }
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct OutputDevice {
    pub id: u16,
    pub name: String,
    pub host_api: String,
}

#[derive(Debug, Deserialize, Serialize)]
#[serde(deny_unknown_fields)]
pub struct OutputView {
    pub selected_id: Option<u16>,
    pub effective_id: Option<u16>,
    pub devices: Vec<OutputDevice>,
    pub error_code: Option<String>,
}
impl OutputView {
    pub fn validate(self) -> Result<Self, TextError> {
        let ids: std::collections::BTreeSet<_> = self.devices.iter().map(|d| d.id).collect();
        if self.devices.len() > 32
            || ids.len() != self.devices.len()
            || self.devices.iter().any(|d| {
                d.id > 1024 || d.name.chars().count() > 128 || d.host_api.chars().count() > 64
            })
            || self.selected_id.is_some_and(|id| id > 1024)
            || self.effective_id.is_some_and(|id| !ids.contains(&id))
            || self.error_code.as_ref().is_some_and(|s| {
                !matches!(
                    s.as_str(),
                    "OUTPUT_UNAVAILABLE"
                        | "OUTPUT_DEVICE_CHANGED"
                        | "MIC_UNAVAILABLE"
                        | "MIC_DEVICE_CHANGED"
                )
            })
        {
            return Err(TextError::contract());
        }
        Ok(self)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn memory_mode_is_main_only_focused_for_mutation_and_has_no_arbitrary_limits() {
        assert!(memory_access("main", true, Some("experimental_low_memory")).is_ok());
        assert!(memory_access("main", false, None).is_ok());
        assert!(memory_access("main", false, Some("normal")).is_err());
        assert!(memory_access("launcher", true, None).is_err());
        assert!(memory_access("launcher", true, Some("experimental_low_memory")).is_err());
        assert!(memory_access("main", true, Some("threshold=0")).is_err());
        let capability = include_str!("../capabilities/launcher.json");
        assert!(!capability.contains("allow-voice-memory"));
    }
    #[test]
    fn memory_cleanup_contract_never_labels_forced_exit_as_recycled() {
        let mut value = serde_json::json!({"mode":"normal","busy":false,"cleanup_active":false,"error_code":null,"last_cleanup":{"status":"recycled","exit_code":0,"forced":false,"ack":null,"duration_ms":10.0}});
        assert!(serde_json::from_value::<MemoryView>(value.clone())
            .unwrap()
            .validate()
            .is_ok());
        value["last_cleanup"]["forced"] = true.into();
        assert!(serde_json::from_value::<MemoryView>(value.clone())
            .unwrap()
            .validate()
            .is_err());
        value["limits"] = 0.into();
        assert!(serde_json::from_value::<MemoryView>(value).is_err());
    }
    #[test]
    fn review_is_not_microphone_capture_or_playback() {
        let mut view = serde_json::json!({"routing":null,"session_id":null,"state":"reviewing","microphone_active":false,"transcript":"Üç artı iki kaç?","reply":"","error_code":null,"message":null,"volume":0.7,"max_seconds":15,"metrics":{"uncertain":1}});
        assert!(serde_json::from_value::<VoiceView>(view.clone())
            .unwrap()
            .validate()
            .is_ok());
        view["microphone_active"] = true.into();
        assert!(serde_json::from_value::<VoiceView>(view)
            .unwrap()
            .validate()
            .is_err());
    }
    #[test]
    fn input_error_contract_is_narrow() {
        let mut view = serde_json::json!({"selected_id":1,"effective_id":null,"devices":[],"error_code":"MIC_DEVICE_CHANGED"});
        assert!(serde_json::from_value::<OutputView>(view.clone())
            .unwrap()
            .validate()
            .is_ok());
        view["error_code"] = "EXECUTE_ANYTHING".into();
        assert!(serde_json::from_value::<OutputView>(view)
            .unwrap()
            .validate()
            .is_err());
    }
    #[test]
    fn microphone_and_volume_are_validated() {
        let valid = serde_json::json!({"routing":null,"session_id":null,"state":"idle","microphone_active":false,
            "transcript":"","reply":"","error_code":null,"message":null,"volume":0.7,"max_seconds":15,"metrics":{}});
        assert!(serde_json::from_value::<VoiceView>(valid.clone())
            .unwrap()
            .validate()
            .is_ok());
        let mut invalid = valid.clone();
        invalid["microphone_active"] = true.into();
        assert!(serde_json::from_value::<VoiceView>(invalid)
            .unwrap()
            .validate()
            .is_err());
        let mut invalid = valid;
        invalid["volume"] = 1.1.into();
        assert!(serde_json::from_value::<VoiceView>(invalid)
            .unwrap()
            .validate()
            .is_err());
    }
    #[test]
    fn output_ids_and_playback_start_are_verified() {
        let valid = serde_json::json!({"selected_id":null,"effective_id":3,"devices":[{"id":3,"name":"Test","host_api":"Test"}],"error_code":null});
        assert!(serde_json::from_value::<OutputView>(valid.clone())
            .unwrap()
            .validate()
            .is_ok());
        let mut bad = valid.clone();
        bad["effective_id"] = 99.into();
        assert!(serde_json::from_value::<OutputView>(bad)
            .unwrap()
            .validate()
            .is_err());
        let mut bad = valid;
        bad["path"] = "private".into();
        assert!(serde_json::from_value::<OutputView>(bad).is_err());
        let mut voice = serde_json::json!({"routing":null,"session_id":null,"state":"speaking","microphone_active":false,"transcript":"","reply":"Test","error_code":null,"message":null,"volume":0.7,"max_seconds":15,"metrics":{}});
        assert!(serde_json::from_value::<VoiceView>(voice.clone())
            .unwrap()
            .validate()
            .is_err());
        voice["metrics"] = serde_json::json!({"playback_started":1});
        assert!(serde_json::from_value::<VoiceView>(voice)
            .unwrap()
            .validate()
            .is_ok());
    }
}
