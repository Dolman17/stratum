//! Windows Credential Manager. Nothing secret is written to a file or shown in a log.
use capture_core::{Error, Result, api::Vault, spool};

pub struct Windows;

fn entry(name: &str) -> Result<keyring::Entry> {
    keyring::Entry::new("Stratum", name).map_err(failed)
}
fn failed(_: keyring::Error) -> Error {
    Error::invalid("Windows Credential Manager refused the request. Sign in to Windows again, then retry")
}

impl Vault for Windows {
    fn read(&self, name: &str) -> Option<String> {
        entry(name).ok()?.get_password().ok()
    }
    fn write(&self, name: &str, value: &str) -> Result<()> {
        entry(name)?.set_password(value).map_err(failed)
    }
    fn forget(&self, name: &str) {
        if let Ok(e) = entry(name) {
            let _ = e.delete_credential();
        }
    }
}

/// The key that encrypts recordings on this computer. A new one is made only when Windows says that none exists,
/// because replacing a key that could not be read would make waiting recordings unreadable.
pub fn spool_key() -> Result<[u8; 32]> {
    let e = entry("recording-key")?;
    match e.get_secret() {
        Ok(found) => found.try_into().map_err(|_| Error::Damaged),
        Err(keyring::Error::NoEntry) => {
            let key = spool::new_key();
            e.set_secret(&key).map_err(failed)?;
            Ok(key)
        }
        Err(other) => Err(failed(other)),
    }
}
