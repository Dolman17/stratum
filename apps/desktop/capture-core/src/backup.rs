//! Copies of the server's encrypted backups on this computer. The archive stays encrypted: this app never has the key that opens it.
use crate::{
    Error, Result,
    api::{Archive, Client},
    reminder::{Answers, Reminder, recent},
    spool::hex,
};
use jiff::Timestamp;
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{ErrorKind, Read, Write},
    net::ToSocketAddrs,
    path::{Path, PathBuf},
    sync::{
        Mutex,
        atomic::{AtomicBool, Ordering},
    },
    time::{Duration, Instant},
};

/// Bytes in one request. A dropped connection loses at most this much, and each request checks the sign-in again.
pub const PART: u64 = 8 * 1024 * 1024;
/// Space left free on the disk after a download.
const SPARE: u64 = 512 * 1024 * 1024;
const POLL: Duration = Duration::from_secs(2);

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Settings {
    pub reminder: Reminder,
    pub folder: PathBuf,
    /// Keep this many downloaded backups. Nothing is ever removed while this is empty.
    #[serde(default)]
    pub keep: Option<u32>,
}
impl Settings {
    pub fn check(&self) -> Result<()> {
        self.reminder.check()?;
        if self.keep.is_some_and(|n| !(1..=1000).contains(&n)) {
            return Err(Error::invalid("Keep between 1 and 1000 backups"));
        }
        folder_ready(&self.folder)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Outcome {
    /// The whole file is here and has the hash that the server recorded.
    Verified,
    Failed,
    /// It was verified once, but no longer matches.
    Damaged,
    /// Removed under the limit that the person set.
    Removed,
}

/// One attempt, kept as history.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Copy {
    pub id: String,
    pub host: String,
    pub outcome: Outcome,
    pub at: Timestamp,
    pub backup_id: Option<String>,
    pub path: Option<PathBuf>,
    pub size: Option<u64>,
    pub sha256: Option<String>,
    pub verified_at: Option<Timestamp>,
    pub message: Option<String>,
    /// The server has recorded this outcome.
    pub reported: bool,
}

/// A download that stopped partway.
#[derive(Clone, Debug, Serialize, Deserialize)]
struct Unfinished {
    host: String,
    archive: Archive,
    folder: PathBuf,
    made: Timestamp,
}
impl Unfinished {
    fn file(&self) -> PathBuf {
        self.folder.join(format!("{}.part", self.archive.filename))
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Data {
    pub settings: Settings,
    #[serde(default)]
    pub answers: Answers,
    #[serde(default)]
    pub copies: Vec<Copy>,
    #[serde(default)]
    unfinished: Option<Unfinished>,
}
impl Data {
    /// The newest backup that is complete and, as far as is known, undamaged.
    pub fn last_success(&self) -> Option<&Copy> {
        self.copies.iter().rev().find(|c| c.outcome == Outcome::Verified)
    }
    pub fn last_verified(&self) -> Option<Timestamp> {
        self.copies.iter().filter(|c| c.outcome == Outcome::Verified).filter_map(|c| c.verified_at).max()
    }
}

/// Settings, answers and history in one file. It holds no client data and nothing secret.
pub struct Book {
    file: PathBuf,
    data: Mutex<Data>,
    running: AtomicBool,
}

impl Book {
    pub fn open(file: PathBuf, folder: PathBuf) -> Self {
        let raw = fs::read(&file).ok();
        let data = raw.as_deref().and_then(|b| serde_json::from_slice(b).ok()).unwrap_or_else(|| {
            if raw.is_some() {
                let _ = fs::rename(&file, file.with_extension("damaged"));
            }
            Data { settings: Settings { reminder: Reminder::default(), folder, keep: None }, answers: Answers::default(), copies: vec![], unfinished: None }
        });
        Self { file, data: Mutex::new(data), running: AtomicBool::new(false) }
    }

    pub fn data(&self) -> Data {
        self.data.lock().unwrap().clone()
    }

    pub fn change(&self, edit: impl FnOnce(&mut Data)) -> Result<()> {
        let mut data = self.data.lock().unwrap();
        let mut next = data.clone();
        edit(&mut next);
        if let Some(dir) = self.file.parent() {
            fs::create_dir_all(dir).map_err(disk)?;
        }
        let temporary = self.file.with_extension("part");
        fs::write(&temporary, serde_json::to_vec_pretty(&next).map_err(|_| Error::invalid("The backup settings could not be saved"))?).map_err(disk)?;
        fs::rename(temporary, &self.file).map_err(disk)?;
        *data = next;
        Ok(())
    }

    /// Hold this while a backup runs or is checked. A second one is refused.
    pub fn begin(&self) -> Result<Running<'_>> {
        if self.running.swap(true, Ordering::SeqCst) { Err(Error::invalid("A backup is already running")) } else { Ok(Running(&self.running)) }
    }

    pub fn running(&self) -> bool {
        self.running.load(Ordering::SeqCst)
    }
}

pub struct Running<'a>(&'a AtomicBool);
impl Drop for Running<'_> {
    fn drop(&mut self) {
        self.0.store(false, Ordering::SeqCst);
    }
}

#[derive(Clone, Copy, Debug, Serialize)]
#[serde(tag = "step", rename_all = "lowercase")]
pub enum Progress {
    /// The server is making the backup.
    Preparing,
    Downloading {
        done: u64,
        total: u64,
    },
    /// The finished file is read back from the disk and compared.
    Checking,
}

fn disk(e: std::io::Error) -> Error {
    match e.kind() {
        ErrorKind::StorageFull => Error::invalid("This computer's disk is full. Free some space, or choose another folder"),
        _ => Error::invalid(format!("This computer could not read or write the backup: {e}")),
    }
}

/// Make the folder if needed, and prove that it can be written to.
pub fn folder_ready(folder: &Path) -> Result<()> {
    let refuse = || Error::invalid(format!("Stratum cannot save to {}. Check that the drive is connected, or choose another folder", folder.display()));
    if !folder.is_absolute() {
        return Err(refuse());
    }
    fs::create_dir_all(folder).map_err(|_| refuse())?;
    let probe = folder.join(format!(".stratum-{}", uuid::Uuid::new_v4().simple()));
    fs::write(&probe, b"").map_err(|_| refuse())?;
    fs::remove_file(&probe).map_err(|_| refuse())
}

/// Make a backup on the server, bring it here and check it. Only a file that matches gets its final name.
pub fn run(client: &Client, book: &Book, now: Timestamp, seen: &mut dyn FnMut(Progress), pause: &mut dyn FnMut(Duration)) -> Result<Copy> {
    let _held = book.begin()?;
    let started = Instant::now();
    let mut copy = Copy {
        id: uuid::Uuid::new_v4().to_string(),
        host: client.host.clone(),
        outcome: Outcome::Failed,
        at: now,
        backup_id: None,
        path: None,
        size: None,
        sha256: None,
        verified_at: None,
        message: None,
        reported: false,
    };
    match fetch(client, book, now, &mut copy, seen, pause) {
        Ok(path) => {
            let now = now + jiff::SignedDuration::from_secs(started.elapsed().as_secs() as i64);
            (copy.outcome, copy.path, copy.verified_at) = (Outcome::Verified, Some(path), Some(now));
            book.change(|d| {
                d.copies.push(copy.clone());
                d.unfinished = None;
                d.answers.finished(&d.settings.reminder, now);
            })?;
            tidy(book);
            send_receipts(client, book);
            Ok(copy)
        }
        Err(e) => {
            copy.message = Some(e.to_string());
            let _ = book.change(|d| {
                d.copies.push(copy);
                // Failures are only a record, so old ones can go. Entries for real files always stay.
                let mut extra = d.copies.iter().filter(|c| c.outcome == Outcome::Failed).count().saturating_sub(50);
                d.copies.retain(|c| {
                    c.outcome != Outcome::Failed || extra == 0 || {
                        extra -= 1;
                        false
                    }
                });
            });
            send_receipts(client, book);
            Err(e)
        }
    }
}

fn fetch(client: &Client, book: &Book, now: Timestamp, copy: &mut Copy, seen: &mut dyn FnMut(Progress), pause: &mut dyn FnMut(Duration)) -> Result<PathBuf> {
    seen(Progress::Preparing);
    let data = book.data();
    let folder = data.settings.folder;
    folder_ready(&folder)?;
    let work = match data.unfinished {
        Some(u) if u.host == client.host && u.folder == folder && recent(u.made, now) => u,
        old => {
            if let Some(old) = old {
                abandon(book, &old)?;
            }
            let u = Unfinished { host: client.host.clone(), archive: prepare(client, pause)?, folder: folder.clone(), made: now };
            book.change(|d| d.unfinished = Some(u.clone()))?;
            u
        }
    };
    let a = &work.archive;
    (copy.backup_id, copy.size, copy.sha256) = (Some(a.id.clone()), Some(a.size), Some(a.sha256.clone()));
    let part = work.file();
    match download(client, a, &part, seen, pause) {
        Err(e @ Error::Api { status: 404 | 410, .. }) => {
            abandon(book, &work)?;
            return Err(e);
        }
        other => other?,
    }
    seen(Progress::Checking);
    if hash(&part)? != a.sha256 {
        abandon(book, &work)?;
        return Err(Error::invalid("The downloaded file does not match the backup on the server, so it was not kept. Try again"));
    }
    let target = free_name(&folder, &a.filename);
    fs::rename(&part, &target).map_err(disk)?;
    Ok(target)
}

/// Forget an unfinished download. The temporary file was never a backup.
fn abandon(book: &Book, u: &Unfinished) -> Result<()> {
    let _ = fs::remove_file(u.file());
    book.change(|d| d.unfinished = None)
}

fn prepare(client: &Client, pause: &mut dyn FnMut(Duration)) -> Result<Archive> {
    let job = client.request_backup()?;
    let (mut lost, mut queued) = (0, 0);
    loop {
        match client.backup_state(&job) {
            Ok(s) => {
                lost = 0;
                match (s.status.as_str(), s.backup) {
                    ("succeeded", Some(a)) if safe_name(&a.filename) => return Ok(a),
                    ("succeeded", _) => return Err(Error::invalid("The server sent a backup that this app does not recognise. Update the Windows app")),
                    ("failed", _) => return Err(Error::invalid(format!("The server could not make the backup: {}", s.error.unwrap_or_else(|| "no reason given".into())))),
                    ("queued", _) => queued += 1,
                    _ => {}
                }
                if queued > 600 {
                    return Err(Error::invalid("The server has not started the backup after 20 minutes. In Stratum, look at Settings, Background work"));
                }
            }
            // The server goes on making the backup during a short break in the connection.
            Err(e) if e.retryable() && lost < 10 => lost += 1,
            Err(e) => return Err(e),
        }
        pause(POLL);
    }
}

/// Names come from the server and become file names here, so only Stratum's own pattern is accepted.
fn safe_name(name: &str) -> bool {
    name.strip_prefix("stratum-").and_then(|n| n.strip_suffix(".tar")).is_some_and(|n| {
        let stamp = n.strip_suffix("-computer").unwrap_or(n);
        stamp.len() == 16
            && stamp.bytes().enumerate().all(|(i, b)| {
                if i == 8 {
                    b == b'T'
                } else if i == 15 {
                    b == b'Z'
                } else {
                    b.is_ascii_digit()
                }
            })
    })
}

fn free_name(folder: &Path, name: &str) -> PathBuf {
    let stem = name.trim_end_matches(".tar");
    let mut names = std::iter::once(name.to_owned()).chain((2..).map(|n| format!("{stem}-{n}.tar"))).map(|n| folder.join(n));
    names.find(|p| fs::symlink_metadata(p).is_err()).expect("there is always another number")
}

fn download(client: &Client, a: &Archive, part: &Path, seen: &mut dyn FnMut(Progress), pause: &mut dyn FnMut(Duration)) -> Result<()> {
    let mut done = fs::metadata(part).map_or(0, |m| m.len());
    if done > a.size {
        fs::remove_file(part).map_err(disk)?;
        done = 0;
    }
    let free = fs4::available_space(part.parent().unwrap_or(part)).map_err(disk)?;
    let need = (a.size - done).saturating_add(SPARE);
    if free < need {
        return Err(Error::invalid(format!(
            "There is not enough space for this backup. It needs {} free, and the drive has {}. Free some space, or choose another folder",
            size(need),
            size(free)
        )));
    }
    let mut file = fs::OpenOptions::new().append(true).create(true).open(part).map_err(disk)?;
    seen(Progress::Downloading { done, total: a.size });
    let mut tries = 0;
    while done < a.size {
        let end = a.size.min(done + PART);
        match client.backup_part(&a.id, done, end) {
            Ok(data) => {
                file.write_all(&data).map_err(disk)?;
                (done, tries) = (end, 0);
                seen(Progress::Downloading { done, total: a.size });
            }
            Err(e) if e.retryable() && tries < 4 => {
                tries += 1;
                pause(Duration::from_secs(1 << tries));
            }
            Err(e) => {
                // What has arrived is kept for the next attempt.
                file.sync_all().map_err(disk)?;
                return Err(e);
            }
        }
    }
    file.sync_all().map_err(disk)
}

fn size(bytes: u64) -> String {
    format!("{:.1} GB", bytes as f64 / 1e9)
}

fn hash(file: &Path) -> Result<String> {
    let mut file = fs::File::open(file).map_err(disk)?;
    let (mut sum, mut block) = (Sha256::new(), vec![0; 1 << 20]);
    loop {
        match file.read(&mut block).map_err(disk)? {
            0 => return Ok(hex(&sum.finalize())),
            n => sum.update(&block[..n]),
        }
    }
}

/// Apply the limit, if there is one. It touches only verified files that Stratum put in the current folder.
fn tidy(book: &Book) {
    let data = book.data();
    let Some(keep) = data.settings.keep else { return };
    let mine = |c: &&Copy| c.outcome == Outcome::Verified && c.path.as_ref().is_some_and(|p| p.parent() == Some(&data.settings.folder) && p.is_file());
    let old: Vec<_> = data.copies.iter().rev().filter(mine).skip(keep.max(1) as usize).collect();
    for c in old {
        if c.path.as_ref().is_some_and(|p| fs::remove_file(p).is_ok()) {
            let _ = book.change(|d| {
                if let Some(x) = d.copies.iter_mut().find(|x| x.id == c.id) {
                    (x.outcome, x.message) = (Outcome::Removed, Some(format!("Removed because you keep the newest {keep}")));
                }
            });
        }
    }
}

/// Read a saved backup again and compare it with the hash from the server. This works without a connection.
pub fn check(book: &Book, id: &str, now: Timestamp) -> Result<()> {
    let _held = book.begin()?;
    let data = book.data();
    let found = data.copies.iter().find(|c| c.id == id && matches!(c.outcome, Outcome::Verified | Outcome::Damaged));
    let (Some(path), Some(sum)) = found.map_or((None, None), |c| (c.path.as_ref(), c.sha256.as_ref())) else { return Err(Error::invalid("That backup is no longer listed")) };
    if !path.is_file() {
        return Err(Error::invalid(format!("The file is not at {}. It may have been moved, or its drive is not connected", path.display())));
    }
    let good = hash(path)? == *sum;
    book.change(|d| {
        if let Some(c) = d.copies.iter_mut().find(|c| c.id == id) {
            if good {
                (c.outcome, c.verified_at, c.message) = (Outcome::Verified, Some(now), None);
            } else {
                (c.outcome, c.message) = (Outcome::Damaged, Some("The file has changed since it was downloaded".into()));
            }
        }
    })?;
    if good { Ok(()) } else { Err(Error::invalid("This backup file is damaged. Do not rely on it. Make a new backup")) }
}

/// Tell the server about outcomes that it has not recorded yet. Failure is fine: they are sent next time.
pub fn send_receipts(client: &Client, book: &Book) {
    for c in book.data().copies.iter().filter(|c| !c.reported && c.host == client.host) {
        let Some(backup) = &c.backup_id else { continue };
        let good = c.outcome != Outcome::Failed;
        match client.backup_receipt(backup, good, c.sha256.as_deref(), c.message.as_deref()) {
            // An answer other than success will not change later, so it is not asked again.
            Err(e) if e.retryable() || matches!(e, Error::SignedOut) => return,
            _ => drop(book.change(|d| d.copies.iter_mut().filter(|x| x.id == c.id).for_each(|x| x.reported = true))),
        }
    }
}

pub enum Question<'a> {
    Backup,
    /// The attempt failed for this reason. Yes means try again.
    Failed(&'a str),
}
#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Answer {
    Yes,
    Later,
    No,
}

/// One reminder from the question to its outcome. If the app ends partway, nothing is recorded and the reminder comes back.
pub fn converse(book: &Book, now: &dyn Fn() -> Timestamp, ask: &mut dyn FnMut(&Question) -> Answer, back_up: &mut dyn FnMut() -> std::result::Result<(), String>) {
    let mut answer = ask(&Question::Backup);
    while answer == Answer::Yes {
        match back_up() {
            Ok(()) => return,
            Err(why) => answer = ask(&Question::Failed(&why)),
        }
    }
    let _ = book.change(|d| match answer {
        Answer::No => d.answers.skip(&d.settings.reminder, now()),
        _ => d.answers.later(&d.settings.reminder, now()),
    });
}

/// Tailscale gives the server its name, so a name that cannot be found points to Tailscale rather than to the server.
pub fn offline_reason(host: &str) -> &'static str {
    let found = url::Url::parse(host)
        .ok()
        .and_then(|u| Some((u.host_str()?.to_owned(), u.port_or_known_default()?)))
        .is_some_and(|h| h.to_socket_addrs().is_ok_and(|mut a| a.next().is_some()));
    if found {
        "The Stratum server did not answer. Check that the server is switched on and that Tailscale is connected on both computers."
    } else {
        "This computer cannot find the Stratum server. Tailscale is probably disconnected. Open Tailscale from the icons near the clock and connect, then retry."
    }
}
