#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
mod mcp;
mod filesystem;
mod github_mcp;

mod application_permissions;
mod backend;
mod calibration;
mod capability;
mod chat;
mod focus_diagnostics;
mod interaction;
mod launcher;
mod planner;
mod plans;
mod routing;
mod skill_import;
mod system_tools;
mod tasks;
mod text;
mod voice;
mod wake;
use backend::{BackendStatus, Supervisor};
use std::sync::Arc;
use tauri::Manager;

#[tauri::command]
async fn backend_status(
    state: tauri::State<'_, Arc<Supervisor>>,
) -> Result<BackendStatus, &'static str> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.inspect())
        .await
        .map_err(|_| "HOST_UNAVAILABLE")
}

#[tauri::command]
async fn backend_restart(
    state: tauri::State<'_, Arc<Supervisor>>,
    interaction: tauri::State<'_, Arc<interaction::Interaction>>,
    app: tauri::AppHandle,
) -> Result<BackendStatus, &'static str> {
    let supervisor = state.inner().clone();
    let gate = interaction.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        let status = supervisor.start(true);
        // HOST_BUSY'de mevcut backend değişmedi; canlı voice owner kaybedilmemeli.
        if status.error_code != Some("HOST_BUSY") {
            gate.reset();
            app.state::<launcher::Host>()
                .model
                .lock()
                .unwrap_or_else(|e| e.into_inner())
                .backend_reset();
        }
        status
    })
    .await
    .map_err(|_| "HOST_UNAVAILABLE")
}

#[tauri::command]
async fn process_text(
    state: tauri::State<'_, Arc<Supervisor>>,
    text: String,
) -> Result<text::TextReply, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.process_text(&text))
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn create_simulated_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    action: tasks::ActionRequest,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.create_task(&action))
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn list_simulated_tasks(
    state: tauri::State<'_, Arc<Supervisor>>,
) -> Result<tasks::TaskList, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.list_tasks())
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn get_simulated_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.task_operation(&task_id, "view", None))
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn decide_simulated_approval(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
    approval_id: String,
    approve: bool,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.task_operation(&task_id, "approval", Some((&approval_id, approve)))
    })
    .await
    .map_err(|_| {
        text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
    })?
}

#[tauri::command]
async fn cancel_simulated_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.task_operation(&task_id, "cancel", None)
    })
    .await
    .map_err(|_| {
        text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
    })?
}

#[tauri::command]
async fn reconcile_simulated_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.task_operation(&task_id, "reconcile", None)
    })
    .await
    .map_err(|_| {
        text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
    })?
}

#[tauri::command]
async fn create_windows_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    action: tasks::ActionRequest,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.create_windows_task(&action))
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn submit_windows_command(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
    action_id: String,
    text: String,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.submit_windows_command(&task_id, &action_id, &text)
    })
    .await
    .map_err(|_| {
        text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
    })?
}

#[tauri::command]
async fn list_windows_tasks(
    state: tauri::State<'_, Arc<Supervisor>>,
) -> Result<tasks::TaskList, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.list_windows_tasks())
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn decide_windows_approval(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
    approval_id: String,
    approve: bool,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || {
        supervisor.windows_operation(&task_id, Some((&approval_id, approve)), false)
    })
    .await
    .map_err(|_| {
        text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
    })?
}

#[tauri::command]
async fn cancel_windows_task(
    state: tauri::State<'_, Arc<Supervisor>>,
    task_id: String,
) -> Result<tasks::TaskView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.windows_operation(&task_id, None, true))
        .await
        .map_err(|_| {
            text::TextError::local("HOST_UNAVAILABLE", "Masaüstü bağlantısı kullanılamıyor.")
        })?
}

#[tauri::command]
async fn cloud_settings(
    state: tauri::State<'_, Arc<Supervisor>>,
) -> Result<chat::CloudState, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.cloud_settings())
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn configure_cloud(
    state: tauri::State<'_, Arc<Supervisor>>,
    config: chat::CloudConfig,
) -> Result<chat::CloudState, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.configure_cloud(config))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn start_chat(
    state: tauri::State<'_, Arc<Supervisor>>,
    request_id: String,
    text: String,
) -> Result<chat::ChatReply, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.start_chat(&request_id, &text))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn poll_chat(
    state: tauri::State<'_, Arc<Supervisor>>,
    request_id: String,
) -> Result<chat::ChatReply, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.poll_chat(&request_id, false))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn cancel_chat(
    state: tauri::State<'_, Arc<Supervisor>>,
    request_id: String,
) -> Result<chat::ChatReply, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.poll_chat(&request_id, true))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn clear_chat(state: tauri::State<'_, Arc<Supervisor>>) -> Result<bool, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.clear_chat())
        .await
        .map_err(|_| text::TextError::contract())?
}

#[tauri::command]
async fn voice_status(
    state: tauri::State<'_, Arc<Supervisor>>,
    interaction: tauri::State<'_, Arc<interaction::Interaction>>,
    window: tauri::WebviewWindow,
) -> Result<voice::VoiceView, text::TextError> {
    let supervisor = state.inner().clone();
    let gate = interaction.inner().clone();
    let owner = window.label().to_owned();
    tauri::async_runtime::spawn_blocking(move || gate.status(supervisor.as_ref(), &owner))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn voice_memory(
    state: tauri::State<'_, Arc<Supervisor>>,
    window: tauri::WebviewWindow,
    mode: Option<String>,
) -> Result<voice::MemoryView, text::TextError> {
    voice::memory_access(
        window.label(),
        window.is_focused().unwrap_or(false),
        mode.as_deref(),
    )?;
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.voice_memory(mode.as_deref()))
        .await
        .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn voice_command(
    state: tauri::State<'_, Arc<Supervisor>>,
    interaction: tauri::State<'_, Arc<interaction::Interaction>>,
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    operation: String,
    session_id: String,
) -> Result<voice::VoiceView, text::TextError> {
    let supervisor = state.inner().clone();
    if matches!(operation.as_str(), "start" | "test") && !window.is_focused().unwrap_or(false) {
        return Err(text::TextError::local(
            "VOICE_BUSY",
            "Önce NOVA penceresini etkinleştirin.",
        ));
    }
    let gate = interaction.inner().clone();
    let owner = window.label().to_owned();
    tauri::async_runtime::spawn_blocking(move || {
        let view =
            gate.command_guarded(supervisor.as_ref(), &owner, &operation, &session_id, || {
                window.is_focused().unwrap_or(false)
            })?;
        if operation == "cancel"
            && view.state == "cancelled"
            && view.session_id.as_deref() == Some(session_id.as_str())
        {
            app.state::<launcher::Host>()
                .model
                .lock()
                .map_err(|_| text::TextError::contract())?
                .consume_review(&session_id);
        }
        Ok(view)
    })
    .await
    .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn voice_volume(
    state: tauri::State<'_, Arc<Supervisor>>,
    volume: f64,
) -> Result<voice::VoiceView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.voice_volume(volume))
        .await
        .map_err(|_| text::TextError::contract())?
}

#[tauri::command]
async fn voice_output(
    state: tauri::State<'_, Arc<Supervisor>>,
    select: bool,
    device_id: Option<u16>,
) -> Result<voice::OutputView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.voice_output(select, device_id))
        .await
        .map_err(|_| text::TextError::contract())?
}

#[tauri::command]
async fn voice_confirm(
    state: tauri::State<'_, Arc<Supervisor>>,
    interaction: tauri::State<'_, Arc<interaction::Interaction>>,
    window: tauri::WebviewWindow,
    app: tauri::AppHandle,
    session_id: String,
    text: String,
) -> Result<voice::VoiceView, text::TextError> {
    if !window.is_visible().unwrap_or(false) || !window.is_focused().unwrap_or(false) {
        return Err(text::TextError::local(
            "VOICE_BUSY",
            "Metni göndermek için NOVA penceresine dönün.",
        ));
    }
    let supervisor = state.inner().clone();
    let gate = interaction.inner().clone();
    let owner = window.label().to_owned();
    tauri::async_runtime::spawn_blocking(move || {
        let view = gate.confirm(supervisor.as_ref(), &owner, &session_id, &text)?;
        if view.session_id.as_deref() == Some(session_id.as_str()) && view.state != "reviewing" {
            app.state::<launcher::Host>()
                .model
                .lock()
                .map_err(|_| text::TextError::contract())?
                .consume_review(&session_id);
        }
        Ok(view)
    })
    .await
    .map_err(|_| text::TextError::contract())?
}
#[tauri::command]
async fn voice_input(
    state: tauri::State<'_, Arc<Supervisor>>,
    select: bool,
    device_id: Option<u16>,
) -> Result<voice::OutputView, text::TextError> {
    let supervisor = state.inner().clone();
    tauri::async_runtime::spawn_blocking(move || supervisor.voice_input(select, device_id))
        .await
        .map_err(|_| text::TextError::contract())?
}

fn main() {
    let supervisor = Arc::new(Supervisor::new());
    let startup = supervisor.clone();
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            launcher::request_show(app.clone());
        }))
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .manage(supervisor)
        .manage(Arc::new(interaction::Interaction::default()))
        .manage(launcher::Host::default())
        .manage(wake::Host::default())
        .invoke_handler(tauri::generate_handler![
            plans::plan_request,
            filesystem::filesystem_request,
            planner::planner_request,
            skill_import::skill_import_request,
            application_permissions::application_permissions,
            system_tools::system_permissions,
            system_tools::configure_system_permissions,
            application_permissions::verify_application_identity,
            application_permissions::grant_application_permission,
            application_permissions::revoke_application_permission,
            backend_status,
            backend_restart,
            process_text,
            create_simulated_task,
            list_simulated_tasks,
            get_simulated_task,
            decide_simulated_approval,
            cancel_simulated_task,
            reconcile_simulated_task,
            create_windows_task,
            submit_windows_command,
            list_windows_tasks,
            decide_windows_approval,
            cancel_windows_task,
            cloud_settings,
            configure_cloud,
            start_chat,
            poll_chat,
            cancel_chat,
            clear_chat,
            voice_status,
            voice_memory,
            voice_command,
            voice_volume,
            voice_output,
            voice_confirm,
            voice_input,
            launcher::launcher_snapshot,
            launcher::launcher_show,
            launcher::launcher_hide,
            launcher::launcher_ready,
            launcher::launcher_save,
            launcher::launcher_chat,
            launcher::launcher_poll,
            launcher::launcher_main,
            launcher::launcher_handoff,
            launcher::launcher_recover,
            wake::wake_status,
            wake::wake_configure
        ])
        .setup(move |app| {
            launcher::setup(app.handle());
            wake::setup(app.handle())?;
            tauri::async_runtime::spawn_blocking(move || {
                startup.start(false);
            });
            Ok(())
        })
        .on_window_event(|window, event| {
            if window.label() == "launcher"
                && matches!(
                    event,
                    tauri::WindowEvent::Moved(_)
                        | tauri::WindowEvent::Resized(_)
                        | tauri::WindowEvent::ScaleFactorChanged { .. }
                )
            {
                launcher::clamp_window(window);
            }
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                if window.label() == "main" {
                    wake::exit(window.app_handle().clone());
                } else if window.label() == "launcher" {
                    launcher::hide(window.app_handle().clone());
                }
            }
            if matches!(
                event,
                tauri::WindowEvent::Focused(false) | tauri::WindowEvent::Destroyed
            ) {
                let app = window.app_handle().clone();
                let owner = window.label().to_owned();
                tauri::async_runtime::spawn_blocking(move || {
                    let _ = app.state::<Arc<interaction::Interaction>>().cancel_capture(
                        app.state::<Arc<Supervisor>>().inner().as_ref(),
                        &owner,
                        false,
                    );
                });
            }
        })
        .build(tauri::generate_context!())
        .expect("NOVA masaüstü başlatılamadı");
    app.run(|handle, event| {
        if matches!(event, tauri::RunEvent::Exit) {
            use tauri_plugin_global_shortcut::GlobalShortcutExt;
            handle
                .state::<launcher::Host>()
                .closing
                .store(true, std::sync::atomic::Ordering::SeqCst);
            let _ = handle.global_shortcut().unregister("Ctrl+Alt+Space");
            handle.state::<Arc<Supervisor>>().stop();
        }
    });
}
