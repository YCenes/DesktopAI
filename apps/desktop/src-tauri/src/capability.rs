//! Trusted main-window lifecycle operations. No evidence input or native dispatch.
use crate::{backend::Supervisor, routing::required_nullable, tasks::identifier, text::TextError};
use serde::Deserialize;
use std::sync::Arc;
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn authenticated_backend_lifecycle_payloads_and_authority_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/capability_contract_fixture.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env_remove("AI_GATEWAY_API_KEY")
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "{}",
            String::from_utf8_lossy(&out.stderr)
        );
        let data: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        for v in data.as_object().unwrap().values() {
            decode(v.clone()).unwrap();
        }
        for mode in 0..5 {
            let mut v = data["accepted"].clone();
            match mode {
                0 => v["accounting_valid"] = serde_json::json!(false),
                1 => v["binding_sha256"] = serde_json::json!("bad"),
                2 => v["inference_count"] = serde_json::json!(2),
                3 => v["permissions"] = serde_json::json!(true),
                _ => v
                    .as_object_mut()
                    .unwrap()
                    .remove("expires_at")
                    .map(|_| ())
                    .unwrap(),
            };
            assert!(decode(v).is_err());
        }
        for v in [
            serde_json::json!({"operation":"capability_start","operation_id":"bad","authorization_id":"bad","goal":"arbitrary"}),
            serde_json::json!({"operation":"capability_accept","operation_id":"bad","evidence":{}}),
        ] {
            assert!(serde_json::from_value::<Request>(v).is_err());
        }
        assert!(!include_str!("../capabilities/launcher.json").contains("allow-planner-request"));
    }
}
#[derive(Deserialize)]
#[serde(tag = "operation", deny_unknown_fields)]
enum Request {
    #[serde(rename = "capability_state")]
    State,
    #[serde(rename = "capability_prepare")]
    Prepare,
    #[serde(rename = "capability_start")]
    Start {
        operation_id: String,
        authorization_id: String,
    },
    #[serde(rename = "capability_accept")]
    Accept { operation_id: String },
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    #[serde(default)]
    probe_instructions: Option<String>,
    status: String,
    model_id: String,
    requested_provider: String,
    phase: String,
    probe_goal: String,
    reservation_state: String,
    #[serde(deserialize_with = "required_nullable")]
    actual_provider: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    binding_sha256: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    evidence_binding_sha256: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    verified_at: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    expires_at: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    failure_code: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    operation_id: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    authorization_id: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    estimated_usd: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    recorded_usd: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    schema_valid: Option<bool>,
    #[serde(deserialize_with = "required_nullable")]
    grounding_valid: Option<bool>,
    #[serde(deserialize_with = "required_nullable")]
    accounting_valid: Option<bool>,
    #[serde(deserialize_with = "required_nullable")]
    http_status: Option<u16>,
    #[serde(deserialize_with = "required_nullable")]
    finish_status: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    input_tokens: Option<u64>,
    #[serde(deserialize_with = "required_nullable")]
    output_tokens: Option<u64>,
    #[serde(deserialize_with = "required_nullable")]
    latency_ms: Option<f64>,
    cooldown_seconds: u32,
    inference_count: u8,
}
fn hash(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn money(s: &str) -> bool {
    let p: Vec<_> = s.split('.').collect();
    p.len() == 2
        && !p[0].is_empty()
        && p[0].len() <= 3
        && p[0].bytes().all(|b| b.is_ascii_digit())
        && p[1].len() == 9
        && p[1].bytes().all(|b| b.is_ascii_digit())
}
fn stamp(s: &str) -> bool {
    s.len() >= 25
        && s.len() <= 32
        && s.is_ascii()
        && s.ends_with("+00:00")
        && s.bytes()
            .all(|b| b.is_ascii_digit() || b"-T:.+".contains(&b))
}
pub fn decode(value: serde_json::Value) -> Result<serde_json::Value, TextError> {
    let r: Reply = serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
    if value
        .as_object()
        .is_some_and(|o| o.contains_key("probe_instructions"))
        && !r
            .probe_instructions
            .as_ref()
            .is_some_and(|s| !s.is_empty() && s.len() <= 1024)
    {
        return Err(TextError::contract());
    }
    if !matches!(
        r.status.as_str(),
        "unverified"
            | "valid"
            | "expired"
            | "binding_mismatch"
            | "provider_disabled"
            | "credential_unavailable"
            | "pricing_unavailable"
            | "budget_unavailable"
            | "verification_failed"
    ) || r.model_id.len() > 64
        || r.requested_provider != "mistral"
        || !matches!(
            r.phase.as_str(),
            "idle" | "prepared" | "running" | "passed" | "failed" | "unknown" | "accepted"
        )
        || r.probe_goal != "CPU ve RAM kullanımımı birlikte göster."
        || !matches!(
            r.reservation_state.as_str(),
            "not_reserved" | "uncertain" | "recorded"
        )
        || r.cooldown_seconds > 86400
        || r.inference_count > 1
    {
        return Err(TextError::contract());
    }
    if r.actual_provider
        .as_deref()
        .is_some_and(|s| !matches!(s, "mistral" | "mismatch"))
        || r.failure_code.as_ref().is_some_and(|s| {
            s.is_empty() || s.len() > 64 || !s.bytes().all(|b| b.is_ascii_uppercase() || b == b'_')
        })
    {
        return Err(TextError::contract());
    }
    for s in [&r.binding_sha256, &r.evidence_binding_sha256]
        .into_iter()
        .flatten()
    {
        if !hash(s) {
            return Err(TextError::contract());
        }
    }
    for s in [&r.estimated_usd, &r.recorded_usd].into_iter().flatten() {
        if !money(s) {
            return Err(TextError::contract());
        }
    }
    for s in [&r.verified_at, &r.expires_at].into_iter().flatten() {
        if !stamp(s) {
            return Err(TextError::contract());
        }
    }
    for s in [&r.operation_id, &r.authorization_id].into_iter().flatten() {
        identifier(s)?;
    }
    if (r.phase == "idle") != r.operation_id.is_none()
        || r.authorization_id.is_some() && r.phase != "prepared"
        || r.verified_at.is_none() != r.expires_at.is_none()
        || r.http_status.is_some_and(|n| !(100..=599).contains(&n))
        || r.finish_status.as_deref().is_some_and(|s| {
            !matches!(
                s,
                "stop" | "length" | "tool_calls" | "function_call" | "content_filter" | "other"
            )
        })
        || r.input_tokens.is_some_and(|n| n > 9007199254740991)
        || r.output_tokens.is_some_and(|n| n > 9007199254740991)
        || r.latency_ms
            .is_some_and(|n| !n.is_finite() || !(0.0..=86400000.0).contains(&n))
    {
        return Err(TextError::contract());
    }
    if matches!(r.phase.as_str(), "passed" | "accepted")
        && !(r.schema_valid == Some(true)
            && r.grounding_valid == Some(true)
            && r.accounting_valid == Some(true)
            && r.reservation_state == "recorded"
            && r.inference_count == 1
            && r.verified_at.is_some())
    {
        return Err(TextError::contract());
    }
    Ok(value)
}
pub async fn request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    value: serde_json::Value,
) -> Result<serde_json::Value, TextError> {
    let mut value = value;
    let profile = value
        .as_object_mut()
        .ok_or_else(TextError::contract)?
        .remove("profile")
        .unwrap_or(serde_json::json!("ordinary"));
    if profile != "ordinary" && profile != "instruction" {
        return Err(TextError::contract());
    }
    let op: Request = serde_json::from_value(value).map_err(|_| TextError::contract())?;
    crate::application_permissions::check(&window, !matches!(op, Request::State), false).await?;
    let mut expected = None;
    let (path, body, post) = match op {
        Request::State => ("/capability/state", None, false),
        Request::Prepare => ("/capability/prepare", Some(serde_json::json!({})), true),
        Request::Start {
            operation_id,
            authorization_id,
        } => {
            identifier(&operation_id)?;
            identifier(&authorization_id)?;
            expected = Some(operation_id.clone());
            (
                "/capability/start",
                Some(
                    serde_json::json!({"operation_id":operation_id,"authorization_id":authorization_id}),
                ),
                true,
            )
        }
        Request::Accept { operation_id } => {
            identifier(&operation_id)?;
            expected = Some(operation_id.clone());
            (
                "/capability/accept",
                Some(serde_json::json!({"operation_id":operation_id})),
                true,
            )
        }
    };
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let path = if profile == "instruction" {
            path.replacen("/capability/", "/instruction-capability/", 1)
        } else {
            path.to_string()
        };
        let v = decode(supervisor.plan_call(&path, body, post)?)?;
        if (profile == "instruction")
            != v.as_object()
                .is_some_and(|o| o.contains_key("probe_instructions"))
        {
            return Err(TextError::contract());
        }
        if expected.is_some_and(|id| v["operation_id"] != id) {
            return Err(TextError::contract());
        }
        Ok(v)
    })
    .await
    .map_err(|_| TextError::contract())?
}
