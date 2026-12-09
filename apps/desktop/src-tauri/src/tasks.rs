use crate::text::TextError;
use serde::{Deserialize, Serialize};
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct EmptyArguments {}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct DiskArguments {
    pub drive: String,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VolumeArguments {
    pub percent: u8,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct MuteArguments {
    pub muted: bool,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct OpenArguments {
    pub app_id: String,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SearchArguments {
    pub query: String,
    pub root_id: String,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FileArguments {
    pub root_id: String,
    pub relative_path: String,
    pub identity: String,
}
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct WebArguments {
    pub query: String,
}

#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "tool_id", deny_unknown_fields)]
pub enum ActionRequest {
    #[serde(rename="windows.list_directory")]
    FsList{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.get_file_info")]
    FsInfo{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.read_text_file")]
    FsRead{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.create_directory")]
    FsDirectory{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.create_text_file")]
    FsText{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.rename_path")]
    FsRename{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.copy_file")]
    FsCopy{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},
    #[serde(rename="windows.move_file")]
    FsMove{task_id:String,action_id:String,arguments:serde_json::Value,scope:String},

    #[serde(rename="mcp.github.get_file_contents")]
    GithubFile {task_id:String,action_id:String,arguments:crate::github_mcp::Arguments,scope:String},
    #[serde(rename="mcp.github.list_issues")]
    GithubIssues {task_id:String,action_id:String,arguments:crate::github_mcp::Arguments,scope:String},
    #[serde(rename="mcp.github.list_pull_requests")]
    GithubPulls {task_id:String,action_id:String,arguments:crate::github_mcp::Arguments,scope:String},
    #[serde(rename = "mcp.can_help.search_topics")]
    McpSearch {
        task_id: String,
        action_id: String,
        arguments: crate::mcp::Arguments,
        scope: String,
    },
    #[serde(rename = "mcp.can_help.get_topic")]
    McpTopic {
        task_id: String,
        action_id: String,
        arguments: crate::mcp::Arguments,
        scope: String,
    },

    #[serde(rename = "windows.get_cpu_info")]
    CpuInfo {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.get_memory_info")]
    MemoryInfo {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.get_power_status")]
    PowerStatus {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.get_disk_usage")]
    DiskUsage {
        task_id: String,
        action_id: String,
        arguments: DiskArguments,
        scope: String,
    },
    #[serde(rename = "windows.get_system_info")]
    SystemInfo {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.get_output_volume")]
    OutputVolume {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.set_output_volume")]
    SetVolume {
        task_id: String,
        action_id: String,
        arguments: VolumeArguments,
        scope: String,
    },
    #[serde(rename = "windows.set_output_mute")]
    SetMute {
        task_id: String,
        action_id: String,
        arguments: MuteArguments,
        scope: String,
    },
    #[serde(rename = "windows.list_visible_apps")]
    VisibleApps {
        task_id: String,
        action_id: String,
        arguments: EmptyArguments,
        scope: String,
    },
    #[serde(rename = "windows.open_app")]
    WindowsOpen {
        task_id: String,
        action_id: String,
        arguments: OpenArguments,
        scope: String,
    },
    #[serde(rename = "windows.search_files")]
    WindowsSearch {
        task_id: String,
        action_id: String,
        arguments: SearchArguments,
        scope: String,
    },
    #[serde(rename = "windows.open_file")]
    WindowsFile {
        task_id: String,
        action_id: String,
        arguments: FileArguments,
        scope: String,
    },
    #[serde(rename = "windows.web_search")]
    WindowsWeb {
        task_id: String,
        action_id: String,
        arguments: WebArguments,
        scope: String,
    },
    #[serde(rename = "fake.open_app")]
    Open {
        task_id: String,
        action_id: String,
        arguments: OpenArguments,
        scope: String,
    },
    #[serde(rename = "fake.search_files")]
    Search {
        task_id: String,
        action_id: String,
        arguments: SearchArguments,
        scope: String,
    },
}

pub fn identifier(value: &str) -> Result<(), TextError> {
    if value.len() != 36
        || !value.bytes().enumerate().all(|(i, b)| {
            if [8, 13, 18, 23].contains(&i) {
                b == b'-'
            } else {
                b.is_ascii_digit() || (b'a'..=b'f').contains(&b)
            }
        })
    {
        return Err(TextError::local(
            "INVALID_ACTION",
            "Görev veya eylem kimliği geçersiz.",
        ));
    }
    Ok(())
}

impl ActionRequest {
    pub fn filesystem_tool(&self)->Option<&'static str>{match self{Self::FsList{..}=>Some("windows.list_directory"),Self::FsInfo{..}=>Some("windows.get_file_info"),Self::FsRead{..}=>Some("windows.read_text_file"),Self::FsDirectory{..}=>Some("windows.create_directory"),Self::FsText{..}=>Some("windows.create_text_file"),Self::FsRename{..}=>Some("windows.rename_path"),Self::FsCopy{..}=>Some("windows.copy_file"),Self::FsMove{..}=>Some("windows.move_file"),_=>None}}
    pub fn system_tool(&self) -> Option<&'static str> {
        match self {
            Self::CpuInfo { .. } => Some("windows.get_cpu_info"),
            Self::MemoryInfo { .. } => Some("windows.get_memory_info"),
            Self::PowerStatus { .. } => Some("windows.get_power_status"),
            Self::DiskUsage { .. } => Some("windows.get_disk_usage"),
            Self::SystemInfo { .. } => Some("windows.get_system_info"),
            Self::OutputVolume { .. } => Some("windows.get_output_volume"),
            Self::SetVolume { .. } => Some("windows.set_output_volume"),
            Self::SetMute { .. } => Some("windows.set_output_mute"),
            Self::VisibleApps { .. } => Some("windows.list_visible_apps"),
            _ => None,
        }
    }
    pub fn simulated(&self) -> bool {
        matches!(self, Self::Open { .. } | Self::Search { .. })
    }
    pub fn task_id(&self) -> &str {
        match self {
            Self::FsList{task_id,..}|Self::FsInfo{task_id,..}|Self::FsRead{task_id,..}|Self::FsDirectory{task_id,..}|Self::FsText{task_id,..}|Self::FsRename{task_id,..}|Self::FsCopy{task_id,..}|Self::FsMove{task_id,..}=>task_id,
            Self::GithubFile{task_id,..}|Self::GithubIssues{task_id,..}|Self::GithubPulls{task_id,..}=>task_id,
            Self::McpSearch { task_id, .. } | Self::McpTopic { task_id, .. } => task_id,
            Self::Open { task_id, .. }
            | Self::Search { task_id, .. }
            | Self::WindowsOpen { task_id, .. }
            | Self::WindowsSearch { task_id, .. }
            | Self::WindowsFile { task_id, .. }
            | Self::WindowsWeb { task_id, .. } => task_id,
            Self::CpuInfo { task_id, .. } => task_id,
            Self::MemoryInfo { task_id, .. } => task_id,
            Self::PowerStatus { task_id, .. } => task_id,
            Self::DiskUsage { task_id, .. } => task_id,
            Self::SystemInfo { task_id, .. } => task_id,
            Self::OutputVolume { task_id, .. } => task_id,
            Self::SetVolume { task_id, .. } => task_id,
            Self::SetMute { task_id, .. } => task_id,
            Self::VisibleApps { task_id, .. } => task_id,
        }
    }
    pub fn validate(&self) -> Result<(), TextError> {
        let (task, action, valid) = match self {
            Self::FsList{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.metadata"&&crate::filesystem::arguments("windows.list_directory",arguments)),
            Self::FsInfo{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.metadata"&&crate::filesystem::arguments("windows.get_file_info",arguments)),
            Self::FsRead{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.read_text"&&crate::filesystem::arguments("windows.read_text_file",arguments)),
            Self::FsDirectory{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.create"&&crate::filesystem::arguments("windows.create_directory",arguments)),
            Self::FsText{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.create"&&crate::filesystem::arguments("windows.create_text_file",arguments)),
            Self::FsRename{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.rename"&&crate::filesystem::arguments("windows.rename_path",arguments)),
            Self::FsCopy{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.copy"&&crate::filesystem::arguments("windows.copy_file",arguments)),
            Self::FsMove{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="windows.filesystem.move"&&crate::filesystem::arguments("windows.move_file",arguments)),

            Self::GithubFile{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="mcp.github.read"&&arguments.valid("get_file_contents")),
            Self::GithubIssues{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="mcp.github.read"&&arguments.valid("list_issues")),
            Self::GithubPulls{task_id,action_id,arguments,scope}=>(task_id,action_id,scope=="mcp.github.read"&&arguments.valid("list_pull_requests")),
            Self::McpSearch {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                scope == "mcp.can_help.read" && arguments.valid("search_topics"),
            ),
            Self::McpTopic {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                scope == "mcp.can_help.read" && arguments.valid("get_topic"),
            ),
            Self::CpuInfo {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.system.read"),
            Self::MemoryInfo {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.system.read"),
            Self::PowerStatus {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.system.read"),
            Self::DiskUsage {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                scope == "windows.system.read"
                    && arguments.drive.len() == 1
                    && arguments.drive.bytes().all(|b| b.is_ascii_uppercase()),
            ),
            Self::SystemInfo {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.system.read"),
            Self::OutputVolume {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.audio.read"),
            Self::SetVolume {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                scope == "windows.audio.control" && arguments.percent <= 100,
            ),
            Self::SetMute {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.audio.control"),
            Self::VisibleApps {
                task_id,
                action_id,
                arguments: _,
                scope,
            } => (task_id, action_id, scope == "windows.desktop.read"),
            Self::WindowsOpen {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                matches!(
                    arguments.app_id.as_str(),
                    "windows.notepad" | "windows.explorer" | "windows.edge" | "windows.vscode"
                ) && scope == "windows.apps",
            ),
            Self::WindowsSearch {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                root_id(&arguments.root_id)
                    && !arguments.query.trim().is_empty()
                    && arguments.query.chars().count() <= 64
                    && scope == "windows.files",
            ),
            Self::WindowsFile {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                root_id(&arguments.root_id)
                    && safe_file(&arguments.relative_path)
                    && hex_id(&arguments.identity)
                    && scope == "windows.files",
            ),
            Self::WindowsWeb {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                !arguments.query.trim().is_empty()
                    && arguments.query.chars().count() <= 256
                    && !arguments.query.contains([':', '\\'])
                    && !arguments.query.chars().any(char::is_control)
                    && scope == "windows.web",
            ),
            Self::Open {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                ["demo.editor", "demo.admin"].contains(&arguments.app_id.as_str())
                    && scope == "simulation.apps",
            ),
            Self::Search {
                task_id,
                action_id,
                arguments,
                scope,
            } => (
                task_id,
                action_id,
                ["ornek", "rapor"].contains(&arguments.query.as_str())
                    && arguments.root_id == "synthetic.documents"
                    && scope == "simulation.files",
            ),
        };
        identifier(task)?;
        identifier(action)?;
        if !valid {
            return Err(TextError::local(
                "INVALID_ACTION",
                "Yalnızca kayıtlı simülasyon argümanları kabul edilir.",
            ));
        }
        Ok(())
    }
}

#[derive(Debug, PartialEq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TaskStatus {
    Queued,
    Running,
    AwaitingApproval,
    Succeeded,
    Failed,
    Cancelled,
    Unknown,
}

pub(crate) fn root_id(value: &str) -> bool {
    !value.is_empty()
        && value.len() <= 32
        && value
            .bytes()
            .all(|c| c.is_ascii_lowercase() || c.is_ascii_digit() || b"_-".contains(&c))
}
fn hex_id(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|c| c.is_ascii_digit() || (b'a'..=b'f').contains(&c))
}
fn safe_file(value: &str) -> bool {
    !value.is_empty()
        && value.chars().count() <= 180
        && !value.contains([':', '\\'])
        && value
            .split('/')
            .all(|p| !p.is_empty() && p != "." && p != ".." && !p.starts_with('.'))
        && value.to_lowercase().ends_with(".txt")
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ApprovalView {
    pub approval_id: String,
    pub action: ActionRequest,
    pub risk: String,
    pub expected_effect: String,
    pub expires_at: f64,
    pub policy_version: String,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ExecutionResult {
    pub status: TaskStatus,
    pub message: String,
    pub simulated: bool,
    pub details: Option<ToolDetails>,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct FileMatch {
    pub root_id: String,
    pub relative_path: String,
    pub identity: String,
    pub size: u64,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Completion {
    ProcessStarted,
    HandoffRequested,
    MetadataSearch,
    SearchSubmitted,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProcessDetails {
    pub completion: Completion,
    pub process_id: Option<u32>,
    pub files: Vec<FileMatch>,
    pub truncated: bool,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(untagged)]
pub enum ToolDetails {
    Filesystem(crate::filesystem::Details),
    Process(ProcessDetails),
    Mcp(crate::mcp::Details),
    Github(crate::github_mcp::Details),
    System(crate::system_tools::SystemDetails),
}
impl ToolDetails {
    fn valid(&self) -> bool {
        match self {
            Self::Filesystem(d) => d.valid(),
            Self::System(d) => d.valid(),
            Self::Mcp(d) => d.valid(),
            Self::Github(d)=>d.valid(),
            Self::Process(d) => {
                d.files.len() <= 20
                    && d.files.iter().all(|f| {
                        root_id(&f.root_id)
                            && safe_file(&f.relative_path)
                            && hex_id(&f.identity)
                            && f.size <= 10 * 1024 * 1024
                    })
            }
        }
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TaskEvent {
    pub sequence: u32,
    pub kind: String,
    pub status: TaskStatus,
    pub created_at: f64,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TaskView {
    pub api_version: String,
    pub simulated: bool,
    pub external_calls: u8,
    pub action: ActionRequest,
    pub status: TaskStatus,
    pub result: Option<ExecutionResult>,
    pub error_code: Option<String>,
    pub approval: Option<ApprovalView>,
    pub events: Vec<TaskEvent>,
}
impl TaskView {
    pub fn validate(&self) -> Result<(), TextError> {
        self.action.validate()?;
        if let Some(result)=&self.result {match (&result.details,self.action.filesystem_tool()){
            (Some(ToolDetails::Filesystem(d)),Some(t)) if d.operation==t=>{
                let v=serde_json::to_value(&self.action).map_err(|_|TextError::contract())?;let a=&v["arguments"];
                let source=a.get("source").or_else(||a.get("directory")).cloned().unwrap_or(serde_json::Value::Null);
                let destination=if t=="windows.rename_path"{serde_json::json!({"parent":a["parent"],"name":a["new_name"]})}else{a.get("destination").cloned().unwrap_or(serde_json::Value::Null)};
                if d.source.clone().unwrap_or(serde_json::Value::Null)!=source||d.destination.clone().unwrap_or(serde_json::Value::Null)!=destination{return Err(TextError::contract())}
            },
            (Some(ToolDetails::Filesystem(_)),_)|(Some(_),Some(_))=>return Err(TextError::contract()),(_,Some(_)) if self.status==TaskStatus::Succeeded=>return Err(TextError::contract()),_=>()}}
        let github=match &self.action{
            ActionRequest::GithubFile{arguments,..}=>Some(("mcp.github.get_file_contents",arguments)),ActionRequest::GithubIssues{arguments,..}=>Some(("mcp.github.list_issues",arguments)),ActionRequest::GithubPulls{arguments,..}=>Some(("mcp.github.list_pull_requests",arguments)),_=>None};
        if let Some(result)=&self.result{match (&result.details,github){(Some(ToolDetails::Github(d)),Some((tool,args))) if d.tool_id==tool&&d.contract_sha256==args.contract_sha256&&d.repository==format!("{}/{}",args.parameters["owner"].as_str().unwrap_or(""),args.parameters["repo"].as_str().unwrap_or("")).to_lowercase()&&if tool=="mcp.github.get_file_contents"{d.data["path"]==args.parameters["path"]&&d.data["reference"]==args.parameters.get("ref").or_else(||args.parameters.get("sha")).cloned().unwrap_or(serde_json::Value::Null)}else{d.data["per_page"]==args.parameters["perPage"]}=>(),(Some(ToolDetails::Github(_)),_)=>return Err(TextError::contract()),(_,Some(_)) if self.status==TaskStatus::Succeeded=>return Err(TextError::contract()),_=>()}}
        let mcp = match &self.action {
            ActionRequest::McpSearch { arguments, .. } => {
                Some(("mcp.can_help.search_topics", arguments))
            }
            ActionRequest::McpTopic { arguments, .. } => {
                Some(("mcp.can_help.get_topic", arguments))
            }
            _ => None,
        };
        if let Some(result) = &self.result {
            match (&result.details, mcp) {
                (Some(ToolDetails::Mcp(d)), Some((tool, args)))
                    if d.tool_id == tool && d.contract_sha256 == args.contract_sha256 =>
                {
                    ()
                }
                (Some(ToolDetails::Mcp(_)), _) => return Err(TextError::contract()),
                (_, Some(_)) if self.status == TaskStatus::Succeeded => {
                    return Err(TextError::contract())
                }
                _ => (),
            }
            match (&result.details, self.action.system_tool()) {
                (Some(ToolDetails::System(d)), Some(tool)) if d.matches_tool(tool) => (),
                (Some(ToolDetails::System(_)), _) | (Some(ToolDetails::Process(_)), Some(_)) => {
                    return Err(TextError::contract())
                }
                (None, Some(_)) if self.status == TaskStatus::Succeeded => {
                    return Err(TextError::contract())
                }
                _ => (),
            }
        }
        let bad = self.api_version != "1"
            || self.simulated != self.action.simulated()
            || self.external_calls != 0
            || self.events.is_empty()
            || self.events.len() > 64
            || self.events.iter().enumerate().any(|(i, e)| {
                e.sequence as usize != i + 1 || e.kind.len() > 64 || !e.created_at.is_finite()
            })
            || self.error_code.as_ref().is_some_and(|v| v.len() > 64)
            || self.result.as_ref().is_some_and(|r| {
                r.simulated != self.simulated
                    || r.message.chars().count() > 512
                    || r.status != self.status
                    || !matches!(r.status, TaskStatus::Succeeded | TaskStatus::Failed)
                    || r.details.as_ref().is_some_and(|d| !d.valid())
            })
            || (self.status == TaskStatus::Succeeded && self.result.is_none())
            || self.approval.as_ref().is_some_and(|a| {
                identifier(&a.approval_id).is_err()
                    || a.action != self.action
                    || a.risk != "high"
                    || !a.expires_at.is_finite()
                    || a.expected_effect.chars().count() > 640
                    || a.policy_version.len() > 64
                    || self.status != TaskStatus::AwaitingApproval
            });
        if bad {
            return Err(TextError::contract());
        }
        Ok(())
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct TaskList {
    pub tasks: Vec<TaskView>,
    #[serde(default)] pub has_more:bool,
    #[serde(default)] pub next_cursor:Option<String>,
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn only_registered_fake_typed_actions_cross_ipc() {
        let id = "00000000-0000-0000-0000-000000000001";
        let valid = serde_json::json!({"task_id":id,"action_id":id,"tool_id":"fake.open_app","scope":"simulation.apps","arguments":{"app_id":"demo.editor"}});
        let a: ActionRequest = serde_json::from_value(valid.clone()).unwrap();
        assert!(a.validate().is_ok());
        for tool in ["windows.unregistered_app", "shell", "fake.unknown"] {
            let mut v = valid.clone();
            v["tool_id"] = serde_json::json!(tool);
            assert!(serde_json::from_value::<ActionRequest>(v).is_err());
        }
        let mut v = valid;
        v["arguments"]["app_id"] = serde_json::json!("C:/Windows/cmd.exe");
        assert!(serde_json::from_value::<ActionRequest>(v)
            .unwrap()
            .validate()
            .is_err());
        assert!(identifier("../../private").is_err());
    }

    #[test]
    fn registered_windows_contract_rejects_paths_and_scope_injection() {
        let id = "00000000-0000-0000-0000-000000000001";
        let value = serde_json::json!({"task_id":id,"action_id":id,"tool_id":"windows.open_app","arguments":{"app_id":"windows.notepad"},"scope":"windows.apps"});
        let good: ActionRequest = serde_json::from_value(value.clone()).unwrap();
        assert!(good.validate().is_ok());
        assert!(!good.simulated());
        for app in [
            "demo.editor",
            "cmd.exe",
            "C:/Windows/notepad.exe",
            "windows.notepad --evil",
        ] {
            let mut bad = value.clone();
            bad["arguments"]["app_id"] = serde_json::json!(app);
            assert!(serde_json::from_value::<ActionRequest>(bad)
                .unwrap()
                .validate()
                .is_err());
        }
        let mut bad = value;
        bad["scope"] = serde_json::json!("host.all");
        assert!(serde_json::from_value::<ActionRequest>(bad)
            .unwrap()
            .validate()
            .is_err());
    }

    #[test]
    fn windows_file_and_browser_inputs_have_no_arbitrary_uri_bridge() {
        assert!(!safe_file("../rapor.txt"));
        assert!(!safe_file("C:/rapor.txt"));
        assert!(!safe_file("a.txt:evil"));
        let id = "00000000-0000-0000-0000-000000000001";
        for query in [
            "file:C:/a",
            "javascript:alert(1)",
            "https://evil.example",
            "bad\nquery",
        ] {
            let a = ActionRequest::WindowsWeb {
                task_id: id.into(),
                action_id: id.into(),
                arguments: WebArguments {
                    query: query.into(),
                },
                scope: "windows.web".into(),
            };
            assert!(a.validate().is_err());
        }
    }
}
