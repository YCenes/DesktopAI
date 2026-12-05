import React from "react";
import ReactDOM from "react-dom/client";
import { App } from "./App";
import { Launcher } from "./Launcher";
import { getCurrentWindow } from '@tauri-apps/api/window';
import "./style.css";

// Route yalnız sunum seçer; IPC yetkisi Rust caller label + capability'den gelir.
let launcher=false;
try{launcher=getCurrentWindow().label==='launcher';}catch{/* IPC'siz browser geliştirme görünümü. */}
ReactDOM.createRoot(document.getElementById("root")!).render(<React.StrictMode>{launcher?<Launcher/>:<App/>}</React.StrictMode>);
