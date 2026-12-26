//! Windows audio devices through WASAPI. Call audio is a loopback of what a speaker or headset plays.
use capture_core::{Error, Result, spool::Track, wav::to_i16};
use cpal::{
    Data, ErrorKind, FromSample, Sample, SampleFormat, SizedSample, Stream, StreamConfig,
    traits::{DeviceTrait, HostTrait, StreamTrait},
};
use serde::Serialize;
use std::{
    str::FromStr,
    sync::mpsc::{SyncSender, sync_channel},
    time::{Duration, Instant},
};

#[derive(Serialize)]
pub struct Device {
    id: String,
    name: String,
    kind: Track,
    is_default: bool,
}

pub enum Event {
    Sound {
        track: Track,
        samples: Vec<i16>,
        at: Instant,
    },
    /// The device was unplugged or changed. Recording continues on the other track while this one is opened again.
    Lost {
        track: Track,
    },
}

pub struct Open {
    pub stream: Stream,
    pub sample_rate: u32,
    pub channels: u16,
}

pub fn devices() -> Result<Vec<Device>> {
    let host = cpal::default_host();
    let mut found = Vec::new();
    for (track, default) in [(Track::Microphone, host.default_input_device()), (Track::Loopback, host.default_output_device())] {
        let default = default.and_then(|d| d.id().ok()).map(|i| i.to_string());
        let list: Vec<cpal::Device> = match track {
            Track::Microphone => host.input_devices().map_err(explain)?.collect(),
            Track::Loopback => host.output_devices().map_err(explain)?.collect(),
        };
        for d in list {
            let (Ok(id), Ok(about)) = (d.id(), d.description()) else { continue };
            let id = id.to_string();
            found.push(Device { is_default: Some(&id) == default.as_ref(), id, name: about.name().to_owned(), kind: track });
        }
    }
    Ok(found)
}

/// Open a device and send its sound to `sink`. `format` keeps the rate and channels of a recording that is already running.
pub fn open(track: Track, id: Option<&str>, format: Option<(u32, u16)>, sink: SyncSender<Event>) -> Result<Open> {
    let host = cpal::default_host();
    let chosen = id.and_then(|i| cpal::DeviceId::from_str(i).ok()).and_then(|i| host.device_by_id(&i));
    let device = match (chosen, track) {
        (Some(d), _) => d,
        (None, _) if id.is_some() && format.is_none() => return Err(Error::invalid("That sound device is no longer connected. Choose another")),
        (None, Track::Microphone) => host.default_input_device().ok_or_else(|| Error::invalid("Windows has no microphone"))?,
        (None, Track::Loopback) => host.default_output_device().ok_or_else(|| Error::invalid("Windows has no speakers or headset"))?,
    };
    let preferred = match track {
        Track::Microphone => device.default_input_config(),
        Track::Loopback => device.default_output_config(),
    }
    .map_err(explain)?;
    let mut config: StreamConfig = preferred.config();
    if let Some((rate, channels)) = format {
        (config.sample_rate, config.channels) = (rate, channels);
    }
    let lost = sink.clone();
    let on_error = move |e: cpal::Error| {
        if matches!(e.kind(), ErrorKind::DeviceNotAvailable | ErrorKind::StreamInvalidated | ErrorKind::DeviceChanged | ErrorKind::HostUnavailable) {
            let _ = lost.try_send(Event::Lost { track });
        }
    };
    let kind = preferred.sample_format();
    // A full queue drops the block instead of holding up Windows audio. The recorder fills the gap with silence.
    let on_sound = move |data: &Data, _: &cpal::InputCallbackInfo| {
        let _ = sink.try_send(Event::Sound { track, samples: convert(data), at: Instant::now() });
    };
    let stream = device.build_input_stream_raw(config, kind, on_sound, on_error, Some(Duration::from_secs(5))).map_err(explain)?;
    stream.play().map_err(explain)?;
    Ok(Open { stream, sample_rate: config.sample_rate, channels: config.channels })
}

fn convert(data: &Data) -> Vec<i16> {
    fn each<T: SizedSample>(data: &Data) -> Vec<i16>
    where
        f32: FromSample<T>,
    {
        data.as_slice::<T>().unwrap_or_default().iter().map(|s| to_i16(f32::from_sample(*s))).collect()
    }
    match data.sample_format() {
        SampleFormat::I16 => data.as_slice::<i16>().unwrap_or_default().to_vec(),
        SampleFormat::F32 => each::<f32>(data),
        SampleFormat::F64 => each::<f64>(data),
        SampleFormat::I24 => each::<cpal::I24>(data),
        SampleFormat::I32 => each::<i32>(data),
        SampleFormat::I8 => each::<i8>(data),
        SampleFormat::U8 => each::<u8>(data),
        SampleFormat::U16 => each::<u16>(data),
        _ => Vec::new(),
    }
}

/// Listen for three seconds and return the loudest sample of each. Nothing is stored.
pub fn test(microphone: Option<&str>, loopback: Option<&str>) -> Result<(f32, f32)> {
    let (tx, rx) = sync_channel(512);
    let mut open_streams = Vec::new();
    for (track, id) in [(Track::Microphone, microphone), (Track::Loopback, loopback)] {
        if id.is_some() {
            open_streams.push(open(track, id, None, tx.clone())?);
        }
    }
    let (end, mut peaks) = (Instant::now() + Duration::from_secs(3), (0f32, 0f32));
    while let Some(left) = end.checked_duration_since(Instant::now()) {
        if let Ok(Event::Sound { track, samples, .. }) = rx.recv_timeout(left) {
            let peak = samples.iter().map(|s| f32::from(s.unsigned_abs()) / 32768.0).fold(0.0, f32::max);
            let slot = if track == Track::Microphone { &mut peaks.0 } else { &mut peaks.1 };
            *slot = slot.max(peak);
        }
    }
    Ok(peaks)
}

fn explain(e: cpal::Error) -> Error {
    Error::invalid(match e.kind() {
        ErrorKind::PermissionDenied => "Windows blocked the microphone. Allow desktop apps in Windows Settings, Privacy and security, Microphone",
        ErrorKind::DeviceBusy => "Another program has sole use of that sound device. Close it, or choose another device",
        ErrorKind::DeviceNotAvailable | ErrorKind::StreamInvalidated | ErrorKind::DeviceChanged => "That sound device is no longer connected. Choose another",
        ErrorKind::HostUnavailable => "The Windows audio service is not running",
        ErrorKind::UnsupportedConfig => "That device's sound format is not supported",
        _ => "Windows could not open that sound device",
    })
}
