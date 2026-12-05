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
            Self::PlanProposal { source, .. }
            | Self::LocalAnswer { source, .. }
            | Self::Conversation { source, .. }
            | Self::ToolRequest { source, .. }
            | Self::Clarification { source, .. }
            | Self::Unsupported { source, .. } => source == "model",
        }
    }
    pub fn validate(&self) -> Result<(), TextError> {
        let (version, source) = match self {
            Self::PlanProposal {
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
