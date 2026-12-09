//! Main-window only bounded filesystem IPC; authority remains in backend.
use serde::{Deserialize,Serialize};
use serde_json::{Value,json};
use crate::{backend::Supervisor,text::TextError,tasks::identifier};
use std::sync::Arc;
pub const TOOLS:[&str;8]=["windows.list_directory","windows.get_file_info","windows.read_text_file","windows.create_directory","windows.create_text_file","windows.rename_path","windows.copy_file","windows.move_file"];
pub fn category(tool:&str)->Option<&'static str>{TOOLS.iter().position(|t|*t==tool).map(|i|["metadata","metadata","read_text","create","create","rename","copy","move"][i])}
fn exact(v:&Value,fields:&[&str])->bool{v.as_object().is_some_and(|m|m.len()==fields.len()&&fields.iter().all(|k|m.contains_key(*k)))}
fn text(v:&Value,n:usize)->bool{v.as_str().is_some_and(|s|s.chars().count()<=n)}
fn hash(v:&Value)->bool{v.as_str().is_some_and(|s|s.len()==64&&s.bytes().all(|b|b.is_ascii_digit()||(b'a'..=b'f').contains(&b)))}
pub fn root(v:&Value)->bool{exact(v,&["root_id","grant_revision"])&&v["root_id"].as_str().is_some_and(|s|crate::tasks::root_id(s))&&v["grant_revision"].as_u64().is_some_and(|n|n>0)}
pub fn reference(v:&Value)->bool{exact(v,&["root","relative_path","identity_sha256"])&&root(&v["root"])&&text(&v["relative_path"],180)&&hash(&v["identity_sha256"])&&v["relative_path"].as_str().is_some_and(|s|s.is_empty()||s.split('/').all(name))}
fn name(s:&str)->bool{let stem=s.split('.').next().unwrap_or("").to_uppercase();if ["CON","PRN","AUX","NUL"].contains(&stem.as_str())||((stem.starts_with("COM")||stem.starts_with("LPT"))&&stem.chars().count()==4&&stem.chars().last().is_some_and(|c|"0123456789\u{b9}\u{b2}\u{b3}".contains(c))){return false} !s.is_empty()&&s.chars().count()<=100&&!s.starts_with('.')&&!s.ends_with([' ','.'])&&s.chars().all(|c|c.is_alphanumeric()||" ._-".contains(c))}
fn dest(v:&Value)->bool{exact(v,&["parent","name"])&&reference(&v["parent"])&&v["name"].as_str().is_some_and(name)}
pub fn arguments(tool:&str,v:&Value)->bool{
 let shape=match tool{
 "windows.list_directory"=>exact(v,&["directory","limit"])&&reference(&v["directory"])&&v["limit"].as_u64().is_some_and(|n|(1..=50).contains(&n)),
 "windows.get_file_info"|"windows.read_text_file"=>exact(v,&["source"])&&reference(&v["source"]),
 "windows.create_directory"=>exact(v,&["destination"])&&dest(&v["destination"]),
 "windows.create_text_file"=>exact(v,&["destination","content_ticket","content_sha256","utf8_bytes"])&&dest(&v["destination"])&&v["content_ticket"].as_str().is_some_and(|s|identifier(s).is_ok())&&hash(&v["content_sha256"])&&v["utf8_bytes"].as_u64().is_some_and(|n|n<=12288),
 "windows.rename_path"=>exact(v,&["source","parent","new_name"])&&reference(&v["source"])&&reference(&v["parent"])&&v["new_name"].as_str().is_some_and(name),
 "windows.copy_file"|"windows.move_file"=>exact(v,&["source","destination"])&&reference(&v["source"])&&dest(&v["destination"]),_=>false};
 if !shape{return false}
 if !matches!(tool,"windows.list_directory"|"windows.get_file_info"|"windows.create_directory"){
  for key in ["source","destination"]{if let Some(value)=v.get(key){let n=if key=="source"{value["relative_path"].as_str().unwrap_or("").rsplit('/').next().unwrap_or("")}else{value["name"].as_str().unwrap_or("")};if !n.to_lowercase().ends_with(".txt")||n.matches('.').count()!=1{return false}}}
  if tool=="windows.rename_path"{let n=v["new_name"].as_str().unwrap_or("");if !n.to_lowercase().ends_with(".txt")||n.matches('.').count()!=1{return false}}
 }
 true
}
#[derive(Debug,Serialize,Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Details{
 pub completion:String,pub operation:String,
 pub paths:Vec<String>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub source:Option<Value>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub destination:Option<Value>,
 pub entries:Vec<Entry>,pub complete:bool,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub reason:Option<String>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub kind:Option<String>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub size:Option<u64>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub content_ticket:Option<String>,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub content_sha256:Option<String>,
 pub effect:String,pub bytes_written:u64,
 #[serde(deserialize_with="crate::routing::required_nullable")]pub error_code:Option<String>,
}
#[derive(Debug,Serialize,Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Entry{pub name:String,pub reference:Value,pub kind:String,pub size:u64}
impl Details{pub fn valid(&self)->bool{
 let expected=match category(&self.operation){Some("metadata")=>if self.operation.ends_with("list_directory"){"filesystem_directory"}else{"filesystem_info"},Some("read_text")=>"filesystem_text",Some(_)=>"filesystem_mutation",None=>return false};
 self.completion==expected&&self.paths.len()<=2&&self.paths.iter().all(|p|p.chars().count()<=240)&&self.entries.len()<=50&&self.entries.iter().all(|e|name(&e.name)&&reference(&e.reference)&&matches!(e.kind.as_str(),"directory"|"file"))&&self.source.as_ref().is_none_or(reference)&&self.destination.as_ref().is_none_or(dest)&&matches!(self.effect.as_str(),"none"|"complete"|"partial"|"unknown")&&self.bytes_written<=1048576&&self.reason.as_deref().is_none_or(|s|matches!(s,"count"|"scan"|"deadline"|"result_bytes"|"policy"))&&self.kind.as_deref().is_none_or(|s|matches!(s,"file"|"directory"))&&self.content_ticket.as_ref().is_none_or(|s|identifier(s).is_ok())&&self.content_sha256.as_ref().is_none_or(|s|hash(&json!(s)))&&self.error_code.as_ref().is_none_or(|s|s.len()<=64)&&serde_json::to_vec(self).is_ok_and(|b|b.len()<=16384)
}}
#[derive(Deserialize)]
#[serde(tag="operation",rename_all="snake_case",deny_unknown_fields)]
pub enum Request{
 State{},RootPreview{path:Option<String>,known_folder:Option<String>},RootAdmit{ticket:String},
 Permissions{root_id:String,revision:u64,permissions:Vec<String>,remove:bool},Select{root_id:String,relative_path:String},
 ContentStage{text:String},Content{ticket:String},
 Goal{text:String,selection:Option<Value>,directory:Option<Value>,destination:Option<Value>,content:Option<Value>},
 Submit{ticket:String,request_id:String},
 TaskPaths{task_id:String},
 Task{task_id:String},
 History{cursor:String},
}
pub fn decode(v:Value,path:&str)->Result<Value,TextError>{
 let valid=match path{
 "state"|"root-admit"|"permissions"=>exact(&v,&["revision","roots"])&&v["revision"].as_u64().is_some_and(|n|n>0)&&v["roots"].as_array().is_some_and(|a|a.len()<=8&&a.iter().all(|r|exact(r,&["root_id","grant_revision","path","identity_sha256","permissions"])&&root(&json!({"root_id":r["root_id"],"grant_revision":r["grant_revision"]}))&&hash(&r["identity_sha256"])&&text(&r["path"],240)&&r["permissions"].as_array().is_some_and(|p|p.len()<=6&&p.iter().all(|c|c.as_str().is_some_and(|s|["metadata","read_text","create","rename","copy","move"].contains(&s)))))),
 "root-preview"=>exact(&v,&["ticket","path","identity_sha256","ttl_seconds"])&&v["ticket"].as_str().is_some_and(|s|identifier(s).is_ok())&&text(&v["path"],240)&&hash(&v["identity_sha256"])&&v["ttl_seconds"]==120,
 "select"=>exact(&v,&["reference","path","kind","size"])&&reference(&v["reference"])&&text(&v["path"],240)&&matches!(v["kind"].as_str(),Some("file"|"directory"))&&v["size"].is_u64(),
 "content-stage"=>exact(&v,&["content_ticket","content_sha256","utf8_bytes"])&&hash(&v["content_sha256"])&&v["content_ticket"].as_str().is_some_and(|s|identifier(s).is_ok())&&v["utf8_bytes"].as_u64().is_some_and(|n|n<=12288),
 "task-paths"=>exact(&v,&["paths"])&&v["paths"].as_array().is_some_and(|p|p.len()<=2&&p.iter().all(|v|text(v,240))),
 "history"=>serde_json::from_value::<crate::tasks::TaskList>(v.clone()).is_ok_and(|h|h.tasks.len()<=20&&h.tasks.iter().all(|t|!t.simulated&&t.validate().is_ok())&&h.next_cursor.as_deref().is_none_or(|s|identifier(s).is_ok())),
 "content"=>exact(&v,&["text","content_sha256","utf8_bytes"])&&hash(&v["content_sha256"])&&v["text"].as_str().is_some_and(|s|s.len()<=12288&&v["utf8_bytes"].as_u64()==Some(s.len() as u64))&&serde_json::to_vec(&v).is_ok_and(|b|b.len()<=16384),
 "goal"=>{if !exact(&v,&["ticket","action","paths","mutation","ttl_seconds"]){false}else{let a=serde_json::from_value::<crate::tasks::ActionRequest>(v["action"].clone());v["ticket"].as_str().is_some_and(|s|identifier(s).is_ok())&&a.is_ok_and(|a|a.validate().is_ok())&&v["paths"].as_array().is_some_and(|a|!a.is_empty()&&a.len()<=2&&a.iter().all(|p|text(p,240)))&&v["mutation"].is_boolean()&&v["ttl_seconds"]==120}},
 "submit"|"task"=>serde_json::from_value::<crate::tasks::TaskView>(v.clone()).is_ok_and(|t|t.validate().is_ok()&&t.action.filesystem_tool().is_some()),_=>false};
 if valid{Ok(v)}else{Err(TextError::contract())}
}
#[tauri::command]
pub async fn filesystem_request(window:tauri::WebviewWindow,state:tauri::State<'_,Arc<Supervisor>>,request:Value)->Result<Value,TextError>{
 if window.label()!="main"{return Err(TextError::contract())}
 if serde_json::to_vec(&request).map_err(|_|TextError::contract())?.len()>81920{return Err(TextError::contract())}
 let r:Request=serde_json::from_value(request).map_err(|_|TextError::contract())?;
 let (path,body)=match r{
 Request::State{}=>("state",None),Request::RootPreview{path,known_folder}=>{if path.as_ref().is_some_and(|s|s.len()>960)||known_folder.as_deref().is_some_and(|s|!matches!(s,"desktop"|"documents")){return Err(TextError::contract())}("root-preview",Some(json!({"path":path,"known_folder":known_folder})))},
 Request::RootAdmit{ticket}=>{identifier(&ticket)?;("root-admit",Some(json!({"ticket":ticket})))},
 Request::Permissions{root_id,revision,permissions,remove}=>{if permissions.len()>6{return Err(TextError::contract())}("permissions",Some(json!({"root_id":root_id,"revision":revision,"permissions":permissions,"remove":remove})))},
 Request::Select{root_id,relative_path}=>("select",Some(json!({"root_id":root_id,"relative_path":relative_path}))),
 Request::ContentStage{text}=>{if text.len()>12288{return Err(TextError::contract())}("content-stage",Some(json!({"text":text})))},
 Request::Content{ticket}=>{identifier(&ticket)?;("content",Some(json!({"ticket":ticket})))},
 Request::Goal{text,selection,directory,destination,content}=>{if text.chars().count()>1024||[&selection,&directory,&destination].into_iter().any(|v|v.as_ref().is_some_and(|r|!reference(r))){return Err(TextError::contract())}("goal",Some(json!({"text":text,"selection":selection,"directory":directory,"destination":destination,"content":content})))},
 Request::Submit{ticket,request_id}=>{identifier(&ticket)?;identifier(&request_id)?;("submit",Some(json!({"ticket":ticket,"request_id":request_id})))},
 Request::TaskPaths{task_id}=>{identifier(&task_id)?;("task-paths",Some(json!({"task_id":task_id})))},
 Request::Task{task_id}=>{identifier(&task_id)?;("task",Some(json!({"task_id":task_id})))},
 Request::History{cursor}=>{identifier(&cursor)?;("history",Some(json!({"cursor":cursor})))},
 };
 let supervisor=state.inner().clone();
 tauri::async_runtime::spawn_blocking(move||{let v=supervisor.plan_call(&format!("/filesystem/{path}"),body,path!="state")?;decode(v,path)}).await.map_err(|_|TextError::contract())?
}

#[cfg(test)]
mod tests{
 use super::*;
 #[test]
 fn authenticated_windows_filesystem_roundtrip(){
  let root=std::path::PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../..");
  let out=std::process::Command::new(root.join(".venv/Scripts/python.exe")).arg(root.join("apps/backend/tests/filesystem_fixture.py")).current_dir(&root).env("NOVA_LOAD_LOCAL_ENV","0").env_remove("AI_GATEWAY_API_KEY").output().unwrap();
  assert!(out.status.success(),"{}",String::from_utf8_lossy(&out.stderr));let d:Value=serde_json::from_slice(&out.stdout).unwrap();
  for v in d["states"].as_array().unwrap(){decode(v.clone(),"state").unwrap();}
  decode(d["root_preview"].clone(),"root-preview").unwrap();decode(d["content"].clone(),"content").unwrap();decode(d["staged"].clone(),"content-stage").unwrap();
  for v in d["selections"].as_array().unwrap(){decode(v.clone(),"select").unwrap();}
  for v in d["previews"].as_array().unwrap(){decode(v.clone(),"goal").unwrap();}
  for v in d["tasks"].as_array().unwrap(){decode(v.clone(),"submit").unwrap();let mut bad=v.clone();bad["action"]["arguments"]["overwrite"]=json!(true);assert!(decode(bad,"submit").is_err());}
  let mut wrong_source=d["tasks"][0].clone();wrong_source["result"]["details"]["source"]["identity_sha256"]=json!("0".repeat(64));assert!(decode(wrong_source,"submit").is_err());
  for v in d["routes"].as_array().unwrap(){let r:crate::routing::RoutingDecision=serde_json::from_value(v.clone()).unwrap();r.validate().unwrap();}
  let h:crate::tasks::TaskList=serde_json::from_value(d["history"].clone()).unwrap();assert_eq!(h.tasks.len(),8);
  decode(d["older_history"].clone(),"history").unwrap();
  assert!(!include_str!("../capabilities/launcher.json").contains("allow-filesystem-request"));
 }
 #[test]
 fn rejects_untrusted_request_extensions(){
  for v in [json!({"operation":"submit","ticket":"x","request_id":"x","approval":true}),json!({"operation":"state","path":"C:/"}),json!({"operation":"shell","command":"anything"})]{assert!(serde_json::from_value::<Request>(v).is_err());}
 }
}
