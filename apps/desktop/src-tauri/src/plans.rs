//! Main-only local plan presentation and bounded commands. No native execution here.
use crate::{
    backend::Supervisor,
    routing::required_nullable,
    tasks::{identifier, TaskView},
    text::TextError,
};
use serde::{Deserialize, Serialize};
use std::sync::Arc;

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn actual_skills_api_sqlite_v4_payloads_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/skills_contract_fixture.py"))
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
        decode_skills(data["listing"].clone(), true).unwrap();
        for p in data["plans"].as_array().unwrap() {
            decode(p.clone(), false).unwrap();
        }
        decode(data["final"].clone(), false).unwrap();
        let t: crate::text::TextReply = serde_json::from_value(data["text"].clone()).unwrap();
        t.validate(data["input"].as_str().unwrap()).unwrap();
        let c: crate::chat::ChatReply = serde_json::from_value(data["chat"].clone()).unwrap();
        c.validate(data["chat"]["request_id"].as_str().unwrap())
            .unwrap();
        for mode in 0..7 {
            let mut v = data["plans"][2].clone();
            match mode {
                0 => v["spec"]["skill"]["inputs"]["threshold"] = serde_json::json!(true),
                1 => v["spec"]["skill"]["manifest_sha256"] = serde_json::json!("bad"),
                2 => v["spec"]["skill"]["grant"] = serde_json::json!(true),
                3 => {
                    v["spec"]["steps"][1]["tool_id"] = serde_json::json!("windows.set_output_mute")
                }
                4 => v["spec"]["steps"][0]["depends_on"] = serde_json::json!(["apps"]),
                5 => v["spec"]["steps"][1]["condition"]["percent"] = serde_json::json!(1),
                _ => v["spec"]["steps"][1]["condition"]["percent"] = serde_json::json!(101),
            }
            assert!(decode(v, false).is_err());
        }
        let mut v = data["listing"].clone();
        v["skills"][0]["tools"][0]["tool_id"] = serde_json::json!("windows.set_output_mute");
        assert!(decode_skills(v, true).is_err());
    }
    #[test]
    fn actual_recovery_api_v3_payloads_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/recovery_contract_fixture.py"))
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
        for k in ["denied", "available", "preview", "final"] {
            decode_recovery(data[k].clone()).unwrap();
        }
        decode(data["final"]["continuation"].clone(), false).unwrap();
        decode(data["listing"].clone(), true).unwrap();
        for mode in 0..5 {
            let mut v = data["preview"].clone();
            match mode {
                0 => v["dispatches"] = serde_json::json!(9),
                1 => {
                    v["proposal"]["steps"][0]["tool_id"] =
                        serde_json::json!("windows.set_output_mute")
                }
                2 => v["proposal"]["recovery"]["root_plan_id"] = serde_json::json!("bad"),
                3 => v["proposal"]["steps"][0]["arguments"] = serde_json::json!({"path":"unsafe"}),
                _ => v["untrusted"] = serde_json::json!(true),
            }
            assert!(decode_recovery(v).is_err());
        }
    }
    #[test]
    fn actual_api_sqlite_graph_json_matches_native_contracts() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let python = root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        });
        let out = std::process::Command::new(python)
            .arg(root.join("apps/backend/tests/plan_contract_fixture.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env_remove("AI_GATEWAY_API_KEY")
            .output()
            .unwrap();
        assert!(
            out.status.success(),
            "fixture: {}",
            String::from_utf8_lossy(&out.stderr)
        );
        assert!(out.stdout.len() < 131072);
        let data: serde_json::Value = serde_json::from_slice(&out.stdout).unwrap();
        decode(data["listing"].clone(), true).unwrap();
        for i in 0..3 {
            decode(data["plans"][i].clone(), false).unwrap();
            let t: crate::text::TextReply =
                serde_json::from_value(data["text"][i].clone()).unwrap();
            t.validate(data["inputs"][i].as_str().unwrap()).unwrap();
            let c: crate::chat::ChatReply =
                serde_json::from_value(data["chat"][i].clone()).unwrap();
            c.validate(data["chat"][i]["request_id"].as_str().unwrap())
                .unwrap();
        }
        let history: crate::tasks::TaskList =
            serde_json::from_value(data["history"].clone()).unwrap();
        assert_eq!(history.tasks.len(), 9);
        for t in history.tasks {
            t.validate().unwrap();
        }
        for mode in 0..5 {
            let mut p = data["plans"][2].clone();
            match mode {
                0 => {
                    p["spec"]["steps"][1]["tool_id"] = serde_json::json!("windows.set_output_mute")
                }
                1 => p["spec"]["steps"][0]["depends_on"] = serde_json::json!(["apps"]),
                2 => p["spec"]["threshold"] = serde_json::json!(true),
                3 => {
                    p["steps"][1]["child"]["result"]["details"]["data"]["apps"][0]["pid"] =
                        serde_json::json!(3)
                }
                _ => p["budget_seconds"] = serde_json::json!(200),
            }
            assert!(decode(p, false).is_err());
        }
    }
    #[test]
    fn launcher_has_no_plan_execution_capability() {
        assert!(include_str!("../capabilities/main.json").contains("allow-plan-request"));
        assert!(!include_str!("../capabilities/launcher.json").contains("allow-plan-request"));
        assert!(!valid_proposal("memory_condition", &None, Some(101)));
        assert!(!valid_proposal("system_overview", &Some("C".into()), None));
    }
}

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct Condition {
    kind: String,
    source_step_id: String,
    percent: u8,
}
#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
#[serde(deny_unknown_fields)]
pub struct StepSpec {
    step_id: String,
    tool_id: String,
    arguments: serde_json::Value,
    depends_on: Vec<String>,
    #[serde(deserialize_with = "required_nullable")]
    condition: Option<Condition>,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanSpec {
    schema_version: u8,
    plan_id: String,
    goal: String,
    template: String,
    #[serde(deserialize_with = "required_nullable")]
    drive: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    threshold: Option<u8>,
    steps: Vec<StepSpec>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    provenance: Option<Provenance>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    recovery: Option<RecoveryBinding>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    skill: Option<SkillBinding>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SkillBinding {
    skill_id: String,
    version: String,
    manifest_sha256: String,
    inputs: serde_json::Value,
    origin: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    admission_id: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    revision: Option<u64>,
}
pub(crate) fn instruction_version(s: &str) -> bool {
    skill_version(s) && s.split('.').all(|p| p.len() == 1 || !p.starts_with('0'))
}
pub(crate) fn instruction_id(id: &str) -> bool {
    id.strip_prefix("instruction.").is_some_and(|s| {
        !s.is_empty()
            && s.len() <= 32
            && s.as_bytes()[0].is_ascii_lowercase()
            && s.bytes()
                .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
    })
}
pub(crate) fn imported_id(id: &str) -> bool {
    let Some(rest) = id.strip_prefix("imported.") else {
        return false;
    };
    let parts: Vec<_> = rest.split('.').collect();
    (1..=2).contains(&parts.len())
        && parts.iter().all(|p| {
            !p.is_empty()
                && p.len() <= 24
                && p.as_bytes()[0].is_ascii_lowercase()
                && p.bytes()
                    .all(|b| b.is_ascii_lowercase() || b.is_ascii_digit() || b == b'_')
        })
}
fn skill_inputs(id: &str, value: &serde_json::Value) -> bool {
    let Some(args) = value.as_object() else {
        return false;
    };
    if imported_id(id) {
        return args.is_empty()
            || args.len() == 1
                && (args
                    .get("drive")
                    .and_then(|x| x.as_str())
                    .is_some_and(|d| d.len() == 1 && d.as_bytes()[0].is_ascii_uppercase())
                    || args
                        .get("threshold")
                        .and_then(|x| x.as_u64())
                        .is_some_and(|n| n <= 100));
    }
    match id {
        "can.system.overview" => {
            args.len() == 1
                && args
                    .get("drive")
                    .and_then(|x| x.as_str())
                    .is_some_and(|d| d.len() == 1 && d.as_bytes()[0].is_ascii_uppercase())
        }
        "can.memory.conditional_apps" => {
            args.len() == 1
                && args
                    .get("threshold")
                    .and_then(|x| x.as_u64())
                    .is_some_and(|n| n <= 100)
        }
        "can.system.performance" | "can.power_audio.snapshot" => args.is_empty(),
        _ => false,
    }
}
pub(crate) fn skill_version(s: &str) -> bool {
    let parts: Vec<_> = s.split('.').collect();
    parts.len() == 3
        && parts
            .iter()
            .all(|p| !p.is_empty() && p.len() <= 3 && p.bytes().all(|b| b.is_ascii_digit()))
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RetainedResult {
    step_id: String,
    task_id: String,
    result_sha256: String,
}
#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct RecoveryBinding {
    root_plan_id: String,
    root_revision: u64,
    root_spec_sha256: String,
    policy_version: String,
    reason: String,
    retained: Vec<RetainedResult>,
}
fn hash(s: &str) -> bool {
    s.len() == 64
        && s.bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
fn recovery_step(s: &str) -> bool {
    matches!(
        s,
        "cpu" | "memory" | "power" | "disk" | "apps" | "s1" | "s2" | "s3" | "s4"
    )
}

#[derive(Debug, Clone, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Provenance {
    source: String,
    model_id: String,
    price_version: String,
    request_id: String,
    policy_version: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    profile: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    binding_sha256: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    goal_sha256: Option<String>,
}

pub fn valid_proposal(template: &str, drive: &Option<String>, threshold: Option<u8>) -> bool {
    drive.is_none()
        && match template {
            "system_overview" | "performance_assessment" | "power_audio_snapshot" => {
                threshold.is_none()
            }
            "memory_condition" => threshold.is_some_and(|n| n <= 100),
            _ => false,
        }
}
impl PlanSpec {
    fn validate(&self) -> Result<(), TextError> {
        identifier(&self.plan_id)?;
        if self.schema_version == 6 {
            return self.validate_instruction();
        }
        if self.schema_version == 4 || self.schema_version == 5 {
            return self.validate_skill();
        }
        if self.schema_version == 3 {
            return self.validate_recovery();
        }
        if self.schema_version == 2 {
            return self.validate_dynamic();
        }
        if self.schema_version != 1
            || self.skill.is_some()
            || self.provenance.is_some()
            || self.recovery.is_some()
            || self.goal.is_empty()
            || self.goal.chars().count() > 500
        {
            return Err(TextError::contract());
        }
        let keys: Vec<&str> = match self.template.as_str() {
            "system_overview"
                if self.threshold.is_none()
                    && self
                        .drive
                        .as_ref()
                        .is_some_and(|d| d.len() == 1 && d.as_bytes()[0].is_ascii_uppercase()) =>
            {
                vec!["cpu", "memory", "power", "disk"]
            }
            "performance_assessment" if self.drive.is_none() && self.threshold.is_none() => {
                vec!["cpu", "memory", "apps"]
            }
            "memory_condition"
                if self.drive.is_none() && self.threshold.is_some_and(|n| n <= 100) =>
            {
                vec!["memory", "apps"]
            }
            _ => return Err(TextError::contract()),
        };
        if self.steps.len() != keys.len() {
            return Err(TextError::contract());
        }
        for (i, (step, key)) in self.steps.iter().zip(&keys).enumerate() {
            let tool = match *key {
                "cpu" => "windows.get_cpu_info",
                "memory" => "windows.get_memory_info",
                "power" => "windows.get_power_status",
                "disk" => "windows.get_disk_usage",
                _ => "windows.list_visible_apps",
            };
            let args = if *key == "disk" {
                serde_json::json!({"drive":self.drive})
            } else {
                serde_json::json!({})
            };
            let dependencies: Vec<String> = if i == 0 {
                vec![]
            } else {
                vec![keys[i - 1].to_string()]
            };
            let condition = if self.template == "memory_condition" && *key == "apps" {
                Some(Condition {
                    kind: "memory_usage_above".into(),
                    source_step_id: "memory".into(),
                    percent: self.threshold.unwrap(),
                })
            } else {
                None
            };
            if step.step_id != *key
                || step.tool_id != tool
                || step.arguments != args
                || step.depends_on != dependencies
                || step.condition != condition
            {
                return Err(TextError::contract());
            }
        }
        Ok(())
    }

    fn validate_instruction(&self) -> Result<(), TextError> {
        let p = self.skill.as_ref().ok_or_else(TextError::contract)?;
        let v = self.provenance.as_ref().ok_or_else(TextError::contract)?;
        if self.template != "instruction_skill"
            || !instruction_id(&p.skill_id)
            || p.origin != "imported_instruction"
            || !instruction_version(&p.version)
            || !hash(&p.manifest_sha256)
            || p.inputs != serde_json::json!({})
            || !p.revision.is_some_and(|r| r <= 9_007_199_254_740_990)
            || v.source != "llm_instruction"
            || v.profile.as_deref() != Some("instruction_read_planner_v1")
            || !v.binding_sha256.as_ref().is_some_and(|s| hash(s))
            || !v.goal_sha256.as_ref().is_some_and(|s| hash(s))
        {
            return Err(TextError::contract());
        }
        identifier(p.admission_id.as_deref().ok_or_else(TextError::contract)?)?;
        let mut copy = self.clone();
        copy.skill = None;
        copy.template = "dynamic_read".into();
        copy.schema_version = 2;
        let pv = copy.provenance.as_mut().unwrap();
        pv.source = "llm".into();
        pv.profile = None;
        pv.binding_sha256 = None;
        pv.goal_sha256 = None;
        copy.validate_dynamic()
    }
    fn validate_dynamic(&self) -> Result<(), TextError> {
        if self.recovery.is_some() || self.skill.is_some() {
            return Err(TextError::contract());
        }
        let p = self.provenance.as_ref().ok_or_else(TextError::contract)?;
        identifier(&p.request_id)?;
        let safe = |s: &str| {
            !s.is_empty()
                && s.len() <= 64
                && s.bytes()
                    .all(|b| b.is_ascii_alphanumeric() || b"/_.-".contains(&b))
        };
        if p.profile.is_some()
            || p.binding_sha256.is_some()
            || p.goal_sha256.is_some()
            || p.source != "llm"
            || p.policy_version != "read-planner-1"
            || !safe(&p.model_id)
            || !safe(&p.price_version)
            || self.template != "dynamic_read"
            || self.drive.is_some()
            || self.threshold.is_some()
            || self.goal.is_empty()
            || self.goal.chars().count() > 500
            || !(2..=4).contains(&self.steps.len())
        {
            return Err(TextError::contract());
        }
        self.validate_read_steps(false)
    }
    fn validate_skill(&self) -> Result<(), TextError> {
        let p = self.skill.as_ref().ok_or_else(TextError::contract)?;
        if self.provenance.is_some()
            || self.recovery.is_some()
            || self.template
                != if self.schema_version == 5 {
                    "imported_skill"
                } else {
                    "builtin_skill"
                }
            || self.drive.is_some()
            || self.threshold.is_some()
            || self.goal.is_empty()
            || self.goal.chars().count() > 500
            || !(2..=4).contains(&self.steps.len())
            || p.origin
                != if self.schema_version == 5 {
                    "imported"
                } else {
                    "builtin"
                }
            || if self.schema_version == 5 {
                !imported_id(&p.skill_id)
                    || p.version
                        .split('.')
                        .any(|n| n.len() > 1 && n.starts_with('0'))
                    || !p
                        .admission_id
                        .as_ref()
                        .is_some_and(|id| identifier(id).is_ok())
                    || !p.revision.is_some_and(|r| r <= 9_007_199_254_740_990)
            } else {
                p.admission_id.is_some() || p.revision.is_some()
            }
            || !hash(&p.manifest_sha256)
            || !skill_version(&p.version)
            || !skill_inputs(&p.skill_id, &p.inputs)
        {
            return Err(TextError::contract());
        }
        self.validate_read_steps(true)?;
        for step in &self.steps {
            if step.tool_id == "windows.get_disk_usage"
                && step.arguments["drive"] != p.inputs["drive"]
            {
                return Err(TextError::contract());
            }
            if let Some(c) = &step.condition {
                if Some(u64::from(c.percent)) != p.inputs["threshold"].as_u64() {
                    return Err(TextError::contract());
                }
            }
        }
        if p.skill_id == "can.system.overview"
            && !self
                .steps
                .iter()
                .any(|s| s.tool_id == "windows.get_disk_usage")
            || p.skill_id == "can.memory.conditional_apps"
                && !self.steps.iter().any(|s| s.condition.is_some())
        {
            return Err(TextError::contract());
        }
        Ok(())
    }
    fn validate_read_steps(&self, named: bool) -> Result<(), TextError> {
        let mut previous: Vec<&str> = Vec::new();
        let mut tools: Vec<&str> = Vec::new();
        for s in &self.steps {
            if !(if named {
                recovery_step(&s.step_id)
            } else {
                matches!(s.step_id.as_str(), "s1" | "s2" | "s3" | "s4")
            }) || previous.contains(&s.step_id.as_str())
                || tools.contains(&s.tool_id.as_str())
                || !matches!(
                    s.tool_id.as_str(),
                    "windows.get_cpu_info"
                        | "windows.get_memory_info"
                        | "windows.get_power_status"
                        | "windows.get_disk_usage"
                        | "windows.get_system_info"
                        | "windows.get_output_volume"
                        | "windows.list_visible_apps"
                )
            {
                return Err(TextError::contract());
            }
            let args = s.arguments.as_object().ok_or_else(TextError::contract)?;
            if s.tool_id == "windows.get_disk_usage" {
                if args.len() != 1
                    || !args
                        .get("drive")
                        .and_then(|d| d.as_str())
                        .is_some_and(|d| d.len() == 1 && d.as_bytes()[0].is_ascii_uppercase())
                {
                    return Err(TextError::contract());
                }
            } else if !args.is_empty() {
                return Err(TextError::contract());
            }
            let mut deps: Vec<&str> = Vec::new();
            for d in &s.depends_on {
                if !previous.contains(&d.as_str()) || deps.contains(&d.as_str()) {
                    return Err(TextError::contract());
                }
                deps.push(d);
            }
            if let Some(c) = &s.condition {
                if c.kind != "memory_usage_above"
                    || c.percent > 100
                    || s.tool_id != "windows.list_visible_apps"
                    || !deps.contains(&c.source_step_id.as_str())
                    || !self.steps.iter().any(|p| {
                        p.step_id == c.source_step_id && p.tool_id == "windows.get_memory_info"
                    })
                {
                    return Err(TextError::contract());
                }
            }
            previous.push(&s.step_id);
            tools.push(&s.tool_id);
        }
        Ok(())
    }

    fn validate_recovery(&self) -> Result<(), TextError> {
        let r = self.recovery.as_ref().ok_or_else(TextError::contract)?;
        identifier(&r.root_plan_id)?;
        if self.skill.is_some()
            || self.provenance.is_some()
            || r.root_plan_id == self.plan_id
            || r.root_revision > 9_007_199_254_740_990
            || !hash(&r.root_spec_sha256)
            || r.policy_version.is_empty()
            || r.policy_version.len() > 128
            || !r
                .policy_version
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || b"_.:-".contains(&b))
            || r.retained.len() > 3
            || !matches!(r.reason.as_str(), "permission_restored" | "transient_read")
            || self.template != "recovery_read"
            || self.drive.is_some()
            || self.threshold.is_some()
            || self.goal.is_empty()
            || self.goal.chars().count() > 500
            || !(1..=4).contains(&self.steps.len())
        {
            return Err(TextError::contract());
        }
        let mut retained = Vec::new();
        for x in &r.retained {
            identifier(&x.task_id)?;
            if !recovery_step(&x.step_id)
                || retained.contains(&x.step_id.as_str())
                || !hash(&x.result_sha256)
            {
                return Err(TextError::contract());
            }
            retained.push(x.step_id.as_str());
        }
        let mut previous = Vec::new();
        let mut tools = Vec::new();
        for s in &self.steps {
            if !recovery_step(&s.step_id)
                || retained.contains(&s.step_id.as_str())
                || previous.contains(&s.step_id.as_str())
                || tools.contains(&s.tool_id.as_str())
                || s.condition.is_some()
                || !matches!(
                    s.tool_id.as_str(),
                    "windows.get_cpu_info"
                        | "windows.get_memory_info"
                        | "windows.get_power_status"
                        | "windows.get_disk_usage"
                        | "windows.get_system_info"
                        | "windows.get_output_volume"
                        | "windows.list_visible_apps"
                )
            {
                return Err(TextError::contract());
            }
            let args = s.arguments.as_object().ok_or_else(TextError::contract)?;
            if s.tool_id == "windows.get_disk_usage" {
                if args.len() != 1
                    || !args
                        .get("drive")
                        .and_then(|x| x.as_str())
                        .is_some_and(|d| d.len() == 1 && d.as_bytes()[0].is_ascii_uppercase())
                {
                    return Err(TextError::contract());
                }
            } else if !args.is_empty() {
                return Err(TextError::contract());
            }
            let mut deps = Vec::new();
            for d in &s.depends_on {
                if !previous.contains(&d.as_str()) || deps.contains(&d.as_str()) {
                    return Err(TextError::contract());
                }
                deps.push(d.as_str());
            }
            previous.push(s.step_id.as_str());
            tools.push(s.tool_id.as_str());
        }
        Ok(())
    }
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct StepView {
    step_id: String,
    status: String,
    #[serde(deserialize_with = "required_nullable")]
    reason: Option<String>,
    #[serde(deserialize_with = "required_nullable")]
    child: Option<TaskView>,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanEvent {
    sequence: u32,
    kind: String,
    created_at: f64,
}
#[derive(Debug, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PlanView {
    spec: PlanSpec,
    status: String,
    revision: u64,
    cancel_requested: bool,
    #[serde(deserialize_with = "required_nullable")]
    error_code: Option<String>,
    steps: Vec<StepView>,
    events: Vec<PlanEvent>,
    summary: Vec<String>,
    required_scopes: Vec<String>,
    conditional_scopes: Vec<String>,
    max_steps: u8,
    budget_seconds: u8,
}
fn valid_status(s: &str) -> bool {
    matches!(
        s,
        "draft"
            | "running"
            | "completed"
            | "partially_completed"
            | "failed"
            | "cancelled"
            | "unknown"
    )
}
impl PlanView {
    pub fn matches_planner(&self, goal: &str, request_id: &str) -> bool {
        matches!(self.spec.schema_version, 2 | 6)
            && self.spec.goal == goal
            && self
                .spec
                .provenance
                .as_ref()
                .is_some_and(|p| p.request_id == request_id)
    }
    pub fn validate(&self) -> Result<(), TextError> {
        self.spec.validate()?;
        if !valid_status(&self.status)
            || self.revision > 9_007_199_254_740_990
            || self.max_steps != 4
            || self.budget_seconds != 20
            || self.steps.len() != self.spec.steps.len()
            || self.events.len() > 40
            || self.summary.len() > 12
            || self.summary.iter().any(|s| s.chars().count() > 2048)
            || self.error_code.as_ref().is_some_and(|s| s.len() > 64)
        {
            return Err(TextError::contract());
        }
        for (s, spec) in self.steps.iter().zip(&self.spec.steps) {
            if s.step_id != spec.step_id
                || !matches!(
                    s.status.as_str(),
                    "pending"
                        | "running"
                        | "queued"
                        | "awaiting_approval"
                        | "completed"
                        | "failed"
                        | "cancelled"
                        | "skipped"
                        | "unknown"
                )
                || s.reason.as_ref().is_some_and(|s| s.len() > 64)
            {
                return Err(TextError::contract());
            }
            if let Some(child) = &s.child {
                child.validate()?;
                let a = serde_json::to_value(&child.action).map_err(|_| TextError::contract())?;
                if child.simulated
                    || child.approval.is_some()
                    || a["tool_id"] != spec.tool_id
                    || a["arguments"] != spec.arguments
                {
                    return Err(TextError::contract());
                }
            }
        }
        for (i, e) in self.events.iter().enumerate() {
            if e.sequence as usize != i + 1
                || e.kind.is_empty()
                || e.kind.len() > 64
                || !e.created_at.is_finite()
                || e.created_at < 0.0
            {
                return Err(TextError::contract());
            }
        }
        let mut required: Vec<String> = self
            .spec
            .steps
            .iter()
            .filter(|s| s.condition.is_none())
            .map(|s| crate::system_tools::scope(&s.tool_id).unwrap().into())
            .collect();
        required.sort();
        required.dedup();
        let mut conditional: Vec<String> = self
            .spec
            .steps
            .iter()
            .filter(|s| s.condition.is_some())
            .map(|s| crate::system_tools::scope(&s.tool_id).unwrap().into())
            .collect();
        conditional.sort();
        conditional.dedup();
        if required != self.required_scopes || conditional != self.conditional_scopes {
            return Err(TextError::contract());
        }
        Ok(())
    }
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PlanSummary {
    plan_id: String,
    goal: String,
    status: String,
    revision: u64,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct PlanList {
    plans: Vec<PlanSummary>,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RecoveryObservation {
    step_id: String,
    outcome: String,
    reason: String,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Freshness {
    step_id: String,
    #[serde(deserialize_with = "required_nullable")]
    age_ms: Option<u64>,
    fresh: bool,
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct RecoveryView {
    root_plan_id: String,
    root_revision: u64,
    eligible: bool,
    reason: String,
    status: String,
    assessment: String,
    observations: Vec<RecoveryObservation>,
    freshness: Vec<Freshness>,
    #[serde(deserialize_with = "required_nullable")]
    proposal: Option<PlanSpec>,
    #[serde(deserialize_with = "required_nullable")]
    expires_at_utc_ms: Option<u64>,
    remaining_active_ms: u32,
    dispatches: u8,
    #[serde(deserialize_with = "required_nullable")]
    continuation: Option<PlanView>,
}
pub fn decode_recovery(value: serde_json::Value) -> Result<serde_json::Value, TextError> {
    if !value["proposal"].is_null() {
        spec_shape(&value["proposal"])?;
    }
    if !value["continuation"].is_null() {
        spec_shape(&value["continuation"]["spec"])?;
    }
    let v: RecoveryView =
        serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
    identifier(&v.root_plan_id)?;
    if v.root_revision > 9_007_199_254_740_990
        || v.remaining_active_ms > 20000
        || v.dispatches > 8
        || v.eligible != (v.status == "available")
        || !matches!(
            v.reason.as_str(),
            "session_expired"
                | "unsupported"
                | "cancelled"
                | "unknown"
                | "not_failed"
                | "terminal"
                | "budget_exhausted"
                | "unclassified"
                | "busy"
                | "permission_required"
                | "available"
        )
        || !matches!(
            v.status.as_str(),
            "available"
                | "unavailable"
                | "offered"
                | "submitted"
                | "completed"
                | "partially_completed"
                | "failed"
                | "cancelled"
                | "unknown"
                | "expired"
                | "invalidated"
        )
        || !matches!(
            v.assessment.as_str(),
            "satisfied" | "partial" | "blocked" | "indeterminate"
        )
        || !(1..=4).contains(&v.observations.len())
        || v.freshness.len() != v.observations.len()
    {
        return Err(TextError::contract());
    }
    for (o, f) in v.observations.iter().zip(&v.freshness) {
        if !recovery_step(&o.step_id)
            || o.reason.is_empty()
            || o.reason.len() > 64
            || o.reason.chars().any(|c| c.is_control())
            || !matches!(
                o.outcome.as_str(),
                "completed"
                    | "missing"
                    | "permission_denied"
                    | "transient_read"
                    | "terminal_failure"
                    | "unavailable"
                    | "cancelled"
                    | "session_expired"
                    | "timeout"
                    | "unknown"
            )
            || f.step_id != o.step_id
            || f.age_ms.is_some_and(|n| n > 9_007_199_254_740_990)
            || (f.fresh && !f.age_ms.is_some_and(|n| n <= 15000))
        {
            return Err(TextError::contract());
        }
    }
    if v.proposal.is_none() != v.expires_at_utc_ms.is_none()
        || v.expires_at_utc_ms
            .is_some_and(|n| n > 9_007_199_254_740_990)
    {
        return Err(TextError::contract());
    }
    if let Some(p) = &v.proposal {
        p.validate()?;
        if p.schema_version != 3
            || !p.recovery.as_ref().is_some_and(|r| {
                r.root_plan_id == v.root_plan_id && r.root_revision == v.root_revision
            })
        {
            return Err(TextError::contract());
        }
    }
    if let Some(p) = &v.continuation {
        p.validate()?;
        let expected = v.proposal.as_ref().ok_or_else(TextError::contract)?;
        if serde_json::to_value(&p.spec).map_err(|_| TextError::contract())?
            != serde_json::to_value(expected).map_err(|_| TextError::contract())?
        {
            return Err(TextError::contract());
        }
    }
    Ok(value)
}

pub(crate) fn spec_shape(value: &serde_json::Value) -> Result<(), TextError> {
    let obj = value.as_object().ok_or_else(TextError::contract)?;
    if matches!(value["schema_version"].as_u64(), Some(2 | 6)) {
        let p = value["provenance"]
            .as_object()
            .ok_or_else(TextError::contract)?;
        let mut keys = vec![
            "source",
            "model_id",
            "price_version",
            "request_id",
            "policy_version",
        ];
        if value["schema_version"] == 6 {
            keys.extend(["profile", "binding_sha256", "goal_sha256"]);
        }
        if p.len() != keys.len() || keys.iter().any(|k| !p.contains_key(*k)) {
            return Err(TextError::contract());
        }
    }
    let extra = match value["schema_version"].as_u64() {
        Some(1) => None,
        Some(2) => Some("provenance"),
        Some(3) => Some("recovery"),
        Some(4) | Some(5) | Some(6) => Some("skill"),
        _ => return Err(TextError::contract()),
    };
    if matches!(value["schema_version"].as_u64(), Some(4 | 5 | 6)) {
        let skill = value["skill"].as_object().ok_or_else(TextError::contract)?;
        let mut keys = vec!["skill_id", "version", "manifest_sha256", "inputs", "origin"];
        if value["schema_version"] == 5 || value["schema_version"] == 6 {
            keys.extend(["admission_id", "revision"]);
        }
        if skill.len() != keys.len() || keys.iter().any(|k| !skill.contains_key(*k)) {
            return Err(TextError::contract());
        }
    }
    let base = [
        "schema_version",
        "plan_id",
        "goal",
        "template",
        "drive",
        "threshold",
        "steps",
    ];
    if (value["schema_version"] == 6 && !obj.contains_key("provenance"))
        || obj.len()
            != base.len() + usize::from(extra.is_some()) + usize::from(value["schema_version"] == 6)
        || base.iter().any(|k| !obj.contains_key(*k))
        || extra.is_some_and(|k| !obj.contains_key(k))
    {
        return Err(TextError::contract());
    }
    Ok(())
}
pub fn decode(value: serde_json::Value, list: bool) -> Result<serde_json::Value, TextError> {
    if list {
        let v: PlanList =
            serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
        if v.plans.len() > 20 {
            return Err(TextError::contract());
        }
        for p in v.plans {
            identifier(&p.plan_id)?;
            if !valid_status(&p.status)
                || p.goal.is_empty()
                || p.goal.chars().count() > 500
                || p.revision > 9_007_199_254_740_990
            {
                return Err(TextError::contract());
            }
        }
    } else {
        spec_shape(&value["spec"])?;
        serde_json::from_value::<PlanView>(value.clone())
            .map_err(|_| TextError::contract())?
            .validate()?;
    }
    Ok(value)
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SkillInput {
    name: String,
    kind: String,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SkillTool {
    tool_id: String,
    argument_fields: Vec<String>,
    scope: String,
    risk: String,
    approval_required: bool,
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SkillView {
    #[serde(default)]
    admission_id: Option<String>,
    #[serde(default)]
    revision: Option<u64>,
    #[serde(default)]
    enabled: Option<bool>,
    #[serde(default)]
    archived: Option<bool>,
    #[serde(default)]
    source_sha256: Option<String>,
    #[serde(default)]
    source_name: Option<String>,
    #[serde(default)]
    admitted_at_ms: Option<u64>,

    skill_id: String,
    version: String,
    manifest_sha256: String,
    display_name: String,
    description: String,
    inputs: Vec<SkillInput>,
    tools: Vec<SkillTool>,
    required_scopes: Vec<String>,
    conditional_scopes: Vec<String>,
    available: bool,
    #[serde(deserialize_with = "required_nullable")]
    unavailable_reason: Option<String>,
    origin: String,
    presentation_profile: String,
    privacy_profile: String,
    max_steps: u8,
    budget_seconds: u8,
}
impl SkillView {
    fn validate(&self) -> Result<(), TextError> {
        let expected = match self.skill_id.as_str() {
            "can.system.overview" => Some(("drive", "local_drive")),
            "can.memory.conditional_apps" => Some(("threshold", "ram_threshold")),
            "can.system.performance" | "can.power_audio.snapshot" => None,
            _ if instruction_id(&self.skill_id) && self.inputs.is_empty() => None,
            _ if imported_id(&self.skill_id) => {
                if self.inputs.len() > 1 {
                    return Err(TextError::contract());
                }
                match self
                    .inputs
                    .first()
                    .map(|i| (i.name.as_str(), i.kind.as_str()))
                {
                    None => None,
                    Some(("drive", "local_drive")) => Some(("drive", "local_drive")),
                    Some(("threshold", "ram_threshold")) => Some(("threshold", "ram_threshold")),
                    _ => return Err(TextError::contract()),
                }
            }
            _ => return Err(TextError::contract()),
        };
        if instruction_id(&self.skill_id) && !instruction_version(&self.version)
            || !skill_version(&self.version)
            || !hash(&self.manifest_sha256)
            || self.origin
                != if instruction_id(&self.skill_id) {
                    "imported_instruction"
                } else if imported_id(&self.skill_id) {
                    "imported"
                } else {
                    "builtin"
                }
            || self.privacy_profile != "local_results_only"
            || !matches!(
                self.presentation_profile.as_str(),
                "local_metrics" | "local_performance"
            )
            || self.max_steps != 4
            || self.budget_seconds != 20
            || self.display_name.is_empty()
            || self.display_name.chars().count() > 80
            || self.description.is_empty() && !imported_id(&self.skill_id)
            || self.description.chars().count() > 400
            || self.inputs.len() != usize::from(expected.is_some())
            || self.available != self.unavailable_reason.is_none()
        {
            return Err(TextError::contract());
        }
        if let Some((name, kind)) = expected {
            if self.inputs[0].name != name || self.inputs[0].kind != kind {
                return Err(TextError::contract());
            }
        }
        if !self.available {
            if !self.tools.is_empty()
                || !self.required_scopes.is_empty()
                || !self.conditional_scopes.is_empty()
                || !matches!(
                    self.unavailable_reason.as_deref(),
                    Some("TOOL_UNAVAILABLE" | "TOOL_INCOMPATIBLE")
                )
            {
                return Err(TextError::contract());
            }
        } else if !(2..=if instruction_id(&self.skill_id) { 7 } else { 4 })
            .contains(&self.tools.len())
        {
            return Err(TextError::contract());
        }
        let mut ids = Vec::new();
        for t in &self.tools {
            let scope = crate::system_tools::scope(&t.tool_id).ok_or_else(TextError::contract)?;
            let fields: Vec<String> = if t.tool_id == "windows.get_disk_usage" {
                vec!["drive".into()]
            } else {
                vec![]
            };
            if ids.contains(&t.tool_id)
                || scope != t.scope
                || t.scope == "windows.audio.control"
                || t.risk != "low"
                || t.approval_required
                || t.argument_fields != fields
            {
                return Err(TextError::contract());
            }
            ids.push(t.tool_id.clone());
        }
        for scopes in [&self.required_scopes, &self.conditional_scopes] {
            let mut sorted = scopes.clone();
            sorted.sort();
            sorted.dedup();
            if &sorted != scopes
                || scopes
                    .iter()
                    .any(|s| !self.tools.iter().any(|t| &t.scope == s))
            {
                return Err(TextError::contract());
            }
        }
        Ok(())
    }
}
#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
struct SkillList {
    skills: Vec<SkillView>,
}
pub fn decode_skills(value: serde_json::Value, list: bool) -> Result<serde_json::Value, TextError> {
    if list {
        for skill in value["skills"].as_array().ok_or_else(TextError::contract)? {
            decode_skill(skill.clone(), false)?;
        }
        let v: SkillList =
            serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
        if v.skills.len() > 20 {
            return Err(TextError::contract());
        }
        let mut seen = Vec::new();
        for s in &v.skills {
            s.validate()?;
            if seen.contains(&s.skill_id) {
                return Err(TextError::contract());
            }
            seen.push(s.skill_id.clone());
        }
    } else {
        decode_skill(value.clone(), false)?;
        serde_json::from_value::<SkillView>(value.clone())
            .map_err(|_| TextError::contract())?
            .validate()?;
    }
    Ok(value)
}

pub(crate) fn decode_skill(
    value: serde_json::Value,
    preview: bool,
) -> Result<serde_json::Value, TextError> {
    let obj = value.as_object().ok_or_else(TextError::contract)?;
    let mut keys = vec![
        "skill_id",
        "version",
        "manifest_sha256",
        "display_name",
        "description",
        "inputs",
        "tools",
        "required_scopes",
        "conditional_scopes",
        "available",
        "unavailable_reason",
        "origin",
        "presentation_profile",
        "privacy_profile",
        "max_steps",
        "budget_seconds",
    ];
    let imported = value["origin"] == "imported" || value["origin"] == "imported_instruction";
    if imported && !preview {
        keys.extend([
            "admission_id",
            "revision",
            "enabled",
            "archived",
            "source_sha256",
            "source_name",
            "admitted_at_ms",
        ]);
    }
    if preview && !imported || obj.len() != keys.len() || keys.iter().any(|k| !obj.contains_key(*k))
    {
        return Err(TextError::contract());
    }
    let skill: SkillView =
        serde_json::from_value(value.clone()).map_err(|_| TextError::contract())?;
    skill.validate()?;
    if imported && !preview {
        identifier(
            skill
                .admission_id
                .as_ref()
                .ok_or_else(TextError::contract)?,
        )?;
        if !skill.revision.is_some_and(|n| n <= 9_007_199_254_740_990)
            || !skill
                .admitted_at_ms
                .is_some_and(|n| n <= 9_007_199_254_740_990)
            || !skill.source_sha256.as_ref().is_some_and(|s| hash(s))
            || !skill.source_name.as_ref().is_some_and(|s| {
                !s.is_empty()
                    && s.chars().count() <= 80
                    && !s.chars().any(|c| c.is_control() || "/\\:".contains(c))
            })
            || skill.enabled.is_none()
            || skill.archived.is_none()
            || skill.enabled == Some(true) && skill.archived == Some(true)
        {
            return Err(TextError::contract());
        }
    }
    Ok(value)
}

#[tauri::command]
pub async fn plan_request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    operation: String,
    goal: Option<String>,
    drive: Option<String>,
    plan_id: Option<String>,
    revision: Option<u64>,
    skill_id: Option<String>,
    skill_version: Option<String>,
    skill_hash: Option<String>,
    skill_inputs: Option<serde_json::Value>,
    mcp_body: Option<serde_json::Value>,
) -> Result<serde_json::Value, TextError> {
    if operation.starts_with("mcp_") {
        if goal.is_some()
            || drive.is_some()
            || plan_id.is_some()
            || revision.is_some()
            || skill_id.is_some()
            || skill_version.is_some()
            || skill_hash.is_some()
            || skill_inputs.is_some()
        {
            return Err(TextError::contract());
        }
        return crate::mcp::request(
            window,
            state,
            operation,
            mcp_body.unwrap_or(serde_json::json!({})),
        )
        .await;
    }
    if mcp_body.is_some() {
        return Err(TextError::contract());
    }
    crate::application_permissions::check(
        &window,
        matches!(
            operation.as_str(),
            "prepare" | "submit" | "recovery_prepare" | "recovery_submit" | "skill_prepare"
        ),
        false,
    )
    .await?;
    if !operation.starts_with("skill")
        && (skill_id.is_some()
            || skill_version.is_some()
            || skill_hash.is_some()
            || skill_inputs.is_some())
    {
        return Err(TextError::contract());
    }
    if operation.starts_with("skill") {
        if goal.is_some() || drive.is_some() || plan_id.is_some() {
            return Err(TextError::contract());
        }
        let (path, body, post) = match operation.as_str() {
            "skills_list"
                if skill_id.is_none()
                    && skill_version.is_none()
                    && skill_hash.is_none()
                    && skill_inputs.is_none()
                    && revision.is_none() =>
            {
                ("/skills".into(), None, false)
            }
            "skill_detail" | "skill_prepare" => {
                let id = skill_id.ok_or_else(TextError::contract)?;
                if !imported_id(&id)
                    && !matches!(
                        id.as_str(),
                        "can.system.overview"
                            | "can.system.performance"
                            | "can.memory.conditional_apps"
                            | "can.power_audio.snapshot"
                    )
                {
                    return Err(TextError::contract());
                }
                if operation == "skill_detail" {
                    if skill_version.is_some()
                        || skill_hash.is_some()
                        || skill_inputs.is_some()
                        || revision.is_some()
                    {
                        return Err(TextError::contract());
                    }
                    (format!("/skills/{id}"), None, false)
                } else {
                    let version = skill_version.ok_or_else(TextError::contract)?;
                    let sha = skill_hash.ok_or_else(TextError::contract)?;
                    let inputs = skill_inputs.ok_or_else(TextError::contract)?;
                    if !crate::plans::skill_version(&version)
                        || !hash(&sha)
                        || !crate::plans::skill_inputs(&id, &inputs)
                        || if imported_id(&id) {
                            !revision.is_some_and(|r| r <= 9_007_199_254_740_990)
                        } else {
                            revision.is_some()
                        }
                    {
                        return Err(TextError::contract());
                    }
                    (
                        format!("/skills/{id}/prepare"),
                        Some(
                            serde_json::json!({"version":version,"manifest_sha256":sha,"inputs":inputs,"revision":revision}),
                        ),
                        true,
                    )
                }
            }
            _ => return Err(TextError::contract()),
        };
        let supervisor = state.inner().clone();
        return tauri::async_runtime::spawn_blocking(move || {
            let v = supervisor.plan_call(&path, body, post)?;
            if operation == "skill_prepare" {
                decode(v, false)
            } else {
                decode_skills(v, operation == "skills_list")
            }
        })
        .await
        .map_err(|_| TextError::contract())?;
    }
    let (path, body, post) = match operation.as_str() {
        "recovery_get" | "recovery_prepare" | "recovery_submit"
            if goal.is_none() && drive.is_none() =>
        {
            let id = plan_id.ok_or_else(TextError::contract)?;
            identifier(&id)?;
            if operation == "recovery_get" {
                if revision.is_some() {
                    return Err(TextError::contract());
                }
                (format!("/{id}/recovery"), None, false)
            } else {
                let revision = revision.ok_or_else(TextError::contract)?;
                if revision > 9_007_199_254_740_990 {
                    return Err(TextError::contract());
                }
                let op = operation.strip_prefix("recovery_").unwrap();
                (
                    format!("/{id}/recovery/{op}"),
                    Some(serde_json::json!({"revision":revision})),
                    true,
                )
            }
        }
        "prepare" if plan_id.is_none() && revision.is_none() => {
            let goal = goal.ok_or_else(TextError::contract)?;
            if goal.is_empty()
                || goal.chars().count() > 500
                || drive
                    .as_ref()
                    .is_some_and(|d| d.len() != 1 || !d.as_bytes()[0].is_ascii_uppercase())
            {
                return Err(TextError::contract());
            }
            (
                "/prepare".to_string(),
                Some(serde_json::json!({"goal":goal,"drive":drive})),
                true,
            )
        }
        "list" if goal.is_none() && drive.is_none() && plan_id.is_none() && revision.is_none() => {
            (String::new(), None, false)
        }
        "get" | "submit" | "cancel" if goal.is_none() && drive.is_none() => {
            let id = plan_id.ok_or_else(TextError::contract)?;
            identifier(&id)?;
            if operation == "get" {
                if revision.is_some() {
                    return Err(TextError::contract());
                }
                (format!("/{id}"), None, false)
            } else {
                let r = revision.ok_or_else(TextError::contract)?;
                if r > 9_007_199_254_740_990 {
                    return Err(TextError::contract());
                }
                (
                    format!("/{id}/{operation}"),
                    Some(serde_json::json!({"revision":r})),
                    true,
                )
            }
        }
        _ => return Err(TextError::contract()),
    };
    let s = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let value = s.plan_call(&path, body, post)?;
        if operation.starts_with("recovery_") {
            decode_recovery(value)
        } else {
            decode(value, operation == "list")
        }
    })
    .await
    .map_err(|_| TextError::contract())?
}
