//! The few server calls that the Windows app makes itself. The screens use the same web client as the browser.
use crate::{
    Error, Result,
    recorder::LiveClip,
    spool::{Meta, hex},
};
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use serde_json::{Value, json};
use sha2::{Digest, Sha256};
use std::{
    sync::Mutex,
    time::{Duration, Instant},
};
use zeroize::Zeroizing;

/// Windows Credential Manager in the app, and memory in tests.
pub trait Vault: Send + Sync {
    fn read(&self, name: &str) -> Option<String>;
    fn write(&self, name: &str, value: &str) -> Result<()>;
    fn forget(&self, name: &str);
}
const REFRESH: &str = "refresh-token";

#[derive(Deserialize)]
struct Tokens {
    access_token: String,
    refresh_token: String,
    expires_in: u64,
}

#[derive(Deserialize)]
pub struct Started {
    device_code: String,
    pub user_code: String,
    expires_in: u64,
    interval: u64,
}

#[derive(Deserialize)]
pub struct CaptureSession {
    pub live: bool,
    pub live_reason: String,
}

#[derive(Deserialize)]
pub struct Recording {
    pub id: String,
    pub status: String,
    pub expected_sha256: Option<String>,
}

#[derive(Deserialize)]
pub struct Upload {
    pub recording: Recording,
    pub received: Vec<u32>,
}

/// An encrypted backup on the server.
#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct Archive {
    pub id: String,
    pub filename: String,
    pub size: u64,
    pub sha256: String,
}

#[derive(Deserialize)]
pub struct BackupState {
    pub status: String,
    pub error: Option<String>,
    pub backup: Option<Archive>,
}

pub struct Client {
    pub host: String,
    agent: ureq::Agent,
    vault: Box<dyn Vault>,
    access: Mutex<Option<(Zeroizing<String>, Instant)>>,
}

enum Body<'a> {
    None,
    Json(Value),
    Bytes(&'a [u8], &'a str),
}

impl Client {
    pub fn new(host: &str, vault: Box<dyn Vault>) -> Self {
        let config = ureq::Agent::config_builder()
            .http_status_as_error(false)
            .max_redirects(0)
            .timeout_connect(Some(Duration::from_secs(10)))
            .timeout_global(Some(Duration::from_secs(120)))
            .user_agent("Stratum desktop");
        #[cfg(windows)]
        let config = config
            .https_only(host.starts_with("https:"))
            .tls_config(ureq::tls::TlsConfig::builder().provider(ureq::tls::TlsProvider::NativeTls).root_certs(ureq::tls::RootCerts::PlatformVerifier).build());
        Self { host: host.into(), agent: config.build().new_agent(), vault, access: Mutex::new(None) }
    }

    fn send(&self, method: &str, path: &str, body: Body, headers: &[(&str, &str)]) -> Result<Vec<u8>> {
        let mut request = ureq::http::Request::builder().method(method).uri(format!("{}/api/v1{path}", self.host));
        for (name, value) in headers {
            request = request.header(*name, *value);
        }
        if method == "POST" {
            request = request.header("Idempotency-Key", uuid::Uuid::new_v4().to_string());
        }
        let (bytes, mime) = match &body {
            Body::None => (Vec::new(), None),
            Body::Json(v) => (v.to_string().into_bytes(), Some("application/json")),
            Body::Bytes(b, mime) => (b.to_vec(), Some(*mime)),
        };
        if let Some(mime) = mime {
            request = request.header("Content-Type", mime);
        }
        let request = request.body(bytes).map_err(|_| Error::invalid("The request could not be built"))?;
        let mut reply = self.agent.run(request).map_err(|e| match e {
            ureq::Error::Tls(_) | ureq::Error::RequireHttpsOnly(_) => Error::invalid("Windows does not trust this server's certificate"),
            #[cfg(windows)]
            ureq::Error::NativeTls(_) => Error::invalid("Windows does not trust this server's certificate"),
            _ => Error::Offline,
        })?;
        let status = reply.status().as_u16();
        let data = reply.body_mut().with_config().limit(crate::backup::PART + 1024 * 1024).read_to_vec().map_err(|_| Error::Offline)?;
        if (200..300).contains(&status) {
            return Ok(data);
        }
        let detail: Value = serde_json::from_slice(&data).unwrap_or_default();
        let text = |k: &str| detail[k].as_str().map(str::to_owned);
        // Tailscale and the reverse proxy answer 502 to 504 without a Stratum error while the server is down.
        if matches!(status, 502..=504) && text("code").is_none() {
            return Err(Error::Offline);
        }
        Err(Error::Api {
            status,
            code: text("code").unwrap_or_else(|| "unknown".into()),
            message: text("message").unwrap_or_else(|| format!("The server answered with error {status}")),
        })
    }

    fn call<T: DeserializeOwned>(&self, method: &str, path: &str, body: Value) -> Result<T> {
        parse(&self.signed(method, path, || if body.is_null() { Body::None } else { Body::Json(body.clone()) }, &[])?)
    }

    fn signed<'a>(&self, method: &str, path: &str, body: impl Fn() -> Body<'a>, headers: &[(&str, &str)]) -> Result<Vec<u8>> {
        let attempt = || {
            let token = Zeroizing::new(format!("Bearer {}", self.access_token()?.as_str()));
            let all: Vec<_> = headers.iter().copied().chain([("Authorization", token.as_str())]).collect();
            self.send(method, path, body(), &all)
        };
        match attempt() {
            // The session may have been renewed or ended elsewhere. Ask for a new token once.
            Err(Error::Api { status: 401, .. }) => {
                *self.access.lock().unwrap() = None;
                attempt()
            }
            other => other,
        }
    }

    // --- Sign-in ---
    pub fn signed_in(&self) -> bool {
        self.vault.read(REFRESH).is_some()
    }

    pub fn sign_in_start(&self, device_name: &str) -> Result<Started> {
        parse(&self.send("POST", "/auth/device/start", Body::Json(json!({ "device_name": device_name })), &[])?)
    }

    /// Wait until the person approves the code in their browser.
    pub fn sign_in_wait(&self, started: &Started, mut pause: impl FnMut(Duration)) -> Result<()> {
        let end = Instant::now() + Duration::from_secs(started.expires_in);
        while Instant::now() < end {
            match self.send("POST", "/auth/device/token", Body::Json(json!({ "device_code": started.device_code })), &[]) {
                Ok(data) => return self.keep(parse(&data)?).map(drop),
                Err(Error::Api { code, .. }) if code == "authorization_pending" => {}
                Err(e) if e.retryable() => {}
                Err(e) => return Err(e),
            }
            pause(Duration::from_secs(started.interval.max(1)));
        }
        Err(Error::invalid("The code expired. Get a new one"))
    }

    fn keep(&self, t: Tokens) -> Result<Zeroizing<String>> {
        self.vault.write(REFRESH, &t.refresh_token)?;
        let token = Zeroizing::new(t.access_token);
        *self.access.lock().unwrap() = Some((token.clone(), Instant::now() + Duration::from_secs(t.expires_in.saturating_sub(60))));
        Ok(token)
    }

    pub fn access_token(&self) -> Result<Zeroizing<String>> {
        let mut slot = self.access.lock().unwrap();
        if let Some((token, until)) = slot.as_ref()
            && Instant::now() < *until
        {
            return Ok(token.clone());
        }
        // The lock is held, because each refresh token works once.
        let refresh = Zeroizing::new(self.vault.read(REFRESH).ok_or(Error::SignedOut)?);
        match self.send("POST", "/auth/refresh", Body::Json(json!({ "refresh_token": refresh.as_str() })), &[]) {
            Ok(data) => {
                let t: Tokens = parse(&data)?;
                self.vault.write(REFRESH, &t.refresh_token)?;
                let token = Zeroizing::new(t.access_token);
                *slot = Some((token.clone(), Instant::now() + Duration::from_secs(t.expires_in.saturating_sub(60))));
                Ok(token)
            }
            Err(Error::Api { status: 401 | 403, .. }) => {
                self.vault.forget(REFRESH);
                *slot = None;
                Err(Error::SignedOut)
            }
            Err(e) => Err(e),
        }
    }

    pub fn sign_out(&self) {
        // The server ends the session if it can be reached. This computer forgets it either way.
        let _ = self.signed("POST", "/auth/logout", || Body::None, &[]);
        self.vault.forget(REFRESH);
        *self.access.lock().unwrap() = None;
    }

    // --- Meetings ---
    pub fn capture_session(&self, meeting: &str) -> Result<CaptureSession> {
        self.call("POST", &format!("/meetings/{}/capture-session", id(meeting)?), Value::Null)
    }

    pub fn bookmark(&self, meeting: &str, at_ms: u64) -> Result<()> {
        self.call::<Value>("POST", &format!("/meetings/{}/bookmarks", id(meeting)?), json!({ "at_ms": at_ms, "label": "Bookmark" })).map(drop)
    }

    pub fn live_audio(&self, meeting: &str, clip: &LiveClip) -> Result<()> {
        let edge = format!("stratum-{}", uuid::Uuid::new_v4().simple());
        let mut form = format!("--{edge}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"live.wav\"\r\nContent-Type: audio/wav\r\n\r\n").into_bytes();
        form.extend(&clip.wav);
        form.extend(format!("\r\n--{edge}--\r\n").as_bytes());
        let mime = format!("multipart/form-data; boundary={edge}");
        let path = format!("/meetings/{}/live-audio?offset_ms={}&track={}", id(meeting)?, clip.offset_ms, clip.track.name());
        self.signed("POST", &path, || Body::Bytes(&form, &mime), &[]).map(drop)
    }

    // --- Uploads ---
    pub fn open_upload(&self, m: &Meta) -> Result<Upload> {
        let started = m.started_at.format(&time::format_description::well_known::Rfc3339).unwrap_or_default();
        let filename = format!("{}-{}.wav", m.track.name(), started.get(..19).unwrap_or("recording").replace(':', "-"));
        let body = json!({ "upload_key": m.upload_key, "track": m.track, "filename": filename, "sample_rate": m.sample_rate, "channels": m.channels, "started_at": started });
        self.call("POST", &format!("/meetings/{}/recordings", id(&m.meeting_id)?), body)
    }

    pub fn put_part(&self, recording: &str, sequence: u32, data: &[u8]) -> Result<()> {
        let sum = hex(&Sha256::digest(data));
        self.signed("PUT", &format!("/recordings/{}/chunks/{sequence}", id(recording)?), || Body::Bytes(data, "application/octet-stream"), &[("X-Chunk-Sha256", &sum)]).map(drop)
    }

    pub fn complete(&self, recording: &str, parts: u32, sha256: &str) -> Result<Recording> {
        self.call("POST", &format!("/recordings/{}/complete", id(recording)?), json!({ "total_chunks": parts, "sha256": sha256 }))
    }

    // --- Backups ---
    /// Ask for a fresh backup. The server joins this to one that is already running.
    pub fn request_backup(&self) -> Result<String> {
        #[derive(Deserialize)]
        struct Asked {
            job_id: String,
        }
        self.call::<Asked>("POST", "/ops/backups/copies", json!({})).map(|a| a.job_id)
    }

    pub fn backup_state(&self, job: &str) -> Result<BackupState> {
        self.call("GET", &format!("/ops/backups/copies/{}", id(job)?), Value::Null)
    }

    /// The bytes from `start` up to, but not including, `end`.
    pub fn backup_part(&self, backup: &str, start: u64, end: u64) -> Result<Vec<u8>> {
        let range = format!("bytes={start}-{}", end - 1);
        let data = self.signed("GET", &format!("/ops/backups/{}/archive", id(backup)?), || Body::None, &[("Range", &range)])?;
        if data.len() as u64 == end - start { Ok(data) } else { Err(Error::Offline) }
    }

    pub fn backup_receipt(&self, backup: &str, verified: bool, sha256: Option<&str>, reason: Option<&str>) -> Result<()> {
        let reason = reason.map(|r| r.chars().take(300).collect::<String>());
        let body = if verified { json!({ "outcome": "verified", "sha256": sha256 }) } else { json!({ "outcome": "failed", "reason": reason }) };
        self.signed("POST", &format!("/ops/backups/{}/receipt", id(backup)?), || Body::Json(body.clone()), &[]).map(drop)
    }
}

/// Identifiers go into addresses, so only real ones are accepted.
fn id(text: &str) -> Result<uuid::Uuid> {
    uuid::Uuid::parse_str(text).map_err(|_| Error::invalid("That record was not found"))
}
fn parse<T: DeserializeOwned>(data: &[u8]) -> Result<T> {
    serde_json::from_slice(data).map_err(|_| Error::invalid("The server sent an answer this version does not understand. Update the Windows app"))
}
