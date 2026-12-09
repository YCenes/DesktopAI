//! Reviewed remote profile. No arbitrary endpoint, headers or saved-secret readback.
use crate::{backend::Supervisor, tasks::identifier, text::TextError};
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::sync::Arc;
pub const ENDPOINT: &str = "https://api.githubcopilot.com/mcp/readonly";
pub const NAMES: [&str; 3] = ["get_file_contents", "list_issues", "list_pull_requests"];
fn profile_hash() -> String {
    let v: Value =
        serde_json::from_str(include_str!("../../../../contracts/mcp_github.json")).unwrap();
    v["profile_sha256"].as_str().unwrap().to_owned()
}
fn hash(v: &str) -> bool {
    v.len() == 64
        && v.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn exact(v: &Value, k: &[&str]) -> bool {
    v.as_object()
        .is_some_and(|o| o.len() == k.len() && k.iter().all(|x| o.contains_key(*x)))
}
fn rev(v: u64) -> bool {
    v <= 9_007_199_254_740_990
}
fn text(v: &Value, n: usize) -> bool {
    v.as_str().is_some_and(|s| {
        !s.is_empty() && s.chars().count() <= n && !s.chars().any(char::is_control)
    })
}
pub fn parameters(name: &str, v: &Value, canonical: bool) -> bool {
    if !NAMES.contains(&name) || !text(&v["owner"], 39) || !text(&v["repo"], 100) {
        return false;
    }
    for key in ["owner", "repo"] {
        if !v[key]
            .as_str()
            .unwrap()
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || b"_.-".contains(&b))
        {
            return false;
        }
    }
    if name == "get_file_contents" {
        let reference = if v.get("ref").is_some() { "ref" } else { "sha" };
        if !exact(v, &["owner", "repo", "path", reference]) || !text(&v["path"], 240) {
            return false;
        }
        let p = v["path"].as_str().unwrap();
        if p.contains(['\\', ':', '%']) || p.split('/').any(|p| ["", ".", ".."].contains(&p)) {
            return false;
        }
        let r = v[reference].as_str().unwrap_or("");
        if reference == "sha" {
            return [40, 64].contains(&r.len()) && r.bytes().all(|b| b.is_ascii_hexdigit());
        }
        return r.len() <= 160
            && (r.starts_with("refs/heads/") || r.starts_with("refs/tags/"))
            && !r.contains("..")
            && r.bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_./-".contains(&b));
    }
    let mut keys = vec!["owner", "repo", "state", "perPage"];
    if canonical {
        keys.push("fields");
        if name == "list_pull_requests" {
            keys.push("page");
            if v["page"] != 1 {
                return false;
            }
        }
    }
    let expected = if name == "list_issues" {
        json!(["number", "title", "state", "updated_at"])
    } else {
        json!(["number", "title", "state", "draft", "html_url"])
    };
    exact(v, &keys)
        && v["perPage"].as_u64().is_some_and(|n| (1..=10).contains(&n))
        && (if name == "list_issues" {
            ["OPEN", "CLOSED"].contains(&v["state"].as_str().unwrap_or(""))
        } else {
            ["open", "closed", "all"].contains(&v["state"].as_str().unwrap_or(""))
        })
        && (!canonical || v["fields"] == expected)
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Arguments {
    pub profile_sha256: String,
    pub credential_revision: u64,
    pub server_admission_id: String,
    pub tool_admission_id: String,
    pub connection_epoch: String,
    pub revision: u64,
    pub contract_sha256: String,
    pub parameters: Value,
}
impl Arguments {
    pub fn valid(&self, n: &str) -> bool {
        self.profile_sha256 == profile_hash()
            && hash(&self.contract_sha256)
            && rev(self.credential_revision)
            && rev(self.revision)
            && [
                &self.server_admission_id,
                &self.tool_admission_id,
                &self.connection_epoch,
            ]
            .iter()
            .all(|s| identifier(s).is_ok())
            && parameters(n, &self.parameters, true)
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Details {
    pub completion: String,
    pub profile_id: String,
    pub tool_id: String,
    pub contract_sha256: String,
    pub repository: String,
    pub data: Value,
}
impl Details {
    pub fn valid(&self) -> bool {
        if self.completion != "mcp_remote_result"
            || self.profile_id != "github_remote_read_v1"
            || !hash(&self.contract_sha256)
            || !self.repository.contains('/')
            || self.repository.len() > 140
            || serde_json::to_vec(self).map_or(true, |b| b.len() > 16384)
        {
            return false;
        }
        let n = self.tool_id.strip_prefix("mcp.github.").unwrap_or("");
        let d = &self.data;
        if n == "get_file_contents" {
            return exact(d, &["kind", "path", "reference", "text", "completeness"])
                && d["kind"] == "file"
                && d["completeness"] == "complete"
                && text(&d["path"], 240)
                && text(&d["reference"], 160)
                && d["text"]
                    .as_str()
                    .is_some_and(|s| s.len() <= 12288 && !s.contains('\0'));
        }
        if !["list_issues", "list_pull_requests"].contains(&n)
            || !exact(
                d,
                &[
                    "kind",
                    "items",
                    "total",
                    "has_next",
                    "page",
                    "per_page",
                    "completeness",
                ],
            )
            || d["kind"]
                != if n == "list_issues" {
                    "issues"
                } else {
                    "pull_requests"
                }
            || d["completeness"] != "page_only"
            || d["page"] != 1
            || !d["per_page"]
                .as_u64()
                .is_some_and(|v| (1..=10).contains(&v))
        {
            return false;
        }
        let Some(items) = d["items"].as_array() else {
            return false;
        };
        items.len() <= d["per_page"].as_u64().unwrap() as usize
            && (d["total"].is_null()
                || d["total"]
                    .as_u64()
                    .is_some_and(|v| v >= items.len() as u64 && rev(v)))
            && (d["has_next"].is_null() || d["has_next"].is_boolean())
            && items.iter().all(|r| {
                r.as_object().is_some_and(|o| {
                    o.keys().all(|k| {
                        if n == "list_issues" {
                            ["number", "title", "state", "updated_at"].contains(&k.as_str())
                        } else {
                            ["number", "title", "state", "draft", "html_url"].contains(&k.as_str())
                        }
                    })
                }) && r["number"].as_u64().is_some_and(|n| n > 0 && rev(n))
                    && text(&r["title"], 512)
                    && ["OPEN", "CLOSED", "open", "closed"]
                        .contains(&r["state"].as_str().unwrap_or(""))
                    && r.get("draft").is_none_or(Value::is_boolean)
                    && ["updated_at", "html_url"]
                        .iter()
                        .all(|k| r.get(*k).is_none_or(|v| text(v, 512)))
            })
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Tool {
    name: String,
    tool_id: String,
    discovered: bool,
    schema: Option<Value>,
    contract_sha256: Option<String>,
    admission_id: Option<String>,
    revision: u64,
    admitted: bool,
    enabled: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct ResourceLimit {
    stage: String,
    category: String,
    configured: u64,
    observed_min: u64,
}
impl ResourceLimit {
    fn valid(&self) -> bool {
        [
            "transport",
            "sse",
            "json",
            "schema",
            "discovery",
            "arguments",
            "result",
        ]
        .contains(&self.stage.as_str())
            && [
                "response_bytes",
                "sse_line_bytes",
                "sse_event_bytes",
                "json_bytes",
                "json_depth",
                "json_nodes",
                "key_characters",
                "array_items",
                "schema_visits",
                "schema_depth",
                "tool_count",
            ]
            .contains(&self.category.as_str())
            && rev(self.configured)
            && self.configured > 0
            && rev(self.observed_min)
            && self.observed_min > self.configured
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Diagnostic {
    resource_limit: Option<ResourceLimit>,
    diagnostic_id: String,
    operation: String,
    error_code: String,
    category: String,
    method: Option<String>,
    http_status: Option<u16>,
    response_kind: Option<String>,
    jsonrpc_error_code: Option<i32>,
    server_versions: Option<Vec<String>>,
    unrecognized_version: bool,
    validation_locations: Vec<String>,
    credential_revision: u64,
    recorded_at_ms: u64,
}
impl Diagnostic {
    fn valid(&self) -> bool {
        self.resource_limit.as_ref().is_none_or(|v| v.valid())
            && identifier(&self.diagnostic_id).is_ok()
            && ["connect", "discover", "listing"].contains(&self.operation.as_str())
            && !self.error_code.is_empty()
            && self.error_code.len() <= 64
            && self
                .error_code
                .bytes()
                .all(|b| b.is_ascii_uppercase() || b == b'_')
            && [
                "authentication",
                "protocol",
                "schema",
                "timeout",
                "transport",
                "configuration",
                "unknown",
            ]
            .contains(&self.category.as_str())
            && self.method.as_ref().is_none_or(|m| {
                ["server/discover", "tools/list", "tools/call"].contains(&m.as_str())
            })
            && self.http_status.is_none_or(|s| (100..=599).contains(&s))
            && self
                .response_kind
                .as_ref()
                .is_none_or(|s| ["json", "sse", "other"].contains(&s.as_str()))
            && self.server_versions.as_ref().is_none_or(|v| {
                v.len() <= 5
                    && v.iter().all(|s| {
                        [
                            "2026-07-28",
                            "2025-11-25",
                            "2025-06-18",
                            "2025-03-26",
                            "2024-11-05",
                        ]
                        .contains(&s.as_str())
                    })
            })
            && {
                let _ = self.unrecognized_version;
                true
            }
            && self.validation_locations.len() <= 8
            && self.validation_locations.iter().all(|s| {
                !s.is_empty()
                    && s.len() <= 96
                    && s.bytes()
                        .all(|b| b.is_ascii_alphanumeric() || b"_.?".contains(&b))
            })
            && rev(self.credential_revision)
            && rev(self.recorded_at_ms)
            && {
                let _ = self.jsonrpc_error_code;
                true
            }
    }
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct State {
    connection_stage: String,
    diagnostic: Option<Diagnostic>,
    diagnostic_current: bool,
    profile_id: String,
    endpoint: String,
    protocol: String,
    profile_sha256: String,
    config_sha256: String,
    credential_ready: bool,
    credential_revision: u64,
    repositories: Vec<String>,
    server_admitted: bool,
    connected: bool,
    connection_epoch: Option<String>,
    discovered: bool,
    permission_enabled: bool,
    revision: u64,
    tool_call_count: u64,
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
        if identifier(&p.ticket).is_err()
            || p.ttl_seconds != 120
            || !p
                .arguments
                .valid(p.tool_id.strip_prefix("mcp.github.").unwrap_or(""))
        {
            return Err(TextError::contract());
        }
        return Ok(v);
    }
    let s: State = serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
    let expected = if s.connected {
        if s.discovered {
            if s.tools.iter().all(|t| t.discovered) {
                "tools_ready"
            } else {
                "protocol_verified"
            }
        } else {
            "client_ready"
        }
    } else if s.connection_stage == "failed" {
        "failed"
    } else {
        "disconnected"
    };
    if s.connection_stage != expected || s.diagnostic.as_ref().is_some_and(|d| !d.valid())
        || s.diagnostic_current && (s.connection_stage != "failed" || s.diagnostic.as_ref().is_none_or(|d| s.failure_code.as_ref() != Some(&d.error_code))) {
        return Err(TextError::contract());
    }
    if s.profile_id != "github_remote_read_v1"
        || s.endpoint != ENDPOINT
        || s.protocol != "2026-07-28"
        || s.profile_sha256 != profile_hash()
        || !hash(&s.config_sha256)
        || ![s.revision, s.credential_revision, s.tool_call_count]
            .into_iter()
            .all(rev)
        || s.repositories.len() > 10
        || s.repositories
            .iter()
            .any(|r| r.len() > 140 || r.split('/').count() != 2)
        || s.connected != s.connection_epoch.is_some()
        || s.connection_epoch
            .as_ref()
            .is_some_and(|v| identifier(v).is_err())
        || (s.discovered || s.permission_enabled) && !s.connected
        || s.tools.len() != 3
        || s.failure_code.as_ref().is_some_and(|e| {
            e.len() > 64 || e.is_empty() || !e.bytes().all(|b| b.is_ascii_uppercase() || b == b'_')
        })
    {
        return Err(TextError::contract());
    }
    let mut seen = std::collections::HashSet::new();
    for t in s.tools {
        if !NAMES.contains(&t.name.as_str())
            || !seen.insert(t.name.clone())
            || t.tool_id != format!("mcp.github.{}", t.name)
            || !rev(t.revision)
            || t.discovered != t.schema.is_some()
            || t.discovered && !s.discovered
            || t.schema.as_ref().is_some_and(|d| {
                d["name"] != t.name || d["inputSchema"].is_null() || d["outputSchema"].is_null()
            })
            || t.contract_sha256.as_ref().is_some_and(|h| !hash(h))
            || t.admission_id
                .as_ref()
                .is_some_and(|id| identifier(id).is_err())
            || (t.enabled || t.admitted) && t.admission_id.is_none()
        {
            return Err(TextError::contract());
        }
    }
    let _ = (s.credential_ready, s.server_admitted);
    Ok(v)
}
#[derive(Deserialize)]
#[serde(tag = "operation", deny_unknown_fields)]
enum Request {
    #[serde(rename = "mcp_github_state")]
    State {},
    #[serde(rename = "mcp_github_credential")]
    Credential {
        revision: u64,
        secret: String,
        repositories: Vec<String>,
    },
    #[serde(rename = "mcp_github_credential_remove")]
    Remove { revision: u64 },
    #[serde(rename = "mcp_github_server_admit")]
    ServerAdmit { config_sha256: String },
    #[serde(rename = "mcp_github_connect")]
    Connect {},
    #[serde(rename = "mcp_github_discover")]
    Discover {},
    #[serde(rename = "mcp_github_list_tools")]
    List {},
    #[serde(rename = "mcp_github_disconnect")]
    Disconnect {},
    #[serde(rename = "mcp_github_tool_admit")]
    Admit {
        name: String,
        contract_sha256: String,
    },
    #[serde(rename = "mcp_github_tool_enable")]
    Enable {
        name: String,
        revision: u64,
        enabled: bool,
    },
    #[serde(rename = "mcp_github_permission")]
    Permission { revision: u64, enabled: bool },
    #[serde(rename = "mcp_github_preview")]
    Preview { name: String, parameters: Value },
    #[serde(rename = "mcp_github_submit")]
    Submit { ticket: String, request_id: String },
}
fn preview_parameters(name: &str, p: &Value) -> Result<(), TextError> {
    if name == "get_file_contents" && !["ref", "sha"].iter().any(|key| p[*key].as_str().is_some_and(|s| !s.is_empty())) {
        return Err(TextError::local("MCP_REFERENCE_REQUIRED", "Dosya okumak için açık refs/heads/... veya refs/tags/... referansı ya da tam commit SHA girin."));
    }
    if !parameters(name, p, false) {
        return Err(TextError::local("MCP_ARGUMENTS_INVALID", "GitHub araç girdileri geçersiz; repository, dosya yolu ve açık referansı kontrol edin."));
    }
    Ok(())
}
pub async fn request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    operation: String,
    body: Value,
) -> Result<Value, TextError> {
    let mut b = body.as_object().ok_or_else(TextError::contract)?.clone();
    if b.contains_key("operation") {
        return Err(TextError::contract());
    }
    b.insert("operation".into(), json!(operation));
    let r: Request = serde_json::from_value(Value::Object(b)).map_err(|_| TextError::contract())?;
    crate::application_permissions::check(&window, !matches!(r, Request::State {}), false).await?;
    let preview = matches!(r, Request::Preview { .. });
    let mut expected = None;
    let (path, data) = match r {
        Request::State {} => ("state", None),
        Request::Connect {} => ("connect", Some(json!({}))),
        Request::Discover {} => ("discover", Some(json!({}))),
        Request::List {} => ("list-tools", Some(json!({}))),
        Request::Disconnect {} => ("disconnect", Some(json!({}))),
        Request::Credential {
            revision,
            secret,
            repositories,
        } => {
            if !rev(revision)
                || !secret.starts_with("github_pat_")
                || !(20..=1024).contains(&secret.len())
                || repositories.is_empty()
                || repositories.len() > 10
            {
                return Err(TextError::contract());
            }
            (
                "credential",
                Some(json!({"revision":revision,"secret":secret,"repositories":repositories})),
            )
        }
        Request::Remove { revision } => {
            if !rev(revision) {
                return Err(TextError::contract());
            }
            ("credential-remove", Some(json!({"revision":revision})))
        }
        Request::ServerAdmit { config_sha256 } => {
            if !hash(&config_sha256) {
                return Err(TextError::contract());
            }
            ("server-admit", Some(json!({"config_sha256":config_sha256})))
        }
        Request::Admit {
            name,
            contract_sha256,
        } => {
            if !NAMES.contains(&name.as_str()) || !hash(&contract_sha256) {
                return Err(TextError::contract());
            }
            (
                "tool-admit",
                Some(json!({"name":name,"contract_sha256":contract_sha256})),
            )
        }
        Request::Enable {
            name,
            revision,
            enabled,
        } => {
            if !NAMES.contains(&name.as_str()) || !rev(revision) {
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
            preview_parameters(&name, &p)?;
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
        let v = supervisor.plan_call(&format!("/mcp/github/{path}"), data, path != "state")?;
        if let Some(id) = expected {
            let t: crate::tasks::TaskView =
                serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
            t.validate()?;
            if t.action.task_id() != id {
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
    fn file_preview_validation_and_backend_task_roundtrip() {
        for args in [json!({"owner":"example","repo":"demo","path":"README.md","ref":""}), json!({"owner":"example","repo":"demo","path":"README.md"})] {
            assert_eq!(preview_parameters("get_file_contents", &args).unwrap_err().error_code, "MCP_REFERENCE_REQUIRED");
        }
        for reference in ["refs/heads/main", "refs/tags/v1"] {
            preview_parameters("get_file_contents", &json!({"owner":"example","repo":"demo","path":"README.md","ref":reference})).unwrap();
        }
        assert_eq!(preview_parameters("get_file_contents", &json!({"owner":"example","repo":"demo","path":"README.md","ref":"main"})).unwrap_err().error_code, "MCP_ARGUMENTS_INVALID");
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/github_file_fixture.py")).current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0").env_remove("AI_GATEWAY_API_KEY").output().unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let data: Value = serde_json::from_slice(&out.stdout).unwrap();
        for preview in data["previews"].as_array().unwrap() { decode(preview.clone(), true).unwrap(); }
        for task in data["tasks"].as_array().unwrap() {
            serde_json::from_value::<crate::tasks::TaskView>(task.clone()).unwrap().validate().unwrap();
        }
        assert_eq!(data["tasks"][3]["error_code"], "MCP_TOOL_ERROR");
        assert_eq!(data["requests"], 7);
    }
    #[test]
    fn hosted_file_formats_backend_payload_roundtrip() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/github_file_fixture.py")).arg("--formats").current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0").env_remove("AI_GATEWAY_API_KEY").output().unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let data: Value = serde_json::from_slice(&out.stdout).unwrap();
        for task in data["tasks"].as_array().unwrap() {
            serde_json::from_value::<crate::tasks::TaskView>(task.clone()).unwrap().validate().unwrap();
        }
        assert_eq!(data["tasks"][0]["result"]["details"]["data"]["path"], ".gitignore");
        assert_eq!(data["tasks"][1]["result"]["details"]["data"]["text"], "");
        assert_eq!(data["tasks"][3]["error_code"], "MCP_REMOTE_FILE_UNSUPPORTED");
        assert!(data["tasks"][3]["result"]["message"].as_str().unwrap().contains("[uri_mismatch]"));
    }
    #[test]
    fn authenticated_http_fixture_sqlite_roundtrip() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let o = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/github_contract_fixture.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env_remove("AI_GATEWAY_API_KEY")
            .output()
            .unwrap();
        assert!(o.status.success(), "{}", String::from_utf8_lossy(&o.stderr));
        let d: Value = serde_json::from_slice(&o.stdout).unwrap();
        for k in [
            "initial",
            "saved",
            "listed",
            "state",
            "disconnected",
            "removed",
        ] {
            decode(d[k].clone(), false).unwrap();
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
                0 => v["endpoint"] = json!("http://localhost"),
                1 => v["secret"] = json!("forbidden"),
                2 => v["tools"][0]["tool_id"] = json!("mcp.github.create_issue"),
                3 => v["connection_epoch"] = Value::Null,
                _ => v["tools"][1] = v["tools"][0].clone(),
            };
            assert!(decode(v, false).is_err());
        }
        let mut t = d["tasks"][1].clone();
        t["result"]["details"]["contract_sha256"] = json!("0".repeat(64));
        assert!(serde_json::from_value::<crate::tasks::TaskView>(t)
            .unwrap()
            .validate()
            .is_err());
    }
    #[test]
    fn closed_commands_and_no_authority() {
        for v in [
            json!({"operation":"mcp_github_connect","endpoint":"http://localhost"}),
            json!({"operation":"mcp_github_submit","ticket":"x","request_id":"x","approval":true}),
        ] {
            assert!(serde_json::from_value::<Request>(v).is_err());
        }
        assert!(!parameters(
            "list_issues",
            &json!({"owner":"example","repo":"demo","state":"OPEN","perPage":true}),
            false
        ));
    }
}

#[cfg(test)]
mod discovery_regression_tests {
    use super::*;
    #[test]
    fn deep_discovery_backend_payloads_roundtrip() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/github_depth_fixture.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env_remove("AI_GATEWAY_API_KEY")
            .output().unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let values: Value = serde_json::from_slice(&out.stdout).unwrap();
        for (_, v) in values.as_object().unwrap() {
            assert!(v["wire_nesting"].as_u64().unwrap() > 16);
            assert_eq!(v["state"]["tool_call_count"], json!(0));
            decode(v["state"].clone(), false).unwrap();
        }
    }
    #[test]
    fn authenticated_discovery_failure_payloads_remain_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/github_discovery_fixture.py"))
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
        let values: Value = serde_json::from_slice(&out.stdout).unwrap();
        for (_, v) in values.as_object().unwrap() {
            for key in ["client", "failed", "disconnected"] {
                decode(v[key].clone(), false).unwrap();
            }
            if !v["protocol"].is_null() {
                decode(v["protocol"].clone(), false).unwrap();
            }
        }
        for mode in 0..4 {
            let mut v = values["http400"]["failed"].clone();
            match mode {
                0 => v["connection_stage"] = json!("tools_ready"),
                1 => v["diagnostic"]["authorization"] = json!("forbidden"),
                2 => v["diagnostic"]["http_status"] = json!(true),
                _ => v["diagnostic"]["validation_locations"] = json!(["secret\r\nvalue"]),
            };
            assert!(decode(v, false).is_err());
        }
    }
}
