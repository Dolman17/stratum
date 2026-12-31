use crate::{hotkeys, state::App};
use capture_core::{Error, Result, backup::Progress};
use tauri::{
    AppHandle, Manager, PhysicalPosition, PhysicalSize, Url, WebviewUrl, WebviewWindow, WebviewWindowBuilder,
    image::Image,
    menu::{Menu, MenuItem},
    tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent},
    webview::NewWindowResponse,
    window::{ProgressBarState, ProgressBarStatus},
};
use tauri_plugin_opener::OpenerExt;

const ICON: Image<'static> = tauri::include_image!("icons/32x32.png");
const RECORDING: Image<'static> = tauri::include_image!("icons/recording.png");
const TRAY: &str = "stratum";

fn build<'a>(app: &'a AppHandle, label: &str, path: &str) -> WebviewWindowBuilder<'a, tauri::Wry, AppHandle> {
    let opener = app.clone();
    WebviewWindowBuilder::new(app, label, WebviewUrl::App(path.into()))
        // The window can only ever show the app itself. Other HTTPS links open in the person's browser.
        .on_navigation(own)
        .on_new_window(move |url, _| {
            if url.scheme() == "https" {
                let _ = opener.opener().open_url(url.as_str(), None::<&str>);
            }
            NewWindowResponse::Deny
        })
}

fn own(url: &Url) -> bool {
    url.scheme() == "blob" || url.host_str() == Some("tauri.localhost") || url.scheme() == "tauri" || (cfg!(debug_assertions) && url.host_str() == Some("localhost"))
}

pub fn main(app: &AppHandle, visible: bool) -> tauri::Result<WebviewWindow> {
    build(app, "main", "").title("Stratum").inner_size(1360.0, 860.0).min_inner_size(900.0, 600.0).visible(visible).build()
}

pub fn show_main(app: &AppHandle) {
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

/// How wide and high the panel is, and where, on a screen whose free area has this size. A large screen leaves the left third for the call.
fn beside(width: f64, height: f64) -> Option<(f64, f64, f64)> {
    (width >= 1880.0).then(|| {
        let call = (width * 0.3).round().max(640.0);
        // The frame and the title bar are not part of the size that is asked for.
        (width - call - 16.0, height - 40.0, call)
    })
}

/// A window that stays on top. Windows is asked to leave it out of screen sharing, which Microsoft does not guarantee.
pub fn panel(app: &AppHandle, meeting: &str) -> Result<()> {
    // Only a real identifier can go into the address.
    if meeting.len() != 36 || !meeting.chars().all(|c| c.is_ascii_hexdigit() || c == '-') {
        return Err(Error::invalid("That meeting was not found"));
    }
    if let Some(old) = app.get_webview_window("panel") {
        let _ = old.destroy();
    }
    let screen = app.get_webview_window("main").and_then(|w| w.current_monitor().ok().flatten()).or_else(|| app.primary_monitor().ok().flatten());
    let window = build(app, "panel", &format!("panel?meeting={meeting}"))
        .title("Stratum private panel")
        .inner_size(480.0, 760.0)
        .min_inner_size(320.0, 320.0)
        .always_on_top(true)
        .content_protected(true)
        .build()
        .map_err(|_| Error::invalid("Windows could not open the private panel"))?;
    // Moved in the screen's own pixels, because screens can differ in scale. If Windows refuses, the small panel is still there.
    if let Some(s) = screen {
        let (scale, area) = (s.scale_factor(), s.work_area());
        let size = area.size.to_logical::<f64>(scale);
        if let Some((width, height, left)) = beside(size.width, size.height) {
            let _ = window.set_position(PhysicalPosition::new(area.position.x + (left * scale) as i32, area.position.y));
            let _ = window.set_size(PhysicalSize::new((width * scale) as u32, (height * scale) as u32));
        }
    }
    Ok(())
}

pub fn tray(app: &AppHandle) -> tauri::Result<()> {
    let menu = Menu::with_items(
        app,
        &[
            &MenuItem::with_id(app, "open", "Open Stratum", true, None::<&str>)?,
            &MenuItem::with_id(app, "stop", "Stop recording", true, None::<&str>)?,
            &MenuItem::with_id(app, "quit", "Quit", true, None::<&str>)?,
        ],
    )?;
    TrayIconBuilder::with_id(TRAY)
        .icon(ICON)
        .tooltip("Stratum")
        .menu(&menu)
        .show_menu_on_left_click(false)
        .on_menu_event(|app, event| match event.id().as_ref() {
            "open" => show_main(app),
            "stop" => {
                let result = app.state::<App>().capture.stop();
                hotkeys::tell(app, "record", result.map(|()| Some("Recording stopped. It is uploading")).map_err(|e| e.to_string()));
            }
            "quit" if app.state::<App>().capture.recording() => {
                show_main(app);
                hotkeys::tell(app, "quit", Err("Stop the recording before you quit".into()));
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click { button: MouseButton::Left, button_state: MouseButtonState::Up, .. } = event {
                show_main(tray.app_handle());
            }
        })
        .build(app)?;
    Ok(())
}

/// Show the recording state in the notification area and the window title, so that it is visible from any program.
pub fn indicate(app: &AppHandle, state: &str) {
    let (text, icon) = match state {
        "recording" => ("Stratum is recording", RECORDING),
        "paused" => ("Stratum: recording paused", ICON),
        "finishing" | "uploading" => ("Stratum: uploading a recording", ICON),
        _ => ("Stratum", ICON),
    };
    if let Some(tray) = app.tray_by_id(TRAY) {
        let _ = tray.set_tooltip(Some(text));
        let _ = tray.set_icon(Some(icon));
    }
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.set_title(text);
    }
}

/// Show a backup's progress on the taskbar button and the icon near the clock. A recording keeps its own message.
pub fn backing_up(app: &AppHandle, now: Option<Progress>) {
    let percent = |done: u64, total: u64| (done * 100).checked_div(total).unwrap_or(100);
    let (status, progress, text) = match now {
        None => (ProgressBarStatus::None, None, "Stratum".into()),
        Some(Progress::Preparing) => (ProgressBarStatus::Indeterminate, None, "Stratum: the server is making a backup".into()),
        Some(Progress::Downloading { done, total }) => (ProgressBarStatus::Normal, Some(percent(done, total)), format!("Stratum: downloading a backup, {}%", percent(done, total))),
        Some(Progress::Checking) => (ProgressBarStatus::Indeterminate, None, "Stratum: checking the backup".into()),
    };
    if let Some(w) = app.get_webview_window("main") {
        let _ = w.set_progress_bar(ProgressBarState { status: Some(status), progress });
    }
    if app.state::<App>().capture.status().state == "idle"
        && let Some(tray) = app.tray_by_id(TRAY)
    {
        let _ = tray.set_tooltip(Some(text));
    }
}

#[cfg(test)]
mod tests {
    use super::beside;

    #[test]
    fn the_panel_leaves_room_for_the_call() {
        assert_eq!(beside(2560.0, 1392.0), Some((1776.0, 1352.0, 768.0)));
        assert_eq!(beside(1920.0, 1040.0), Some((1264.0, 1000.0, 640.0)));
        assert_eq!(beside(1536.0, 824.0), None);
    }
}
