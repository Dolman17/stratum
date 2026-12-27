fn main() {
    // Every command is refused unless a file in capabilities/ allows it for that window.
    let commands = &[
        "app_info",
        "set_host",
        "sign_in_start",
        "sign_in_wait",
        "sign_out",
        "access_token",
        "list_devices",
        "test_audio",
        "capture_start",
        "capture_pause",
        "capture_resume",
        "capture_stop",
        "capture_status",
        "spools",
        "spool_resume",
        "spool_discard",
        "open_panel",
        "hotkeys_set",
        "open_sign_in",
        "backup_view",
        "backup_settings",
        "backup_choose_folder",
        "backup_open_folder",
        "backup_now",
        "backup_later",
        "backup_check",
        "backup_test_reminder",
    ];
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(tauri_build::AppManifest::new().commands(commands))).expect("the app manifest is valid");
}
