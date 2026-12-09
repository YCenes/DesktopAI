use crate::tasks::{identifier, ActionRequest, TaskList, TaskView};
use crate::text::{validate_input, TextError, TextReply};
use reqwest::blocking::Client;
use serde::{Deserialize, Serialize};
use std::{
    io::{BufRead, BufReader, Read, Write},
    path::PathBuf,
    process::{Child, ChildStdin, Command, Stdio},
    sync::{mpsc, Mutex},
    thread,
    time::{Duration, Instant},
};

const MAX_TASK_RESPONSE_BYTES: u64 = 1_048_576;

#[derive(Clone, Debug, Serialize)]
pub struct BackendStatus {
    pub state: &'static str,
    pub error_code: Option<&'static str>,
}

impl BackendStatus {
    fn new(state: &'static str, error_code: Option<&'static str>) -> Self {
        Self { state, error_code }
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Handshake {
    protocol: u8,
    port: u16,
}

fn read_handshake(reader: impl Read) -> Result<u16, &'static str> {
    let mut line = String::new();
    BufReader::new(reader.take(4097))
        .read_line(&mut line)
        .map_err(|_| "BOOTSTRAP_INVALID")?;
    if line.len() > 4096 || !line.ends_with('\n') {
        return Err("BOOTSTRAP_INVALID");
    }
    let message: Handshake = serde_json::from_str(&line).map_err(|_| "BOOTSTRAP_INVALID")?;
    if message.protocol != 1 || message.port == 0 {
        return Err("BOOTSTRAP_INVALID");
    }
    Ok(message.port)
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Health {
    api_version: String,
    app_version: String,
    status: String,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Readiness {
    api_version: String,
    status: String,
}

struct OwnedBackend {
    child: Child,
    input: Option<ChildStdin>,
    client: Client,
    port: u16,
    token: String,            // Debug/Serialize uygulanmaz; frontend'e taşınmaz.
    permission_token: String, // Separate host-only authority, bootstrap pipe only.
}

impl OwnedBackend {
    fn task_request<T: serde::de::DeserializeOwned>(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<serde_json::Value>,
    ) -> Result<T, TextError> {
        self.api_request(method, &format!("/tasks{path}"), body)
    }

    fn api_request<T: serde::de::DeserializeOwned>(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<serde_json::Value>,
    ) -> Result<T, TextError> {
        let mut request = self
            .client
            .request(
                method,
                format!("http://127.0.0.1:{}/api/v1{}", self.port, path),
            )
            .timeout(Duration::from_secs(15))
            .bearer_auth(&self.token);
        if let Some(body) = body {
            request = request.json(&body);
        }
        let response = request.send().map_err(|_| {
            TextError::local(
                "TASK_REQUEST_FAILED",
                "Görev isteği tamamlanamadı. Geçmişi yenileyin; yeni kimlikle tekrar göndermeyin.",
            )
        })?;
        let success = response.status().is_success();
        let mut bytes = Vec::new();
        response
            .take(MAX_TASK_RESPONSE_BYTES + 1)
            .read_to_end(&mut bytes)
            .map_err(|_| TextError::contract())?;
        if bytes.len() as u64 > MAX_TASK_RESPONSE_BYTES {
            return Err(TextError::contract());
        }
        if !success {
            let error: TextError =
                serde_json::from_slice(&bytes).map_err(|_| TextError::contract())?;
            if error.error_code.len() > 64 || error.message.chars().count() > 512 {
                return Err(TextError::contract());
            }
            return Err(error);
        }
        serde_json::from_slice(&bytes).map_err(|_| TextError::contract())
    }
    fn process_text(&self, text: &str) -> Result<TextReply, TextError> {
        let response = self
            .client
            .post(format!("http://127.0.0.1:{}/api/v1/text", self.port))
            .bearer_auth(&self.token)
            .json(&serde_json::json!({"text": text}))
            .send()
            .map_err(|_| {
                TextError::local(
                    "BACKEND_REQUEST_FAILED",
                    "Metin backend'e iletilemedi. Lütfen yeniden deneyin.",
                )
            })?;
        let success = response.status().is_success();
        let mut body = Vec::new();
        response
            .take(16_385)
            .read_to_end(&mut body)
            .map_err(|_| TextError::contract())?;
        if body.len() > 16_384 {
            return Err(TextError::contract());
        }
        if !success {
            let error: TextError =
                serde_json::from_slice(&body).map_err(|_| TextError::contract())?;
            if error.error_code.len() > 64 || error.message.chars().count() > 512 {
                return Err(TextError::contract());
            }
            return Err(error);
        }
        serde_json::from_slice::<TextReply>(&body)
            .map_err(|_| TextError::contract())?
            .validate(text)
    }

    fn ready(&self) -> bool {
        let base = format!("http://127.0.0.1:{}", self.port);
        let health = self
            .client
            .get(format!("{base}/api/v1/health"))
            .bearer_auth(&self.token)
            .send()
            .and_then(|r| r.error_for_status())
            .and_then(|r| r.json::<Health>());
        let Ok(health) = health else {
            return false;
        };
        if health.api_version != "1" || health.app_version != "0.1.0" || health.status != "ok" {
            return false;
        }
        self.client
            .get(format!("{base}/api/v1/ready"))
            .bearer_auth(&self.token)
            .send()
            .and_then(|r| r.error_for_status())
            .and_then(|r| r.json::<Readiness>())
            .map(|r| r.api_version == "1" && r.status == "ready")
            .unwrap_or(false)
    }

    fn stop(&mut self) {
        if let Some(mut input) = self.input.take() {
            let _ = input.write_all(b"shutdown\n");
            let _ = input.flush();
            // Pipe kapanışı da child'ın EOF izlemesini tetikler.
        }
        let deadline = Instant::now() + Duration::from_secs(3);
        while Instant::now() < deadline {
            if matches!(self.child.try_wait(), Ok(Some(_))) {
                return;
            }
            thread::sleep(Duration::from_millis(30));
        }
        let _ = self.child.kill();
        let _ = self.child.wait();
    }
}

impl Drop for OwnedBackend {
    fn drop(&mut self) {
        self.stop();
    }
}

pub struct Supervisor {
    backend: Mutex<Option<OwnedBackend>>,
    status: Mutex<BackendStatus>,
}

impl Supervisor {
    pub fn plan_call(
        &self,
        path: &str,
        body: Option<serde_json::Value>,
        post: bool,
    ) -> Result<serde_json::Value, TextError> {
        let (client, port, token, private) = {
            let slot = self.backend.lock().map_err(|_| TextError::contract())?;
            let b = slot.as_ref().ok_or_else(TextError::contract)?;
            (
                b.client.clone(),
                b.port,
                b.token.clone(),
                b.permission_token.clone(),
            )
        };
        let mut request = client
            .request(
                if post {
                    reqwest::Method::POST
                } else {
                    reqwest::Method::GET
                },
                format!("http://127.0.0.1:{port}/api/v1/plans{path}"),
            )
            .bearer_auth(token)
            .header("x-can-permission-token", private)
            .timeout(Duration::from_secs(if path.starts_with("/mcp/github/") {
                15
            } else if path.starts_with("/mcp/") {
                8
            } else {
                5
            }));
        if let Some(b) = body {
            request = request.json(&b)
        }
        let response = request.send().map_err(|_| TextError::contract())?;
        let success = response.status().is_success();
        let mut bytes = Vec::new();
        response
            .take(if path.starts_with("/mcp/github/") {262145} else {65537})
            .read_to_end(&mut bytes)
            .map_err(|_| TextError::contract())?;
        if bytes.len() > if path.starts_with("/mcp/github/") {262144} else {65536} {
            return Err(TextError::contract());
        }
        if !success {
            return Err(
                serde_json::from_slice::<TextError>(&bytes).map_err(|_| TextError::contract())?
            );
        }
        serde_json::from_slice(&bytes).map_err(|_| TextError::contract())
    }
    pub fn permission_call(
        &self,
        operation: &str,
        body: Option<serde_json::Value>,
    ) -> Result<serde_json::Value, TextError> {
        let suffix = match operation {
            "list" => "",
            "system_list" | "system_configure" => "",
            "verify" => "/verify",
            "grant" => "/grant",
            "revoke" => "/revoke",
            _ => return Err(TextError::contract()),
        };
        // Never hold the shared supervisor mutex through potentially slow trust verification.
        let (client, port, token, permission_token) = {
            let slot = self.backend.lock().map_err(|_| TextError::local(
                "APP_MANAGEMENT_HOST_STATE", "Masaüstü bağlantısının durumu güvenle okunamadı. CAN'ı normal biçimde kapatıp yeniden başlatın. İzin deposunu değiştirmeyin.",
            ))?;
            let backend = slot.as_ref().ok_or_else(|| {
                TextError::local("BACKEND_UNAVAILABLE", "Backend bağlantısı yok.")
            })?;
            (
                backend.client.clone(),
                backend.port,
                backend.token.clone(),
                backend.permission_token.clone(),
            )
        };
        let method = if operation == "list" || operation == "system_list" {
            reqwest::Method::GET
        } else {
            reqwest::Method::POST
        };
        let mut request = client
            .request(
                method,
                format!(
                    "http://127.0.0.1:{}/api/v1/{}{}",
                    port,
                    if operation.starts_with("system_") {
                        "system-permissions"
                    } else {
                        "application-permissions"
                    },
                    suffix
                ),
            )
            .bearer_auth(&token)
            .header("x-can-permission-token", &permission_token)
            .timeout(Duration::from_secs(12));
        if let Some(payload) = body {
            request = request.json(&payload);
        }
        let response = request.send().map_err(|_| {
            TextError::local(
                "APP_MANAGEMENT_TRANSPORT",
                "İzin isteği doğrulanamadı. Otomatik tekrar yapmayın; durumu yenileyin.",
            )
        })?;
        let success = response.status().is_success();
        let mut bytes = Vec::new();
        response
            .take(8193)
            .read_to_end(&mut bytes)
            .map_err(|_| TextError::contract())?;
        if bytes.len() > 8192 {
            return Err(TextError::contract());
        }
        if !success {
            let error: TextError =
                serde_json::from_slice(&bytes).map_err(|_| TextError::contract())?;
            if error.error_code.len() > 64 || error.message.chars().count() > 512 {
                return Err(TextError::contract());
            }
            return Err(error);
        }
        serde_json::from_slice(&bytes).map_err(|_| TextError::contract())
    }
    pub fn voice_memory(&self, mode: Option<&str>) -> Result<crate::voice::MemoryView, TextError> {
        if mode.is_some_and(|v| !matches!(v, "normal" | "experimental_low_memory")) {
            return Err(TextError::contract());
        }
        let result: crate::voice::MemoryView = self.chat_call(
            if mode.is_some() {
                reqwest::Method::POST
            } else {
                reqwest::Method::GET
            },
            "/voice/memory",
            mode.map(|v| serde_json::json!({"mode":v})),
        )?;
        result.validate()
    }
    pub fn wake_heartbeat(&self, indicator: bool) -> Result<crate::wake::WakeView, TextError> {
        let view: crate::wake::WakeView = self.chat_call(
            reqwest::Method::POST,
            "/wake",
            Some(serde_json::json!({"operation":"heartbeat","indicator":indicator})),
        )?;
        view.validate()
    }
    pub fn wake_call(&self, operation: Option<&str>) -> Result<crate::wake::WakeView, TextError> {
        let body = operation.map(|op| serde_json::json!({"operation":op,"indicator":op=="enable"}));
        let view: crate::wake::WakeView = self.chat_call(
            if operation.is_some() {
                reqwest::Method::POST
            } else {
                reqwest::Method::GET
            },
            "/wake",
            body,
        )?;
        view.validate()
    }
    pub fn wake_capture(&self, event: &str) -> Result<crate::voice::VoiceView, TextError> {
        identifier(event)?;
        let view: crate::voice::VoiceView = self.chat_call(
            reqwest::Method::POST,
            "/wake",
            Some(serde_json::json!({"operation":"capture","event_id":event,"session_id":event})),
        )?;
        view.validate()
    }
    pub fn voice_status(&self) -> Result<crate::voice::VoiceView, TextError> {
        let reply: crate::voice::VoiceView =
            self.chat_call(reqwest::Method::GET, "/voice", None)?;
        reply.validate()
    }
    pub fn voice_command(
        &self,
        operation: &str,
        session_id: &str,
    ) -> Result<crate::voice::VoiceView, TextError> {
        identifier(session_id)?;
        if !matches!(
            operation,
            "start" | "stop" | "cancel" | "interrupt" | "test"
        ) {
            return Err(TextError::contract());
        }
        let reply: crate::voice::VoiceView = self.chat_call(
            reqwest::Method::POST,
            "/voice",
            Some(serde_json::json!({"operation":operation,"session_id":session_id})),
        )?;
        reply.validate()
    }
    pub fn voice_volume(&self, volume: f64) -> Result<crate::voice::VoiceView, TextError> {
        if !volume.is_finite() || !(0.0..=1.0).contains(&volume) {
            return Err(TextError::contract());
        }
        let reply: crate::voice::VoiceView = self.chat_call(
            reqwest::Method::POST,
            "/voice/volume",
            Some(serde_json::json!({"volume":volume})),
        )?;
        reply.validate()
    }
    pub fn voice_confirm(
        &self,
        session_id: &str,
        text: &str,
    ) -> Result<crate::voice::VoiceView, TextError> {
        identifier(session_id)?;
        validate_input(text)?;
        let reply: crate::voice::VoiceView = self.chat_call(
            reqwest::Method::POST,
            "/voice",
            Some(serde_json::json!({"operation":"confirm","session_id":session_id,"text":text})),
        )?;
        reply.validate()
    }
    pub fn voice_input(
        &self,
        select: bool,
        device_id: Option<u16>,
    ) -> Result<crate::voice::OutputView, TextError> {
        if device_id.is_some_and(|id| id > 1024) || (!select && device_id.is_some()) {
            return Err(TextError::contract());
        }
        let reply: crate::voice::OutputView = self.chat_call(
            if select {
                reqwest::Method::POST
            } else {
                reqwest::Method::GET
            },
            "/voice/input",
            if select {
                Some(serde_json::json!({"device_id":device_id}))
            } else {
                None
            },
        )?;
        reply.validate()
    }
    pub fn voice_output(
        &self,
        select: bool,
        device_id: Option<u16>,
    ) -> Result<crate::voice::OutputView, TextError> {
        if device_id.is_some_and(|id| id > 1024) || (!select && device_id.is_some()) {
            return Err(TextError::contract());
        }
        let reply: crate::voice::OutputView = self.chat_call(
            if select {
                reqwest::Method::POST
            } else {
                reqwest::Method::GET
            },
            "/voice/output",
            if select {
                Some(serde_json::json!({"device_id":device_id}))
            } else {
                None
            },
        )?;
        reply.validate()
    }
    pub fn cloud_settings(&self) -> Result<crate::chat::CloudState, TextError> {
        let reply: crate::chat::CloudState =
            self.chat_call(reqwest::Method::GET, "/cloud/settings", None)?;
        reply.validate()
    }
    pub fn configure_cloud(
        &self,
        config: crate::chat::CloudConfig,
    ) -> Result<crate::chat::CloudState, TextError> {
        config.validate()?;
        let reply: crate::chat::CloudState = self.chat_call(
            reqwest::Method::POST,
            "/cloud/settings",
            Some(serde_json::to_value(config).map_err(|_| TextError::contract())?),
        )?;
        reply.validate()
    }
    pub fn start_chat(&self, id: &str, text: &str) -> Result<crate::chat::ChatReply, TextError> {
        identifier(id)?;
        validate_input(text)?;
        let reply: crate::chat::ChatReply = self.chat_call(
            reqwest::Method::POST,
            "/chat",
            Some(serde_json::json!({"request_id":id,"text":text})),
        )?;
        reply.validate(id)
    }
    pub fn poll_chat(&self, id: &str, cancel: bool) -> Result<crate::chat::ChatReply, TextError> {
        identifier(id)?;
        let path = if cancel {
            format!("/chat/{id}/cancel")
        } else {
            format!("/chat/{id}")
        };
        let reply: crate::chat::ChatReply = self.chat_call(
            if cancel {
                reqwest::Method::POST
            } else {
                reqwest::Method::GET
            },
            &path,
            None,
        )?;
        reply.validate(id)
    }
    pub fn clear_chat(&self) -> Result<bool, TextError> {
        let reply: crate::chat::Cleared =
            self.chat_call(reqwest::Method::POST, "/cloud/clear", None)?;
        Ok(reply.cleared)
    }
    fn chat_call<T: serde::de::DeserializeOwned>(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<serde_json::Value>,
    ) -> Result<T, TextError> {
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        backend.api_request(method, path, body)
    }
    pub fn create_windows_task(&self, action: &ActionRequest) -> Result<TaskView, TextError> {
        action.validate()?;
        if action.simulated() {
            return Err(TextError::contract());
        }
        self.windows_call(
            reqwest::Method::POST,
            "/windows/tasks",
            Some(serde_json::to_value(action).map_err(|_| TextError::contract())?),
            Some(action.task_id()),
        )
    }
    pub fn submit_windows_command(
        &self,
        task_id: &str,
        action_id: &str,
        text: &str,
    ) -> Result<TaskView, TextError> {
        identifier(task_id)?;
        identifier(action_id)?;
        validate_input(text)?;
        self.windows_call(
            reqwest::Method::POST,
            "/windows/commands",
            Some(serde_json::json!({"task_id":task_id,"action_id":action_id,"text":text})),
            Some(task_id),
        )
    }
    pub fn list_windows_tasks(&self) -> Result<TaskList, TextError> {
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        let reply: TaskList = backend.api_request(reqwest::Method::GET, "/windows/tasks", None)?;
        if reply.tasks.len() > 20 {
            return Err(TextError::contract());
        }
        for task in &reply.tasks {
            task.validate()?;
            if task.simulated {
                return Err(TextError::contract());
            }
        }
        Ok(reply)
    }
    fn windows_call(
        &self,
        method: reqwest::Method,
        path: &str,
        body: Option<serde_json::Value>,
        id: Option<&str>,
    ) -> Result<TaskView, TextError> {
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        let reply: TaskView = backend.api_request(method, path, body)?;
        reply.validate()?;
        if reply.simulated || id.is_some_and(|id| reply.action.task_id() != id) {
            return Err(TextError::contract());
        }
        Ok(reply)
    }
    pub fn windows_operation(
        &self,
        task_id: &str,
        approval: Option<(&str, bool)>,
        cancel: bool,
    ) -> Result<TaskView, TextError> {
        identifier(task_id)?;
        let (suffix, body) = if let Some((id, approve)) = approval {
            identifier(id)?;
            (
                "/approval",
                Some(serde_json::json!({"approval_id":id,"approve":approve,"source":"screen"})),
            )
        } else if cancel {
            ("/cancel", None)
        } else {
            return Err(TextError::contract());
        };
        self.windows_call(
            reqwest::Method::POST,
            &format!("/windows/tasks/{task_id}{suffix}"),
            body,
            Some(task_id),
        )
    }
    pub fn create_task(&self, action: &ActionRequest) -> Result<TaskView, TextError> {
        action.validate()?;
        if !action.simulated() {
            return Err(TextError::contract());
        }
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        let reply: TaskView = backend.task_request(
            reqwest::Method::POST,
            "",
            Some(serde_json::to_value(action).map_err(|_| TextError::contract())?),
        )?;
        reply.validate()?;
        if reply.action != *action {
            return Err(TextError::contract());
        }
        Ok(reply)
    }
    pub fn list_tasks(&self) -> Result<TaskList, TextError> {
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        let reply: TaskList = backend.task_request(reqwest::Method::GET, "", None)?;
        if reply.tasks.len() > 20 {
            return Err(TextError::contract());
        }
        for task in &reply.tasks {
            task.validate()?;
        }
        Ok(reply)
    }
    pub fn task_operation(
        &self,
        task_id: &str,
        operation: &str,
        approval: Option<(&str, bool)>,
    ) -> Result<TaskView, TextError> {
        identifier(task_id)?;
        let (method, suffix, body) = match operation {
            "view" => (reqwest::Method::GET, "", None),
            "cancel" => (reqwest::Method::POST, "/cancel", None),
            "reconcile" => (reqwest::Method::POST, "/reconcile", None),
            "approval" => {
                let (id, approve) = approval.ok_or_else(TextError::contract)?;
                identifier(id)?;
                (
                    reqwest::Method::POST,
                    "/approval",
                    Some(serde_json::json!({"approval_id":id,"approve":approve,"source":"screen"})),
                )
            }
            _ => return Err(TextError::contract()),
        };
        let slot = self.backend.lock().map_err(|_| TextError::contract())?;
        let backend = slot
            .as_ref()
            .ok_or_else(|| TextError::local("BACKEND_UNAVAILABLE", "Backend'e bağlanılamadı."))?;
        let reply: TaskView = backend.task_request(method, &format!("/{task_id}{suffix}"), body)?;
        reply.validate()?;
        if reply.action.task_id() != task_id {
            return Err(TextError::contract());
        }
        Ok(reply)
    }
    pub fn new() -> Self {
        Self {
            backend: Mutex::new(None),
            status: Mutex::new(BackendStatus::new("connecting", None)),
        }
    }

    fn publish(&self, state: &'static str, error_code: Option<&'static str>) -> BackendStatus {
        let next = BackendStatus::new(state, error_code);
        *self.status.lock().unwrap_or_else(|e| e.into_inner()) = next.clone();
        next
    }

    fn snapshot(&self) -> BackendStatus {
        self.status
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .clone()
    }

    pub fn start(&self, reconnect: bool) -> BackendStatus {
        // Başlatma/restart/stop aynı child sahipliği kilidinden geçer.
        let mut slot = if reconnect {
            match self.backend.try_lock() {
                Ok(slot) => slot,
                Err(_) => return BackendStatus::new("failed", Some("HOST_BUSY")),
            }
        } else {
            // İlk başlangıç, kısa süreli bir status sorgusu yüzünden atlanamaz.
            self.backend.lock().unwrap_or_else(|e| e.into_inner())
        };
        if !reconnect {
            if let Some(backend) = slot.as_ref() {
                return if backend.ready() {
                    self.publish("ready", None)
                } else {
                    self.publish("failed", Some("BACKEND_UNREACHABLE"))
                };
            }
        }
        self.publish(
            if reconnect {
                "reconnecting"
            } else {
                "connecting"
            },
            None,
        );
        drop(slot.take());
        match launch_backend(Duration::from_secs(45)) {
            Ok(child) => {
                *slot = Some(child);
                self.publish("ready", None)
            }
            Err(code) => self.publish("failed", Some(code)),
        }
    }

    pub fn inspect(&self) -> BackendStatus {
        let Ok(mut slot) = self.backend.try_lock() else {
            return self.snapshot();
        };
        let Some(backend) = slot.as_mut() else {
            return self.snapshot();
        };
        let error = match backend.child.try_wait() {
            Ok(Some(_)) | Err(_) => Some("BACKEND_EXITED"),
            Ok(None) if !backend.ready() => Some("BACKEND_UNREACHABLE"),
            Ok(None) => None,
        };
        if let Some(code) = error {
            drop(slot.take());
            return self.publish("failed", Some(code));
        }
        self.snapshot()
    }

    pub fn stop(&self) {
        let mut slot = self.backend.lock().unwrap_or_else(|e| e.into_inner());
        drop(slot.take());
    }

    pub fn process_text(&self, text: &str) -> Result<TextReply, TextError> {
        validate_input(text)?;
        let slot = self.backend.lock().map_err(|_| {
            TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?;
        let backend = slot.as_ref().ok_or_else(|| {
            TextError::local(
                "BACKEND_UNAVAILABLE",
                "Backend'e bağlanılamadı. Önce yeniden bağlanın.",
            )
        })?;
        backend.process_text(text)
    }
}

fn launch_backend(timeout: Duration) -> Result<OwnedBackend, &'static str> {
    if !cfg!(debug_assertions) {
        return Err("DEV_BACKEND_ONLY");
    }
    let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
    let python = base_python(&root)?;
    if !python.is_file() {
        return Err("PYTHON_UNAVAILABLE");
    }
    let mut entropy = [0_u8; 32];
    getrandom::fill(&mut entropy).map_err(|_| "ENTROPY_UNAVAILABLE")?;
    let token: String = entropy.iter().map(|b| format!("{b:02x}")).collect();
    let client = Client::builder()
        .no_proxy()
        .redirect(reqwest::redirect::Policy::none())
        .connect_timeout(Duration::from_millis(200))
        .timeout(Duration::from_millis(500))
        .build()
        .map_err(|_| "CLIENT_INIT_FAILED")?;
    let mut command = Command::new(python);
    // Bu noktaya yalnız debug host ulaşır; diagnostic opt-in ayrıca gerekir.
    command.env("NOVA_KWS_DIAGNOSTIC_DEV_HOST", "1");
    #[cfg(test)]
    command
        .env("NOVA_LOAD_LOCAL_ENV", "0")
        .env("NOVA_KWS_NATIVE_DIAGNOSTIC", "0");
    command
        .args(["-I", "-S", "-u"])
        .arg(root.join("scripts/dev_backend.py"))
        .current_dir(&root)
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::null());
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x08000000); // CREATE_NO_WINDOW
    }
    launch_command(command, client, token, timeout)
}

fn base_python(root: &std::path::Path) -> Result<PathBuf, &'static str> {
    let config =
        std::fs::read_to_string(root.join(".venv/pyvenv.cfg")).map_err(|_| "PYTHON_UNAVAILABLE")?;
    config
        .lines()
        .find_map(|line| line.strip_prefix("executable = "))
        .map(|value| PathBuf::from(value.trim()))
        .filter(|path| path.is_absolute() && path.is_file())
        .ok_or("PYTHON_UNAVAILABLE")
}

fn launch_command(
    mut command: Command,
    client: Client,
    token: String,
    timeout: Duration,
) -> Result<OwnedBackend, &'static str> {
    let mut permission_entropy = [0u8; 32];
    getrandom::fill(&mut permission_entropy).map_err(|_| "ENTROPY_UNAVAILABLE")?;
    let permission_token: String = permission_entropy
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect();
    let child = command.spawn().map_err(|_| "BACKEND_START_FAILED")?;
    let mut owned = OwnedBackend {
        child,
        input: None,
        client,
        port: 0,
        token,
        permission_token,
    };
    owned.input = owned.child.stdin.take();
    let stdout = owned.child.stdout.take().ok_or("BOOTSTRAP_INVALID")?;
    let deadline = Instant::now() + timeout;
    let bootstrap = serde_json::json!({ "protocol": 1, "token": owned.token, "permission_token":owned.permission_token });
    let input = owned.input.as_mut().ok_or("BOOTSTRAP_INVALID")?;
    writeln!(input, "{bootstrap}").map_err(|_| "BOOTSTRAP_FAILED")?;
    input.flush().map_err(|_| "BOOTSTRAP_FAILED")?;
    let (sender, receiver) = mpsc::sync_channel(1);
    thread::spawn(move || {
        let _ = sender.send(read_handshake(stdout));
    });
    owned.port = receiver
        .recv_timeout(timeout)
        .map_err(|_| "STARTUP_TIMEOUT")??;
    loop {
        if owned
            .child
            .try_wait()
            .map_err(|_| "BACKEND_EXITED")?
            .is_some()
        {
            return Err("BACKEND_EXITED");
        }
        if Instant::now() >= deadline {
            return Err("STARTUP_TIMEOUT");
        }
        if owned.ready() {
            if Instant::now() >= deadline {
                return Err("STARTUP_TIMEOUT");
            }
            return Ok(owned);
        }
        thread::sleep(Duration::from_millis(50));
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn github_file_uses_desktop_isolated_runtime() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let data = std::env::temp_dir().join(format!("can-github-file-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command.args(["-I", "-S", "-u"])
            .arg(root.join("apps/backend/tests/github_depth_host_child.py")).arg("--files")
            .current_dir(&root).env_clear().env("NOVA_LOAD_LOCAL_ENV", "0")
            .env("NOVA_LLM_MODE", "disabled").env("NOVA_TASK_DATA_DIR", &data)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        for key in ["SystemRoot", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA"] {
            if let Some(value) = std::env::var_os(key) { command.env(key, value); }
        }
        #[cfg(windows)] {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let owned = launch_command(command, Client::builder().no_proxy().build().unwrap(), "e".repeat(64), Duration::from_secs(15)).unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(owned);
        let call = |operation: &str, body| supervisor.plan_call(&format!("/mcp/github/{operation}"), Some(body), true).unwrap();
        let saved = call("credential", serde_json::json!({"revision":0,"secret":"github_pat_synthetic_fixture_never_valid_123","repositories":["example/demo"]}));
        call("server-admit", serde_json::json!({"config_sha256":saved["config_sha256"]}));
        call("connect", serde_json::json!({}));call("discover", serde_json::json!({}));
        let listed = call("list-tools", serde_json::json!({}));
        let tool = listed["tools"].as_array().unwrap().iter().find(|t| t["name"]=="get_file_contents").unwrap();
        call("tool-admit", serde_json::json!({"name":"get_file_contents","contract_sha256":tool["contract_sha256"]}));
        let state = call("tool-enable", serde_json::json!({"name":"get_file_contents","revision":0,"enabled":true}));
        call("permission", serde_json::json!({"revision":state["revision"],"enabled":true}));
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
        for (i, id) in ["10000000-0000-4000-8000-000000000001", "10000000-0000-4000-8000-000000000002"].iter().enumerate() {
            let preview = call("preview", serde_json::json!({"name":"get_file_contents","parameters":{"owner":"example","repo":"demo","path":".gitignore","ref":"refs/heads/main"}}));
            crate::github_mcp::decode(preview.clone(), true).unwrap();
            let task = call("submit", serde_json::json!({"ticket":preview["ticket"],"request_id":id}));
            serde_json::from_value::<crate::tasks::TaskView>(task.clone()).unwrap().validate().unwrap();
            if i==0 {
                assert_eq!(task["status"], "succeeded");
                assert_eq!(task["result"]["details"]["data"]["path"], ".gitignore");
            } else {
                assert_eq!(task["error_code"], "MCP_REMOTE_FILE_UNSUPPORTED");
                assert!(task["result"]["message"].as_str().unwrap().contains("[uri_mismatch]"));
            }
        }
        call("disconnect", serde_json::json!({}));
        let evidence: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(data.join("runtime-evidence.json")).unwrap()).unwrap();
        assert_eq!(evidence["requests"], serde_json::json!(["server/discover","tools/list","tools/call","tools/call"]));
        supervisor.stop();assert!(data.starts_with(std::env::temp_dir()));std::fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn github_discovery_uses_desktop_isolated_runtime_policy() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let data = std::env::temp_dir().join(format!("can-github-runtime-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command.args(["-I", "-S", "-u"])
            // Test-only carrier substitution delegates to scripts/dev_backend.py.
            .arg(root.join("apps/backend/tests/github_depth_host_child.py"))
            .current_dir(&root).env_clear()
            .env("NOVA_LOAD_LOCAL_ENV", "0").env("NOVA_LLM_MODE", "disabled")
            .env("NOVA_TASK_DATA_DIR", &data)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        for key in ["SystemRoot", "WINDIR", "TEMP", "TMP", "LOCALAPPDATA"] {
            if let Some(value) = std::env::var_os(key) { command.env(key, value); }
        }
        #[cfg(windows)] {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let owned = launch_command(command, Client::builder().no_proxy().build().unwrap(), "e".repeat(64), Duration::from_secs(15)).unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(owned);
        let call = |operation: &str, body| supervisor.plan_call(&format!("/mcp/github/{operation}"), body, operation != "state");
        let initial = crate::github_mcp::decode(call("state", None).unwrap(), false).unwrap();
        assert_eq!(initial["diagnostic_current"], false);
        let saved = call("credential", Some(serde_json::json!({"revision":0,"secret":"github_pat_synthetic_fixture_never_valid_123","repositories":["example/demo"]}))).unwrap();
        call("server-admit", Some(serde_json::json!({"config_sha256":saved["config_sha256"]}))).unwrap();
        for operation in ["connect", "discover", "list-tools", "disconnect", "connect", "discover"] {
            let state = crate::github_mcp::decode(call(operation, Some(serde_json::json!({}))).unwrap(), false).unwrap();
            assert_eq!(state["diagnostic_current"], false);
            assert_eq!(state["permission_enabled"], false);
            assert_eq!(state["tool_call_count"], 0);
            if operation == "list-tools" { assert_eq!(state["connection_stage"], "tools_ready"); }
        }
        assert_eq!(call("list-tools", Some(serde_json::json!({}))).unwrap_err().error_code, "MCP_REMOTE_DATA_LIMIT");
        let failed = crate::github_mcp::decode(call("state", None).unwrap(), false).unwrap();
        assert_eq!(failed["diagnostic_current"], true);
        assert_eq!(failed["diagnostic"]["resource_limit"]["configured"], 64);
        assert_eq!(failed["diagnostic"]["resource_limit"]["observed_min"], 65);
        assert_ne!(failed["diagnostic"]["diagnostic_id"], initial["diagnostic"]["diagnostic_id"]);
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
        call("disconnect", Some(serde_json::json!({}))).unwrap();
        let evidence: serde_json::Value = serde_json::from_str(&std::fs::read_to_string(data.join("runtime-evidence.json")).unwrap()).unwrap();
        assert_eq!(evidence["discovery_depth"], 64);
        assert_eq!(evidence["isolated"], 1);
        assert_eq!(evidence["no_site"], 1);
        assert_eq!(evidence["requests"], serde_json::json!(["server/discover","tools/list","server/discover","tools/list"]));
        supervisor.stop();
        // Only this test's verified, unique workspace is eligible for cleanup.
        assert!(data.starts_with(std::env::temp_dir()));
        std::fs::remove_dir_all(data).unwrap();
    }
    #[test]
    fn mcp_connection_uses_desktop_isolated_bootstrap() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let data = std::env::temp_dir().join(format!("can-mcp-connection-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command
            .args(["-I", "-S", "-u"])
            .arg(root.join("scripts/dev_backend.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env("NOVA_LLM_MODE", "disabled")
            .env("NOVA_TASK_DATA_DIR", &data)
            .env_remove("AI_GATEWAY_API_KEY")
            .env_remove("NOVA_WINDOWS_TOOLS_CONFIG")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        #[cfg(windows)]
        {
            use std::os::windows::process::CommandExt;
            command.creation_flags(0x08000000);
        }
        let owned = launch_command(
            command,
            Client::builder().no_proxy().build().unwrap(),
            "e".repeat(64),
            Duration::from_secs(8),
        )
        .unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(owned);
        let state = crate::mcp::decode(
            supervisor.plan_call("/mcp/state", None, false).unwrap(),
            false,
        )
        .unwrap();
        assert_eq!(state["connected"], false);
        supervisor
            .plan_call(
                "/mcp/server-admit",
                Some(serde_json::json!({"config_sha256":state["config_sha256"]})),
                true,
            )
            .unwrap();
        for operation in ["connect", "discover", "disconnect"] {
            let state = crate::mcp::decode(
                supervisor
                    .plan_call(
                        &format!("/mcp/{operation}"),
                        Some(serde_json::json!({})),
                        true,
                    )
                    .unwrap(),
                false,
            )
            .unwrap();
            assert_eq!(state["tool_call_count"], 0);
            assert_eq!(state["permission_enabled"], false);
            assert_eq!(state["connected"], operation != "disconnect");
            assert!(state["tools"]
                .as_array()
                .unwrap()
                .iter()
                .all(|t| t["admitted"] == false && t["enabled"] == false));
        }
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
    }
    #[test]
    fn permission_poisoned_host_is_not_misreported_as_response_schema_failure() {
        let supervisor = std::sync::Arc::new(Supervisor::new());
        let fault = supervisor.clone();
        let result = thread::spawn(move || {
            let _held = fault.backend.lock().unwrap();
            panic!("controlled host fault; no child process or user store");
        })
        .join();
        assert!(result.is_err());
        assert_eq!(
            supervisor
                .permission_call("list", None)
                .unwrap_err()
                .error_code,
            "APP_MANAGEMENT_HOST_STATE"
        );
    }

    #[test]
    fn permission_ipc_private_bootstrap_authority_never_grants_on_list() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let data = std::env::temp_dir().join(format!("can-permission-ipc-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command
            .args(["-I", "-S", "-u"])
            .arg(root.join("scripts/dev_backend.py"))
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env("NOVA_TASK_DATA_DIR", &data)
            .env("NOVA_LLM_MODE", "disabled")
            .env_remove("AI_GATEWAY_API_KEY")
            .env_remove("NOVA_WINDOWS_TOOLS_CONFIG")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        let owned = launch_command(
            command,
            Client::builder()
                .no_proxy()
                .timeout(Duration::from_secs(3))
                .build()
                .unwrap(),
            "e".repeat(64),
            Duration::from_secs(8),
        )
        .unwrap();
        assert_ne!(owned.token, owned.permission_token);
        let supervisor = std::sync::Arc::new(Supervisor::new());
        *supervisor.backend.lock().unwrap() = Some(owned);
        let list = supervisor.permission_call("list", None).unwrap();
        let system = supervisor.permission_call("system_list", None).unwrap();
        assert_eq!(system["system_information"], false);
        let local = supervisor.process_text("RAM kullanımımı göster").unwrap();
        assert!(
            matches!(local.routing,crate::routing::RoutingDecision::ToolRequest{ref tool_id,..} if tool_id=="windows.get_memory_info")
        );
        let configured=supervisor.permission_call("system_configure",Some(serde_json::json!({"revision":0,"system_information":true,"visible_applications":false,"audio_mutations":false}))).unwrap();
        assert_eq!(configured["revision"], 1);
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
        assert!(supervisor.permission_call("system_configure",Some(serde_json::json!({"revision":0,"system_information":false,"visible_applications":false,"audio_mutations":false}))).is_err());
        let view = &list["applications"][0];
        assert_eq!(view["enabled"], false);
        assert_eq!(list["applications"][1]["app_id"], "windows.explorer");
        let decoded: crate::application_permissions::PermissionView =
            serde_json::from_value(view.clone()).unwrap();
        decoded.validate().unwrap();
        for key in ["stored_sha256", "verification", "error_code"] {
            assert!(view.get(key).unwrap().is_null());
        }
        // The actual async permission focus-probe boundary must not panic or
        // poison the supervisor; subsequent list/refresh must remain usable.
        let probe_supervisor = supervisor.clone();
        let probe = tauri::async_runtime::block_on(crate::application_permissions::approval_probe(
            move || {
                let windows = probe_supervisor.list_windows_tasks().unwrap();
                let simulated = probe_supervisor.list_tasks().unwrap();
                crate::launcher::FocusCheck {
                    capture_active: false,
                    approval_checked: true,
                    approval_pending: Some(
                        windows.tasks.iter().chain(simulated.tasks.iter()).any(|t| {
                            matches!(t.status, crate::tasks::TaskStatus::AwaitingApproval)
                        }),
                    ),
                }
            },
        ))
        .unwrap();
        assert!(probe.allowed());
        assert_eq!(supervisor.permission_call("list", None).unwrap(), list);
        let error=supervisor.permission_call("grant",Some(serde_json::json!({"app_id":"windows.notepad","receipt_id":"00000000-0000-0000-0000-000000000001","revision":0}))).unwrap_err();
        assert_eq!(error.error_code, "APP_RECEIPT_INVALID");
        assert!(!data.join("application-permissions.sqlite3").exists());
        supervisor.stop();
        if data.exists() {
            let resolved = data.canonicalize().unwrap();
            let temp = std::env::temp_dir().canonicalize().unwrap();
            assert_eq!(resolved.parent(), Some(temp.as_path()));
            assert!(resolved
                .file_name()
                .unwrap()
                .to_string_lossy()
                .starts_with("can-permission-ipc-"));
            std::fs::remove_dir_all(resolved).unwrap();
        }
    }

    #[test]
    fn persisted_apps_api_json_and_both_texts_pass_native_decoders() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        // Unlike dev_backend.py, this test helper uses normal venv site loading.
        let python = root.join(if cfg!(windows) {
            ".venv/Scripts/python.exe"
        } else {
            ".venv/bin/python"
        });
        let output = Command::new(python)
            .arg(root.join("apps/backend/tests/system_history_fixture.py"))
            .current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env_remove("AI_GATEWAY_API_KEY")
            .output()
            .unwrap();
        assert!(
            output.status.success(),
            "synthetic authenticated API fixture failed"
        );
        assert!(output.stdout.len() < 32768);
        let data: serde_json::Value = serde_json::from_slice(&output.stdout).unwrap();
        for (index, raw) in data["text"].as_array().unwrap().iter().enumerate() {
            let reply: crate::text::TextReply = serde_json::from_value(raw.clone()).unwrap();
            reply
                .validate(data["inputs"][index].as_str().unwrap())
                .unwrap();
        }
        let task: TaskView = serde_json::from_value(data["task"].clone()).unwrap();
        task.validate().unwrap();
        assert_eq!(task.action.system_tool(), Some("windows.list_visible_apps"));
        let history: TaskList = serde_json::from_value(data["history"].clone()).unwrap();
        assert_eq!(history.tasks.len(), 3);
        for task in history.tasks {
            task.validate().unwrap();
        }
        assert_eq!(data["text"][1]["routing"]["kind"], "clarification");
    }

    #[test]
    fn chat_ipc_uses_fake_backend_without_key_and_no_windows_tasks() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let data = std::env::temp_dir().join(format!("nova-chat-ipc-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command
            .args(["-I", "-S", "-u"])
            .arg(root.join("scripts/dev_backend.py"))
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env("NOVA_TASK_DATA_DIR", &data)
            .env("NOVA_LLM_MODE", "fake")
            .env_remove("AI_GATEWAY_API_KEY")
            .env_remove("NOVA_WINDOWS_TOOLS_CONFIG")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        let client = Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_millis(500))
            .build()
            .unwrap();
        let backend =
            launch_command(command, client, "b".repeat(64), Duration::from_secs(45)).unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(backend);
        let state = supervisor.cloud_settings().unwrap();
        assert!(!state.enabled);
        assert!(state.simulated);
        let arithmetic = supervisor
            .start_chat("00000000-0000-0000-0000-000000000011", "2 + 2 kaç?")
            .unwrap();
        assert_eq!(arithmetic.reply, "Dört.");
        assert_eq!(arithmetic.external_calls, 0);
        supervisor
            .configure_cloud(crate::chat::CloudConfig {
                routing_fallback: false,
                enabled: true,
                model_id: "mistral/ministral-8b".into(),
                monthly_usd: "1".into(),
                per_task_usd: "0.01".into(),
            })
            .unwrap();
        let id = "00000000-0000-0000-0000-000000000012";
        let mut reply = supervisor.start_chat(id, "Python nedir?").unwrap();
        let end = Instant::now() + Duration::from_secs(5);
        while reply.status == crate::chat::ChatStatus::Running && Instant::now() < end {
            thread::sleep(Duration::from_millis(20));
            reply = supervisor.poll_chat(id, false).unwrap();
        }
        assert_eq!(reply.status, crate::chat::ChatStatus::Succeeded);
        assert_eq!(reply.source, crate::chat::ChatSource::Fake);
        assert!(reply.action.is_none());
        assert_eq!(supervisor.cloud_settings().unwrap().usage.requests, 1);
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
        assert!(supervisor.clear_chat().unwrap());
        supervisor.stop();
        assert!(data.starts_with(std::env::temp_dir()));
        std::fs::remove_dir_all(data).unwrap();
    }

    #[test]
    fn bounded_unicode_file_history_fits_task_transport_limit() {
        let id = "00000000-0000-0000-0000-000000000001";
        let file = serde_json::json!({"root_id":"test","relative_path":format!("{}.txt","æ¼¢".repeat(170)),"identity":"a".repeat(64),"size":10});
        let task = serde_json::json!({"api_version":"1","simulated":false,"external_calls":0,
            "action":{"task_id":id,"action_id":id,"tool_id":"windows.search_files","arguments":{"root_id":"test","query":"æ¼¢"},"scope":"windows.files"},
            "status":"succeeded","error_code":null,"approval":null,
            "result":{"status":"succeeded","message":"Metadata araması tamamlandı.","simulated":false,"details":{"completion":"metadata_search","process_id":null,"files":vec![file;20],"truncated":true}},
            "events":[{"sequence":1,"kind":"execution_result","status":"succeeded","created_at":1.0}]});
        let value = serde_json::json!({"tasks":vec![task;20]});
        let bytes = serde_json::to_vec(&value).unwrap();
        assert!(bytes.len() > 262_144);
        assert!((bytes.len() as u64) < MAX_TASK_RESPONSE_BYTES);
        let list: TaskList = serde_json::from_slice(&bytes).unwrap();
        for task in list.tasks {
            task.validate().unwrap();
        }
    }

    #[test]
    fn filesystem_isolated_desktop_runtime_real_windows_primitives() {
        let root=PathBuf::from(env!("CARGO_MANIFEST_DIR")).ancestors().nth(3).unwrap().to_path_buf();
        let nonce=std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_nanos();
        let data=root.join(format!("can-fs-desktop-{nonce}"));
        let files=data.join("files");std::fs::create_dir_all(&files).unwrap();
        std::fs::write(files.join("sample.txt"),"yerel sentetik veri").unwrap();
        let mut command=Command::new(base_python(&root).unwrap());
        command.args(["-I","-S","-u"]).arg(root.join("scripts/dev_backend.py")).current_dir(&root)
            .env("NOVA_LOAD_LOCAL_ENV","0").env("NOVA_TASK_DATA_DIR",&data).env("NOVA_LLM_MODE","disabled")
            .env_remove("AI_GATEWAY_API_KEY").env_remove("NOVA_WINDOWS_TOOLS_CONFIG")
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null());
        let owned=launch_command(command,Client::builder().no_proxy().redirect(reqwest::redirect::Policy::none()).timeout(Duration::from_secs(8)).build().unwrap(),"f".repeat(64),Duration::from_secs(20)).unwrap();
        let supervisor=Supervisor::new();*supervisor.backend.lock().unwrap()=Some(owned);
        let call=|op:&str,body:Option<serde_json::Value>|{let v=supervisor.plan_call(&format!("/filesystem/{op}"),body,op!="state").unwrap();crate::filesystem::decode(v,op).unwrap()};
        let preview=call("root-preview",Some(serde_json::json!({"path":files.to_str().unwrap(),"known_folder":null})));
        let admitted=call("root-admit",Some(serde_json::json!({"ticket":preview["ticket"]})));
        assert_eq!(admitted["roots"][0]["permissions"],serde_json::json!([]));
        let r=&admitted["roots"][0]["root_id"];
        call("permissions",Some(serde_json::json!({"root_id":r,"revision":admitted["revision"],"permissions":["metadata","read_text","create"],"remove":false})));
        let dir=call("select",Some(serde_json::json!({"root_id":r,"relative_path":""})));
        let selected=call("select",Some(serde_json::json!({"root_id":r,"relative_path":"sample.txt"})));
        let p=call("goal",Some(serde_json::json!({"text":"Seçtiğim metin dosyasını oku.","selection":selected["reference"]})));
        assert!(supervisor.list_windows_tasks().unwrap().tasks.is_empty());
        let task=call("submit",Some(serde_json::json!({"ticket":p["ticket"],"request_id":"11111111-0000-4000-8000-000000000001"})));
        assert_eq!(task["status"],"succeeded");
        let content=call("content",Some(serde_json::json!({"ticket":task["result"]["details"]["content_ticket"]})));
        assert_eq!(content["text"],"yerel sentetik veri");
        let staged=call("content-stage",Some(serde_json::json!({"text":"yeni sentetik dosya"})));
        let p=call("goal",Some(serde_json::json!({"text":"Seçili klasörde yeni.txt adında metin dosyası oluştur.","directory":dir["reference"],"content":staged})));
        let pending=call("submit",Some(serde_json::json!({"ticket":p["ticket"],"request_id":"11111111-0000-4000-8000-000000000002"})));
        assert_eq!(pending["status"],"awaiting_approval");assert!(!files.join("yeni.txt").exists());
        let task:crate::tasks::TaskView=serde_json::from_value(pending).unwrap();
        let approval=task.approval.unwrap().approval_id;
        let done=supervisor.windows_operation("11111111-0000-4000-8000-000000000002",Some((&approval,true)),false).unwrap();
        assert_eq!(done.status,crate::tasks::TaskStatus::Succeeded);
        assert_eq!(std::fs::read_to_string(files.join("yeni.txt")).unwrap(),"yeni sentetik dosya");
        assert_eq!(supervisor.list_windows_tasks().unwrap().tasks.len(),2);
        supervisor.stop();assert_eq!(data.parent(),Some(root.as_path()));std::fs::remove_dir_all(data).unwrap();
    }

    #[test]
    fn task_ipc_uses_real_backend_approval_and_persistent_results() {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let nonce = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos();
        let data = std::env::temp_dir().join(format!("nova-task-ipc-{nonce}"));
        let mut command = Command::new(base_python(&root).unwrap());
        command
            .args(["-I", "-S", "-u"])
            .arg(root.join("scripts/dev_backend.py"))
            .env("NOVA_LOAD_LOCAL_ENV", "0")
            .env("NOVA_TASK_DATA_DIR", &data)
            .env_remove("NOVA_WINDOWS_TOOLS_CONFIG")
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        let client = Client::builder()
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .timeout(Duration::from_millis(500))
            .build()
            .unwrap();
        let backend =
            launch_command(command, client, "b".repeat(64), Duration::from_secs(45)).unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(backend);
        let action:ActionRequest=serde_json::from_value(serde_json::json!({
            "task_id":"00000000-0000-0000-0000-000000000001","action_id":"00000000-0000-0000-0000-000000000002",
            "tool_id":"fake.open_app","arguments":{"app_id":"demo.editor"},"scope":"simulation.apps"})).unwrap();
        let pending = supervisor.create_task(&action).unwrap();
        assert_eq!(pending.status, crate::tasks::TaskStatus::AwaitingApproval);
        let approval = pending.approval.unwrap().approval_id;
        let result = supervisor
            .task_operation(action.task_id(), "approval", Some((&approval, true)))
            .unwrap();
        assert_eq!(result.status, crate::tasks::TaskStatus::Succeeded);
        assert!(result.result.unwrap().simulated);
        assert_eq!(
            supervisor
                .task_operation(action.task_id(), "approval", Some((&approval, true)))
                .unwrap_err()
                .error_code,
            "APPROVAL_REPLAY"
        );
        assert_eq!(supervisor.list_tasks().unwrap().tasks.len(), 1);
        let real:ActionRequest=serde_json::from_value(serde_json::json!({
            "task_id":"00000000-0000-0000-0000-000000000004","action_id":"00000000-0000-0000-0000-000000000005",
            "tool_id":"windows.open_app","arguments":{"app_id":"windows.notepad"},"scope":"windows.apps"})).unwrap();
        assert!(supervisor.create_task(&real).is_err());
        let denied = supervisor.create_windows_task(&real).unwrap();
        assert_eq!(denied.status, crate::tasks::TaskStatus::Failed);
        assert_eq!(denied.error_code.as_deref(), Some("APP_DISABLED"));
        assert!(!denied.simulated);
        assert_eq!(supervisor.list_windows_tasks().unwrap().tasks.len(), 1);
        assert_eq!(
            supervisor
                .submit_windows_command(
                    "00000000-0000-0000-0000-000000000006",
                    "00000000-0000-0000-0000-000000000007",
                    "Chrome'u aç"
                )
                .unwrap_err()
                .error_code,
            "APP_NOT_ALLOWED"
        );
        assert!(supervisor
            .task_operation("../../bad", "view", None)
            .is_err());
        supervisor.stop();
        assert!(data.starts_with(std::env::temp_dir()));
        std::fs::remove_dir_all(data).unwrap();
    }

    #[test]
    fn handshake_rejects_bad_protocol_port_and_extra_fields() {
        assert_eq!(
            read_handshake(b"{\"protocol\":1,\"port\":43210}\n".as_slice()),
            Ok(43210)
        );
        for invalid in [
            "{\"protocol\":2,\"port\":1}\n",
            "{\"protocol\":1,\"port\":0}\n",
            "{\"protocol\":1,\"port\":1,\"token\":\"secret\"}\n",
            "not json\n",
        ] {
            assert!(read_handshake(invalid.as_bytes()).is_err());
        }
        assert!(read_handshake("x".repeat(5000).as_bytes()).is_err());
    }

    #[test]
    fn status_contract_has_no_secrets_or_addresses() {
        let value =
            serde_json::to_value(BackendStatus::new("failed", Some("STARTUP_TIMEOUT"))).unwrap();
        assert_eq!(
            value,
            serde_json::json!({"state":"failed","error_code":"STARTUP_TIMEOUT"})
        );
    }

    fn test_command(code: &str) -> Command {
        let root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let mut command = Command::new(base_python(&root).unwrap());
        command
            .args(["-I", "-S", "-u", "-c", code])
            .stdin(Stdio::piped())
            .stdout(Stdio::piped())
            .stderr(Stdio::null());
        command
    }

    #[test]
    fn startup_timeout_releases_owned_process_socket() {
        use std::net::{TcpListener, TcpStream};
        let listener = TcpListener::bind("127.0.0.1:0").unwrap();
        let address = listener.local_addr().unwrap();
        drop(listener);
        let code = format!(
            "import socket,sys,json; sys.stdin.readline(); s=socket.socket(); s.bind(('127.0.0.1',{})); s.listen(); print(json.dumps({{'protocol':1,'port':{}}}),flush=True); sys.stdin.readline()",
            address.port(), address.port()
        );
        let client = Client::builder()
            .no_proxy()
            .timeout(Duration::from_millis(100))
            .build()
            .unwrap();
        let result = launch_command(
            test_command(&code),
            client,
            "a".repeat(64),
            Duration::from_millis(500),
        );
        assert!(matches!(result, Err("STARTUP_TIMEOUT")));
        assert!(TcpStream::connect_timeout(&address, Duration::from_millis(100)).is_err());
    }

    #[test]
    fn unexpected_exit_is_reported_without_exposing_child_output() {
        let code = "import sys; sys.stdin.readline(); print('process detail',flush=True)";
        let client = Client::builder()
            .no_proxy()
            .timeout(Duration::from_millis(100))
            .build()
            .unwrap();
        let result = launch_command(
            test_command(code),
            client,
            "a".repeat(64),
            Duration::from_secs(2),
        );
        assert!(matches!(result, Err("BOOTSTRAP_INVALID")));
    }

    #[test]
    fn real_backend_exit_changes_supervisor_status() {
        let mut backend =
            launch_backend(Duration::from_secs(45)).expect("Test backend'i başlamalı");
        backend.child.kill().unwrap();
        backend.child.wait().unwrap();
        let supervisor = Supervisor::new();
        *supervisor.backend.lock().unwrap() = Some(backend);
        supervisor.publish("ready", None);
        let status = supervisor.inspect();
        assert_eq!(status.state, "failed");
        assert_eq!(status.error_code, Some("BACKEND_EXITED"));
        assert!(supervisor.backend.lock().unwrap().is_none());
    }

    #[test]
    fn real_backend_graceful_stop_releases_port() {
        use std::net::{SocketAddr, TcpStream};
        let mut backend =
            launch_backend(Duration::from_secs(45)).expect("Test backend'i başlamalı");
        let address: SocketAddr = format!("127.0.0.1:{}", backend.port).parse().unwrap();
        assert!(backend.ready());
        backend.stop();
        assert!(backend.child.try_wait().unwrap().is_some());
        assert!(TcpStream::connect_timeout(&address, Duration::from_millis(100)).is_err());
    }

    #[test]
    fn initial_start_waits_for_concurrent_status_lock() {
        let supervisor = std::sync::Arc::new(Supervisor::new());
        let status_lock = supervisor.backend.lock().unwrap();
        let worker = supervisor.clone();
        let (entered_tx, entered_rx) = mpsc::channel();
        let (result_tx, result_rx) = mpsc::channel();
        let handle = thread::spawn(move || {
            entered_tx.send(()).unwrap();
            result_tx.send(worker.start(false)).unwrap();
        });
        entered_rx.recv_timeout(Duration::from_secs(2)).unwrap();
        assert!(matches!(
            result_rx.recv_timeout(Duration::from_millis(200)),
            Err(mpsc::RecvTimeoutError::Timeout)
        ));
        drop(status_lock);
        let result = result_rx.recv_timeout(Duration::from_secs(50)).unwrap();
        assert_eq!(result.state, "ready");
        handle.join().unwrap();
        supervisor.stop();
    }

    #[test]
    fn repeated_initial_start_keeps_single_owned_backend() {
        let supervisor = Supervisor::new();
        assert_eq!(supervisor.start(false).state, "ready");
        let first = supervisor
            .backend
            .lock()
            .unwrap()
            .as_ref()
            .unwrap()
            .child
            .id();
        for _ in 0..3 {
            assert_eq!(supervisor.start(false).state, "ready");
        }
        assert_eq!(
            supervisor
                .backend
                .lock()
                .unwrap()
                .as_ref()
                .unwrap()
                .child
                .id(),
            first
        );
        supervisor.stop();
        assert!(supervisor.backend.lock().unwrap().is_none());
    }

    #[test]
    fn text_ipc_service_uses_real_authenticated_backend_without_actions() {
        let supervisor = Supervisor::new();
        assert_eq!(
            supervisor.process_text("2+2").unwrap_err().error_code,
            "BACKEND_UNAVAILABLE"
        );
        assert_eq!(supervisor.start(false).state, "ready");
        let voice = supervisor.voice_status().unwrap();
        assert_eq!(voice.state, "idle");
        assert!(!voice.microphone_active);
        assert_eq!(supervisor.voice_volume(0.4).unwrap().volume, 0.4);
        assert!(supervisor.voice_volume(1.1).is_err());
        assert!(supervisor
            .voice_command("approve", "00000000-0000-0000-0000-000000000001")
            .is_err());
        let result = supervisor.process_text("2 + 2 kaç?").unwrap();
        assert_eq!(result.reply, "Dört.");
        assert_eq!(result.intent, crate::text::Intent::Arithmetic);
        assert_eq!(
            supervisor.process_text("1/0").unwrap_err().error_code,
            "ARITHMETIC_DIVISION_BY_ZERO"
        );
        let action = supervisor.process_text("Chrome'u aç").unwrap();
        assert!(action.action.is_none());
        assert!(matches!(
            action.routing,
            crate::routing::RoutingDecision::Unsupported { .. }
        ));
        let proposal = supervisor
            .process_text("Not Defteri üzerinden boş bir pencere açabilir misin?")
            .unwrap();
        assert!(
            matches!(proposal.routing, crate::routing::RoutingDecision::ToolRequest { ref tool_id, ref arguments, .. }
            if tool_id == "windows.open_app" && arguments["app_id"] == "windows.notepad")
        );
        let clarify = supervisor.process_text("onu aç").unwrap();
        assert!(clarify.action.is_none());
        assert!(matches!(
            clarify.routing,
            crate::routing::RoutingDecision::Clarification { .. }
        ));
        let negative = supervisor.process_text("Notepad açma").unwrap();
        let explorer = supervisor
            .process_text("Windows Gezgini'ni açabilir misin?")
            .unwrap();
        assert!(
            matches!(explorer.routing,crate::routing::RoutingDecision::ToolRequest {ref arguments,..} if arguments["app_id"]=="windows.explorer")
        );
        assert!(negative.action.is_none());
        assert!(matches!(
            negative.routing,
            crate::routing::RoutingDecision::Conversation { .. }
        ));
        assert_eq!(
            supervisor.process_text("Python nedir?").unwrap().intent,
            crate::text::Intent::GeneralChat
        );
        assert_eq!(supervisor.inspect().state, "ready");
        supervisor.stop();
    }
}
