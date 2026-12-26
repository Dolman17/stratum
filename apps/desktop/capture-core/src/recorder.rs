//! Turns device audio into encrypted parts. Time is passed in, so tests need neither devices nor waiting.
use crate::{
    Error, Result,
    spool::{Entry, Store, Track},
    wav,
};
use std::{
    sync::Arc,
    time::{Duration, Instant},
};

const PART: Duration = Duration::from_secs(5);
const LIVE: Duration = Duration::from_secs(10);
/// Windows sends no call audio while nothing is playing. Gaps longer than this become silence, so both tracks stay in step.
const GAP: Duration = Duration::from_millis(250);
const IDLE: Duration = Duration::from_millis(1000);
/// Recording does not start below this, and stops itself at `FLOOR`.
pub const WARN: u64 = 2 * 1024 * 1024 * 1024;
pub const FLOOR: u64 = 512 * 1024 * 1024;
/// The spool never grows past this, however long the server is away.
pub const SPOOL_LIMIT: u64 = 20 * 1024 * 1024 * 1024;

pub struct Input {
    pub track: Track,
    pub sample_rate: u32,
    pub channels: u16,
}

/// A short 16 kHz copy for live transcription.
pub struct LiveClip {
    pub track: Track,
    pub offset_ms: u64,
    pub wav: Vec<u8>,
}

struct Line {
    entry: Entry,
    held: Vec<i16>,
    frames: u64,
    parts: u32,
    data: u64,
    level: f32,
    live: Vec<i16>,
    live_from: u64,
}

pub struct Recorder {
    store: Arc<Store>,
    lines: Vec<Line>,
    live: bool,
    running: Option<Instant>,
    before: Duration,
}

impl Recorder {
    pub fn start(store: Arc<Store>, host: &str, meeting_id: &str, inputs: &[Input], live: bool, now: Instant) -> Result<Self> {
        if inputs.is_empty() {
            return Err(Error::invalid("Choose a microphone or call audio to record"));
        }
        if store.free_space() < WARN {
            return Err(Error::invalid("Less than 2 GB of disk space is free. Free some space, then start again"));
        }
        if store.used() > SPOOL_LIMIT / 2 {
            return Err(Error::invalid("Too many recordings are waiting on this computer. Upload or delete them first"));
        }
        let mut lines = Vec::new();
        for i in inputs {
            if i.channels == 0 || i.sample_rate < 8000 {
                return Err(Error::invalid("That device's sound format is not supported"));
            }
            let entry = store.create(host, meeting_id, i.track, i.sample_rate, i.channels)?;
            lines.push(Line { entry, held: Vec::new(), frames: 0, parts: 0, data: 0, level: 0.0, live: Vec::new(), live_from: 0 });
        }
        Ok(Self { store, lines, live, running: Some(now), before: Duration::ZERO })
    }

    pub fn elapsed(&self, now: Instant) -> Duration {
        self.before + self.running.map_or(Duration::ZERO, |s| now.saturating_duration_since(s))
    }

    pub fn paused(&self) -> bool {
        self.running.is_none()
    }

    pub fn pause(&mut self, now: Instant) -> Result<()> {
        self.fill(now, GAP)?;
        self.before = self.elapsed(now);
        self.running = None;
        self.lines.iter_mut().for_each(|l| l.level = 0.0);
        Ok(())
    }

    pub fn resume(&mut self, now: Instant) {
        self.running.get_or_insert(now);
    }

    /// The latest peak, 0 to 1.
    pub fn level(&self, track: Track) -> f32 {
        self.lines.iter().find(|l| l.entry.meta.track == track).map_or(0.0, |l| l.level)
    }

    /// Bytes recorded so far, including what is not yet on disk.
    pub fn bytes(&self) -> u64 {
        self.lines.iter().map(|l| l.data + l.held.len() as u64 * 2).sum()
    }

    pub fn entries(&self) -> Vec<Entry> {
        self.lines.iter().map(|l| l.entry.clone()).collect()
    }

    /// Add sound that has just arrived. Sound that arrives while paused is dropped here as well as at the device.
    pub fn push(&mut self, track: Track, samples: &[i16], now: Instant) -> Result<()> {
        if self.running.is_none() {
            return Ok(());
        }
        let elapsed = self.elapsed(now);
        let live = self.live;
        let Some(line) = self.lines.iter_mut().find(|l| l.entry.meta.track == track) else { return Ok(()) };
        let new = (samples.len() / usize::from(line.entry.meta.channels)) as u64;
        line.silence(elapsed.saturating_sub(line.span(new)), GAP, live);
        let peak = samples.iter().map(|s| f32::from(s.unsigned_abs()) / 32768.0).fold(0.0, f32::max);
        line.level = peak.max(line.level * 0.8).min(1.0);
        line.add(samples, live);
        line.flush(&self.store, false)
    }

    /// Call about four times a second. It fills quiet tracks with silence and returns clips that are due for live transcription.
    pub fn tick(&mut self, now: Instant) -> Result<Vec<LiveClip>> {
        if self.running.is_some() {
            self.fill(now, IDLE)?;
        }
        Ok(self.lines.iter_mut().filter_map(|l| l.clip(LIVE)).collect())
    }

    fn fill(&mut self, now: Instant, tolerance: Duration) -> Result<()> {
        let (elapsed, live) = (self.elapsed(now), self.live);
        for line in &mut self.lines {
            if line.silence(elapsed, tolerance, live) {
                line.level = 0.0;
            }
            line.flush(&self.store, false)?;
        }
        Ok(())
    }

    /// A WAV file cannot be longer than this.
    pub fn full(&self) -> bool {
        self.lines.iter().any(|l| l.data + l.held.len() as u64 * 2 >= wav::MAX_DATA)
    }

    /// Write what is left and close every track. Returns the finished recordings and the last live clips.
    pub fn stop(mut self, now: Instant) -> Result<(Vec<Entry>, Vec<LiveClip>)> {
        if self.running.is_some() {
            self.pause(now)?;
        }
        let clips = self.lines.iter_mut().filter_map(|l| l.clip(Duration::from_secs(1))).collect();
        let mut done = Vec::new();
        for mut line in self.lines {
            line.flush(&self.store, true)?;
            self.store.finish(&mut line.entry)?;
            done.push(line.entry);
        }
        Ok((done, clips))
    }
}

impl Line {
    fn span(&self, frames: u64) -> Duration {
        Duration::from_secs_f64(frames as f64 / f64::from(self.entry.meta.sample_rate))
    }

    fn silence(&mut self, until: Duration, tolerance: Duration, live: bool) -> bool {
        let missing = until.saturating_sub(self.span(self.frames));
        if missing <= tolerance {
            return false;
        }
        let frames = (missing.as_secs_f64() * f64::from(self.entry.meta.sample_rate)) as usize;
        self.add(&vec![0; frames * usize::from(self.entry.meta.channels)], live);
        true
    }

    fn add(&mut self, samples: &[i16], live: bool) {
        self.held.extend_from_slice(samples);
        if live {
            self.live.extend_from_slice(samples);
        }
        self.frames += (samples.len() / usize::from(self.entry.meta.channels)) as u64;
    }

    fn flush(&mut self, store: &Store, all: bool) -> Result<()> {
        // Very high sample rates are cut sooner, because the server takes at most 4 MiB in one part.
        let size =
            ((PART.as_secs() * u64::from(self.entry.meta.sample_rate)) as usize).min(1_000_000 / usize::from(self.entry.meta.channels)) * usize::from(self.entry.meta.channels);
        while self.held.len() >= size || (all && !self.held.is_empty()) {
            let rest = self.held.split_off(size.min(self.held.len()));
            let bytes: Vec<u8> = self.held.iter().flat_map(|s| s.to_le_bytes()).collect();
            store.write_part(&self.entry, self.parts + 1, &bytes)?;
            self.parts += 1;
            self.data += bytes.len() as u64;
            self.held = rest;
        }
        Ok(())
    }

    fn clip(&mut self, at_least: Duration) -> Option<LiveClip> {
        let (rate, channels) = (self.entry.meta.sample_rate, self.entry.meta.channels);
        let frames = (self.live.len() / usize::from(channels)) as u64;
        if frames == 0 || self.span(frames) < at_least {
            return None;
        }
        let samples = std::mem::take(&mut self.live);
        let from = self.live_from;
        self.live_from += frames;
        // Nothing was said, so there is nothing to transcribe.
        if samples.iter().all(|s| s.unsigned_abs() < 40) {
            return None;
        }
        Some(LiveClip { track: self.entry.meta.track, offset_ms: from * 1000 / u64::from(rate), wav: wav::speech_copy(&samples, rate, channels) })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: u32 = 16_000;
    fn begin(live: bool) -> (tempfile::TempDir, Arc<Store>, Recorder, Instant) {
        let dir = tempfile::tempdir().unwrap();
        let store = Arc::new(Store::open(dir.path(), [1; 32]).unwrap());
        let t = Instant::now();
        let inputs = [Input { track: Track::Microphone, sample_rate: RATE, channels: 1 }, Input { track: Track::Loopback, sample_rate: 48_000, channels: 2 }];
        let r = Recorder::start(store.clone(), "h", "m", &inputs, live, t).unwrap();
        (dir, store, r, t)
    }
    fn ms(n: u64) -> Duration {
        Duration::from_millis(n)
    }
    fn seconds(store: &Store, e: &Entry) -> f64 {
        store.bytes(e) as f64 / f64::from(e.meta.sample_rate) / f64::from(e.meta.channels) / 2.0
    }

    #[test]
    fn both_tracks_stay_in_step_when_the_call_is_quiet() {
        let (_d, store, mut r, t) = begin(false);
        for i in 1..=120 {
            r.push(Track::Microphone, &[500; 1600], t + ms(i * 100)).unwrap();
            // The other side speaks only from second 8 to 9.
            if (81..=90).contains(&i) {
                r.push(Track::Loopback, &[9000; 9600], t + ms(i * 100)).unwrap();
            }
            r.tick(t + ms(i * 100)).unwrap();
        }
        assert!(r.level(Track::Microphone) > 0.01 && r.level(Track::Loopback) < 0.001);
        let (done, _) = r.stop(t + ms(12_000)).unwrap();
        for e in &done {
            assert!((seconds(&store, e) - 12.0).abs() < 0.3, "{} {}", e.meta.track.name(), seconds(&store, e));
        }
        let call: Vec<i16> = (1..=store.audio_parts(&done[1]))
            .flat_map(|n| store.read_part(&done[1], n).unwrap())
            .collect::<Vec<u8>>()
            .chunks_exact(2)
            .map(|b| i16::from_le_bytes([b[0], b[1]]))
            .collect();
        let first = call.iter().position(|s| *s != 0).unwrap() as f64 / 96_000.0;
        assert!((first - 8.0).abs() < 0.3, "{first}");
        assert_eq!(call.iter().filter(|s| **s == 9000).count(), 96_000);
    }

    #[test]
    fn nothing_is_kept_while_paused() {
        let (_d, store, mut r, t) = begin(false);
        r.push(Track::Microphone, &[100; 16_000], t + ms(1000)).unwrap();
        r.pause(t + ms(1000)).unwrap();
        for i in 0..50 {
            r.push(Track::Microphone, &[7777; 1600], t + ms(1000 + i * 100)).unwrap();
            r.tick(t + ms(1000 + i * 100)).unwrap();
        }
        assert_eq!(r.elapsed(t + ms(60_000)), ms(1000));
        r.resume(t + ms(61_000));
        r.push(Track::Microphone, &[100; 16_000], t + ms(62_000)).unwrap();
        assert_eq!(r.elapsed(t + ms(62_000)), ms(2000));
        let (done, _) = r.stop(t + ms(62_000)).unwrap();
        let data: Vec<u8> = (1..=store.audio_parts(&done[0])).flat_map(|n| store.read_part(&done[0], n).unwrap()).collect();
        assert_eq!(data.len(), 64_000);
        assert!(data.chunks_exact(2).all(|b| i16::from_le_bytes([b[0], b[1]]) == 100));
    }

    #[test]
    fn live_clips_carry_their_place_in_the_recording_and_skip_silence() {
        let (_d, _store, mut r, t) = begin(true);
        let mut clips = Vec::new();
        for i in 1..=25 {
            r.push(Track::Microphone, &[3000; 16_000], t + ms(i * 1000)).unwrap();
            clips.extend(r.tick(t + ms(i * 1000)).unwrap());
        }
        clips.extend(r.stop(t + ms(25_000)).unwrap().1);
        assert_eq!(
            clips.iter().map(|c| (c.track, c.offset_ms, c.wav.len())).collect::<Vec<_>>(),
            [(Track::Microphone, 0, 320_044), (Track::Microphone, 10_000, 320_044), (Track::Microphone, 20_000, 160_044)]
        );
    }

    #[test]
    fn parts_stay_under_the_server_limit_at_high_sample_rates() {
        let dir = tempfile::tempdir().unwrap();
        let store = Arc::new(Store::open(dir.path(), [1; 32]).unwrap());
        let t = Instant::now();
        let mut r = Recorder::start(store.clone(), "h", "m", &[Input { track: Track::Microphone, sample_rate: 192_000, channels: 8 }], false, t).unwrap();
        r.push(Track::Microphone, &vec![1; 192_000 * 8 * 3], t + ms(3000)).unwrap();
        let (done, _) = r.stop(t + ms(3000)).unwrap();
        for n in 1..=store.audio_parts(&done[0]) {
            let len = store.read_part(&done[0], n).unwrap().len();
            assert!(len <= 4 * 1024 * 1024 && len.is_multiple_of(16));
        }
        assert_eq!(store.bytes(&done[0]), 192_000 * 16 * 3);
    }

    #[test]
    fn needs_an_input() {
        let dir = tempfile::tempdir().unwrap();
        let store = Arc::new(Store::open(dir.path(), [1; 32]).unwrap());
        assert!(Recorder::start(store, "h", "m", &[], false, Instant::now()).is_err());
    }
}
