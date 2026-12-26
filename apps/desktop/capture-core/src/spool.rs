//! Recordings wait on disk in encrypted parts until the server confirms the whole file. The key is in Windows Credential Manager.
use crate::{Error, Result, wav};
use chacha20poly1305::{
    KeyInit, XChaCha20Poly1305, XNonce,
    aead::{Aead, Payload},
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::{
    fs,
    io::Write,
    path::{Path, PathBuf},
};
use zeroize::Zeroizing;

const NONCE: usize = 24;
const OVERHEAD: u64 = NONCE as u64 + 16;

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Track {
    Microphone,
    Loopback,
}
impl Track {
    pub fn name(self) -> &'static str {
        match self {
            Self::Microphone => "microphone",
            Self::Loopback => "loopback",
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Meta {
    pub upload_key: String,
    /// The server the recording belongs to. It is never sent to another one.
    pub host: String,
    pub meeting_id: String,
    pub track: Track,
    #[serde(with = "time::serde::rfc3339")]
    pub started_at: time::OffsetDateTime,
    pub sample_rate: u32,
    pub channels: u16,
    /// Set once recording has ended and part 0, the WAV header, is written.
    pub complete: bool,
}

/// What Settings and the meeting page list.
#[derive(Clone, Debug, Serialize)]
pub struct Listed {
    pub upload_key: String,
    pub meeting_id: String,
    pub track: Track,
    pub started_at: String,
    pub bytes: u64,
    pub complete: bool,
}

pub struct Store {
    root: PathBuf,
    key: Zeroizing<[u8; 32]>,
}

#[derive(Clone, Debug)]
pub struct Entry {
    dir: PathBuf,
    pub meta: Meta,
}

pub fn new_key() -> [u8; 32] {
    let mut key = [0; 32];
    getrandom::fill(&mut key).expect("the operating system provides random numbers");
    key
}

impl Store {
    pub fn open(root: impl Into<PathBuf>, key: [u8; 32]) -> Result<Self> {
        let root = root.into();
        fs::create_dir_all(&root)?;
        Ok(Self { root, key: Zeroizing::new(key) })
    }

    pub fn free_space(&self) -> u64 {
        fs4::available_space(&self.root).unwrap_or(0)
    }

    pub fn used(&self) -> u64 {
        self.list().iter().map(|e| self.bytes(e)).sum()
    }

    pub fn create(&self, host: &str, meeting_id: &str, track: Track, sample_rate: u32, channels: u16) -> Result<Entry> {
        let upload_key = uuid::Uuid::new_v4().to_string();
        let entry = Entry {
            dir: self.root.join(&upload_key),
            meta: Meta { upload_key, host: host.into(), meeting_id: meeting_id.into(), track, started_at: time::OffsetDateTime::now_utc(), sample_rate, channels, complete: false },
        };
        fs::create_dir(&entry.dir)?;
        self.save_meta(&entry)?;
        Ok(entry)
    }

    /// Recordings that can be opened, oldest first. Anything else in the folder is left alone.
    pub fn list(&self) -> Vec<Entry> {
        let mut all: Vec<Entry> = fs::read_dir(&self.root).into_iter().flatten().flatten().filter_map(|d| self.load(d.path()).ok()).collect();
        all.sort_by_key(|e| e.meta.started_at);
        all
    }

    /// Only a key that names a listed recording is accepted, so a key can never point outside the spool.
    pub fn find(&self, upload_key: &str) -> Result<Entry> {
        self.list().into_iter().find(|e| e.meta.upload_key == upload_key).ok_or_else(|| Error::invalid("That recording is no longer on this computer"))
    }

    pub fn describe(&self, e: &Entry) -> Listed {
        Listed {
            upload_key: e.meta.upload_key.clone(),
            meeting_id: e.meta.meeting_id.clone(),
            track: e.meta.track,
            bytes: self.bytes(e),
            complete: e.meta.complete,
            started_at: e.meta.started_at.format(&time::format_description::well_known::Rfc3339).unwrap_or_default(),
        }
    }

    fn load(&self, dir: PathBuf) -> Result<Entry> {
        let name = dir.file_name().and_then(|n| n.to_str()).ok_or(Error::Damaged)?.to_owned();
        let meta: Meta = serde_json::from_slice(&self.unseal(&fs::read(dir.join("meta"))?, &format!("{name}|meta"))?).map_err(|_| Error::Damaged)?;
        if meta.upload_key != name {
            return Err(Error::Damaged);
        }
        Ok(Entry { dir, meta })
    }

    fn save_meta(&self, e: &Entry) -> Result<()> {
        let data = serde_json::to_vec(&e.meta).map_err(|_| Error::Damaged)?;
        write_whole(&e.dir, "meta", &self.seal(&data, &format!("{}|meta", e.meta.upload_key))?)
    }

    fn seal(&self, data: &[u8], place: &str) -> Result<Vec<u8>> {
        let mut nonce = [0; NONCE];
        getrandom::fill(&mut nonce).map_err(|_| Error::Damaged)?;
        let cipher = XChaCha20Poly1305::new((&*self.key).into());
        let sealed = cipher.encrypt(XNonce::from_slice(&nonce), Payload { msg: data, aad: place.as_bytes() }).map_err(|_| Error::Damaged)?;
        Ok([&nonce[..], &sealed].concat())
    }

    fn unseal(&self, data: &[u8], place: &str) -> Result<Vec<u8>> {
        if data.len() < OVERHEAD as usize {
            return Err(Error::Damaged);
        }
        let (nonce, sealed) = data.split_at(NONCE);
        XChaCha20Poly1305::new((&*self.key).into()).decrypt(XNonce::from_slice(nonce), Payload { msg: sealed, aad: place.as_bytes() }).map_err(|_| Error::Damaged)
    }

    pub fn write_part(&self, e: &Entry, sequence: u32, data: &[u8]) -> Result<()> {
        write_whole(&e.dir, &format!("{sequence:06}"), &self.seal(data, &format!("{}|{sequence}", e.meta.upload_key))?)
    }

    pub fn read_part(&self, e: &Entry, sequence: u32) -> Result<Vec<u8>> {
        self.unseal(&fs::read(e.dir.join(format!("{sequence:06}")))?, &format!("{}|{sequence}", e.meta.upload_key))
    }

    /// Audio parts in order from 1, up to the first gap. A crash can only lose the part that was being written.
    pub fn audio_parts(&self, e: &Entry) -> u32 {
        (1..).take_while(|n| e.dir.join(format!("{n:06}")).is_file()).last().unwrap_or(0)
    }

    pub fn bytes(&self, e: &Entry) -> u64 {
        (1..=self.audio_parts(e)).map(|n| fs::metadata(e.dir.join(format!("{n:06}"))).map_or(0, |m| m.len().saturating_sub(OVERHEAD))).sum()
    }

    /// End the recording, or repair one that a crash cut short: write the header now that the length is known.
    pub fn finish(&self, e: &mut Entry) -> Result<()> {
        if !e.meta.complete {
            let data = u32::try_from(self.bytes(e)).map_err(|_| Error::Damaged)?;
            self.write_part(e, 0, &wav::header(e.meta.sample_rate, e.meta.channels, data))?;
            e.meta.complete = true;
            self.save_meta(e)?;
        }
        Ok(())
    }

    /// The checksum of the finished file. This opens every part, so damage is found before anything is deleted.
    pub fn checksum(&self, e: &Entry) -> Result<(u32, String)> {
        let last = self.audio_parts(e);
        let mut hash = Sha256::new();
        for n in 0..=last {
            hash.update(self.read_part(e, n)?);
        }
        Ok((last + 1, hex(&hash.finalize())))
    }

    pub fn remove(&self, e: &Entry) -> Result<()> {
        // The description goes last, so an interrupted removal can still be listed and finished.
        for item in fs::read_dir(&e.dir)?.flatten() {
            if item.file_name() != "meta" {
                fs::remove_file(item.path())?;
            }
        }
        fs::remove_dir_all(&e.dir)?;
        Ok(())
    }
}

pub fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// Write beside the final name and rename, so a part is either whole or absent.
fn write_whole(dir: &Path, name: &str, data: &[u8]) -> Result<()> {
    let temporary = dir.join(format!("{name}.part"));
    let mut file = fs::File::create(&temporary)?;
    file.write_all(data)?;
    file.sync_all()?;
    drop(file);
    fs::rename(temporary, dir.join(name))?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn store() -> (tempfile::TempDir, Store) {
        let dir = tempfile::tempdir().unwrap();
        let store = Store::open(dir.path().join("spool"), [7; 32]).unwrap();
        (dir, store)
    }

    #[test]
    fn nothing_readable_reaches_the_disk() {
        let (dir, store) = store();
        let e = store.create("https://a.b.ts.net", "meeting-7731", Track::Microphone, 48_000, 1).unwrap();
        store.write_part(&e, 1, b"spoken words in the clear").unwrap();
        let mut stack = vec![dir.path().to_path_buf()];
        while let Some(p) = stack.pop() {
            if p.is_dir() {
                stack.extend(fs::read_dir(p).unwrap().map(|x| x.unwrap().path()));
            } else {
                let raw = fs::read(&p).unwrap();
                for secret in [&b"spoken words"[..], b"meeting-7731"] {
                    assert!(!raw.windows(secret.len()).any(|w| w == secret), "{}", p.display());
                }
            }
        }
        let other = Store::open(dir.path().join("spool"), [8; 32]).unwrap();
        assert!(other.list().is_empty());
        assert!(matches!(other.read_part(&e, 1), Err(Error::Damaged)));
    }

    #[test]
    fn parts_cannot_be_changed_or_swapped() {
        let (_dir, store) = store();
        let e = store.create("h", "m", Track::Loopback, 48_000, 2).unwrap();
        store.write_part(&e, 1, b"one").unwrap();
        store.write_part(&e, 2, b"two").unwrap();
        fs::copy(e.dir.join("000001"), e.dir.join("000002")).unwrap();
        assert!(matches!(store.read_part(&e, 2), Err(Error::Damaged)));
        let mut raw = fs::read(e.dir.join("000001")).unwrap();
        *raw.last_mut().unwrap() ^= 1;
        fs::write(e.dir.join("000001"), raw).unwrap();
        assert!(matches!(store.read_part(&e, 1), Err(Error::Damaged)));
    }

    #[test]
    fn a_crash_leaves_a_recording_that_can_be_finished() {
        let (dir, store) = store();
        let e = store.create("h", "m", Track::Microphone, 16_000, 1).unwrap();
        for n in 1..=3 {
            store.write_part(&e, n, &[n as u8; 100]).unwrap();
        }
        fs::write(e.dir.join("000004.part"), b"cut short").unwrap();
        let again = Store::open(dir.path().join("spool"), [7; 32]).unwrap();
        let mut found = again.find(&e.meta.upload_key).unwrap();
        assert!(!again.describe(&found).complete);
        again.finish(&mut found).unwrap();
        assert_eq!(again.read_part(&found, 0).unwrap(), wav::header(16_000, 1, 300));
        let (parts, sum) = again.checksum(&found).unwrap();
        let whole = [&wav::header(16_000, 1, 300)[..], &[1; 100], &[2; 100], &[3; 100]].concat();
        assert_eq!((parts, sum), (4, hex(&Sha256::digest(whole))));
        again.remove(&found).unwrap();
        assert!(again.list().is_empty());
        assert!(again.find("../../etc").is_err());
    }
}
