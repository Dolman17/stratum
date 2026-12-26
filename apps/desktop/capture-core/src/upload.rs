//! Sends recordings in parts and deletes the local copy only after the server confirms the checksum of the whole file.
use crate::{
    Error, Result,
    api::{Client, Recording},
    spool::{Entry, Store},
};
use std::collections::HashSet;

/// What the server already has, for one recording that is still being made or sent.
pub struct Sender {
    pub entry: Entry,
    recording: Option<String>,
    sent: HashSet<u32>,
    pub sent_bytes: u64,
}

impl Sender {
    pub fn new(entry: Entry) -> Self {
        Self { entry, recording: None, sent: HashSet::new(), sent_bytes: 0 }
    }

    /// Send every part that is on disk and not yet on the server. Safe to repeat after any interruption.
    pub fn send_parts(&mut self, client: &Client, store: &Store, mut progress: impl FnMut(u64)) -> Result<String> {
        if self.entry.meta.host != client.host {
            return Err(Error::invalid(format!("This recording belongs to {}. Connect to that server to upload it", self.entry.meta.host)));
        }
        let id = match &self.recording {
            Some(id) => id.clone(),
            None => {
                let state = client.open_upload(&self.entry.meta)?;
                if state.recording.status == "verified" {
                    // The answer to the last step was lost. The checksum still has to match before anything is deleted.
                    self.sent = (0..=store.audio_parts(&self.entry)).collect();
                } else {
                    self.sent = state.received.into_iter().collect();
                }
                self.recording.insert(state.recording.id).clone()
            }
        };
        let first = u32::from(!self.entry.meta.complete);
        for n in first..=store.audio_parts(&self.entry) {
            if self.sent.contains(&n) {
                continue;
            }
            let data = store.read_part(&self.entry, n)?;
            client.put_part(&id, n, &data)?;
            self.sent.insert(n);
            self.sent_bytes += data.len() as u64;
            progress(self.sent_bytes);
        }
        Ok(id)
    }

    /// Finish the file, send the rest, check the server's receipt, then delete the local copy.
    pub fn finish(&mut self, client: &Client, store: &Store, progress: impl FnMut(u64)) -> Result<()> {
        store.finish(&mut self.entry)?;
        if store.audio_parts(&self.entry) == 0 {
            return store.remove(&self.entry);
        }
        let id = self.send_parts(client, store, progress)?;
        let (parts, sum) = store.checksum(&self.entry)?;
        match client.complete(&id, parts, &sum) {
            Ok(Recording { status, expected_sha256: Some(theirs), .. }) if status == "verified" && theirs.eq_ignore_ascii_case(&sum) => store.remove(&self.entry),
            Ok(_) => Err(Error::invalid("The server did not confirm this recording. It stays on this computer")),
            Err(e) => {
                // Ask the server again what it has before the next attempt.
                self.recording = None;
                Err(e)
            }
        }
    }
}
