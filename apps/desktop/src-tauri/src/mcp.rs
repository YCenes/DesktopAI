//! Fixed CAN-owned MCP policy and main-window IPC. Never accepts a launch vector.
use crate::{backend::Supervisor, tasks::identifier, text::TextError};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::Arc;
fn hash(v: &str) -> bool {
    v.len() == 64
        && v.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn rev(n: u64) -> bool {
    n <= 9_007_199_254_740_990
}
fn plain(s: &str, n: usize) -> bool {
    !s.is_empty() && s.chars().count() <= n && !s.chars().any(|c| {
        c.is_control()
            || matches!(c,'\u{200b}'..='\u{200f}'|'\u{202a}'..='\u{202e}'|'\u{2060}'..='\u{206f}')
    })
}
pub fn policy(name: &str) -> Value {
    let p: Value =
        serde_json::from_str(include_str!("../../../../contracts/mcp_can_help.json")).unwrap();
    p[name].clone()
}
fn name(tool: &str) -> Option<&str> {
    match tool {
        "mcp.can_help.search_topics" => Some("search_topics"),
        "mcp.can_help.get_topic" => Some("get_topic"),
        _ => None,
    }
}
fn exact(v: &Value, keys: &[&str]) -> bool {
    v.as_object()
        .is_some_and(|o| o.len() == keys.len() && keys.iter().all(|k| o.contains_key(*k)))
}
fn topic(v: &Value) -> bool {
    matches!(
        v.as_str(),
        Some("memory_basics" | "storage_basics" | "power_basics")
    )
}
pub(crate) fn parameters(n: &str, v: &Value) -> bool {
    match n {
        "search_topics" => {
            exact(v, &["category", "limit"])
                && matches!(
                    v["category"].as_str(),
                    Some("all" | "memory" | "storage" | "power")
                )
                && v["limit"].as_u64().is_some_and(|n| (1..=3).contains(&n))
        }
        "get_topic" => exact(v, &["topic_id"]) && topic(&v["topic_id"]),
        _ => false,
    }
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Arguments {
    pub server_admission_id: String,
    pub tool_admission_id: String,
    pub connection_epoch: String,
    pub revision: u64,
    pub config_sha256: String,
    pub contract_sha256: String,
    pub parameters: Value,
}
impl Arguments {
    pub fn valid(&self, n: &str) -> bool {
        identifier(&self.server_admission_id).is_ok()
            && identifier(&self.tool_admission_id).is_ok()
            && identifier(&self.connection_epoch).is_ok()
            && rev(self.revision)
            && hash(&self.config_sha256)
            && policy(n)["contract_sha256"] == self.contract_sha256
            && parameters(n, &self.parameters)
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Details {
    pub completion: String,
    pub server_id: String,
    pub tool_id: String,
    pub contract_sha256: String,
    pub data: Value,
}
impl Details {
    pub fn valid(&self) -> bool {
        let Some(n) = name(&self.tool_id) else {
            return false;
        };
        if self.completion != "mcp_result"
            || self.server_id != "can_help"
            || policy(n)["contract_sha256"] != self.contract_sha256
            || self.data["data_origin"] != "demo"
        {
            return false;
        }
        let d = &self.data;
        match n {
            "search_topics" => {
                exact(d, &["ids", "data_origin"])
                    && d["ids"].as_array().is_some_and(|a| {
                        a.len() <= 3
                            && a.iter()
                                .enumerate()
                                .all(|(i, v)| topic(v) && !a[..i].contains(v))
                    })
            }
            _ => {
                exact(d, &["topic_id", "title", "advice", "data_origin"])
                    && topic(&d["topic_id"])
                    && d["title"].as_str().is_some_and(|s| plain(s, 80))
                    && d["advice"].as_str().is_some_and(|s| plain(s, 1024))
            }
        }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tool {
    tool_id: String,
    name: String,
    description: String,
    input_schema: Value,
    output_schema: Value,
    contract_sha256: String,
    discovered: bool,
    admission_id: Option<String>,
    revision: u64,
    enabled: bool,
    admitted: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct State {
    server_id: String,
    protocol: String,
    sdk_version: String,
    config_sha256: Option<String>,
    server_admission_id: Option<String>,
    server_admitted: bool,
    connected: bool,
    connection_epoch: Option<String>,
    discovered: bool,
    tool_call_count: u64,
    permission_enabled: bool,
    revision: u64,
    tools: Vec<Tool>,
    failure_code: Option<String>,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Preview {
    ticket: String,
    tool_id: String,
    arguments: Arguments,
    ttl_seconds: u32,
}
pub fn decode(v: Value, preview: bool) -> Result<Value, TextError> {
    if preview {
        let p: Preview = serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
        let n = name(&p.tool_id).ok_or_else(TextError::contract)?;
        if identifier(&p.ticket).is_err() || p.ttl_seconds != 120 || !p.arguments.valid(n) {
            return Err(TextError::contract());
        }
        return Ok(v);
    }
    let s: State = serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
    if s.server_id != "can_help"
        || s.protocol != "2026-07-28"
        || s.sdk_version != "2.3.0"
        || s.config_sha256.as_ref().is_some_and(|h| !hash(h))
        || s.server_admission_id
            .as_ref()
            .is_some_and(|id| identifier(id).is_err())
        || s.connected != s.connection_epoch.is_some()
        || s.connection_epoch
            .as_ref()
            .is_some_and(|id| identifier(id).is_err())
        || s.discovered && !s.connected
        || s.permission_enabled && !s.connected
        || s.server_admitted && s.config_sha256.is_none()
        || !rev(s.tool_call_count)
        || !rev(s.revision)
        || s.tools.len() != 2
        || s.failure_code.as_ref().is_some_and(|e| {
            e.is_empty() || e.len() > 64 || !e.bytes().all(|b| b.is_ascii_uppercase() || b == b'_')
        })
    {
        return Err(TextError::contract());
    }
    let mut seen = std::collections::HashSet::new();
    for t in &s.tools {
        let p = policy(&t.name);
        if !seen.insert(&t.name)
            || name(&t.tool_id) != Some(t.name.as_str())
            || p.is_null()
            || p["description"] != t.description
            || p["inputSchema"] != t.input_schema
            || p["outputSchema"] != t.output_schema
            || p["contract_sha256"] != t.contract_sha256
            || !rev(t.revision)
            || t.admitted && t.admission_id.is_none()
            || t.admission_id
                .as_ref()
                .is_some_and(|id| identifier(id).is_err())
            || t.discovered && !s.discovered
            || t.enabled && t.admission_id.is_none()
        {
            return Err(TextError::contract());
        }
    }
    Ok(v)
}
#[derive(Deserialize)]
#[serde(tag = "operation", deny_unknown_fields)]
enum Request {
    #[serde(rename = "mcp_state")]
    State {},
    #[serde(rename = "mcp_server_admit")]
    ServerAdmit { config_sha256: String },
    #[serde(rename = "mcp_connect")]
    Connect {},
    #[serde(rename = "mcp_discover")]
    Discover {},
    #[serde(rename = "mcp_list_tools")]
    ListTools {},
    #[serde(rename = "mcp_tool_admit")]
    ToolAdmit {
        name: String,
        contract_sha256: String,
    },
    #[serde(rename = "mcp_tool_enable")]
    ToolEnable {
        name: String,
        revision: u64,
        enabled: bool,
    },
    #[serde(rename = "mcp_permission")]
    Permission { revision: u64, enabled: bool },
    #[serde(rename = "mcp_preview")]
    Preview { name: String, parameters: Value },
    #[serde(rename = "mcp_submit")]
    Submit { ticket: String, request_id: String },
    #[serde(rename = "mcp_disconnect")]
    Disconnect {},
}
pub async fn request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    operation: String,
    body: Value,
) -> Result<Value, TextError> {
    if operation.starts_with("mcp_github_"){return crate::github_mcp::request(window,state,operation,body).await}
    let mut b = body.as_object().ok_or_else(TextError::contract)?.clone();
    if b.contains_key("operation") {
        return Err(TextError::contract());
    }
    b.insert("operation".into(), json!(operation));
    let op: Request =
        serde_json::from_value(Value::Object(b)).map_err(|_| TextError::contract())?;
    crate::application_permissions::check(&window, !matches!(op, Request::State {}), false).await?;
    let preview = matches!(op, Request::Preview { .. });
    let submit = matches!(op, Request::Submit { .. });
    let mut expected = None;
    let (path, data) = match op {
        Request::State {} => ("state", None),
        Request::Connect {} => ("connect", Some(json!({}))),
        Request::Discover {} => ("discover", Some(json!({}))),
        Request::ListTools {} => ("list-tools", Some(json!({}))),
        Request::Disconnect {} => ("disconnect", Some(json!({}))),
        Request::ServerAdmit { config_sha256 } => {
            if !hash(&config_sha256) {
                return Err(TextError::contract());
            }
            ("server-admit", Some(json!({"config_sha256":config_sha256})))
        }
        Request::ToolAdmit {
            name,
            contract_sha256,
        } => {
            if policy(&name)["contract_sha256"] != contract_sha256 {
                return Err(TextError::contract());
            }
            (
                "tool-admit",
                Some(json!({"name":name,"contract_sha256":contract_sha256})),
            )
        }
        Request::ToolEnable {
            name,
            revision,
            enabled,
        } => {
            if policy(&name).is_null() || !rev(revision) {
                return Err(TextError::contract());
            }
            (
                "tool-enable",
                Some(json!({"name":name,"revision":revision,"enabled":enabled})),
            )
        }
        Request::Permission { revision, enabled } => {
            if !rev(revision) {
                return Err(TextError::contract());
            }
            (
                "permission",
                Some(json!({"revision":revision,"enabled":enabled})),
            )
        }
        Request::Preview {
            name,
            parameters: p,
        } => {
            if !parameters(&name, &p) {
                return Err(TextError::contract());
            }
            ("preview", Some(json!({"name":name,"parameters":p})))
        }
        Request::Submit { ticket, request_id } => {
            identifier(&ticket)?;
            identifier(&request_id)?;
            expected = Some(request_id.clone());
            (
                "submit",
                Some(json!({"ticket":ticket,"request_id":request_id})),
            )
        }
    };
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let v = supervisor.plan_call(&format!("/mcp/{path}"), data, path != "state")?;
        if submit {
            let t: crate::tasks::TaskView =
                serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
            t.validate()?;
            if expected.as_deref() != Some(t.action.task_id()) {
                return Err(TextError::contract());
            }
            Ok(v)
        } else {
            decode(v, preview)
        }
    })
    .await
    .map_err(|_| TextError::contract())?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn actual_mcp_authenticated_sqlite_stdio_contracts() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/mcp_contract_fixture.py"))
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
        let d: Value = serde_json::from_slice(&out.stdout).unwrap();
        for key in ["initial", "listed", "state", "disconnected"] {
            decode(d[key].clone(), false).unwrap();
        }
        for v in d["previews"].as_array().unwrap() {
            decode(v.clone(), true).unwrap();
        }
        for v in d["tasks"].as_array().unwrap() {
            let t: crate::tasks::TaskView = serde_json::from_value(v.clone()).unwrap();
            t.validate().unwrap();
        }
        for mode in 0..5 {
            let mut v = d["state"].clone();
            match mode {
                0 => v["tools"][0]["input_schema"]["additionalProperties"] = json!(true),
                1 => v["tools"][0]["tool_id"] = json!("windows.set_output_mute"),
                2 => v["connection_epoch"] = Value::Null,
                3 => v["command"] = json!("forbidden"),
                _ => v["tools"][1] = v["tools"][0].clone(),
            };
            assert!(decode(v, false).is_err());
        }
    }
    #[test]
    fn request_is_not_arbitrary_launch_or_authorization() {
        for v in [
            json!({"operation":"mcp_connect","command":"anything"}),
            json!({"operation":"mcp_submit","ticket":"x","request_id":"x","approval":true}),
        ] {
            assert!(serde_json::from_value::<Request>(v).is_err())
        }
        assert!(!parameters(
            "search_topics",
            &json!({"category":"all","limit":true})
        ));
    }
}
