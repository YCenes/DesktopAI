//! Main-only explicit cloud proposal. No credentials or native execution in this module.
use crate::{backend::Supervisor, plans::PlanView, tasks::identifier, text::TextError};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn actual_authenticated_backend_payloads_and_dynamic_plan_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        }))
        .arg(root.join("apps/backend/tests/planner_contract_fixture.py"))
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
        for key in ["state", "configured", "eligible", "ready"] {
            decode(data[key].clone()).unwrap();
        }
        crate::plans::decode(data["completed"].clone(), false).unwrap();
        crate::plans::decode(data["preview"].clone(), false).unwrap();
        crate::plans::decode(data["preview_listing"].clone(), true).unwrap();
        assert_eq!(data["preview"], data["ready"]["plan"]);
        assert_eq!(
            data["preview"]["spec"]["plan_id"],
            data["completed"]["spec"]["plan_id"]
        );
        for mode in 0..6 {
            let mut p = data["ready"].clone();
            match mode {
                0 => {
                    p["plan"]["spec"]["steps"][0]["tool_id"] =
                        serde_json::json!("windows.set_output_volume")
                }
                1 => p["plan"]["spec"]["steps"][0]["depends_on"] = serde_json::json!(["s2"]),
                2 => p["plan"]["spec"]["provenance"]["approved"] = serde_json::json!(true),
                3 => p["plan"]["spec"]["schema_version"] = serde_json::json!(3),
                4 => p["plan"]["spec"]["steps"][1]["step_id"] = serde_json::json!("s1"),
                _ => p["goal"] = serde_json::json!("different goal"),
            }
            assert!(decode(p).is_err());
        }
        assert!(include_str!("../capabilities/main.json").contains("allow-planner-request"));
        assert!(!include_str!("../capabilities/launcher.json").contains("allow-planner-request"));
    }
    #[test]
    fn instruction_api_v6_and_context_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/instruction_contract_fixture.py"))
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
        let v: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        crate::skill_import::decode_preview(v["preview"].clone()).unwrap();
        crate::plans::decode_skills(v["listing"].clone(), true).unwrap();
        for key in ["eligible", "ready"] {
            decode(v[key].clone()).unwrap();
        }
        for key in [
            "capability_state",
            "capability_passed",
            "capability_accepted",
        ] {
            crate::capability::decode(v[key].clone()).unwrap();
        }
        for key in ["draft", "final"] {
            crate::plans::decode(v[key].clone(), false).unwrap();
        }
        for mode in 0..4 {
            let mut bad = v["ready"].clone();
            match mode {
                0 => bad["plan"]["spec"]["provenance"]["approved"] = serde_json::json!(true),
                1 => bad["plan"]["spec"]["skill"]["origin"] = serde_json::json!("builtin"),
                2 => bad["instruction"]["revision"] = serde_json::json!(true),
                _ => {
                    bad["plan"]["spec"]["steps"][0]["tool_id"] =
                        serde_json::json!("windows.set_output_volume")
                }
            };
            assert!(decode(bad).is_err());
        }
    }
    #[test]
    fn client_cannot_supply_native_authority_or_arbitrary_paths() {
        for value in [
            serde_json::json!({"operation":"configure","enabled":true,"approved":true}),
            serde_json::json!({"operation":"start","goal":"g","ticket":"t","request_id":"r","path":"private"}),
        ] {
            assert!(serde_json::from_value::<Request>(value).is_err());
        }
    }
}

#[derive(Deserialize)]
#[serde(tag = "operation", deny_unknown_fields)]
pub enum Request {
    #[serde(rename = "state")]
    State,
    #[serde(rename = "configure")]
    Configure { enabled: bool },
    #[serde(rename = "inspect")]
    Inspect { goal: String },
    #[serde(rename = "instruction_inspect")]
    InstructionInspect {
        goal: String,
        skill_id: String,
        revision: u64,
    },
    #[serde(rename = "instruction_detail")]
    InstructionDetail { skill_id: String },
    #[serde(rename = "skill_suggestions")]
    SkillSuggestions { goal: String },
    #[serde(rename = "start")]
    Start {
        goal: String,
        ticket: String,
        request_id: String,
    },
    #[serde(rename = "get")]
    Get { request_id: String },
    #[serde(rename = "cancel")]
    Cancel { request_id: String },
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct Reply {
    #[serde(default)]
    instruction: Option<serde_json::Value>,
    enabled: bool,
    status: String,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    goal: Option<String>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    ticket: Option<String>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    request_id: Option<String>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    reply: Option<String>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    plan: Option<PlanView>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    estimated_usd: Option<String>,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    actual_usd: Option<String>,
    usage_known: bool,
    #[serde(deserialize_with = "crate::routing::required_nullable")]
    block_code: Option<String>,
}
pub fn decode_context(v: &serde_json::Value) -> Result<(), TextError> {
    let o = v.as_object().ok_or_else(TextError::contract)?;
    let keys = [
        "skill_id",
        "version",
        "manifest_sha256",
        "admission_id",
        "revision",
        "instructions",
        "model_id",
        "requested_provider",
        "binding_sha256",
    ];
    let hash = |x: &serde_json::Value| {
        x.as_str().is_some_and(|s| {
            s.len() == 64
                && s.bytes()
                    .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        })
    };
    if o.len() != keys.len()
        || keys.iter().any(|k| !o.contains_key(*k))
        || !v["skill_id"]
            .as_str()
            .is_some_and(crate::plans::instruction_id)
        || !v["version"]
            .as_str()
            .is_some_and(crate::plans::instruction_version)
        || !hash(&v["manifest_sha256"])
        || !v["revision"]
            .as_u64()
            .is_some_and(|n| n <= 9_007_199_254_740_990)
        || !v["instructions"]
            .as_str()
            .is_some_and(|s| !s.is_empty() && s.len() <= 1024)
        || !v["model_id"].as_str().is_some_and(|s| {
            !s.is_empty()
                && s.len() <= 64
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"/_.-".contains(&b))
        })
        || v["requested_provider"] != "mistral"
        || !v["binding_sha256"].is_null() && !hash(&v["binding_sha256"])
    {
        return Err(TextError::contract());
    }
    identifier(v["admission_id"].as_str().ok_or_else(TextError::contract)?)?;
    Ok(())
}
pub fn decode(value: serde_json::Value) -> Result<serde_json::Value, TextError> {
    if !value["plan"].is_null() {
        crate::plans::spec_shape(&value["plan"]["spec"])?;
    }
    let r: Reply = serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
    if value
        .as_object()
        .is_some_and(|o| o.contains_key("instruction"))
    {
        decode_context(r.instruction.as_ref().ok_or_else(TextError::contract)?)?;
        if !value["plan"].is_null() {
            if value["plan"]["spec"]["schema_version"] != 6 {
                return Err(TextError::contract());
            }
            for k in [
                "skill_id",
                "version",
                "manifest_sha256",
                "admission_id",
                "revision",
            ] {
                if value["plan"]["spec"]["skill"][k] != value["instruction"][k] {
                    return Err(TextError::contract());
                }
            }
        }
    } else if value["plan"]["spec"]["schema_version"] == 6 {
        return Err(TextError::contract());
    }
    if !matches!(
        r.status.as_str(),
        "idle"
            | "eligible"
            | "running"
            | "ready"
            | "clarification"
            | "unsupported"
            | "failed"
            | "cancelled"
    ) || r
        .goal
        .as_ref()
        .is_some_and(|s| s.is_empty() || s.chars().count() > 500)
        || r.reply.as_ref().is_some_and(|s| s.chars().count() > 1024)
        || r.block_code.as_ref().is_some_and(|s| {
            s.is_empty() || s.len() > 64 || !s.bytes().all(|b| b.is_ascii_uppercase() || b == b'_')
        })
        || (r.status == "ready") != r.plan.is_some()
        || (r.status == "eligible") != r.ticket.is_some()
    {
        return Err(TextError::contract());
    }
    for id in [&r.ticket, &r.request_id].into_iter().flatten() {
        identifier(id)?;
    }
    for cost in [&r.estimated_usd, &r.actual_usd].into_iter().flatten() {
        let parts: Vec<_> = cost.split('.').collect();
        if parts.len() > 2
            || parts[0].is_empty()
            || parts[0].len() > 16
            || !parts[0].bytes().all(|b| b.is_ascii_digit())
            || parts.get(1).is_some_and(|s| {
                s.is_empty() || s.len() > 9 || !s.bytes().all(|b| b.is_ascii_digit())
            })
        {
            return Err(TextError::contract());
        }
    }
    if matches!(r.status.as_str(), "eligible" | "running" | "ready") && r.goal.is_none()
        || matches!(r.status.as_str(), "running" | "ready") && r.request_id.is_none()
    {
        return Err(TextError::contract());
    }
    if let Some(p) = r.plan {
        p.validate()?;
        if !p.matches_planner(
            r.goal.as_deref().ok_or_else(TextError::contract)?,
            r.request_id.as_deref().ok_or_else(TextError::contract)?,
        ) {
            return Err(TextError::contract());
        }
    }
    Ok(value)
}
#[tauri::command]
pub async fn planner_request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    payload: serde_json::Value,
) -> Result<serde_json::Value, TextError> {
    if payload["operation"]
        .as_str()
        .is_some_and(|s| s.starts_with("capability_"))
    {
        return crate::capability::request(window, state, payload).await;
    }
    let request: Request = serde_json::from_value(payload).map_err(|_| TextError::contract())?;
    crate::application_permissions::check(
        &window,
        matches!(
            request,
            Request::Configure { .. }
                | Request::Inspect { .. }
                | Request::Start { .. }
                | Request::InstructionInspect { .. }
        ),
        false,
    )
    .await?;
    let mut expected_id = None;
    let mut expected_goal = None;
    let (path, body, post) = match request {
        Request::State => ("/planner/state".into(), None, false),
        Request::Configure { enabled } => (
            "/planner/configure".into(),
            Some(serde_json::json!({"enabled":enabled})),
            true,
        ),
        Request::Inspect { goal } => {
            expected_goal = Some(goal.clone());
            (
                "/planner/inspect".into(),
                Some(serde_json::json!({"goal":goal})),
                true,
            )
        }
        Request::InstructionInspect {
            goal,
            skill_id,
            revision,
        } => {
            if !crate::plans::instruction_id(&skill_id) || revision > 9_007_199_254_740_990 {
                return Err(TextError::contract());
            }
            expected_goal = Some(goal.clone());
            (
                "/planner/instruction-inspect".into(),
                Some(serde_json::json!({"goal":goal,"skill_id":skill_id,"revision":revision})),
                true,
            )
        }
        Request::InstructionDetail { skill_id } => {
            if !crate::plans::instruction_id(&skill_id) {
                return Err(TextError::contract());
            }
            let supervisor = state.inner().clone();
            return tauri::async_runtime::spawn_blocking(move || {
                let v = supervisor.plan_call(
                    &format!("/instruction-skills/{skill_id}"),
                    None,
                    false,
                )?;
                if v.as_object().is_none_or(|o| o.len() != 2)
                    || v["skill"]["skill_id"] != skill_id
                    || v["skill"]["origin"] != "imported_instruction"
                    || !v["instructions"]
                        .as_str()
                        .is_some_and(|s| !s.is_empty() && s.len() <= 1024)
                {
                    return Err(TextError::contract());
                }
                crate::plans::decode_skill(v["skill"].clone(), false)?;
                Ok(v)
            })
            .await
            .map_err(|_| TextError::contract())?;
        }
        Request::SkillSuggestions { goal } => {
            if goal.is_empty() || goal.chars().count() > 500 {
                return Err(TextError::contract());
            }
            let supervisor = state.inner().clone();
            return tauri::async_runtime::spawn_blocking(move || {
                crate::plans::decode_skills(
                    supervisor.plan_call(
                        "/skill-suggestions",
                        Some(serde_json::json!({"goal":goal})),
                        true,
                    )?,
                    true,
                )
            })
            .await
            .map_err(|_| TextError::contract())?;
        }
        Request::Start {
            goal,
            ticket,
            request_id,
        } => {
            identifier(&ticket)?;
            identifier(&request_id)?;
            expected_id = Some(request_id.clone());
            expected_goal = Some(goal.clone());
            (
                "/planner/start".into(),
                Some(serde_json::json!({"goal":goal,"ticket":ticket,"request_id":request_id})),
                true,
            )
        }
        Request::Get { request_id } => {
            identifier(&request_id)?;
            expected_id = Some(request_id.clone());
            (format!("/planner/requests/{request_id}"), None, false)
        }
        Request::Cancel { request_id } => {
            identifier(&request_id)?;
            expected_id = Some(request_id.clone());
            (
                format!("/planner/requests/{request_id}/cancel"),
                Some(serde_json::json!({})),
                true,
            )
        }
    };
    if expected_goal
        .as_ref()
        .is_some_and(|g| g.is_empty() || g.chars().count() > 500)
    {
        return Err(TextError::contract());
    }
    let s = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let value = decode(s.plan_call(&path, body, post)?)?;
        if expected_goal.is_some_and(|g| value["goal"] != g)
            || expected_id.is_some_and(|id| value["request_id"] != id)
        {
            return Err(TextError::contract());
        }
        Ok(value)
    })
    .await
    .map_err(|_| TextError::contract())?
}
