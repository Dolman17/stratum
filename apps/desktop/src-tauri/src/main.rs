#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]
#![forbid(unsafe_code)]

mod audio;
mod backup;
mod capture;
mod commands;
mod hotkeys;
mod state;
mod vault;
mod windows;

use tauri::{Manager, WindowEvent};

fn main() {
    tauri::Builder::default()
        // A second copy would open the same microphone and spool, so it only brings this one forward.
        .plugin(tauri_plugin_single_instance::init(|app, args, _| {
            if !args.iter().any(|a| a == backup::BACKGROUND) {
                windows::show_main(app);
            }
        }))
        .plugin(tauri_plugin_global_shortcut::Builder::new().build())
        .plugin(tauri_plugin_opener::Builder::new().open_js_links_on_click(false).build())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_autostart::Builder::new().app_name("Stratum").arg(backup::BACKGROUND).build())
        .invoke_handler(tauri::generate_handler![
            commands::app_info,
            commands::set_host,
            commands::sign_in_start,
            commands::sign_in_wait,
            commands::sign_out,
            commands::access_token,
            commands::list_devices,
            commands::test_audio,
            commands::capture_start,
            commands::capture_pause,
            commands::capture_resume,
            commands::capture_stop,
            commands::capture_status,
            commands::spools,
            commands::spool_resume,
            commands::spool_discard,
            commands::open_panel,
            commands::hotkeys_set,
            commands::open_sign_in,
            commands::backup_view,
            commands::backup_settings,
            commands::backup_choose_folder,
            commands::backup_open_folder,
            commands::backup_now,
            commands::backup_later,
            commands::backup_check,
            commands::backup_test_reminder,
        ])
        .setup(|app| {
            let state = state::App::load(app.handle())?;
            app.manage(state);
            windows::main(app.handle(), !std::env::args().any(|a| a == backup::BACKGROUND))?;
            windows::tray(app.handle())?;
            hotkeys::restore(app.handle());
            capture::resume_finished(app.handle());
            backup::watch(app.handle());
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::CloseRequested { api, .. } = event
                && window.label() == "main"
            {
                let app = window.app_handle();
                if app.state::<state::App>().capture.recording() {
                    // Closing must not hide or cut short a recording. The title still says that it is running.
                    api.prevent_close();
                    let _ = window.minimize();
                } else if backup::stays(app) {
                    api.prevent_close();
                    let _ = window.hide();
                } else {
                    app.exit(0);
                }
            }
        })
        .run(tauri::generate_context!())
        .expect("Stratum could not start");
}
