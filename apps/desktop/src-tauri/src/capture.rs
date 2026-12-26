//! One recording at a time: a thread that owns the devices, a thread for live clips, and one for uploads.
use crate::{
    audio::{self, Event},
    state::App,
    windows,
};
use capture_core::{
    Error, Result,
    api::Client,
    recorder::{FLOOR, Input, LiveClip, Recorder, SPOOL_LIMIT, WARN},
    spool::{Entry, Store, Track},
    upload::Sender as Upload,
};
use serde::Serialize;
use std::{
    collections::HashSet,
    sync::{
        Arc, Mutex,
        mpsc::{RecvTimeoutError, SyncSender, sync_channel},
    },
    thread,
    time::{Duration, Instant},
};
use tauri::{AppHandle, Emitter, Manager};

#[derive(Clone, Copy, Default, Serialize)]
pub struct Levels {
    pub microphone: f32,
    pub loopback: f32,
}

#[derive(Clone, Serialize)]
pub struct Status {
    pub state: &'static str,
    pub meeting_id: Option<String>,
    pub elapsed_ms: u64,
    pub pending_bytes: u64,
    pub uploaded_bytes: u64,
    pub free_disk_bytes: u64,
    pub low_disk: bool,
    pub message: Option<String>,
    pub levels: Levels,
}
impl Default for Status {
    fn default() -> Self {
        Self { state: "idle", meeting_id: None, elapsed_ms: 0, pending_bytes: 0, uploaded_bytes: 0, free_disk_bytes: 0, low_disk: false, message: None, levels: Levels::default() }
    }
}

enum Order {
    Pause,
    Resume,
    Stop,
}

#[derive(Default)]
pub struct Capture {
    status: Mutex<Status>,
    orders: Mutex<Option<SyncSender<Order>>>,
    busy: Mutex<HashSet<String>>,
}

impl Capture {
    pub fn status(&self) -> Status {
        self.status.lock().unwrap().clone()
    }
    pub fn recording(&self) -> bool {
        matches!(self.status().state, "recording" | "paused" | "finishing")
    }
    /// Being recorded or uploaded now.
    pub fn uses(&self, upload_key: &str) -> bool {
        self.busy.lock().unwrap().contains(upload_key)
    }
    fn order(&self, order: Order) -> Result<()> {
        let sent = self.orders.lock().unwrap().as_ref().is_some_and(|o| o.send(order).is_ok());
        if sent { Ok(()) } else { Err(Error::invalid("Nothing is being recorded")) }
    }
    pub fn pause(&self) -> Result<()> {
        self.order(Order::Pause)
    }
    pub fn resume(&self) -> Result<()> {
        self.order(Order::Resume)
    }
    pub fn stop(&self) -> Result<()> {
        self.order(Order::Stop)
    }
    fn set(&self, app: &AppHandle, edit: impl FnOnce(&mut Status)) {
        let (before, now) = {
            let mut s = self.status.lock().unwrap();
            let before = s.state;
            edit(&mut s);
            (before, s.clone())
        };
        if before != now.state {
            windows::indicate(app, now.state);
        }
        let _ = app.emit("capture", now);
    }
}

pub fn announce(app: &AppHandle) {
    app.state::<App>().capture.set(app, |_| {});
}

pub fn start(app: &AppHandle, meeting: &str, microphone: Option<String>, loopback: Option<String>) -> Result<()> {
    let state = app.state::<App>();
    let client = state.client()?;
    let mut orders = state.capture.orders.lock().unwrap();
    if orders.is_some() {
        return Err(Error::invalid("A recording is already running"));
    }
    // The server checks the meeting's capture setting and recorded permission before any device opens.
    let session = client.capture_session(meeting)?;
    let (sound, sounds) = sync_channel::<Event>(1024);
    let mut lines = Vec::new();
    for (track, id) in [(Track::Microphone, microphone), (Track::Loopback, loopback)] {
        if let Some(id) = id {
            let open = audio::open(track, Some(&id), None, sound.clone())?;
            lines.push(Line { track, id, format: (open.sample_rate, open.channels), stream: Some(open.stream), retry: Instant::now() });
        }
    }
    let inputs: Vec<_> = lines.iter().map(|l| Input { track: l.track, sample_rate: l.format.0, channels: l.format.1 }).collect();
    let recorder = Recorder::start(state.store.clone(), &client.host, meeting, &inputs, session.live, Instant::now())?;
    state.capture.busy.lock().unwrap().extend(recorder.entries().iter().map(|e| e.meta.upload_key.clone()));
    let (order, incoming) = sync_channel(8);
    *orders = Some(order);
    drop(orders);
    let note = (!session.live && session.live_reason != "Recording only").then_some(session.live_reason);
    state.capture.set(app, |s| *s = Status { state: "recording", meeting_id: Some(meeting.into()), message: note, ..Status::default() });

    let live = session.live.then(|| live_sender(client, meeting.to_owned()));
    let app = app.clone();
    thread::spawn(move || run(&app, recorder, lines, &sounds, &sound, &incoming, live.as_ref()));
    Ok(())
}

struct Line {
    track: Track,
    id: String,
    format: (u32, u16),
    stream: Option<cpal::Stream>,
    retry: Instant,
}

/// Live clips are a convenience. When the server falls behind they are dropped, and the whole recording is transcribed later.
fn live_sender(client: Arc<Client>, meeting: String) -> SyncSender<LiveClip> {
    let (tx, rx) = sync_channel::<LiveClip>(4);
    thread::spawn(move || rx.into_iter().for_each(|clip| drop(client.live_audio(&meeting, &clip))));
    tx
}

fn run(
    app: &AppHandle,
    mut recorder: Recorder,
    mut lines: Vec<Line>,
    sounds: &std::sync::mpsc::Receiver<Event>,
    sound: &SyncSender<Event>,
    orders: &std::sync::mpsc::Receiver<Order>,
    live: Option<&SyncSender<LiveClip>>,
) {
    let state = app.state::<App>();
    let capture = &state.capture;
    let running = Arc::new(Mutex::new(true));
    let early = upload_while_recording(app, &recorder, running.clone());
    let (mut shown, mut checked, mut ending) = (Instant::now(), Instant::now(), None::<String>);
    let mut free = state.store.free_space();
    let waiting = state.store.used();
    let mut stop = false;
    let mut failure: Option<Error> = None;
    while !stop && failure.is_none() {
        let step = (|| -> Result<()> {
            match sounds.recv_timeout(Duration::from_millis(50)) {
                Ok(Event::Sound { track, samples, at }) => recorder.push(track, &samples, at)?,
                Ok(Event::Lost { track }) => {
                    for l in lines.iter_mut().filter(|l| l.track == track) {
                        l.stream = None;
                    }
                }
                Err(RecvTimeoutError::Timeout | RecvTimeoutError::Disconnected) => {}
            }
            let now = Instant::now();
            while let Ok(order) = orders.try_recv() {
                match order {
                    Order::Pause if !recorder.paused() => {
                        recorder.pause(now)?;
                        // Closing the devices also turns off Windows' own microphone indicator.
                        lines.iter_mut().for_each(|l| l.stream = None);
                    }
                    Order::Resume if recorder.paused() => {
                        lines.iter_mut().for_each(|l| l.retry = now);
                        reopen(&mut lines, sound, now);
                        recorder.resume(Instant::now());
                    }
                    Order::Stop => stop = true,
                    _ => {}
                }
            }
            if shown.elapsed() < Duration::from_millis(250) {
                return Ok(());
            }
            shown = now;
            if !recorder.paused() {
                reopen(&mut lines, sound, now);
            }
            for clip in recorder.tick(now)? {
                if let Some(live) = live {
                    let _ = live.try_send(clip);
                }
            }
            if checked.elapsed() > Duration::from_secs(5) {
                (checked, free) = (now, state.store.free_space());
                let reason = if free < FLOOR {
                    Some("Recording stopped because the disk is almost full. What was recorded is safe")
                } else if waiting + recorder.bytes() > SPOOL_LIMIT {
                    Some("Recording stopped because too much is waiting to upload. What was recorded is safe")
                } else if recorder.full() {
                    Some("Recording stopped at the longest length that one file can hold. Start another to continue")
                } else {
                    None
                };
                if let Some(reason) = reason {
                    (ending, stop) = (Some(reason.into()), true);
                }
            }
            let missing: Vec<_> = lines.iter().filter(|l| l.stream.is_none()).map(|l| if l.track == Track::Microphone { "microphone" } else { "call audio" }).collect();
            capture.set(app, |s| {
                s.state = if recorder.paused() { "paused" } else { "recording" };
                s.elapsed_ms = recorder.elapsed(now).as_millis() as u64;
                s.pending_bytes = recorder.bytes().saturating_sub(s.uploaded_bytes);
                (s.free_disk_bytes, s.low_disk) = (free, free < WARN);
                s.levels = Levels { microphone: recorder.level(Track::Microphone), loopback: recorder.level(Track::Loopback) };
                if !recorder.paused() && !missing.is_empty() {
                    s.message = Some(format!("The {} device was lost. Stratum is trying to open it again and records silence until then", missing.join(" and ")));
                } else if s.message.as_deref().is_some_and(|m| m.contains("device was lost")) {
                    s.message = None;
                }
            });
            Ok(())
        })();
        failure = step.err();
    }
    drop(lines);
    capture.set(app, |s| (s.state, s.levels) = ("finishing", Levels::default()));
    // Sound that arrived before Stop still belongs to the recording.
    while let Ok(Event::Sound { track, samples, at }) = sounds.try_recv() {
        if recorder.push(track, &samples, at).is_err() {
            break;
        }
    }
    *running.lock().unwrap() = false;
    let _ = early.join();
    let entries = recorder.entries();
    let result = recorder.stop(Instant::now());
    *capture.orders.lock().unwrap() = None;
    let error = failure.or(result.as_ref().err().map(|e| Error::invalid(e.to_string())));
    let finished = match result {
        Ok((done, clips)) => {
            if let Some(live) = live {
                clips.into_iter().for_each(|c| drop(live.try_send(c)));
            }
            done
        }
        Err(_) => entries,
    };
    if let Some(e) = error {
        for entry in &finished {
            capture.busy.lock().unwrap().remove(&entry.meta.upload_key);
        }
        capture.set(app, |s| (s.state, s.message) = ("failed", Some(format!("{e}. What was recorded until then is on this computer and can be uploaded below"))));
        return;
    }
    capture.set(app, |s| (s.state, s.message) = ("uploading", ending));
    send(app, finished);
}

fn reopen(lines: &mut [Line], sound: &SyncSender<Event>, now: Instant) {
    for l in lines.iter_mut().filter(|l| l.stream.is_none() && l.retry <= now) {
        l.retry = now + Duration::from_secs(3);
        l.stream = audio::open(l.track, Some(&l.id), Some(l.format), sound.clone()).ok().map(|o| o.stream);
    }
}

/// Parts go to the server while recording continues, so little is left to send at the end. Local copies stay until the final receipt.
fn upload_while_recording(app: &AppHandle, recorder: &Recorder, running: Arc<Mutex<bool>>) -> thread::JoinHandle<()> {
    let (app, entries) = (app.clone(), recorder.entries());
    thread::spawn(move || {
        let state = app.state::<App>();
        let Ok(client) = state.client() else { return };
        let mut uploads: Vec<_> = entries.into_iter().map(Upload::new).collect();
        while *running.lock().unwrap() {
            for u in &mut uploads {
                let _ = u.send_parts(&client, &state.store, |_| {});
            }
            let total = uploads.iter().map(|u| u.sent_bytes).sum();
            state.capture.set(&app, |s| s.uploaded_bytes = total);
            for _ in 0..20 {
                if !*running.lock().unwrap() {
                    return;
                }
                thread::sleep(Duration::from_millis(100));
            }
        }
    })
}

/// Continue an upload that was interrupted, or finish a recording that a crash cut short.
pub fn upload(app: &AppHandle, entry: Entry) -> Result<()> {
    let state = app.state::<App>();
    if !state.capture.busy.lock().unwrap().insert(entry.meta.upload_key.clone()) {
        return Err(Error::invalid("This recording is already uploading"));
    }
    let app = app.clone();
    thread::spawn(move || send(&app, vec![entry]));
    Ok(())
}

/// At start and after sign-in, recordings that ended normally continue uploading by themselves.
pub fn resume_finished(app: &AppHandle) {
    let state = app.state::<App>();
    let Ok(client) = state.client() else { return };
    if client.signed_in() {
        for e in state.store.list().into_iter().filter(|e| e.meta.complete && e.meta.host == client.host) {
            let _ = upload(app, e);
        }
    }
}

fn send(app: &AppHandle, entries: Vec<Entry>) {
    let state = app.state::<App>();
    let store: &Store = &state.store;
    let mut waiting: Vec<_> = entries.into_iter().map(Upload::new).collect();
    let mut wait = Duration::from_secs(2);
    while !waiting.is_empty() {
        let mut later = Vec::new();
        for mut u in waiting {
            let key = u.entry.meta.upload_key.clone();
            let total = store.bytes(&u.entry);
            show(app, |s| s.state = "uploading");
            let result = state.client().and_then(|c| u.finish(&c, store, |sent| show(app, |s| (s.uploaded_bytes, s.pending_bytes) = (sent, total.saturating_sub(sent)))));
            match result {
                Ok(()) => {
                    state.capture.busy.lock().unwrap().remove(&key);
                    wait = Duration::from_secs(2);
                }
                Err(e) if e.retryable() => {
                    // Not "uploading": the person can start another recording while the server is away.
                    show(app, |s| (s.state, s.message) = ("idle", Some(format!("{e}. The recording is encrypted on this computer and uploads by itself when the server answers"))));
                    later.push(u);
                }
                Err(e) => {
                    state.capture.busy.lock().unwrap().remove(&key);
                    show(app, |s| (s.state, s.message) = ("failed", Some(e.to_string())));
                }
            }
        }
        waiting = later;
        if !waiting.is_empty() {
            thread::sleep(wait);
            wait = (wait * 2).min(Duration::from_secs(120));
        }
    }
    show(app, |s| {
        if s.state != "failed" {
            *s = Status { message: Some("Recording stored on the server and removed from this computer".into()), ..Status::default() };
        }
    });
}

/// Upload progress must never cover the state of a recording that is running.
fn show(app: &AppHandle, edit: impl FnOnce(&mut Status)) {
    let state = app.state::<App>();
    if state.capture.orders.lock().unwrap().is_none() {
        state.capture.set(app, edit);
    }
}
