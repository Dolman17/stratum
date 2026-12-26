//! Signs in to a running server, records a synthetic tone, loses the connection halfway and finishes the upload.
//! tests/e2e/desktop.spec.ts starts it and approves the code in a real browser.
//! Use: server_check <host> <meeting id> <empty folder>
use capture_core::{
    Error, Result,
    api::{Client, Vault},
    recorder::{Input, Recorder},
    spool::{Store, Track},
    upload::Sender,
    wav::to_i16,
};
use std::{
    collections::HashMap,
    io::{Read, Write},
    net::{TcpListener, TcpStream},
    sync::{
        Arc, Mutex,
        atomic::{AtomicUsize, Ordering},
    },
    thread,
    time::{Duration, Instant},
};

#[derive(Default, Clone)]
struct Memory(Arc<Mutex<HashMap<String, String>>>);
impl Vault for Memory {
    fn read(&self, name: &str) -> Option<String> {
        self.0.lock().unwrap().get(name).cloned()
    }
    fn write(&self, name: &str, value: &str) -> Result<()> {
        self.0.lock().unwrap().insert(name.into(), value.into());
        Ok(())
    }
    fn forget(&self, name: &str) {
        self.0.lock().unwrap().remove(name);
    }
}

/// A relay to the server that breaks the connection once `allowed` bytes have been sent, and refuses new ones.
fn relay(server: String, allowed: Arc<AtomicUsize>) -> String {
    let listener = TcpListener::bind("127.0.0.1:0").unwrap();
    let address = format!("http://{}", listener.local_addr().unwrap());
    thread::spawn(move || {
        for client in listener.incoming().flatten() {
            let upstream = TcpStream::connect(&server).unwrap();
            for (mut from, mut to, counted) in [(client.try_clone().unwrap(), upstream.try_clone().unwrap(), true), (upstream, client, false)] {
                let allowed = allowed.clone();
                thread::spawn(move || {
                    let mut block = [0; 16384];
                    while let Ok(n) = from.read(&mut block) {
                        let left = allowed.load(Ordering::SeqCst);
                        if counted && left != usize::MAX {
                            allowed.store(left.saturating_sub(n), Ordering::SeqCst);
                        }
                        if n == 0 || left < n || to.write_all(&block[..n]).is_err() {
                            break;
                        }
                    }
                    let _ = to.shutdown(std::net::Shutdown::Both);
                    let _ = from.shutdown(std::net::Shutdown::Both);
                });
            }
        }
    });
    address
}

fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [server, meeting, folder] = args.as_slice() else { return Err("use: server_check <host:port> <meeting id> <folder>".into()) };
    let allowed = Arc::new(AtomicUsize::new(usize::MAX));
    let host = relay(server.clone(), allowed.clone());
    let vault = Memory::default();
    let client = Client::new(&host, Box::new(vault.clone()));
    let started = client.sign_in_start("Test computer")?;
    println!("code {}", started.user_code);
    client.sign_in_wait(&started, |_| thread::sleep(Duration::from_millis(300)))?;
    assert!(client.signed_in());
    // A new client has only the stored refresh token, as after a restart. The token must change each time it is used.
    let first = vault.read("refresh-token");
    let client = Client::new(&host, Box::new(vault.clone()));
    client.capture_session(meeting)?;
    assert_ne!(first, vault.read("refresh-token"));

    let store = Arc::new(Store::open(folder, [9; 32])?);
    let t = Instant::now();
    let at = |s: u64| t + Duration::from_secs(s);
    let mut recorder = Recorder::start(store.clone(), &host, meeting, &[Input { track: Track::Microphone, sample_rate: 16_000, channels: 1 }], false, t)?;
    for s in 0..22u64 {
        let tone: Vec<i16> = (0..16_000).map(|i| to_i16((i as f32 * 330.0 * std::f32::consts::TAU / 16_000.0).sin() * 0.3)).collect();
        recorder.push(Track::Microphone, &tone, at(s + 1))?;
    }
    client.bookmark(meeting, recorder.elapsed(at(22)).as_millis() as u64)?;
    let (mut done, _) = recorder.stop(at(22))?;
    let entry = done.remove(0);
    let key = entry.meta.upload_key.clone();

    // The connection drops after a few parts. The recording must still be here, and must continue where it stopped.
    let mut upload = Sender::new(entry);
    allowed.store(400_000, Ordering::SeqCst);
    let fresh = Client::new(&host, Box::new(vault.clone()));
    match upload.finish(&fresh, &store, |_| {}) {
        Err(Error::Offline) => println!("interrupted after {} bytes", upload.sent_bytes),
        other => return Err(format!("the interruption was not noticed: {other:?}").into()),
    }
    assert!(store.find(&key).is_ok());
    allowed.store(usize::MAX, Ordering::SeqCst);
    let mut again = Sender::new(store.find(&key)?);
    let client = Client::new(&host, Box::new(vault.clone()));
    again.finish(&client, &store, |_| {})?;
    assert!(store.list().is_empty(), "the local copy is deleted after the receipt");
    println!("resumed with {} bytes", again.sent_bytes);
    client.sign_out();
    assert!(!client.signed_in() && matches!(client.access_token(), Err(Error::SignedOut)));
    println!("done");
    Ok(())
}
