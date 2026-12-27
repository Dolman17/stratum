use crate::{backup::Backups, capture::Capture, vault};
use capture_core::{
    Error, Result,
    api::{Client, Started},
    backup::Book,
    hotkeys::ACTIONS,
    spool::Store,
};
use serde::{Deserialize, Serialize};
use std::{
    collections::HashMap,
    fs,
    path::PathBuf,
    sync::{Arc, Mutex},
};
use tauri::{AppHandle, Manager};

#[derive(Clone, Serialize, Deserialize)]
#[serde(default)]
pub struct Config {
    pub host: String,
    pub hotkeys: HashMap<String, String>,
    pub told_about_tray: bool,
}
impl Default for Config {
    fn default() -> Self {
        Self { host: String::new(), hotkeys: ACTIONS.iter().map(|(a, k)| ((*a).into(), (*k).into())).collect(), told_about_tray: false }
    }
}

pub struct App {
    file: PathBuf,
    config: Mutex<Config>,
    client: Mutex<Option<Arc<Client>>>,
    pub store: Arc<Store>,
    pub pending: Mutex<Option<Started>>,
    pub capture: Capture,
    pub backups: Backups,
}

/// A local HTTP server is accepted only in development builds.
pub const DEVELOPMENT: bool = cfg!(debug_assertions);

impl App {
    pub fn load(app: &AppHandle) -> std::result::Result<Self, Box<dyn std::error::Error>> {
        let file = app.path().app_config_dir()?.join("settings.json");
        let mut config: Config = fs::read(&file).ok().and_then(|b| serde_json::from_slice(&b).ok()).unwrap_or_default();
        // The file can be edited by hand, so the address is checked every time.
        config.host = capture_core::host::check(&config.host, DEVELOPMENT).unwrap_or_default();
        let store = Arc::new(Store::open(app.path().app_local_data_dir()?.join("spool"), vault::spool_key()?)?);
        let client = (!config.host.is_empty()).then(|| Arc::new(Client::new(&config.host, Box::new(vault::Windows))));
        let documents = app.path().document_dir().or_else(|_| app.path().home_dir())?;
        let backups = Backups::new(Book::open(file.with_file_name("backups.json"), documents.join("Stratum").join("Backups")));
        Ok(Self { file, config: Mutex::new(config), client: Mutex::new(client), store, pending: Mutex::new(None), capture: Capture::default(), backups })
    }

    pub fn config(&self) -> Config {
        self.config.lock().unwrap().clone()
    }

    pub fn client(&self) -> Result<Arc<Client>> {
        self.client.lock().unwrap().clone().ok_or_else(|| Error::invalid("Choose your Stratum server first"))
    }

    pub fn change(&self, edit: impl FnOnce(&mut Config)) -> Result<()> {
        let mut config = self.config.lock().unwrap();
        let mut next = config.clone();
        edit(&mut next);
        if let Some(dir) = self.file.parent() {
            fs::create_dir_all(dir)?;
        }
        let temporary = self.file.with_extension("part");
        fs::write(&temporary, serde_json::to_vec_pretty(&next).map_err(|_| Error::Damaged)?)?;
        fs::rename(temporary, &self.file)?;
        *config = next;
        Ok(())
    }

    pub fn set_host(&self, text: &str) -> Result<()> {
        let host = if text.trim().is_empty() { String::new() } else { capture_core::host::check(text, DEVELOPMENT)? };
        let old = self.client.lock().unwrap().take();
        if let Some(old) = old.filter(|c| c.host != host && c.signed_in()) {
            old.sign_out();
        }
        self.change(|c| c.host = host.clone())?;
        *self.client.lock().unwrap() = (!host.is_empty()).then(|| Arc::new(Client::new(&host, Box::new(vault::Windows))));
        Ok(())
    }
}
