//! The backup engine against a real HTTP server on this computer that can drop, spoil or refuse a download.
use capture_core::{
    Error, Result,
    api::{Client, Vault},
    backup::{Book, Outcome, Progress, check, folder_ready, offline_reason, run, send_receipts},
    spool::hex,
};
use jiff::{Timestamp, ToSpan};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::{BufRead, BufReader, Read, Write},
    net::TcpListener,
    path::PathBuf,
    sync::{Arc, Mutex},
    thread,
};

struct Token;
impl Vault for Token {
    fn read(&self, _: &str) -> Option<String> {
        Some("refresh".into())
    }
    fn write(&self, _: &str, _: &str) -> Result<()> {
        Ok(())
    }
    fn forget(&self, _: &str) {}
}

/// What the server does, and what it was asked.
struct Plan {
    data: Vec<u8>,
    name: String,
    claimed_size: Option<u64>,
    /// Parts that can be sent before every connection is cut.
    parts_left: usize,
    spoil: bool,
    job_error: Option<&'static str>,
    refuse: Option<(u16, &'static str)>,
    gone: bool,
    asked: Vec<String>,
    receipts: Vec<serde_json::Value>,
    made: usize,
}

struct Setup {
    plan: Arc<Mutex<Plan>>,
    client: Client,
    book: Book,
    dir: tempfile::TempDir,
}

const BIG: usize = 20 * 1024 * 1024;

fn setup(size: usize) -> Setup {
    let data: Vec<u8> = (0..size).map(|i| (i * 31 % 251) as u8).collect();
    let plan = Arc::new(Mutex::new(Plan {
        data,
        name: "stratum-20260115T090000Z-computer.tar".into(),
        claimed_size: None,
        parts_left: usize::MAX,
        spoil: false,
        job_error: None,
        refuse: None,
        gone: false,
        asked: vec![],
        receipts: vec![],
        made: 0,
    }));
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let host = format!("http://{}", listener.local_addr().unwrap());
    let shared = plan.clone();
    thread::spawn(move || {
        for stream in listener.incoming().flatten() {
            let plan = shared.clone();
            thread::spawn(move || serve(stream, &plan));
        }
    });
    let dir = tempfile::tempdir().unwrap();
    let book = Book::open(dir.path().join("config/backups.json"), dir.path().join("Documents/Stratum/Backups"));
    Setup { plan, client: Client::new(&host, Box::new(Token)), book, dir }
}

fn serve(stream: std::net::TcpStream, plan: &Mutex<Plan>) {
    let mut reader = BufReader::new(stream.try_clone().unwrap());
    let mut out = stream;
    loop {
        let mut first = String::new();
        if reader.read_line(&mut first).unwrap_or(0) == 0 {
            return;
        }
        let (mut length, mut range) = (0usize, None);
        loop {
            let mut line = String::new();
            reader.read_line(&mut line).unwrap();
            let line = line.trim().to_ascii_lowercase();
            if line.is_empty() {
                break;
            }
            if let Some(v) = line.strip_prefix("content-length: ") {
                length = v.parse().unwrap();
            }
            if let Some(v) = line.strip_prefix("range: bytes=") {
                let (a, b) = v.split_once('-').unwrap();
                range = Some((a.parse::<usize>().unwrap(), b.parse::<usize>().unwrap()));
            }
        }
        let mut body = vec![0; length];
        reader.read_exact(&mut body).unwrap();
        let path = first.split(' ').nth(1).unwrap().trim_start_matches("/api/v1").to_owned();
        let mut p = plan.lock().unwrap();
        let mut reply = |status: u16, body: &[u8]| {
            let _ = write!(out, "HTTP/1.1 {status} X\r\nContent-Length: {}\r\n\r\n", body.len()).and_then(|()| out.write_all(body));
        };
        if path == "/auth/refresh" {
            reply(200, br#"{"access_token":"a","refresh_token":"r","expires_in":900}"#);
            continue;
        }
        p.asked.push(format!("{} {path}", first.split(' ').next().unwrap()));
        if let Some((status, message)) = p.refuse {
            reply(status, format!(r#"{{"code":"forbidden","message":"{message}"}}"#).as_bytes());
        } else if path == "/ops/backups/copies" {
            p.made += 1;
            reply(202, br#"{"job_id":"11111111-1111-4111-8111-111111111111","joined":false}"#);
        } else if path.starts_with("/ops/backups/copies/") {
            let answer = match p.job_error {
                Some(e) => serde_json::json!({ "status": "failed", "error": e, "backup": null }),
                None => serde_json::json!({ "status": "succeeded", "error": null, "backup": {
                    "id": "22222222-2222-4222-8222-222222222222", "filename": p.name, "size": p.claimed_size.unwrap_or(p.data.len() as u64), "sha256": hex(&Sha256::digest(&p.data)) } }),
            };
            reply(200, answer.to_string().as_bytes());
        } else if path.ends_with("/archive") {
            if p.gone {
                reply(410, br#"{"code":"backup_gone","message":"That backup is no longer on the server. Make a new one"}"#);
                continue;
            }
            let (a, b) = range.expect("a download always asks for one part");
            let mut part = p.data[a..=b].to_vec();
            if p.spoil {
                part[0] ^= 1;
            }
            if p.parts_left == 0 {
                // Cut the connection in the middle of the part.
                let _ = write!(out, "HTTP/1.1 206 X\r\nContent-Length: {}\r\n\r\n", part.len()).and_then(|()| out.write_all(&part[..part.len() / 2]));
                let _ = out.shutdown(std::net::Shutdown::Both);
                return;
            }
            p.parts_left -= 1;
            reply(206, &part);
        } else if path.ends_with("/receipt") {
            p.receipts.push(serde_json::from_slice(&body).unwrap());
            reply(204, b"");
        } else {
            reply(404, b"{}");
        }
    }
}

impl Setup {
    fn go(&self) -> Result<PathBuf> {
        self.at(Timestamp::now(), &mut |_| {})
    }
    fn at(&self, now: Timestamp, seen: &mut dyn FnMut(Progress)) -> Result<PathBuf> {
        run(&self.client, &self.book, now, seen, &mut |_| {}).map(|c| c.path.unwrap())
    }
    fn files(&self) -> Vec<String> {
        let mut all: Vec<_> = fs::read_dir(self.book.data().settings.folder).into_iter().flatten().map(|f| f.unwrap().file_name().into_string().unwrap()).collect();
        all.sort();
        all
    }
    fn downloads(&self) -> usize {
        self.plan.lock().unwrap().asked.iter().filter(|a| a.ends_with("/archive")).count()
    }
}

#[test]
fn a_backup_arrives_whole_and_is_reported_to_the_server() {
    let s = setup(BIG);
    let mut seen = vec![];
    let path = s.at(Timestamp::now(), &mut |p| seen.push(p)).unwrap();
    assert_eq!(fs::read(&path).unwrap(), s.plan.lock().unwrap().data);
    assert_eq!(path, s.dir.path().join("Documents/Stratum/Backups/stratum-20260115T090000Z-computer.tar"));
    assert!(matches!(seen.first(), Some(Progress::Preparing)) && matches!(seen.last(), Some(Progress::Checking)));
    assert!(seen.iter().any(|p| matches!(p, Progress::Downloading { done, total } if done == total && *total == BIG as u64)));
    let receipts = s.plan.lock().unwrap().receipts.clone();
    assert_eq!((receipts.len(), receipts[0]["outcome"].as_str()), (1, Some("verified")));
    let c = &s.book.data().copies[0];
    assert!(c.outcome == Outcome::Verified && c.verified_at.is_some() && c.reported);
}

#[test]
fn an_interrupted_download_is_never_a_backup_and_continues_where_it_stopped() {
    let s = setup(BIG);
    s.plan.lock().unwrap().parts_left = 1;
    assert!(matches!(s.go(), Err(Error::Offline)));
    assert_eq!(s.files(), ["stratum-20260115T090000Z-computer.tar.part"], "only the temporary file exists");
    let d = s.book.data();
    assert!(d.copies[0].outcome == Outcome::Failed && d.last_success().is_none());
    let before = s.downloads();
    s.plan.lock().unwrap().parts_left = usize::MAX;
    let path = s.go().unwrap();
    assert_eq!(fs::read(path).unwrap(), s.plan.lock().unwrap().data);
    assert_eq!(s.files(), ["stratum-20260115T090000Z-computer.tar"]);
    assert_eq!(s.plan.lock().unwrap().made, 1, "the same server backup is used");
    assert_eq!(s.downloads() - before, 2, "the first of three parts is not fetched again");
}

#[test]
fn an_old_unfinished_download_is_dropped_for_a_fresh_backup() {
    let s = setup(BIG);
    s.plan.lock().unwrap().parts_left = 1;
    s.go().unwrap_err();
    let mut p = s.plan.lock().unwrap();
    (p.parts_left, p.name) = (usize::MAX, "stratum-20260116T090000Z-computer.tar".into());
    drop(p);
    s.at(Timestamp::now() + 24.hours(), &mut |_| {}).unwrap();
    assert_eq!(s.plan.lock().unwrap().made, 2);
    assert_eq!(s.files(), ["stratum-20260116T090000Z-computer.tar"]);
}

#[test]
fn a_backup_that_left_the_server_is_replaced_by_a_new_one() {
    let s = setup(BIG);
    s.plan.lock().unwrap().parts_left = 1;
    s.go().unwrap_err();
    s.plan.lock().unwrap().gone = true;
    assert!(s.go().unwrap_err().to_string().contains("no longer on the server"));
    let mut p = s.plan.lock().unwrap();
    (p.gone, p.parts_left) = (false, usize::MAX);
    drop(p);
    s.go().unwrap();
    assert_eq!(s.plan.lock().unwrap().made, 2);
}

#[test]
fn a_download_with_one_wrong_byte_is_refused_and_removed() {
    let s = setup(1000);
    s.plan.lock().unwrap().spoil = true;
    let e = s.go().unwrap_err().to_string();
    assert!(e.contains("does not match"), "{e}");
    assert!(s.files().is_empty());
    assert_eq!(s.plan.lock().unwrap().receipts[0]["outcome"], "failed");
    assert!(s.book.data().last_success().is_none());
}

#[test]
fn existing_files_are_never_replaced() {
    let s = setup(1000);
    let folder = s.book.data().settings.folder;
    fs::create_dir_all(&folder).unwrap();
    fs::write(folder.join("stratum-20260115T090000Z-computer.tar"), b"someone else's file").unwrap();
    let path = s.go().unwrap();
    assert_eq!(path.file_name().unwrap(), "stratum-20260115T090000Z-computer-2.tar");
    assert_eq!(fs::read(folder.join("stratum-20260115T090000Z-computer.tar")).unwrap(), b"someone else's file");
}

#[test]
fn too_little_space_stops_before_anything_is_downloaded() {
    let s = setup(1000);
    s.plan.lock().unwrap().claimed_size = Some(1 << 60);
    let e = s.go().unwrap_err().to_string();
    assert!(e.contains("not enough space"), "{e}");
    assert!(s.downloads() == 0 && s.files().is_empty());
}

#[test]
fn a_name_from_the_server_cannot_leave_the_folder() {
    for name in ["../evil.tar", "C:\\evil.tar", "stratum-1.exe", "stratum-20260115T090000Z.tar\\..\\x", "CON"] {
        let s = setup(1000);
        s.plan.lock().unwrap().name = name.into();
        assert!(s.go().is_err(), "{name}");
        assert_eq!(s.downloads(), 0);
    }
}

#[test]
fn only_one_backup_runs_at_a_time() {
    let s = setup(1000);
    let held = s.book.begin().unwrap();
    assert!(s.go().unwrap_err().to_string().contains("already running"));
    assert!(s.plan.lock().unwrap().asked.is_empty() && s.book.data().copies.is_empty());
    drop(held);
    s.go().unwrap();
}

#[test]
fn a_person_without_permission_or_a_failed_server_backup_is_told_why() {
    let s = setup(1000);
    s.plan.lock().unwrap().refuse = Some((403, "Only the owner can do this"));
    assert_eq!(s.go().unwrap_err().to_string(), "Only the owner can do this");
    let s = setup(1000);
    s.plan.lock().unwrap().job_error = Some("There is not enough space for a backup");
    assert_eq!(s.go().unwrap_err().to_string(), "The server could not make the backup: There is not enough space for a backup");
    assert!(s.files().is_empty());
}

#[test]
fn a_folder_that_cannot_be_used_is_found_before_the_server_is_asked() {
    let s = setup(1000);
    let file = s.dir.path().join("file");
    fs::write(&file, b"").unwrap();
    assert!(folder_ready(&file).is_err() && folder_ready(&PathBuf::from("relative")).is_err());
    s.book.change(|d| d.settings.folder = file.join("in a file")).unwrap();
    assert!(s.go().unwrap_err().to_string().contains("choose another folder"));
    assert!(s.plan.lock().unwrap().asked.is_empty());
}

fn many(s: &Setup, days: u32) {
    for day in 1..=days {
        s.plan.lock().unwrap().name = format!("stratum-202601{day:02}T090000Z-computer.tar");
        s.at(Timestamp::now() + i64::from(day * 24).hours(), &mut |_| {}).unwrap();
    }
}

#[test]
fn every_backup_is_kept_unless_a_limit_is_set() {
    let s = setup(1000);
    assert_eq!(s.book.data().settings.keep, None);
    many(&s, 5);
    assert_eq!(s.files().len(), 5);
}

#[test]
fn a_limit_removes_only_old_backups_that_stratum_downloaded_and_says_so() {
    let s = setup(1000);
    let folder = s.book.data().settings.folder;
    fs::create_dir_all(&folder).unwrap();
    fs::write(folder.join("stratum-20200101T020000Z.tar"), b"put here by hand").unwrap();
    fs::write(folder.join("notes.txt"), b"mine").unwrap();
    s.book.change(|d| d.settings.keep = Some(2)).unwrap();
    many(&s, 4);
    assert_eq!(s.files(), ["notes.txt", "stratum-20200101T020000Z.tar", "stratum-20260103T090000Z-computer.tar", "stratum-20260104T090000Z-computer.tar"]);
    let outcomes: Vec<_> = s.book.data().copies.iter().map(|c| c.outcome).collect();
    assert_eq!(outcomes, [Outcome::Removed, Outcome::Removed, Outcome::Verified, Outcome::Verified]);
}

#[test]
fn a_failed_backup_never_removes_an_old_one() {
    let s = setup(1000);
    many(&s, 3);
    s.book.change(|d| d.settings.keep = Some(1)).unwrap();
    s.plan.lock().unwrap().spoil = true;
    s.plan.lock().unwrap().name = "stratum-20260109T090000Z-computer.tar".into();
    s.go().unwrap_err();
    assert_eq!(s.files().len(), 3);
}

#[test]
fn a_saved_backup_can_be_checked_again_later() {
    let s = setup(1000);
    let path = s.go().unwrap();
    let id = s.book.data().copies[0].id.clone();
    let later = Timestamp::now() + 48.hours();
    check(&s.book, &id, later).unwrap();
    assert_eq!(s.book.data().copies[0].verified_at, Some(later));
    let mut raw = fs::read(&path).unwrap();
    raw[500] ^= 1;
    fs::write(&path, raw).unwrap();
    assert!(check(&s.book, &id, later + 1.hour()).is_err());
    let d = s.book.data();
    assert!(d.copies[0].outcome == Outcome::Damaged && d.last_success().is_none());
    assert!(path.is_file(), "a damaged file is reported, not deleted");
}

#[test]
fn a_receipt_that_could_not_be_sent_waits_for_the_next_connection() {
    let s = setup(1000);
    s.go().unwrap();
    s.book.change(|d| d.copies[0].reported = false).unwrap();
    s.plan.lock().unwrap().receipts.clear();
    send_receipts(&s.client, &s.book);
    send_receipts(&s.client, &s.book);
    assert_eq!(s.plan.lock().unwrap().receipts.len(), 1);
    s.book.change(|d| (d.copies[0].reported, d.copies[0].host) = (false, "https://other.a.ts.net".into())).unwrap();
    send_receipts(&s.client, &s.book);
    assert_eq!(s.plan.lock().unwrap().receipts.len(), 1, "another server is never told");
}

#[test]
fn the_book_survives_a_restart_and_a_damaged_file_is_kept_aside() {
    let s = setup(1000);
    s.go().unwrap();
    let file = s.dir.path().join("config/backups.json");
    let again = Book::open(file.clone(), PathBuf::from("/unused"));
    assert_eq!(again.data().copies.len(), 1);
    assert_eq!(again.data().settings.folder, s.book.data().settings.folder);
    fs::write(&file, b"{ not json").unwrap();
    assert!(Book::open(file.clone(), PathBuf::from("/d")).data().copies.is_empty());
    assert_eq!(fs::read(file.with_extension("damaged")).unwrap(), b"{ not json");
}

#[test]
fn a_missing_connection_is_explained() {
    assert!(offline_reason("https://stratum.no-such-tailnet.invalid").contains("Tailscale"));
    assert!(offline_reason("http://127.0.0.1:9").contains("server"));
}

mod asking {
    use super::*;
    use capture_core::backup::{Answer, Question, converse};

    fn nine() -> Timestamp {
        "2026-01-15T09:00:00Z".parse().unwrap()
    }
    /// Answers in order, and a backup that fails as often as told. Returns the questions that were asked and the attempts.
    fn talk(book: &Book, answers: &[Answer], failures: usize) -> (Vec<String>, usize) {
        let (mut asked, mut tries, mut answers) = (vec![], 0, answers.iter());
        converse(
            book,
            &nine,
            &mut |q| {
                asked.push(match q {
                    Question::Backup => "backup?".into(),
                    Question::Failed(why) => (*why).to_owned(),
                });
                *answers.next().expect("no more questions than expected")
            },
            &mut || {
                tries += 1;
                if tries <= failures { Err("Tailscale is off".into()) } else { Ok(()) }
            },
        );
        assert!(answers.next().is_none(), "every answer was used");
        (asked, tries)
    }
    fn due(book: &Book, at: Timestamp) -> bool {
        let d = book.data();
        d.settings.reminder.due(&d.answers, at)
    }

    #[test]
    fn no_never_starts_a_backup_and_waits_for_tomorrow() {
        let s = setup(1);
        assert_eq!(talk(&s.book, &[Answer::No], 0), (vec!["backup?".into()], 0));
        assert!(!due(&s.book, nine() + 10.hours()) && due(&s.book, nine() + 24.hours()));
    }

    #[test]
    fn later_never_starts_a_backup_and_waits_an_hour() {
        let s = setup(1);
        assert_eq!(talk(&s.book, &[Answer::Later], 0).1, 0);
        assert!(!due(&s.book, nine() + 59.minutes()) && due(&s.book, nine() + 60.minutes()));
    }

    #[test]
    fn a_failure_offers_another_try_until_it_works() {
        let s = setup(1);
        let (asked, tries) = talk(&s.book, &[Answer::Yes, Answer::Yes, Answer::Yes], 2);
        assert_eq!((asked, tries), (vec!["backup?".into(), "Tailscale is off".into(), "Tailscale is off".into()], 3));
    }

    #[test]
    fn later_after_a_failure_asks_again_in_an_hour() {
        let s = setup(1);
        talk(&s.book, &[Answer::Yes, Answer::Later], 1);
        assert!(!due(&s.book, nine() + 59.minutes()) && due(&s.book, nine() + 60.minutes()));
    }
}
