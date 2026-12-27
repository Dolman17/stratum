use crate::{
    audio, backup, capture, hotkeys,
    state::{App, DEVELOPMENT},
    windows,
};
use capture_core::{Error, backup as core, hotkeys::Outcome, spool::Listed};
use serde::Serialize;
use std::{collections::HashMap, path::PathBuf};
use tauri::{AppHandle, Manager, State};
use tauri_plugin_opener::OpenerExt;

type Answer<T> = Result<T, String>;

/// Devices, disk and network can all wait, so none of them may hold up the windows.
async fn work<T: Send + 'static>(app: &AppHandle, job: impl FnOnce(&AppHandle, &App) -> Result<T, Error> + Send + 'static) -> Answer<T> {
    let app = app.clone();
    match tauri::async_runtime::spawn_blocking(move || job(&app, &app.state::<App>())).await {
        Ok(result) => result.map_err(|e| e.to_string()),
        Err(_) => Err("Stratum stopped that step because of an internal error".into()),
    }
}

#[derive(Serialize)]
pub struct Info {
    host: String,
    signed_in: bool,
    unsigned_build: bool,
    screen_share_protection: bool,
    version: String,
}

#[tauri::command]
pub async fn app_info(app: AppHandle) -> Answer<Info> {
    work(&app, |app, s| {
        Ok(Info {
            host: s.config().host,
            signed_in: s.client().is_ok_and(|c| c.signed_in()),
            version: app.package_info().version.to_string(),
            screen_share_protection: true,
            // The release build on a runner with a certificate sets this.
            unsigned_build: DEVELOPMENT || option_env!("STRATUM_SIGNED") != Some("1"),
        })
    })
    .await
}

#[tauri::command]
pub async fn set_host(app: AppHandle, host: String) -> Answer<()> {
    work(&app, move |_, s| {
        if s.capture.recording() {
            return Err(Error::invalid("Stop the recording before you change server"));
        }
        s.set_host(&host)
    })
    .await
}

#[tauri::command]
pub async fn sign_in_start(app: AppHandle) -> Answer<String> {
    work(&app, |_, s| {
        let name = std::env::var("COMPUTERNAME").unwrap_or_else(|_| "Windows computer".into());
        let started = s.client()?.sign_in_start(&name)?;
        let code = started.user_code.clone();
        *s.pending.lock().unwrap() = Some(started);
        Ok(code)
    })
    .await
}

#[tauri::command]
pub async fn sign_in_wait(app: AppHandle) -> Answer<()> {
    work(&app, |app, s| {
        let started = s.pending.lock().unwrap().take().ok_or_else(|| Error::invalid("Get a new code"))?;
        s.client()?.sign_in_wait(&started, std::thread::sleep)?;
        capture::resume_finished(app);
        Ok(())
    })
    .await
}

#[tauri::command]
pub async fn sign_out(app: AppHandle) -> Answer<()> {
    work(&app, |_, s| {
        if s.capture.recording() {
            return Err(Error::invalid("Stop the recording before you sign out"));
        }
        s.client()?.sign_out();
        Ok(())
    })
    .await
}

/// A short-lived token for the shared web screens. The refresh token never leaves Windows Credential Manager.
#[tauri::command]
pub async fn access_token(app: AppHandle) -> Answer<Option<String>> {
    work(&app, |_, s| match s.client()?.access_token() {
        Ok(t) => Ok(Some(t.to_string())),
        Err(Error::SignedOut) => Ok(None),
        Err(e) => Err(e),
    })
    .await
}

#[tauri::command]
pub async fn list_devices(app: AppHandle) -> Answer<Vec<audio::Device>> {
    work(&app, |_, _| audio::devices()).await
}

#[tauri::command]
pub async fn test_audio(app: AppHandle, microphone: Option<String>, loopback: Option<String>) -> Answer<capture::Levels> {
    work(&app, move |_, _| audio::test(microphone.as_deref(), loopback.as_deref()).map(|(microphone, loopback)| capture::Levels { microphone, loopback })).await
}

#[tauri::command]
pub async fn capture_start(app: AppHandle, meeting_id: String, microphone: Option<String>, loopback: Option<String>, consent: bool) -> Answer<()> {
    work(&app, move |app, _| {
        if !consent {
            return Err(Error::invalid("Confirm that you told everyone before you record"));
        }
        capture::start(app, &meeting_id, microphone, loopback)
    })
    .await
}

#[tauri::command]
pub async fn capture_pause(app: AppHandle) -> Answer<()> {
    work(&app, |_, s| s.capture.pause()).await
}
#[tauri::command]
pub async fn capture_resume(app: AppHandle) -> Answer<()> {
    work(&app, |_, s| s.capture.resume()).await
}
#[tauri::command]
pub async fn capture_stop(app: AppHandle) -> Answer<()> {
    work(&app, |_, s| s.capture.stop()).await
}
#[tauri::command]
pub fn capture_status(state: State<App>) -> capture::Status {
    state.capture.status()
}

#[tauri::command]
pub async fn spools(app: AppHandle) -> Answer<Vec<Listed>> {
    work(&app, |_, s| Ok(s.store.list().iter().filter(|e| !s.capture.uses(&e.meta.upload_key)).map(|e| s.store.describe(e)).collect())).await
}

#[tauri::command]
pub async fn spool_resume(app: AppHandle, upload_key: String) -> Answer<()> {
    work(&app, move |app, s| capture::upload(app, s.store.find(&upload_key)?)).await
}

#[tauri::command]
pub async fn spool_discard(app: AppHandle, upload_key: String) -> Answer<()> {
    work(&app, move |_, s| {
        if s.capture.uses(&upload_key) {
            return Err(Error::invalid("This recording is in use. Wait until it has finished"));
        }
        s.store.remove(&s.store.find(&upload_key)?)
    })
    .await
}

#[tauri::command]
pub async fn open_panel(app: AppHandle, meeting_id: String) -> Answer<()> {
    windows::panel(&app, &meeting_id).map_err(|e| e.to_string())
}

#[tauri::command]
pub async fn hotkeys_set(app: AppHandle, keys: HashMap<String, String>) -> Answer<Vec<Outcome>> {
    app.state::<App>().change(|c| c.hotkeys = keys.clone()).map_err(|e| e.to_string())?;
    Ok(hotkeys::register(&app, &keys))
}

#[tauri::command]
pub async fn backup_view(app: AppHandle) -> Answer<backup::View> {
    work(&app, |app, _| Ok(backup::view(app))).await
}

#[tauri::command]
pub async fn backup_settings(app: AppHandle, settings: core::Settings, start_with_windows: bool) -> Answer<()> {
    work(&app, move |app, _| backup::save(app, settings, start_with_windows)).await
}

#[tauri::command]
pub async fn backup_choose_folder(app: AppHandle) -> Answer<Option<PathBuf>> {
    work(&app, |app, _| Ok(backup::choose_folder(app))).await
}

/// Google, Dropbox and Microsoft refuse to sign people in inside an app's own window, so their browser does it.
#[tauri::command]
pub async fn open_sign_in(app: AppHandle, url: String) -> Answer<()> {
    work(&app, move |app, _| {
        if !capture_core::host::sign_in_page(&url) {
            return Err(Error::invalid("The server sent an unexpected sign-in address, so it was not opened"));
        }
        app.opener().open_url(&url, None::<&str>).map_err(|_| Error::invalid("Windows could not open your browser"))
    })
    .await
}

#[tauri::command]
pub async fn backup_open_folder(app: AppHandle) -> Answer<()> {
    work(&app, |app, s| {
        let folder = s.backups.book.data().settings.folder;
        core::folder_ready(&folder)?;
        app.opener().open_path(folder.to_string_lossy(), None::<&str>).map_err(|_| Error::invalid("Windows could not open the folder"))
    })
    .await
}

/// Answers when the backup has finished or failed. Progress is sent as events.
#[tauri::command]
pub async fn backup_now(app: AppHandle) -> Answer<()> {
    work(&app, |app, _| backup::run(app).map_err(Error::Invalid)).await
}

#[tauri::command]
pub async fn backup_later(app: AppHandle) -> Answer<()> {
    work(&app, |app, _| backup::later(app)).await
}

#[tauri::command]
pub async fn backup_check(app: AppHandle, id: String) -> Answer<()> {
    work(&app, move |_, s| core::check(&s.backups.book, &id, jiff::Timestamp::now())).await
}

#[tauri::command]
pub async fn backup_test_reminder(app: AppHandle) -> Answer<core::Answer> {
    work(&app, |app, _| backup::test(app)).await
}
