//! Sınırlı sayısal worker tanılaması; yeni IPC veya eylem yetkisi yok.
use serde::{Deserialize, Serialize};

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SystemMemory {
    utc_ms: u64,
    monotonic_ms: f64,
    duration_ms: f64,
    valid: bool,
    reason: String,
    available_mib: Option<f64>,
    commit_total_mib: Option<f64>,
    commit_limit_mib: Option<f64>,
    commit_headroom_mib: Option<f64>,
}
impl SystemMemory {
    fn valid_contract(&self) -> bool {
        let values = [
            self.available_mib,
            self.commit_total_mib,
            self.commit_limit_mib,
            self.commit_headroom_mib,
        ];
        self.monotonic_ms.is_finite()
            && self.monotonic_ms >= 0.0
            && self.duration_ms.is_finite()
            && self.duration_ms >= 0.0
            && matches!(
                self.reason.as_str(),
                "ok" | "api_failed" | "invalid_counters" | "stale"
            )
            && values.iter().flatten().all(|v| v.is_finite() && *v >= 0.0)
            && (!self.valid
                || (self.reason == "ok"
                    && self.duration_ms <= 1000.0
                    && values.iter().all(Option::is_some)
                    && self
                        .commit_limit_mib
                        .zip(self.commit_total_mib)
                        .zip(self.commit_headroom_mib)
                        .is_some_and(|((limit, total), head)| {
                            total <= limit && (limit - total - head).abs() <= 0.000001
                        })))
    }
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct ProcessMemory {
    rss_mib: Option<f64>,
    private_commit_mib: Option<f64>,
    valid: bool,
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Event {
    audio: Option<serde_json::Value>,
    error_code: Option<String>,
    sequence: u64,
    worker: String,
    event: String,
    operation: String,
    pid: Option<u32>,
    whisper: String,
    piper: String,
    phase: String,
    owner: String,
    active_operations: u32,
    exit_code: Option<i64>,
    ack: Option<bool>,
    forced: Option<bool>,
    duration_ms: Option<f64>,
    memory: SystemMemory,
    process: ProcessMemory,
}
impl Event {
    fn valid(&self) -> bool {
        self.error_code.as_ref().is_none_or(|s| {
            !s.is_empty() && s.len() <= 64 && s.chars().all(|c| matches!(c, 'A'..='Z' | '_'))
        }) && self
            .audio
            .as_ref()
            .is_none_or(|v| self.worker == "wake" && self.event == "stage" && audio_valid(v))
            && self.sequence > 0
            && self.pid != Some(0)
            && matches!(
                self.worker.as_str(),
                "speech" | "wake" | "playback" | "capture" | "voice"
            )
            && matches!(
                self.event.as_str(),
                "create_begin"
                    | "created"
                    | "request_start"
                    | "request_end"
                    | "model_state"
                    | "ready"
                    | "listening"
                    | "detected"
                    | "exit_begin"
                    | "exit"
                    | "unexpected_exit"
                    | "stage"
            )
            && matches!(
                self.operation.as_str(),
                "idle"
                    | "stt"
                    | "tts"
                    | "diagnostics"
                    | "playback"
                    | "capture_start"
                    | "capture_finish"
                    | "wake"
            )
            && [&self.whisper, &self.piper]
                .iter()
                .all(|v| matches!(v.as_str(), "not_loaded" | "loading" | "loaded" | "unknown"))
            && matches!(
                self.phase.as_str(),
                "idle"
                    | "listening"
                    | "transcribing"
                    | "reviewing"
                    | "processing"
                    | "speaking"
                    | "error"
                    | "cancelled"
                    | "unknown"
            )
            && matches!(
                self.owner.as_str(),
                "none" | "wake" | "wake_command" | "ptt" | "uncertain"
            )
            && [
                self.duration_ms,
                self.process.rss_mib,
                self.process.private_commit_mib,
            ]
            .iter()
            .flatten()
            .all(|v| v.is_finite() && *v >= 0.0)
            && (!self.process.valid
                || (self.process.rss_mib.is_some() && self.process.private_commit_mib.is_some()))
            && self.memory.valid_contract()
    }
}

fn audio_valid(value: &serde_json::Value) -> bool {
    let Some(v) = value.as_object() else {
        return false;
    };
    let counters = [
        "rate",
        "channels",
        "queue_capacity",
        "queue_depth",
        "queue_high_water",
        "callback_count",
        "produced_frames",
        "enqueued_frames",
        "consumed_frames",
        "rejected_frames",
        "native_input_overflows",
        "native_status_count",
        "native_status_mask",
        "queue_full_count",
        "oversize_count",
        "feed_count",
        "reset_count",
        "replay_feed_count",
    ];
    let timings = [
        "callback_max_ms",
        "callback_gap_max_ms",
        "feed_ms_sum",
        "feed_ms_max",
        "consumer_ms_max",
        "queue_delay_ms_max",
        "replay_ms_max",
        "elapsed_ms",
    ];
    let other = [
        "feed_hist",
        "first_error_kind",
        "first_error_stage",
        "consumer_stage_at_error",
        "first_error_ms",
        "first_error_utc_ms",
        "final",
    ];
    if v.get("timing_context")
        .is_some_and(|c| !timing_context_valid(c))
        || v.len()
            != counters.len()
                + timings.len()
                + other.len()
                + usize::from(v.contains_key("timing_context"))
        || counters.iter().any(|k| {
            v.get(*k)
                .and_then(|n| n.as_u64())
                .is_none_or(|n| n > 9_007_199_254_740_991)
        })
        || timings.iter().any(|k| {
            v.get(*k)
                .and_then(|n| n.as_f64())
                .is_none_or(|n| !n.is_finite() || !(0.0..=9_007_199_254_740_991.0).contains(&n))
        })
        || other.iter().any(|k| !v.contains_key(*k))
        || !matches!(
            v["rate"].as_u64(),
            Some(16000 | 22050 | 24000 | 32000 | 44100 | 48000)
        )
        || v["channels"] != 1
        || v["queue_capacity"] != 8
        || v["final"].as_bool().is_none()
    {
        return false;
    }
    let (depth, high) = (
        v["queue_depth"].as_u64().unwrap(),
        v["queue_high_water"].as_u64().unwrap(),
    );
    if depth > high || high > 8 || v["native_status_mask"].as_u64().unwrap() > 31 {
        return false;
    }
    let Some(hist) = v["feed_hist"].as_array() else {
        return false;
    };
    if hist.len() != 7
        || hist
            .iter()
            .any(|n| n.as_u64().is_none_or(|n| n > 9_007_199_254_740_991))
        || hist.iter().filter_map(|n| n.as_u64()).sum::<u64>() != v["feed_count"].as_u64().unwrap()
    {
        return false;
    }
    if v["first_error_kind"].is_null() {
        return [
            "first_error_stage",
            "consumer_stage_at_error",
            "first_error_ms",
            "first_error_utc_ms",
        ]
        .iter()
        .all(|k| v[*k].is_null());
    }
    matches!(
        v["first_error_kind"].as_str(),
        Some(
            "native_input_overflow"
                | "native_status"
                | "packet_size"
                | "queue_full"
                | "capture_error"
        )
    ) && matches!(
        v["first_error_stage"].as_str(),
        Some("callback" | "queue" | "capture")
    ) && matches!(
        v["consumer_stage_at_error"].as_str(),
        Some("starting" | "waiting" | "conversion" | "reset_replay" | "inference" | "idle")
    ) && v["first_error_ms"]
        .as_f64()
        .is_some_and(|n| n.is_finite() && n >= 0.0 && n <= v["elapsed_ms"].as_f64().unwrap())
        && v["first_error_utc_ms"].as_u64().is_some()
}

fn timing_context_valid(value: &serde_json::Value) -> bool {
    let Some(v) = value.as_object() else {
        return false;
    };
    let keys = [
        "max_feed_start_ms",
        "max_feed_end_ms",
        "max_feed_thread_ms",
        "max_feed_process_ms",
        "max_callback_start_ms",
        "max_callback_end_ms",
        "error_callback_start_ms",
        "error_callback_end_ms",
        "overlap_feed_seq",
        "overlap_feed_start_ms",
        "overlap_feed_end_ms",
        "overlap_feed_wall_ms",
        "overlap_feed_thread_ms",
        "overlap_feed_process_ms",
    ];
    if v.len() != keys.len()
        || keys.iter().any(|k| !v.contains_key(*k))
        || v.values().any(|n| {
            !n.is_null()
                && n.as_f64()
                    .is_none_or(|n| !n.is_finite() || !(0.0..=9_007_199_254_740_991.0).contains(&n))
        })
        || (!v["overlap_feed_seq"].is_null()
            && v["overlap_feed_seq"].as_u64().is_none_or(|n| n == 0))
    {
        return false;
    }
    ["max_feed", "max_callback", "error_callback", "overlap_feed"]
        .iter()
        .all(|p| {
            let (a, b) = (&v[&format!("{p}_start_ms")], &v[&format!("{p}_end_ms")]);
            b.is_null() || a.as_f64().zip(b.as_f64()).is_some_and(|(a, b)| b >= a)
        })
}
#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Calibration {
    version: u8,
    dropped: u64,
    failures: u64,
    events: Vec<Event>,
}
impl Calibration {
    pub fn valid(&self) -> bool {
        self.version == 1
            && self.events.len() <= 48
            && self.events.iter().all(Event::valid)
            && self
                .events
                .windows(2)
                .all(|w| w[0].sequence < w[1].sequence)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn correlated_feed_context_is_numeric_bounded_and_backwards_compatible() {
        let mut value = serde_json::json!({"max_feed_start_ms":0.0,"max_feed_end_ms":331.0,"max_feed_thread_ms":5.0,"max_feed_process_ms":10.0,
            "max_callback_start_ms":0.0,"max_callback_end_ms":0.1,"error_callback_start_ms":180.0,"error_callback_end_ms":180.1,
            "overlap_feed_seq":1,"overlap_feed_start_ms":0.0,"overlap_feed_end_ms":331.0,"overlap_feed_wall_ms":331.0,
            "overlap_feed_thread_ms":5.0,"overlap_feed_process_ms":10.0});
        assert!(timing_context_valid(&value));
        let mut changed = value.clone();
        changed["transcript"] = "private".into();
        assert!(!timing_context_valid(&changed));
        let mut changed = value.clone();
        changed["overlap_feed_seq"] = true.into();
        assert!(!timing_context_valid(&changed));
        value["overlap_feed_end_ms"] = (-1.0).into();
        assert!(!timing_context_valid(&value));
    }
    #[test]
    fn kws_numeric_contract_rejects_payload_and_invalid_counters() {
        let counters = [
            "rate",
            "channels",
            "queue_capacity",
            "queue_depth",
            "queue_high_water",
            "callback_count",
            "produced_frames",
            "enqueued_frames",
            "consumed_frames",
            "rejected_frames",
            "native_input_overflows",
            "native_status_count",
            "native_status_mask",
            "queue_full_count",
            "oversize_count",
            "feed_count",
            "reset_count",
            "replay_feed_count",
        ];
        let timings = [
            "callback_max_ms",
            "callback_gap_max_ms",
            "feed_ms_sum",
            "feed_ms_max",
            "consumer_ms_max",
            "queue_delay_ms_max",
            "replay_ms_max",
            "elapsed_ms",
        ];
        let mut value = serde_json::json!({"feed_hist":[0,0,0,0,0,0,0],"first_error_kind":null,"first_error_stage":null,"consumer_stage_at_error":null,
            "first_error_ms":null,"first_error_utc_ms":null,"final":true});
        for key in counters.into_iter().chain(timings) {
            value[key] = 0.into();
        }
        value["rate"] = 16000.into();
        value["channels"] = 1.into();
        value["queue_capacity"] = 8.into();
        assert!(audio_valid(&value));
        let mut changed = value.clone();
        changed["transcript"] = "private".into();
        assert!(!audio_valid(&changed));
        let mut changed = value.clone();
        changed["queue_capacity"] = 9.into();
        assert!(!audio_valid(&changed));
        let mut changed = value.clone();
        changed["callback_count"] = true.into();
        assert!(!audio_valid(&changed));
        let mut changed = value.clone();
        changed["first_error_kind"] = "driver text".into();
        assert!(!audio_valid(&changed));
        value["first_error_kind"] = "queue_full".into();
        value["consumer_stage_at_error"] = "inference".into();
        value["first_error_stage"] = "queue".into();
        value["first_error_ms"] = 0.into();
        value["first_error_utc_ms"] = 1.into();
        assert!(audio_valid(&value));
    }
    #[test]
    fn closed_numeric_contract_rejects_sensitive_fields_and_oversized_events() {
        let mut value = serde_json::json!({"version":1,"dropped":0,"failures":0,"events":[]});
        assert!(serde_json::from_value::<Calibration>(value.clone())
            .unwrap()
            .valid());
        value["transcript"] = serde_json::json!("özel veri");
        assert!(serde_json::from_value::<Calibration>(value).is_err());
        let invalid: SystemMemory = serde_json::from_value(serde_json::json!({"utc_ms":1,"monotonic_ms":1.0,"duration_ms":0.0,"valid":true,"reason":"ok","available_mib":200.0,"commit_total_mib":800.0,"commit_limit_mib":700.0,"commit_headroom_mib":100.0})).unwrap();
        assert!(!invalid.valid_contract());
    }
}
