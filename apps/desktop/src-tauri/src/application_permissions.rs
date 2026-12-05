use crate::{backend::Supervisor, text::TextError};
use serde::{Deserialize, Serialize};
use std::sync::{atomic::Ordering, Arc};
use tauri::Manager;

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct ProductionIdentity {
    path: String,
    sha256: String,
    identity: String,
    publisher: String,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct InstallationIdentity {
    path: String,
    sha256: String,
    identity: String,
    publisher: String,
    installation_kind: String,
    trust_policy: String,
    policy_version: String,
    signer_sha256: String,
    #[serde(deserialize_with = "required_nullable")]
    user_sid: Option<String>,
    risk_acknowledged: bool,
}

#[derive(Serialize, Deserialize)]
#[serde(untagged)]
pub enum Identity {
    Production(ProductionIdentity),
    Installation(InstallationIdentity),
}

impl Identity {
    fn kind(&self) -> Option<&str> {
        match self {
            Self::Production(_) => None,
            Self::Installation(v) => Some(&v.installation_kind),
        }
    }
    fn validate(&self, app: &str) -> Result<(), TextError> {
        let (path, sha, id, publisher) = match self {
            Self::Production(v) => {
                if !matches!(app, "windows.notepad" | "windows.explorer") {
                    return Err(TextError::contract());
                }
                (&v.path, &v.sha256, &v.identity, &v.publisher)
            }
            Self::Installation(v) => {
                if !hash(&v.policy_version) || !hash(&v.signer_sha256) {
                    return Err(TextError::contract());
                }
                let valid = match (app, v.installation_kind.as_str(), v.trust_policy.as_str()) {
                    ("windows.edge", "machine", "machine_edge_b")
                    | ("windows.vscode", "machine", "machine_vscode_a") => {
                        v.user_sid.is_none() && !v.risk_acknowledged
                    }
                    ("windows.vscode", "user", "user_vscode_c") => {
                        v.user_sid.as_ref().is_some_and(|s| {
                            s.len() <= 184
                                && s.strip_prefix("S-1-5-21-").is_some_and(|tail| {
                                    tail.split('-').count() == 4
                                        && tail.split('-').all(|n| {
                                            !n.is_empty() && n.bytes().all(|b| b.is_ascii_digit())
                                        })
                                })
                        })
                    }
                    _ => false,
                };
                if !valid {
                    return Err(TextError::contract());
                }
                (&v.path, &v.sha256, &v.identity, &v.publisher)
            }
        };
        if path.is_empty()
            || path.chars().count() > 240
            || !hash(sha)
            || !hash(id)
            || publisher != "Microsoft Corporation"
        {
            return Err(TextError::contract());
        }
        Ok(())
    }
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PermissionView {
    app_id: String,
    name: String,
    source: String,
    source_path: String,
    read_only: bool,
    revision: u64,
    enabled: bool,
    #[serde(deserialize_with = "required_nullable")]
    stored_sha256: Option<String>,
    identity_status: String,
    #[serde(deserialize_with = "required_nullable")]
    verification: Option<Identity>,
    #[serde(deserialize_with = "required_nullable")]
    error_code: Option<String>,
    task_approval_required: bool,
}

fn required_nullable<'de, D, T>(deserializer: D) -> Result<Option<T>, D::Error>
where
    D: serde::Deserializer<'de>,
    T: Deserialize<'de>,
{
    Option::<T>::deserialize(deserializer)
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct VerifiedView {
    state: PermissionView,
    receipt_id: String,
    revision: u64,
}

#[derive(Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct PermissionList {
    applications: Vec<PermissionView>,
}

fn valid_app(app: &str) -> Result<(), TextError> {
    if matches!(
        app,
        "windows.notepad" | "windows.explorer" | "windows.edge" | "windows.vscode"
    ) {
        Ok(())
    } else {
        Err(TextError::contract())
    }
}

fn hash(value: &str) -> bool {
    value.len() == 64
        && value
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
}
impl PermissionView {
    pub fn validate(&self) -> Result<(), TextError> {
        if valid_app(&self.app_id).is_err()
            || self.name
                != match self.app_id.as_str() {
                    "windows.notepad" => "Not Defteri",
                    "windows.explorer" => "Dosya Gezgini",
                    "windows.edge" => "Microsoft Edge",
                    "windows.vscode" => "Visual Studio Code",
                    _ => "",
                }
            || !matches!(self.source.as_str(), "managed" | "temporary_external")
            || self.read_only != (self.source == "temporary_external")
            || self.source_path.is_empty()
            || self.source_path.chars().count() > 512
            || self.revision > 9_007_199_254_740_990
            || !self.task_approval_required
            || !matches!(
                self.identity_status.as_str(),
                "not_checked" | "verified" | "changed" | "unavailable"
            )
            || self.stored_sha256.as_ref().is_some_and(|v| !hash(v))
            || self
                .error_code
                .as_ref()
                .is_some_and(|v| v.is_empty() || v.len() > 64)
        {
            return Err(TextError::contract());
        }
        if let Some(v) = &self.verification {
            v.validate(&self.app_id)?;
        } else if matches!(self.identity_status.as_str(), "verified" | "changed") {
            return Err(TextError::contract());
        }
        Ok(())
    }
}

pub fn allowed(label: &str, focused: bool, closing: bool, capturing: bool) -> bool {
    label == "main" && focused && !closing && !capturing
}

pub fn local_origin(scheme: &str, host: Option<&str>, port: Option<u16>, debug: bool) -> bool {
    (scheme == "tauri" && host == Some("localhost") && port.is_none())
        || (scheme == "http" && host == Some("tauri.localhost") && port.is_none())
        || (debug && scheme == "http" && host == Some("127.0.0.1") && port == Some(1420))
}

fn check_local(window: &tauri::WebviewWindow, mutation: bool) -> Result<(), TextError> {
    if window.label() != "main" {
        return Err(TextError::contract());
    }
    let url = window.url().map_err(|_| TextError::contract())?;
    if !url.username().is_empty()
        || url.password().is_some()
        || !local_origin(
            url.scheme(),
            url.host_str(),
            url.port(),
            cfg!(debug_assertions),
        )
    {
        return Err(TextError::contract());
    }
    if mutation {
        let app = window.app_handle();
        let closing = app
            .state::<crate::launcher::Host>()
            .closing
            .load(Ordering::SeqCst);
        let capturing = app
            .state::<Arc<crate::interaction::Interaction>>()
            .capturing();
        if closing {
            return Err(TextError::local(
                "APP_MANAGEMENT_CLOSING",
                "CAN kapanıyor; izin değiştirilemez.",
            ));
        }
        if capturing {
            return Err(TextError::local(
                "APP_MANAGEMENT_CAPTURE",
                "Aktif ses kaydını bitirin; izin değiştirilmedi.",
            ));
        }
        if !allowed(
            window.label(),
            window.is_focused().unwrap_or(false),
            closing,
            capturing,
        ) {
            return Err(TextError::local(
                "APP_MANAGEMENT_FOCUS",
                "İzin değişikliği için CAN ana penceresini odaklayıp yeniden açıkça deneyin.",
            ));
        }
    }
    Ok(())
}

// focus_check uses reqwest::blocking. It must never run in async IPC: a
// runtime panic while the supervisor lock is held poisons subsequent calls.
pub(crate) async fn approval_probe(
    probe: impl FnOnce() -> crate::launcher::FocusCheck + Send + 'static,
) -> Result<crate::launcher::FocusCheck, TextError> {
    tauri::async_runtime::spawn_blocking(probe)
        .await
        .map_err(|_| {
            TextError::local(
                "APP_MANAGEMENT_APPROVAL_UNKNOWN",
                "Görev onay durumu okunamadı; izin değiştirilmedi.",
            )
        })
}

fn approval_result(policy: &crate::launcher::FocusCheck) -> Result<(), TextError> {
    if policy.capture_active {
        return Err(TextError::local(
            "APP_MANAGEMENT_CAPTURE",
            "Aktif ses kaydını bitirin; izin değiştirilmedi.",
        ));
    }
    if !policy.approval_checked || policy.approval_pending.is_none() {
        return Err(TextError::local(
            "APP_MANAGEMENT_APPROVAL_UNKNOWN",
            "Görev onay durumu doğrulanamadı. Görev geçmişini kontrol edin; izin değiştirilmedi.",
        ));
    }
    if policy.approval_pending == Some(true) {
        return Err(TextError::local(
            "APP_MANAGEMENT_APPROVAL_PENDING",
            "Bekleyen görev onayını önce sonuçlandırın veya iptal edin.",
        ));
    }
    Ok(())
}

pub(crate) async fn check(
    window: &tauri::WebviewWindow,
    mutation: bool,
    revoke: bool,
) -> Result<(), TextError> {
    check_local(window, mutation)?;
    // Explicit revoke remains permitted in focused main with pending approvals.
    if mutation && !revoke {
        let app = window.app_handle().clone();
        let policy = approval_probe(move || crate::launcher::focus_check(&app)).await?;
        approval_result(&policy)?;
        // Focus/capture/closing may have changed during the HTTP roundtrip.
        check_local(window, true)?;
    }
    Ok(())
}

#[tauri::command]
pub async fn application_permissions(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
) -> Result<PermissionList, TextError> {
    check(&window, false, false).await?;
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let list: PermissionList =
            serde_json::from_value(supervisor.permission_call("list", None)?)
                .map_err(|_| response_contract())?;
        if list.applications.len() != 4
            || list
                .applications
                .iter()
                .zip([
                    "windows.notepad",
                    "windows.explorer",
                    "windows.edge",
                    "windows.vscode",
                ])
                .any(|(app, id)| app.app_id != id || app.revision != list.applications[0].revision)
        {
            return Err(response_contract());
        }
        for view in &list.applications {
            view.validate()?;
        }
        Ok(list)
    })
    .await
    .map_err(|_| TextError::contract())?
}

fn state_call(
    supervisor: &Supervisor,
    op: &str,
    body: Option<serde_json::Value>,
) -> Result<PermissionView, TextError> {
    decode_permission(supervisor.permission_call(op, body)?)
}

fn response_contract() -> TextError {
    TextError::local(
        "APP_PERMISSION_BACKEND_CONTRACT",
        "Backend izin yanıtının alanları doğrulanamadı; izin değiştirilmedi.",
    )
}

pub(crate) fn decode_permission(value: serde_json::Value) -> Result<PermissionView, TextError> {
    let view: PermissionView = serde_json::from_value(value).map_err(|_| response_contract())?;
    view.validate().map_err(|_| response_contract())?;
    Ok(view)
}

#[tauri::command]
pub async fn verify_application_identity(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    app_id: String,
    installation_kind: Option<String>,
) -> Result<VerifiedView, TextError> {
    check(&window, true, false).await?;
    valid_app(&app_id)?;
    if installation_kind.as_ref().is_some_and(|k| {
        !matches!(k.as_str(), "machine" | "user") || k == "user" && app_id != "windows.vscode"
    }) {
        return Err(TextError::contract());
    }
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let view: VerifiedView = serde_json::from_value(supervisor.permission_call(
            "verify",
            Some(serde_json::json!({"app_id":app_id,"installation_kind":installation_kind})),
        )?)
        .map_err(|_| response_contract())?;
        view.state.validate().map_err(|_| response_contract())?;
        if view.state.app_id != app_id {
            return Err(response_contract());
        }
        if installation_kind.as_ref().is_some_and(|kind| {
            view.state.verification.as_ref().and_then(|v| v.kind()) != Some(kind.as_str())
        }) {
            return Err(response_contract());
        }
        crate::tasks::identifier(&view.receipt_id)?;
        if view.revision != view.state.revision {
            return Err(TextError::contract());
        }
        Ok(view)
    })
    .await
    .map_err(|_| TextError::contract())?
}

#[tauri::command]
pub async fn grant_application_permission(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    receipt_id: String,
    revision: u64,
    app_id: String,
    risk_acknowledged: bool,
) -> Result<PermissionView, TextError> {
    check(&window, true, false).await?;
    valid_app(&app_id)?;
    crate::tasks::identifier(&receipt_id)?;
    if revision > 9_007_199_254_740_990 {
        return Err(TextError::contract());
    }
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let result = state_call(
            &supervisor,
            "grant",
            Some(serde_json::json!({"app_id":app_id,"receipt_id":receipt_id,"revision":revision,"risk_acknowledged":risk_acknowledged})),
        )?;
        if result.app_id != app_id {
            return Err(response_contract());
        }
        Ok(result)
    })
    .await
    .map_err(|_| TextError::contract())?
}

#[tauri::command]
pub async fn revoke_application_permission(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    revision: u64,
    app_id: String,
) -> Result<PermissionView, TextError> {
    check(&window, true, true).await?;
    valid_app(&app_id)?;
    if revision > 9_007_199_254_740_990 {
        return Err(TextError::contract());
    }
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let result = state_call(
            &supervisor,
            "revoke",
            Some(serde_json::json!({"app_id":app_id,"revision":revision})),
        )?;
        if result.app_id != app_id {
            return Err(response_contract());
        }
        Ok(result)
    })
    .await
    .map_err(|_| TextError::contract())?
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn installation_identity_is_strict_and_bound_to_application_policy() {
        let raw = serde_json::json!({"path":"C:/synthetic/Local/Programs/Microsoft VS Code/Code.exe","sha256":"a".repeat(64),"identity":"b".repeat(64),"publisher":"Microsoft Corporation","installation_kind":"user","trust_policy":"user_vscode_c","policy_version":"c".repeat(64),"signer_sha256":"d".repeat(64),"user_sid":"S-1-5-21-1-2-3-1001","risk_acknowledged":false});
        let identity: Identity = serde_json::from_value(raw.clone()).unwrap();
        assert!(identity.validate("windows.vscode").is_ok());
        assert!(identity.validate("windows.edge").is_err());
        assert!(identity.validate("windows.notepad").is_err());
        assert_eq!(serde_json::to_value(identity).unwrap(), raw);
        for key in [
            "policy_version",
            "installation_kind",
            "user_sid",
            "risk_acknowledged",
        ] {
            let mut missing = raw.clone();
            missing.as_object_mut().unwrap().remove(key);
            assert!(serde_json::from_value::<Identity>(missing).is_err());
        }
        for (key, value) in [
            ("trust_policy", serde_json::json!("machine_edge_b")),
            ("installation_kind", serde_json::json!("zip")),
            ("user_sid", serde_json::Value::Null),
            ("signer_sha256", serde_json::json!("invented")),
        ] {
            let mut invalid = raw.clone();
            invalid[key] = value;
            assert!(serde_json::from_value::<Identity>(invalid)
                .unwrap()
                .validate("windows.vscode")
                .is_err());
        }
        let mut machine = raw;
        machine["installation_kind"] = serde_json::json!("machine");
        machine["trust_policy"] = serde_json::json!("machine_edge_b");
        machine["user_sid"] = serde_json::Value::Null;
        let identity: Identity = serde_json::from_value(machine.clone()).unwrap();
        assert!(identity.validate("windows.edge").is_ok());
        machine["risk_acknowledged"] = serde_json::json!(true);
        assert!(serde_json::from_value::<Identity>(machine)
            .unwrap()
            .validate("windows.edge")
            .is_err());
    }
    #[test]
    fn pending_unknown_and_capture_are_distinct_and_fail_closed() {
        for (capture, checked, pending, expected) in [
            (false, true, Some(false), None),
            (
                false,
                true,
                Some(true),
                Some("APP_MANAGEMENT_APPROVAL_PENDING"),
            ),
            (false, true, None, Some("APP_MANAGEMENT_APPROVAL_UNKNOWN")),
            (
                false,
                false,
                Some(false),
                Some("APP_MANAGEMENT_APPROVAL_UNKNOWN"),
            ),
            (true, false, None, Some("APP_MANAGEMENT_CAPTURE")),
        ] {
            let result = approval_result(&crate::launcher::FocusCheck {
                capture_active: capture,
                approval_checked: checked,
                approval_pending: pending,
            });
            assert_eq!(
                result.err().map(|e| e.error_code),
                expected.map(str::to_owned)
            );
        }
    }
    #[test]
    fn explicit_nulls_roundtrip_and_missing_fields_remain_rejected() {
        let raw = serde_json::json!({"app_id":"windows.notepad","name":"Not Defteri","source":"managed","source_path":"C:/synthetic/application-permissions.sqlite3","read_only":false,"revision":0,"enabled":false,"stored_sha256":null,"identity_status":"not_checked","verification":null,"error_code":null,"task_approval_required":true});
        let view = decode_permission(raw.clone()).unwrap();
        assert_eq!(serde_json::to_value(view).unwrap(), raw);
        for key in ["stored_sha256", "verification", "error_code"] {
            let mut missing = raw.clone();
            missing.as_object_mut().unwrap().remove(key);
            assert!(
                decode_permission(missing).is_err(),
                "{key} must be explicit null"
            );
        }
        let mut invalid = raw.clone();
        invalid["identity_status"] = serde_json::json!("unknown");
        assert!(decode_permission(invalid).is_err());
        let mut invalid = raw;
        invalid["identity_status"] = serde_json::json!("verified");
        assert!(decode_permission(invalid).is_err());
    }

    #[test]
    fn explorer_identity_is_closed_and_cannot_relabel_notepad() {
        let raw = serde_json::json!({"app_id":"windows.explorer","name":"Dosya Gezgini","source":"managed","source_path":"C:/synthetic/application-permissions.sqlite3","read_only":false,"revision":0,"enabled":false,"stored_sha256":null,"identity_status":"not_checked","verification":null,"error_code":null,"task_approval_required":true});
        assert!(decode_permission(raw.clone()).is_ok());
        let mut wrong = raw.clone();
        wrong["name"] = serde_json::json!("Not Defteri");
        assert!(decode_permission(wrong).is_err());
        let mut wrong = raw;
        wrong["app_id"] = serde_json::json!("C:/Windows/explorer.exe");
        assert!(decode_permission(wrong).is_err());
    }

    #[test]
    fn approved_win32_targets_are_exact_and_chrome_stays_denied() {
        for (app, name) in [
            ("windows.edge", "Microsoft Edge"),
            ("windows.vscode", "Visual Studio Code"),
        ] {
            let raw = serde_json::json!({"app_id":app,"name":name,"source":"managed","source_path":"C:/synthetic/application-permissions.sqlite3","read_only":false,"revision":0,"enabled":false,"stored_sha256":null,"identity_status":"not_checked","verification":null,"error_code":null,"task_approval_required":true});
            assert!(decode_permission(raw).is_ok());
            let action:crate::tasks::ActionRequest=serde_json::from_value(serde_json::json!({"task_id":"00000000-0000-0000-0000-000000000001","action_id":"00000000-0000-0000-0000-000000000002","tool_id":"windows.open_app","scope":"windows.apps","arguments":{"app_id":app}})).unwrap();
            assert!(action.validate().is_ok());
        }
        assert!(valid_app("windows.chrome").is_err());
        assert!(valid_app("C:/Program Files/app.exe").is_err());
    }
    #[test]
    fn only_local_app_or_exact_debug_origin_is_accepted() {
        assert!(local_origin("tauri", Some("localhost"), None, false));
        assert!(local_origin("http", Some("tauri.localhost"), None, false));
        assert!(local_origin("http", Some("127.0.0.1"), Some(1420), true));
        assert!(!local_origin("http", Some("127.0.0.1"), Some(1420), false));
        assert!(!local_origin("https", Some("evil.example"), None, true));
        assert!(!local_origin("http", Some("127.0.0.1"), Some(1421), true));
    }
    #[test]
    fn only_focused_main_can_manage() {
        assert!(allowed("main", true, false, false));
        for (label, focus, closing, capture) in [
            ("launcher", true, false, false),
            ("other", true, false, false),
            ("main", false, false, false),
            ("main", true, true, false),
            ("main", true, false, true),
        ] {
            assert!(!allowed(label, focus, closing, capture));
        }
    }
    #[test]
    fn launcher_manifest_never_contains_management_capabilities() {
        let raw = include_str!("../capabilities/launcher.json");
        let manifest: serde_json::Value = serde_json::from_str(raw).unwrap();
        for name in [
            "allow-application-permissions",
            "allow-verify-application-identity",
            "allow-grant-application-permission",
            "allow-revoke-application-permission",
        ] {
            assert!(!manifest["permissions"]
                .as_array()
                .unwrap()
                .iter()
                .any(|v| v == name));
        }
    }
    #[test]
    fn forged_schema_and_non_microsoft_identity_fail() {
        assert!(serde_json::from_value::<PermissionView>(
            serde_json::json!({"app_id":"windows.notepad","path":"cmd.exe"})
        )
        .is_err());
        assert!(!hash("abc"));
        assert!(!hash(&"G".repeat(64)));
        assert!(hash(&"a".repeat(64)));
    }
}
