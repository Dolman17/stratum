use crate::{capture, state::App, windows};
use capture_core::hotkeys::{Outcome, plan};
use serde::Serialize;
use std::collections::HashMap;
use tauri::{AppHandle, Emitter, Manager};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

/// Told to the main window, which shows `message` and opens the right screen.
#[derive(Clone, Serialize)]
pub struct Pressed {
    pub action: String,
    pub ok: bool,
    pub message: Option<String>,
}

pub fn tell(app: &AppHandle, action: &str, result: Result<Option<&str>, String>) {
    let (ok, message) = match result {
        Ok(m) => (true, m.map(str::to_owned)),
        Err(m) => (false, Some(m)),
    };
    let _ = app.emit_to("main", "hotkey", Pressed { action: action.into(), ok, message });
}

pub fn restore(app: &AppHandle) {
    let _ = register(app, &app.state::<App>().config().hotkeys);
}

/// Replace all shortcuts. Windows refuses one that another program holds, and that is reported for each.
pub fn register(app: &AppHandle, keys: &HashMap<String, String>) -> Vec<Outcome> {
    let shortcuts = app.global_shortcut();
    let _ = shortcuts.unregister_all();
    let (wanted, mut results) = plan(keys);
    for (id, key) in wanted {
        let action = id.clone();
        let done = shortcuts.on_shortcut(key.as_str(), move |app, _, event| {
            if event.state == ShortcutState::Pressed {
                let (app, action) = (app.clone(), action.clone());
                std::thread::spawn(move || press(&app, &action));
            }
        });
        results.push(Outcome { id, ok: done.is_ok(), message: done.err().map(|_| "Another program uses this".into()) });
    }
    results
}

fn press(app: &AppHandle, action: &str) {
    let state = app.state::<App>();
    let now = state.capture.status();
    let active = state.capture.recording();
    match action {
        "record" if active => tell(app, action, state.capture.stop().map(|()| Some("Recording stopped. It is uploading")).map_err(|e| e.to_string())),
        // A shortcut never starts a recording. The person has to confirm in the meeting that everyone was told.
        "record" => {
            windows::show_main(app);
            tell(app, action, Ok(Some("Open the meeting, tell everyone, then start recording there")));
        }
        "pause" if now.state == "paused" => tell(app, action, state.capture.resume().map(|()| Some("Recording again")).map_err(|e| e.to_string())),
        "pause" => tell(app, action, state.capture.pause().map(|()| Some("Recording paused")).map_err(|e| e.to_string())),
        "bookmark" => {
            let result = match now.meeting_id.filter(|_| active) {
                Some(id) => state.client().and_then(|c| c.bookmark(&id, now.elapsed_ms)).map(|()| Some("Bookmark added")).map_err(|e| e.to_string()),
                None => Err("Nothing is being recorded, so there is no moment to mark".into()),
            };
            tell(app, action, result);
        }
        "capture" => {
            windows::show_main(app);
            tell(app, action, Ok(None));
        }
        "panel" => match (app.get_webview_window("panel"), now.meeting_id) {
            (Some(panel), _) => drop(panel.close()),
            (None, Some(id)) => {
                if let Err(e) = windows::panel(app, &id) {
                    tell(app, action, Err(e.to_string()));
                }
            }
            (None, None) => {
                windows::show_main(app);
                tell(app, action, Err("Open the private panel from a meeting first".into()));
            }
        },
        _ => {}
    }
    capture::announce(app);
}
