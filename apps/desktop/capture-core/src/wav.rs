//! 16-bit PCM WAV, kept at the device's own sample rate.

pub const HEADER: usize = 44;
/// A WAV size field is 32 bits. Stop well before it, and before the server's 4 GiB limit.
pub const MAX_DATA: u64 = 4_000_000_000;

pub fn header(rate: u32, channels: u16, data: u32) -> [u8; HEADER] {
    let block = channels * 2;
    let mut h = [0u8; HEADER];
    h[..4].copy_from_slice(b"RIFF");
    h[4..8].copy_from_slice(&(data + 36).to_le_bytes());
    h[8..16].copy_from_slice(b"WAVEfmt ");
    h[16..20].copy_from_slice(&16u32.to_le_bytes());
    h[20..22].copy_from_slice(&1u16.to_le_bytes());
    h[22..24].copy_from_slice(&channels.to_le_bytes());
    h[24..28].copy_from_slice(&rate.to_le_bytes());
    h[28..32].copy_from_slice(&(rate * u32::from(block)).to_le_bytes());
    h[32..34].copy_from_slice(&block.to_le_bytes());
    h[34..36].copy_from_slice(&16u16.to_le_bytes());
    h[36..40].copy_from_slice(b"data");
    h[40..].copy_from_slice(&data.to_le_bytes());
    h
}

pub fn to_i16(x: f32) -> i16 {
    (x.clamp(-1.0, 1.0) * 32767.0).round() as i16
}

/// A small 16 kHz mono copy for live transcription. The recording itself is never resampled.
pub fn speech_copy(samples: &[i16], rate: u32, channels: u16) -> Vec<u8> {
    let ch = usize::from(channels.max(1));
    let mono: Vec<f32> = samples.chunks_exact(ch).map(|f| f.iter().map(|s| f32::from(*s)).sum::<f32>() / ch as f32).collect();
    let step = f64::from(rate) / 16_000.0;
    let count = (mono.len() as f64 / step) as usize;
    let mut out = Vec::with_capacity(HEADER + count * 2);
    out.extend(header(16_000, 1, (count * 2) as u32));
    for i in 0..count {
        // Averaging each output sample's span also removes most of what is above 8 kHz.
        let from = (i as f64 * step) as usize;
        let to = (((i + 1) as f64 * step) as usize).clamp(from + 1, mono.len().max(from + 1));
        let span = &mono[from.min(mono.len() - 1)..to.min(mono.len())];
        out.extend(((span.iter().sum::<f32>() / span.len().max(1) as f32) as i16).to_le_bytes());
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_speech_copy_keeps_length_and_pitch() {
        let tone: Vec<i16> = (0..44_100).flat_map(|i| [to_i16((i as f32 * 440.0 * std::f32::consts::TAU / 44_100.0).sin() * 0.5); 2]).collect();
        let wav = speech_copy(&tone, 44_100, 2);
        assert_eq!(wav.len(), HEADER + 16_000 * 2);
        assert_eq!(&wav[24..28], &16_000u32.to_le_bytes());
        let s: Vec<i16> = wav[HEADER..].chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]])).collect();
        let crossings = s.windows(2).filter(|w| w[0] < 0 && w[1] >= 0).count();
        assert!((438..=441).contains(&crossings), "{crossings}");
        assert_eq!(speech_copy(&[], 48_000, 2).len(), HEADER);
    }
}
