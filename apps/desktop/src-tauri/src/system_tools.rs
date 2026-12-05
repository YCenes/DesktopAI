use crate::text::TextError;
use serde::{Deserialize, Serialize};
use std::sync::Arc;

pub fn scope(name: &str) -> Option<&'static str> {
    match name {
        "windows.get_cpu_info"
        | "windows.get_memory_info"
        | "windows.get_power_status"
        | "windows.get_disk_usage"
        | "windows.get_system_info" => Some("windows.system.read"),
        "windows.get_output_volume" => Some("windows.audio.read"),
        "windows.set_output_volume" | "windows.set_output_mute" => Some("windows.audio.control"),
        "windows.list_visible_apps" => Some("windows.desktop.read"),
        _ => None,
    }
}

#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct AppName {
    observed_name: String,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum SystemData {
    Cpu {
        architecture: String,
        logical_processors: u32,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        physical_cores: Option<u32>,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        utilization_percent: Option<f64>,
        sample_ms: f64,
        coverage: String,
    },
    Memory {
        total_bytes: u64,
        available_bytes: u64,
        used_bytes: u64,
        utilization_percent: f64,
    },
    Power {
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        battery_present: Option<bool>,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        ac_online: Option<bool>,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        charging: Option<bool>,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        percent: Option<u8>,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        remaining_seconds: Option<u64>,
    },
    Disk {
        drive: String,
        caller_capacity_bytes: u64,
        volume_free_bytes: u64,
        available_to_user_bytes: u64,
    },
    System {
        os_major: u32,
        os_minor: u32,
        os_build: u32,
        architecture: String,
        logical_processors: u32,
        #[serde(deserialize_with = "crate::routing::required_nullable")]
        physical_cores: Option<u32>,
        physical_ram_bytes: u64,
    },
    Audio {
        endpoint_ref: String,
        role: String,
        percent: f64,
        muted: bool,
    },
    AudioMutation {
        endpoint_ref: String,
        role: String,
        before_percent: f64,
        before_muted: bool,
        percent: f64,
        muted: bool,
        write_verified: bool,
    },
    Apps {
        apps: Vec<AppName>,
        skipped_count: u32,
        truncated: bool,
    },
}
fn percent(n: f64) -> bool {
    n.is_finite() && (0.0..=100.0).contains(&n)
}
fn hash(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn bytes(n: u64) -> bool {
    n <= 9_007_199_254_740_991
}
impl SystemData {
    fn valid(&self) -> bool {
        match self {
            Self::Cpu {
                architecture,
                logical_processors,
                physical_cores,
                utilization_percent,
                sample_ms,
                coverage,
            } => {
                !architecture.is_empty()
                    && architecture.len() <= 32
                    && *logical_processors > 0
                    && physical_cores.is_none_or(|v| v > 0)
                    && utilization_percent.is_none_or(percent)
                    && sample_ms.is_finite()
                    && *sample_ms >= 0.0
                    && matches!(coverage.as_str(), "machine" | "unsupported")
            }
            Self::Memory {
                total_bytes,
                available_bytes,
                used_bytes,
                utilization_percent,
            } => {
                bytes(*total_bytes)
                    && *total_bytes > 0
                    && *available_bytes <= *total_bytes
                    && *used_bytes == *total_bytes - *available_bytes
                    && percent(*utilization_percent)
            }
            Self::Power {
                percent: level,
                remaining_seconds,
                ..
            } => level.is_none_or(|n| n <= 100) && remaining_seconds.is_none_or(bytes),
            Self::Disk {
                drive,
                caller_capacity_bytes,
                volume_free_bytes,
                available_to_user_bytes,
            } => {
                drive.len() == 1
                    && drive.bytes().all(|b| b.is_ascii_uppercase())
                    && bytes(*caller_capacity_bytes)
                    && bytes(*volume_free_bytes)
                    && *available_to_user_bytes <= *caller_capacity_bytes
            }
            Self::System {
                architecture,
                logical_processors,
                physical_cores,
                physical_ram_bytes,
                ..
            } => {
                !architecture.is_empty()
                    && architecture.len() <= 32
                    && *logical_processors > 0
                    && physical_cores.is_none_or(|v| v > 0)
                    && bytes(*physical_ram_bytes)
            }
            Self::Audio {
                endpoint_ref,
                role,
                percent: n,
                ..
            } => hash(endpoint_ref) && role == "multimedia" && percent(*n),
            Self::AudioMutation {
                endpoint_ref,
                role,
                before_percent,
                percent: n,
                write_verified,
                ..
            } => {
                hash(endpoint_ref)
                    && role == "multimedia"
                    && percent(*n)
                    && percent(*before_percent)
                    && *write_verified
            }
            Self::Apps { apps, .. } => {
                apps.len() <= 64
                    && apps.iter().all(|a| {
                        !a.observed_name.is_empty()
                            && a.observed_name.chars().count() <= 64
                            && !a
                                .observed_name
                                .chars()
                                .any(|c| c.is_control() || "/\\:".contains(c))
                    })
            }
        }
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SystemDetails {
    completion: String,
    observed_at_utc_ms: u64,
    duration_ms: f64,
    availability: String,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    reason_code: Option<String>,
    data: SystemData,
}
impl SystemDetails {
    pub fn matches_tool(&self, tool: &str) -> bool {
        matches!(
            (&self.data, tool),
            (SystemData::Cpu { .. }, "windows.get_cpu_info")
                | (SystemData::Memory { .. }, "windows.get_memory_info")
                | (SystemData::Power { .. }, "windows.get_power_status")
                | (SystemData::Disk { .. }, "windows.get_disk_usage")
                | (SystemData::System { .. }, "windows.get_system_info")
                | (SystemData::Audio { .. }, "windows.get_output_volume")
                | (
                    SystemData::AudioMutation { .. },
                    "windows.set_output_volume" | "windows.set_output_mute"
                )
                | (SystemData::Apps { .. }, "windows.list_visible_apps")
        )
    }
    pub fn valid(&self) -> bool {
        self.completion == "system_snapshot"
            && bytes(self.observed_at_utc_ms)
            && self.duration_ms.is_finite()
            && self.duration_ms >= 0.0
            && matches!(
                self.availability.as_str(),
                "available" | "partial" | "unavailable"
            )
            && self
                .reason_code
                .as_ref()
                .is_none_or(|s| !s.is_empty() && s.len() <= 64)
            && self.data.valid()
    }
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SystemPermissions {
    revision: u64,
    system_information: bool,
    visible_applications: bool,
    audio_mutations: bool,
    pending: bool,
    session_only: bool,
}
impl SystemPermissions {
    fn validate(self) -> Result<Self, TextError> {
        if self.session_only && self.revision <= 9_007_199_254_740_990 {
            Ok(self)
        } else {
            Err(TextError::contract())
        }
    }
}

#[tauri::command]
pub async fn system_permissions(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<crate::backend::Supervisor>>,
) -> Result<SystemPermissions, TextError> {
    crate::application_permissions::check(&window, false, false).await?;
    let s = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let view: SystemPermissions =
            serde_json::from_value(s.permission_call("system_list", None)?)
                .map_err(|_| TextError::contract())?;
        view.validate()
    })
    .await
    .map_err(|_| TextError::contract())?
}
#[tauri::command]
pub async fn configure_system_permissions(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<crate::backend::Supervisor>>,
    revision: u64,
    system_information: bool,
    visible_applications: bool,
    audio_mutations: bool,
) -> Result<SystemPermissions, TextError> {
    // Like app revocation, remain usable with pending task approval; focused main only.
    crate::application_permissions::check(&window, true, true).await?;
    if revision > 9_007_199_254_740_990 {
        return Err(TextError::contract());
    }
    let s = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move||{
  let view:SystemPermissions=serde_json::from_value(s.permission_call("system_configure",Some(serde_json::json!({"revision":revision,"system_information":system_information,"visible_applications":visible_applications,"audio_mutations":audio_mutations})))?).map_err(|_|TextError::contract())?;view.validate()
 }).await.map_err(|_|TextError::contract())?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn all_nine_tools_have_closed_arguments_and_routing() {
        let id = "00000000-0000-0000-0000-000000000001";
        for name in [
            "windows.get_cpu_info",
            "windows.get_memory_info",
            "windows.get_power_status",
            "windows.get_disk_usage",
            "windows.get_system_info",
            "windows.get_output_volume",
            "windows.set_output_volume",
            "windows.set_output_mute",
            "windows.list_visible_apps",
        ] {
            let args = match name {
                "windows.get_disk_usage" => serde_json::json!({"drive":"C"}),
                "windows.set_output_volume" => serde_json::json!({"percent":30}),
                "windows.set_output_mute" => serde_json::json!({"muted":true}),
                _ => serde_json::json!({}),
            };
            let value = serde_json::json!({"task_id":id,"action_id":id,"tool_id":name,"arguments":args,"scope":scope(name).unwrap()});
            let action: crate::tasks::ActionRequest =
                serde_json::from_value(value.clone()).unwrap();
            assert!(action.validate().is_ok());
            assert_eq!(action.system_tool(), Some(name));
            let mut invalid = value;
            invalid["arguments"]["path"] = serde_json::json!("cmd.exe");
            assert!(serde_json::from_value::<crate::tasks::ActionRequest>(invalid).is_err());
            let route:crate::routing::RoutingDecision=serde_json::from_value(serde_json::json!({"schema_version":1,"source":"rule","kind":"tool_request","tool_id":name,"arguments":args})).unwrap();
            assert!(route.validate().is_ok());
            let model:crate::routing::RoutingDecision=serde_json::from_value(serde_json::json!({"schema_version":1,"source":"model","kind":"tool_request","tool_id":name,"arguments":args})).unwrap();
            assert!(model.validate().is_err());
        }
        for args in [
            serde_json::json!({"percent":true}),
            serde_json::json!({"percent":-1}),
            serde_json::json!({"percent":30.5}),
        ] {
            let value = serde_json::json!({"task_id":id,"action_id":id,"tool_id":"windows.set_output_volume","arguments":args,"scope":"windows.audio.control"});
            assert!(serde_json::from_value::<crate::tasks::ActionRequest>(value).is_err());
        }
    }
    #[test]
    fn bounded_measurement_schema_rejects_private_extra_fields_and_wrong_kind() {
        let raw = serde_json::json!({"completion":"system_snapshot","observed_at_utc_ms":1000,"duration_ms":1.0,"availability":"available","reason_code":null,"data":{"kind":"memory","total_bytes":8,"available_bytes":2,"used_bytes":6,"utilization_percent":75.0}});
        let detail: SystemDetails = serde_json::from_value(raw.clone()).unwrap();
        assert!(detail.valid());
        assert!(detail.matches_tool("windows.get_memory_info"));
        assert!(!detail.matches_tool("windows.get_cpu_info"));
        let mut extra = raw.clone();
        extra["data"]["command_line"] = serde_json::json!("private");
        assert!(serde_json::from_value::<SystemDetails>(extra).is_err());
        let mut wrong = raw.clone();
        wrong["data"]["used_bytes"] = serde_json::json!(7);
        assert!(!serde_json::from_value::<SystemDetails>(wrong)
            .unwrap()
            .valid());
        let mut missing = raw;
        missing.as_object_mut().unwrap().remove("reason_code");
        assert!(serde_json::from_value::<SystemDetails>(missing).is_err());
    }
    #[test]
    fn only_main_capability_can_change_system_permissions() {
        let launcher = include_str!("../capabilities/launcher.json");
        let main = include_str!("../capabilities/main.json");
        assert!(!launcher.contains("allow-system-permissions"));
        assert!(!launcher.contains("allow-configure-system-permissions"));
        assert!(main.contains("allow-configure-system-permissions"));
    }
}
