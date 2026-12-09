//! Closed presentation-only routing contract. No execution or permission API.
use crate::text::TextError;
use serde::{Deserialize, Serialize};

pub fn required_nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::<T>::deserialize(deserializer)
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(tag = "kind", rename_all = "snake_case", deny_unknown_fields)]
pub enum RoutingDecision {
    FilesystemRequest {schema_version:u8,source:String,operation:String,target:String,name:Option<String>,destination:Option<String>},
    McpRequest {
        schema_version: u8,
        source: String,
        tool_id: String,
        parameters: serde_json::Value,
    },
    PlanProposal {
        schema_version: u8,
        source: String,
        template: String,
        #[serde(deserialize_with = "required_nullable")]
        drive: Option<String>,
        #[serde(deserialize_with = "required_nullable")]
        threshold: Option<u8>,
    },
    LocalAnswer {
        schema_version: u8,
        source: String,
        intent: String,
    },
    Conversation {
        schema_version: u8,
        source: String,
    },
    ToolRequest {
        schema_version: u8,
        source: String,
        tool_id: String,
        arguments: serde_json::Value,
    },
    Clarification {
        schema_version: u8,
        source: String,
        reason: String,
        missing_fields: Vec<String>,
    },
    Unsupported {
        schema_version: u8,
        source: String,
        reason: String,
    },
}
impl RoutingDecision {
    pub fn is_model(&self) -> bool {
        match self {
            Self::FilesystemRequest {source,..} | Self::McpRequest { source, .. }
            | Self::PlanProposal { source, .. }
            | Self::LocalAnswer { source, .. }
            | Self::Conversation { source, .. }
            | Self::ToolRequest { source, .. }
            | Self::Clarification { source, .. }
            | Self::Unsupported { source, .. } => source == "model",
        }
    }
    pub fn validate(&self) -> Result<(), TextError> {
        let (version, source) = match self {
            Self::FilesystemRequest {schema_version,source,..} | Self::McpRequest { schema_version, source, .. }
            | Self::PlanProposal {
                schema_version,
                source,
                ..
            }
            | Self::LocalAnswer {
                schema_version,
                source,
                ..
            }
            | Self::Conversation {
                schema_version,
                source,
            }
            | Self::ToolRequest {
                schema_version,
                source,
                ..
            }
            | Self::Clarification {
                schema_version,
                source,
                ..
            }
            | Self::Unsupported {
                schema_version,
                source,
                ..
            } => (*schema_version, source),
        };
        if version != 1 || !matches!(source.as_str(), "rule" | "model") {
            return Err(TextError::contract());
        }
        match self {
            Self::FilesystemRequest {source,operation,target,name,destination,..}=>{if source!="rule"||crate::filesystem::category(&format!("windows/{operation}").replace("/",".")).is_none()||target.chars().count()>180||name.as_ref().is_some_and(|n|n.chars().count()>100)||destination.as_deref().is_some_and(|s|!matches!(s,"desktop"|"documents"|"selection")){return Err(TextError::contract())}},
            Self::McpRequest { tool_id, parameters, .. } => {
                let valid = match tool_id.as_str() {
                    "mcp.github.list_issues" | "mcp.github.list_pull_requests" => crate::github_mcp::parameters(tool_id.rsplit('.').next().unwrap(), parameters, false),
                    "mcp.can_help.search_topics" | "mcp.can_help.get_topic" => crate::mcp::parameters(tool_id.rsplit('.').next().unwrap(), parameters),
                    _ => false,
                };
                if source != "rule" || !valid { return Err(TextError::contract()); }
            }
            Self::PlanProposal {
                template,
                drive,
                threshold,
                ..
            } if source != "rule" || !crate::plans::valid_proposal(template, drive, *threshold) => {
                return Err(TextError::contract())
            }
            Self::LocalAnswer { intent, .. }
                if source != "rule" || !matches!(intent.as_str(), "greeting" | "arithmetic") =>
            {
                return Err(TextError::contract())
            }
            Self::ToolRequest {
                tool_id, arguments, ..
            } => {
                let scope = match tool_id.as_str() {
                    "windows.open_app" => "windows.apps",
                    "windows.search_files" => "windows.files",
                    "windows.web_search" => "windows.web",
                    name if crate::system_tools::scope(name).is_some() && source == "rule" => {
                        crate::system_tools::scope(name).unwrap()
                    }
                    _ => return Err(TextError::contract()),
                };
                let action:crate::tasks::ActionRequest=serde_json::from_value(serde_json::json!({"task_id":"00000000-0000-0000-0000-000000000001","action_id":"00000000-0000-0000-0000-000000000002","tool_id":tool_id,"arguments":arguments,"scope":scope})).map_err(|_|TextError::contract())?;
                action.validate().map_err(|_| TextError::contract())?;
                if tool_id == "windows.search_files"
                    && arguments
                        .get("query")
                        .and_then(|q| q.as_str())
                        .is_none_or(|q| {
                            q.trim().is_empty()
                                || q.chars()
                                    .any(|c| !c.is_alphanumeric() && !" ._-".contains(c))
                        })
                {
                    return Err(TextError::contract());
                }
            }
            Self::Clarification {
                reason,
                missing_fields,
                ..
            } => {
                if !matches!(
                    reason.as_str(),
                    "missing_argument"
                        | "ambiguous_target"
                        | "root_selection"
                        | "multiple_intents"
                        | "unresolved_reference"
                        | "mcp_repository_missing" | "mcp_repository_ambiguous" | "mcp_repository_denied" | "mcp_arguments" | "mcp_configuration"
                ) || missing_fields.is_empty()
                    || missing_fields.len() > 4
                    || missing_fields
                        .iter()
                        .any(|f| !matches!(f.as_str(), "app" | "query" | "root" | "request"))
                    || (0..missing_fields.len())
                        .any(|i| missing_fields[i + 1..].contains(&missing_fields[i]))
                {
                    return Err(TextError::contract());
                }
            }
            Self::Unsupported { reason, .. }
                if !matches!(
                    reason.as_str(),
                    "unsupported_target" | "unsupported_capability"
                ) =>
            {
                return Err(TextError::contract())
            }
            _ => {}
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn closed_variants_and_canonical_tools_only() {
        for value in [
            serde_json::json!({"schema_version":1,"source":"rule","kind":"local_answer","intent":"arithmetic"}),
            serde_json::json!({"schema_version":1,"source":"rule","kind":"conversation"}),
            serde_json::json!({"schema_version":1,"source":"model","kind":"tool_request","tool_id":"windows.open_app","arguments":{"app_id":"windows.notepad"}}),
            serde_json::json!({"schema_version":1,"source":"rule","kind":"clarification","reason":"unresolved_reference","missing_fields":["app"]}),
            serde_json::json!({"schema_version":1,"source":"rule","kind":"unsupported","reason":"unsupported_target"}),
        ] {
            let route: RoutingDecision = serde_json::from_value(value.clone()).unwrap();
            route.validate().unwrap();
            assert_eq!(serde_json::to_value(route).unwrap(), value);
        }
    }
    #[test]
    fn forged_tools_extra_authority_and_invalid_variants_fail() {
        for value in [
            serde_json::json!({"schema_version":1,"source":"rule","kind":"execute"}),
            serde_json::json!({"schema_version":1,"source":"rule","kind":"conversation","approved":true}),
            serde_json::json!({"schema_version":1,"source":"model","kind":"local_answer","intent":"arithmetic"}),
            serde_json::json!({"schema_version":1,"source":"model","kind":"tool_request","tool_id":"shell","arguments":{}}),
            serde_json::json!({"schema_version":1,"source":"model","kind":"tool_request","tool_id":"windows.open_app","arguments":{"app_id":"windows.chrome"}}),
            serde_json::json!({"schema_version":1,"source":"rule","kind":"clarification","reason":"unknown","missing_fields":[]}),
            serde_json::json!({"schema_version":true,"source":"rule","kind":"conversation"}),
        ] {
            assert!(serde_json::from_value::<RoutingDecision>(value)
                .map(|r| r.validate().is_err())
                .unwrap_or(true));
        }
    }
}
    #[test]
    fn natural_mcp_authenticated_backend_payloads() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/natural_mcp_fixture.py")).current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0").env_remove("AI_GATEWAY_API_KEY").output().unwrap();
        assert!(out.status.success(), "{}", String::from_utf8_lossy(&out.stderr));
        let data: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        for reply in data["replies"].as_array().unwrap() {
            let t: crate::text::TextReply = serde_json::from_value(reply.clone()).unwrap();
            t.validate(reply["original_text"].as_str().unwrap()).unwrap();
        }
        let chat: crate::chat::ChatReply = serde_json::from_value(data["chat"].clone()).unwrap();
        chat.validate(data["chat"]["request_id"].as_str().unwrap()).unwrap();
        for task in data["tasks"].as_array().unwrap() {
            serde_json::from_value::<crate::tasks::TaskView>(task.clone()).unwrap().validate().unwrap();
        }
        for mode in 0..4 {
            let mut v=data["replies"][0]["routing"].clone();
            match mode {
                0 => v["source"]="model".into(),
                1 => v["tool_id"]="mcp.github.get_file_contents".into(),
                2 => v["parameters"]["grant"]=true.into(),
                _ => v["parameters"]["perPage"]=11.into(),
            };
            assert!(serde_json::from_value::<RoutingDecision>(v).unwrap().validate().is_err());
        }
        assert_eq!(data["cloud_calls"],0);
    }
