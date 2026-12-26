use std::fmt;

pub type Result<T> = std::result::Result<T, Error>;

/// Messages are shown to the person as they are. They never contain tokens, audio or file contents.
#[derive(Debug)]
pub enum Error {
    /// The server cannot be reached. Work is kept and tried again.
    Offline,
    /// This computer has to sign in again.
    SignedOut,
    Api {
        status: u16,
        code: String,
        message: String,
    },
    Io(std::io::Error),
    /// A spool file was changed or damaged, or was written with a different key.
    Damaged,
    Invalid(String),
}

impl Error {
    pub fn invalid(text: impl Into<String>) -> Self {
        Self::Invalid(text.into())
    }
    /// Trying again later can succeed without the person doing anything.
    pub fn retryable(&self) -> bool {
        match self {
            Self::Offline => true,
            Self::Api { status, .. } => *status >= 500 || *status == 429 || *status == 408,
            _ => false,
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Offline => f.write_str("The Stratum server cannot be reached. Check that Tailscale is connected"),
            Self::SignedOut => f.write_str("Sign in again on this computer"),
            Self::Api { message, .. } => f.write_str(message),
            Self::Io(e) if e.kind() == std::io::ErrorKind::StorageFull => f.write_str("This computer's disk is full"),
            Self::Io(e) => write!(f, "This computer could not read or write the recording: {e}"),
            Self::Damaged => f.write_str("Part of this recording on this computer is damaged and cannot be opened"),
            Self::Invalid(text) => f.write_str(text),
        }
    }
}
impl std::error::Error for Error {}
impl From<std::io::Error> for Error {
    fn from(e: std::io::Error) -> Self {
        Self::Io(e)
    }
}
