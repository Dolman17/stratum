//! Everything the Windows app does with a recording apart from opening audio devices and drawing windows.
#![forbid(unsafe_code)]

pub mod api;
pub mod error;
pub mod host;
pub mod hotkeys;
pub mod recorder;
pub mod spool;
pub mod upload;
pub mod wav;

pub use error::{Error, Result};
