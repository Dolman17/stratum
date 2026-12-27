//! Asks about the daily backup and runs it. The rules are in capture-core; this file has the dialog, the notifications and the clock.
use crate::{state::App, windows};
use capture_core::{
    Error, Result,
    backup::{self, Answer, Book, Copy, Data, Progress, Question, Settings},
};
use jiff::Timestamp;
use rfd::{FileDialog, MessageButtons, MessageDialog, MessageDialogResult, MessageLevel};
use serde::Serialize;
use std::{
    path::PathBuf,
    sync::{
        Mutex,
        atomic::{AtomicBool, Ordering},
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{AppHandle, Emitter, Manager, WebviewUrl, WebviewWindowBuilder};
use tauri_plugin_autostart::ManagerExt;
use tauri_plugin_notification::NotificationExt;

/// Windows starts the app with this after sign-in, so it waits near the clock without opening a window.
pub const BACKGROUND: &str = "--background";
const YES: &str = "Yes, back up now";
const LATER: &str = "Later";
const NO: &str = "No, skip today";
const RETRY: &str = "Retry";

pub struct Backups {
    pub book: Book,
    progress: Mutex<Option<Progress>>,
    /// A reminder is on the screen, so a second one must not open.
    asking: AtomicBool,
}
impl Backups {
    pub fn new(book: Book) -> Self {
        Self { book, progress: Mutex::new(None), asking: AtomicBool::new(false) }
    }
}

#[derive(Serialize)]
struct Listed {
    #[serde(flatten)]
    copy: Copy,
    /// The file is where it was saved.
    present: bool,
}

#[derive(Serialize)]
pub struct View {
    settings: Settings,
    start_with_windows: bool,
    progress: Option<Progress>,
    next_reminder: Option<Timestamp>,
    last_success: Option<Timestamp>,
    last_verified: Option<Timestamp>,
    copies: Vec<Listed>,
}

pub fn view(app: &AppHandle) -> View {
    let b = &app.state::<App>().backups;
    let d = b.book.data();
    View {
        start_with_windows: app.autolaunch().is_enabled().unwrap_or(false),
        progress: *b.progress.lock().unwrap(),
        next_reminder: d.settings.reminder.next(&d.answers, Timestamp::now()),
        last_success: d.last_success().map(|c| c.at),
        last_verified: d.last_verified(),
        copies: d.copies.into_iter().rev().map(|copy| Listed { present: copy.path.as_ref().is_some_and(|p| p.is_file()), copy }).collect(),
        settings: d.settings,
    }
}

pub fn save(app: &AppHandle, settings: Settings, start_with_windows: bool) -> Result<()> {
    settings.check()?;
    let start = app.autolaunch();
    if start.is_enabled().unwrap_or(false) != start_with_windows {
        let done = if start_with_windows { start.enable() } else { start.disable() };
        done.map_err(|_| Error::invalid("Windows refused the change to Start with Windows. Check Settings, Apps, Startup in Windows"))?;
    }
    app.state::<App>().backups.book.change(|d: &mut Data| d.settings = settings)?;
    changed(app);
    Ok(())
}

fn changed(app: &AppHandle) {
    let _ = app.emit_to("main", "backup", *app.state::<App>().backups.progress.lock().unwrap());
}

fn progress(app: &AppHandle, now: Option<Progress>) {
    *app.state::<App>().backups.progress.lock().unwrap() = now;
    windows::backing_up(app, now);
    changed(app);
}

/// Runs to the end on the calling thread. The text of an error is ready to be shown.
pub fn run(app: &AppHandle) -> std::result::Result<(), String> {
    let state = app.state::<App>();
    let client = state.client().map_err(|e| e.to_string())?;
    let mut last = Instant::now();
    let result = backup::run(
        &client,
        &state.backups.book,
        Timestamp::now(),
        &mut |p| {
            // Each part of a download is progress, but the screen needs only a few updates a second.
            let small = matches!(p, Progress::Downloading { done, total } if done != 0 && done != total);
            if !small || last.elapsed() > Duration::from_millis(250) {
                last = Instant::now();
                progress(app, Some(p));
            }
        },
        &mut thread::sleep,
    );
    if !state.backups.book.running() {
        progress(app, None);
    }
    match result {
        Ok(copy) => {
            tell(app, "Backup saved and checked", &format!("It is in {}", copy.path.as_deref().and_then(|p| p.parent()).unwrap_or(std::path::Path::new("")).display()));
            Ok(())
        }
        Err(Error::Offline) => Err(backup::offline_reason(&client.host).into()),
        Err(Error::SignedOut) => Err("This computer is signed out of Stratum. Open Stratum and sign in, then retry.".into()),
        Err(e) => Err(e.to_string()),
    }
}

fn tell(app: &AppHandle, title: &str, body: &str) {
    let _ = app.notification().builder().title(title).body(body).show();
}

/// Checks the clock often instead of setting an alarm, so a reminder that passed during sleep appears soon after waking.
pub fn watch(app: &AppHandle) {
    let app = app.clone();
    thread::spawn(move || {
        let mut receipts = Instant::now();
        loop {
            let state = app.state::<App>();
            let d = state.backups.book.data();
            let ready = !state.config().host.is_empty() && !state.capture.recording() && !state.backups.book.running();
            if ready && d.settings.reminder.due(&d.answers, Timestamp::now()) && !state.backups.asking.swap(true, Ordering::SeqCst) {
                let app = app.clone();
                thread::spawn(move || {
                    remind(&app);
                    app.state::<App>().backups.asking.store(false, Ordering::SeqCst);
                    changed(&app);
                });
            }
            if ready && receipts.elapsed() > Duration::from_mins(10) {
                receipts = Instant::now();
                if let Ok(client) = state.client() {
                    backup::send_receipts(&client, &state.backups.book);
                }
            }
            thread::sleep(Duration::from_secs(15));
        }
    });
}

fn remind(app: &AppHandle) {
    let state = app.state::<App>();
    backup::converse(&state.backups.book, &Timestamp::now, &mut |q| ask(app, q, false), &mut || {
        windows::show_main(app);
        let _ = app.emit_to("main", "open", "/settings/backups");
        run(app)
    });
}

/// Shows the real reminder and changes nothing.
pub fn test(app: &AppHandle) -> Result<Answer> {
    let asking = &app.state::<App>().backups.asking;
    if asking.swap(true, Ordering::SeqCst) {
        return Err(Error::invalid("A reminder is already open. Answer it first"));
    }
    let answer = ask(app, &Question::Backup, true);
    asking.store(false, Ordering::SeqCst);
    Ok(answer)
}

/// A native Windows dialog. Closing it, or Escape, means Later, so a backup is never skipped by accident.
fn ask(app: &AppHandle, question: &Question, test: bool) -> Answer {
    // A hidden window that is always on top owns the dialog, so the dialog appears above other programs and does not block Stratum.
    let _ = app.get_webview_window("reminder").map(|w| w.destroy());
    let owner = "about:blank".parse().ok().and_then(|blank| {
        WebviewWindowBuilder::new(app, "reminder", WebviewUrl::External(blank))
            .title("Stratum")
            .visible(false)
            .focused(false)
            .skip_taskbar(true)
            .always_on_top(true)
            .inner_size(1.0, 1.0)
            .build()
            .ok()
    });
    let title = if test { "Stratum backup (test)" } else { "Stratum backup" };
    let dialog = match question {
        Question::Backup => MessageDialog::new()
            .set_level(MessageLevel::Info)
            .set_description("Would you like to back up Stratum to this computer?")
            .set_buttons(MessageButtons::YesNoCancelCustom(YES.into(), LATER.into(), NO.into())),
        Question::Failed(why) => MessageDialog::new()
            .set_level(MessageLevel::Warning)
            .set_description(format!("The backup did not finish. Your earlier backups are safe.\n\n{why}"))
            .set_buttons(MessageButtons::OkCancelCustom(RETRY.into(), LATER.into())),
    };
    let dialog = dialog.set_title(title);
    let answer = match &owner {
        Some(w) => dialog.set_parent(w).show(),
        None => dialog.show(),
    };
    if let Some(w) = owner {
        let _ = w.destroy();
    }
    match answer {
        MessageDialogResult::Custom(b) if b == YES || b == RETRY => Answer::Yes,
        MessageDialogResult::Custom(b) if b == NO => Answer::No,
        _ => Answer::Later,
    }
}

pub fn later(app: &AppHandle) -> Result<()> {
    app.state::<App>().backups.book.change(|d| d.answers.later(&d.settings.reminder, Timestamp::now()))?;
    changed(app);
    Ok(())
}

pub fn choose_folder(app: &AppHandle) -> Option<PathBuf> {
    let now = app.state::<App>().backups.book.data().settings.folder;
    let dialog = FileDialog::new().set_title("Choose where to keep Stratum backups").set_directory(now);
    match app.get_webview_window("main") {
        Some(w) => dialog.set_parent(&w).pick_folder(),
        None => dialog.pick_folder(),
    }
}

/// Closing the window keeps the app near the clock while something still needs it.
pub fn stays(app: &AppHandle) -> bool {
    let state = app.state::<App>();
    let needed = state.backups.book.running() || (state.backups.book.data().settings.reminder.enabled && !state.config().host.is_empty());
    if needed && !state.config().told_about_tray {
        tell(app, "Stratum is still running", "It waits near the clock so that it can remind you to back up. To close it, right-click its icon and choose Quit.");
        let _ = state.change(|c| c.told_about_tray = true);
    }
    needed
}
