//! Signs in to a running server, makes a backup there, downloads and checks it, as the Windows app does.
//! tests/e2e/desktop.spec.ts starts it and approves the code in a real browser.
//! Use: backup_check <http://host:port> <empty folder>
use capture_core::{
    Result,
    api::{Client, Vault},
    backup::{Book, Progress, check, run},
};
use jiff::Timestamp;
use std::{collections::HashMap, path::PathBuf, sync::Mutex, thread, time::Duration};

#[derive(Default)]
struct Memory(Mutex<HashMap<String, String>>);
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

fn main() -> std::result::Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    let [host, folder] = args.as_slice() else { return Err("use: backup_check <http://host:port> <folder>".into()) };
    let folder = PathBuf::from(folder);
    let client = Client::new(host, Box::new(Memory::default()));
    let started = client.sign_in_start("Backup test computer")?;
    println!("code {}", started.user_code);
    client.sign_in_wait(&started, |_| thread::sleep(Duration::from_millis(300)))?;
    let book = Book::open(folder.join("backups.json"), folder.join("Stratum/Backups"));
    let mut steps = vec![];
    let copy = run(&client, &book, Timestamp::now(), &mut |p| steps.push(p), &mut thread::sleep)?;
    assert!(steps.iter().any(|p| matches!(p, Progress::Downloading { done, total } if done == total)));
    assert!(book.data().copies[0].reported, "the server recorded the copy");
    check(&book, &copy.id, Timestamp::now())?;
    client.sign_out();
    println!("saved {}", copy.path.ok_or("no file")?.file_name().unwrap().display());
    Ok(())
}
