//! One explicit native JSON selection. Renderer cannot supply a path or manifest.
use crate::{backend::Supervisor, tasks::identifier, text::TextError};
use serde::Deserialize;
use std::sync::Arc;
const MAX_BYTES: usize = 6144;
#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn actual_authenticated_import_payloads_and_v5_are_strict() {
        let root = std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
        let out = std::process::Command::new(root.join(".venv/Scripts/python.exe"))
            .arg(root.join("apps/backend/tests/skill_import_contract_fixture.py"))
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
        decode_preview(data["preview"].clone()).unwrap();
        crate::plans::decode_skills(data["listing"].clone(), true).unwrap();
        for key in ["admitted", "enabled", "disabled"] {
            crate::plans::decode_skill(data[key].clone(), false).unwrap();
        }
        for key in ["draft", "final"] {
            crate::plans::decode(data[key].clone(), false).unwrap();
        }
        let mut v = data["draft"].clone();
        v["spec"]["skill"]["revision"] = serde_json::json!(true);
        assert!(crate::plans::decode(v, false).is_err());
        for v in [
            serde_json::json!({"operation":"choose_file","path":"C:\\secret.json"}),
            serde_json::json!({"operation":"choose_file","manifest":{}}),
            serde_json::json!({"operation":"admit","ticket":"x","replace":false,"enabled":true}),
        ] {
            assert!(serde_json::from_value::<Request>(v).is_err());
        }
        assert!(
            !include_str!("../capabilities/launcher.json").contains("allow-skill-import-request")
        );
    }
    #[test]
    #[cfg(target_os = "windows")]
    fn selected_synthetic_file_is_bounded_and_no_dialog_is_opened() {
        let name = format!(
            "can-skill-reader-{}",
            std::time::SystemTime::now()
                .duration_since(std::time::UNIX_EPOCH)
                .unwrap()
                .as_nanos()
        );
        let dir = std::env::temp_dir().join(name);
        std::fs::create_dir(&dir).unwrap();
        let file = dir.join("synthetic.json");
        std::fs::write(&file, b"{}").unwrap();
        let result = native::read_selected(&file);
        assert!(result.is_ok(), "{result:?}");
        let md = dir.join("SKILL.md");
        std::fs::write(&md, b"---\nname: test\n---\ntext").unwrap();
        assert!(native::read_selected(&md).is_ok());
        std::fs::write(&md, [0xffu8, 0xfe]).unwrap();
        assert!(native::read_selected(&md).is_err());
        std::fs::remove_file(&md).unwrap();
        std::fs::write(&file, vec![b' '; MAX_BYTES + 1]).unwrap();
        assert!(native::read_selected(&file).is_err());
        assert!(
            native::read_selected(std::path::Path::new("\\\\server\\share\\example.json")).is_err()
        );
        std::fs::remove_file(&file).unwrap();
        std::fs::remove_dir(&dir).unwrap();
    }
}
fn file_error() -> TextError {
    TextError::local("SKILL_FILE_INVALID","Yalnız yerel, bağlantı/reparse içermeyen UTF-8 JSON veya SKILL.md dosyası seçin (en fazla 6 KiB). Dosya içe aktarılmadı.")
}
#[derive(Deserialize)]
#[serde(tag = "operation", deny_unknown_fields)]
enum Request {
    #[serde(rename = "choose_file")]
    ChooseFile {},
    #[serde(rename = "admit")]
    Admit { ticket: String, replace: bool },
    #[serde(rename = "enabled")]
    Enabled {
        skill_id: String,
        version: String,
        manifest_sha256: String,
        revision: u64,
        enabled: bool,
    },
    #[serde(rename = "archive")]
    Archive {
        skill_id: String,
        version: String,
        manifest_sha256: String,
        revision: u64,
    },
}
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Preview {
    ticket: String,
    skill: serde_json::Value,
    source_sha256: String,
    source_name: String,
    replaces_version: Option<String>,
    ttl_seconds: u16,
    #[serde(default)]
    instructions: Option<String>,
}
pub(crate) fn decode_preview(v: serde_json::Value) -> Result<serde_json::Value, TextError> {
    let r: Preview = serde_json::from_value(v.clone()).map_err(|_| TextError::contract())?;
    identifier(&r.ticket)?;
    crate::plans::decode_skill(r.skill, true)?;
    if (v["skill"]["origin"] == "imported_instruction") != r.instructions.is_some()
        || r.instructions
            .as_ref()
            .is_some_and(|s| s.is_empty() || s.len() > 1024)
        || v.as_object()
            .is_none_or(|o| o.len() != 6 + usize::from(r.instructions.is_some()))
        || r.ttl_seconds != 120
        || r.source_sha256.len() != 64
        || !r
            .source_sha256
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || r.source_name.is_empty()
        || r.source_name.chars().count() > 80
        || r.source_name
            .chars()
            .any(|c| c.is_control() || "/\\:".contains(c))
        || r.replaces_version.is_some_and(|s| !version(&s))
    {
        return Err(TextError::contract());
    }
    Ok(v)
}
fn version(s: &str) -> bool {
    let p: Vec<_> = s.split('.').collect();
    p.len() == 3
        && p.iter().all(|v| {
            !v.is_empty()
                && v.len() <= 3
                && v.bytes().all(|b| b.is_ascii_digit())
                && (v.len() == 1 || !v.starts_with('0'))
        })
}
fn identity(id: &str, ver: &str, hash: &str, revision: u64) -> Result<(), TextError> {
    if !(crate::plans::imported_id(id) || crate::plans::instruction_id(id))
        || !version(ver)
        || hash.len() != 64
        || !hash
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || revision > 9_007_199_254_740_990
    {
        return Err(TextError::contract());
    }
    Ok(())
}

#[cfg(target_os = "windows")]
mod native {
    use super::*;
    use std::{
        ffi::c_void,
        io::Read,
        os::windows::{
            ffi::{OsStrExt, OsStringExt},
            io::{FromRawHandle, OwnedHandle},
        },
        path::{Component, Path, PathBuf, Prefix},
    };
    #[repr(C)]
    struct OpenFileName {
        size: u32,
        owner: *mut c_void,
        instance: *mut c_void,
        filter: *const u16,
        custom_filter: *mut u16,
        max_custom: u32,
        filter_index: u32,
        file: *mut u16,
        max_file: u32,
        file_title: *mut u16,
        max_title: u32,
        initial_dir: *const u16,
        title: *const u16,
        flags: u32,
        file_offset: u16,
        file_extension: u16,
        default_ext: *const u16,
        custom_data: isize,
        hook: *mut c_void,
        template: *const u16,
        reserved: *mut c_void,
        reserved_int: u32,
        flags_ex: u32,
    }
    #[link(name = "comdlg32")]
    unsafe extern "system" {
        fn GetOpenFileNameW(value: *mut OpenFileName) -> i32;
        fn CommDlgExtendedError() -> u32;
    }
    #[link(name = "kernel32")]
    unsafe extern "system" {
        fn CreateFileW(
            name: *const u16,
            access: u32,
            share: u32,
            security: *mut c_void,
            creation: u32,
            flags: u32,
            template: *mut c_void,
        ) -> *mut c_void;
        fn GetFileInformationByHandleEx(
            handle: *mut c_void,
            class: i32,
            data: *mut c_void,
            size: u32,
        ) -> i32;
        fn GetDriveTypeW(root: *const u16) -> u32;
        fn GetFileType(handle: *mut c_void) -> u32;
    }
    #[repr(C)]
    struct Attributes {
        attributes: u32,
        tag: u32,
    }
    fn wide(p: &Path) -> Vec<u16> {
        p.as_os_str().encode_wide().chain(Some(0)).collect()
    }
    pub fn read_selected(path: &Path) -> Result<(String, String), TextError> {
        let components: Vec<_> = path.components().collect();
        if components.len() > 32 || path.as_os_str().encode_wide().count() > 1024 {
            return Err(file_error());
        }
        if !matches!(components.first(),Some(Component::Prefix(p)) if matches!(p.kind(),Prefix::Disk(_)))||!path.is_absolute()||components.iter().any(|c|matches!(c,Component::ParentDir|Component::CurDir)||matches!(c,Component::Normal(n) if n.to_string_lossy().contains(':')||n.to_string_lossy().ends_with(['.',' '])))||!(path.extension().is_some_and(|s|s.eq_ignore_ascii_case("json"))||path.file_name().is_some_and(|s|s=="SKILL.md")){return Err(file_error());}
        let root = path.ancestors().last().ok_or_else(file_error)?;
        if !matches!(unsafe { GetDriveTypeW(wide(root).as_ptr()) }, 2 | 3) {
            return Err(file_error());
        }
        let mut held = Vec::new();
        for node in path.ancestors().collect::<Vec<_>>().into_iter().rev() {
            let final_node = node == path;
            let handle = unsafe {
                CreateFileW(
                    wide(node).as_ptr(),
                    if final_node { 0x80000000 } else { 0x80 },
                    1,
                    std::ptr::null_mut(),
                    3,
                    0x00200000 | 0x02000000,
                    std::ptr::null_mut(),
                )
            };
            if handle as isize == -1 {
                return Err(file_error());
            }
            let owned = unsafe { OwnedHandle::from_raw_handle(handle) };
            let mut info = Attributes {
                attributes: 0,
                tag: 0,
            };
            if unsafe {
                GetFileInformationByHandleEx(
                    handle,
                    9,
                    (&mut info as *mut Attributes).cast(),
                    std::mem::size_of::<Attributes>() as u32,
                )
            } == 0
                || info.attributes & 0x400 != 0
                || final_node
                    && (info.attributes & 0x10 != 0 || unsafe { GetFileType(handle) } != 1)
                || !final_node && info.attributes & 0x10 == 0
            {
                return Err(file_error());
            }
            if final_node {
                let file = std::fs::File::from(owned);
                let size = file.metadata().map_err(|_| file_error())?.len();
                if size == 0 || size > MAX_BYTES as u64 {
                    return Err(file_error());
                }
                let mut bytes = Vec::new();
                file.take((MAX_BYTES + 1) as u64)
                    .read_to_end(&mut bytes)
                    .map_err(|_| file_error())?;
                if bytes.len() != size as usize || bytes.len() > MAX_BYTES {
                    return Err(file_error());
                }
                let text = String::from_utf8(bytes).map_err(|_| file_error())?;
                let name = path
                    .file_name()
                    .and_then(|n| n.to_str())
                    .filter(|s| {
                        s.chars().count() <= 80
                            && !s.chars().any(|c| c.is_control() || "/\\:".contains(c))
                    })
                    .unwrap_or("selected.json")
                    .to_string();
                return Ok((text, name));
            }
            held.push(owned); // Deny ancestor rename/delete until the opened file has been read.
        }
        Err(file_error())
    }
    pub fn choose(owner: usize) -> Result<Option<(String, String)>, TextError> {
        let mut path = vec![0u16; 32768];
        let filter: Vec<u16> = "Beceri JSON veya SKILL.md\0*.json;SKILL.md\0\0"
            .encode_utf16()
            .collect();
        let title: Vec<u16> = "Beceri JSON veya SKILL.md dosyasını seçin\0"
            .encode_utf16()
            .collect();
        let mut request: OpenFileName = unsafe { std::mem::zeroed() };
        request.size = std::mem::size_of::<OpenFileName>() as u32;
        request.owner = owner as *mut c_void;
        request.filter = filter.as_ptr();
        request.filter_index = 1;
        request.file = path.as_mut_ptr();
        request.max_file = path.len() as u32;
        request.title = title.as_ptr();
        request.flags = 0x1000 | 0x800 | 8 | 0x02000000 | 0x80000 | 0x100000;
        if unsafe { GetOpenFileNameW(&mut request) } == 0 {
            return if unsafe { CommDlgExtendedError() } == 0 {
                Ok(None)
            } else {
                Err(file_error())
            };
        }
        let end = path.iter().position(|n| *n == 0).ok_or_else(file_error)?;
        read_selected(&PathBuf::from(std::ffi::OsString::from_wide(&path[..end]))).map(Some)
    }
}

#[tauri::command]
pub async fn skill_import_request(
    window: tauri::WebviewWindow,
    state: tauri::State<'_, Arc<Supervisor>>,
    payload: serde_json::Value,
) -> Result<serde_json::Value, TextError> {
    let op: Request = serde_json::from_value(payload).map_err(|_| TextError::contract())?;
    crate::application_permissions::check(&window, true, false).await?;
    let supervisor = state.inner().clone();
    if matches!(op, Request::ChooseFile {}) {
        #[cfg(target_os = "windows")]
        {
            let owner = window.hwnd().map_err(|_| file_error())?.0 as usize;
            let selected = tauri::async_runtime::spawn_blocking(move || native::choose(owner))
                .await
                .map_err(|_| file_error())??;
            let Some((text, source_name)) = selected else {
                return Ok(serde_json::Value::Null);
            };
            crate::application_permissions::check(&window, true, false).await?;
            return tauri::async_runtime::spawn_blocking(move || {
                decode_preview(supervisor.plan_call(
                    "/skill-imports/preview",
                    Some(serde_json::json!({"text":text,"source_name":source_name})),
                    true,
                )?)
            })
            .await
            .map_err(|_| file_error())?;
        }
        #[cfg(not(target_os = "windows"))]
        return Err(file_error());
    }
    let (path, body) = match op {
        Request::Admit { ticket, replace } => {
            identifier(&ticket)?;
            (
                "/skill-imports/admit",
                serde_json::json!({"ticket":ticket,"replace":replace}),
            )
        }
        Request::Enabled {
            skill_id,
            version,
            manifest_sha256,
            revision,
            enabled,
        } => {
            identity(&skill_id, &version, &manifest_sha256, revision)?;
            (
                "/skill-imports/enabled",
                serde_json::json!({"skill_id":skill_id,"version":version,"manifest_sha256":manifest_sha256,"revision":revision,"enabled":enabled}),
            )
        }
        Request::Archive {
            skill_id,
            version,
            manifest_sha256,
            revision,
        } => {
            identity(&skill_id, &version, &manifest_sha256, revision)?;
            (
                "/skill-imports/archive",
                serde_json::json!({"skill_id":skill_id,"version":version,"manifest_sha256":manifest_sha256,"revision":revision}),
            )
        }
        _ => return Err(TextError::contract()),
    };
    tauri::async_runtime::spawn_blocking(move || {
        crate::plans::decode_skill(supervisor.plan_call(path, Some(body), true)?, false)
    })
    .await
    .map_err(|_| TextError::contract())?
}
