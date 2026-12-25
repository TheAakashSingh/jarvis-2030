// Audio in: the default microphone (cpal: WASAPI on Windows, ALSA on Linux, which PipeWire and PulseAudio
// both answer) or a WAV file played in real time (dev tests), both mixed down to mono 16 kHz for Parakeet and
// metered for the listening animation.

use crate::{Ev, RATE};
#[cfg(any(windows, target_os = "linux"))]
use crate::log;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::Sender;
use std::sync::{Arc, Mutex};


/// Mono, any rate in, 16 kHz out. Each output sample averages the input it covers (a box filter),
/// which is enough anti-aliasing for speech.
pub struct Resampler {
    step: f64,
    next: f64,
    base: usize,
    hist: Vec<f32>,
}

impl Resampler {
    pub fn new(rate: u32) -> Self {
        Resampler { step: rate as f64 / RATE as f64, next: 0.0, base: 0, hist: Vec::new() }
    }

    pub fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        if self.step == 1.0 {
            return out.extend_from_slice(input);
        }
        self.hist.extend_from_slice(input);
        let half = (self.step / 2.0).max(0.5);
        loop {
            let lo = (self.next - half).floor().max(0.0) as usize;
            let hi = (self.next + half).ceil() as usize;
            if hi > self.base + self.hist.len() {
                break;
            }
            let s = &self.hist[lo - self.base..hi - self.base];
            out.push(s.iter().sum::<f32>() / s.len() as f32);
            self.next += self.step;
        }
        let keep = ((self.next - half).floor().max(0.0) as usize).max(self.base);
        self.hist.drain(..keep - self.base);
        self.base = keep;
    }
}

/// Noise removal (RNNoise): fans, traffic, keyboard and room hum go, the voice stays. It works on 10 ms pieces at
/// 48 kHz, so sound at another rate is brought there first; what comes out is 48 kHz.
pub struct Denoiser {
    state: Box<nnnoiseless::DenoiseState<'static>>,
    up: Option<Upsampler>,
    pending: Vec<f32>,
    first: bool,
    /// Pieces left before the gap after a voice is hushed, and how loud things are let through now (0 to 1).
    hold: u32,
    gain: f32,
}

/// Any rate up (or slightly down) to 48 kHz, straight lines between samples.
struct Upsampler {
    step: f64,
    at: f64,
    last: f32,
}

impl Upsampler {
    fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        for &s in input {
            while self.at < 1.0 {
                out.push(self.last + (s - self.last) * self.at as f32);
                self.at += self.step;
            }
            self.at -= 1.0;
            self.last = s;
        }
    }
}

pub const CLEAN_RATE: u32 = 48_000;

impl Denoiser {
    pub fn new(rate: u32) -> Self {
        let up = (rate != CLEAN_RATE).then(|| Upsampler { step: rate as f64 / CLEAN_RATE as f64, at: 0.0, last: 0.0 });
        Denoiser { state: nnnoiseless::DenoiseState::new(), up, pending: Vec::new(), first: true, hold: 0, gain: 1.0 }
    }

    pub fn push(&mut self, input: &[f32], out: &mut Vec<f32>) {
        const N: usize = nnnoiseless::DenoiseState::FRAME_SIZE;
        match self.up.as_mut() {
            Some(u) => u.push(input, &mut self.pending),
            None => self.pending.extend_from_slice(input),
        }
        let whole = self.pending.len() / N * N;
        let (mut frame, mut clean) = ([0.0f32; N], [0.0f32; N]);
        for piece in self.pending[..whole].chunks_exact(N) {
            // RNNoise counts in 16-bit sample values.
            for (f, s) in frame.iter_mut().zip(piece) {
                *f = s * 32768.0;
            }
            let speech = self.state.process_frame(&mut clean, &frame);
            // Between words what little noise is left is turned well down, not cut: a soft word start still comes through.
            // It opens at once for a voice and closes 0.4 s after one.
            self.hold = if speech > 0.35 { 40 } else { self.hold.saturating_sub(1) };
            let want = if self.hold > 0 { 1.0 } else { 0.08 };
            self.gain += (want - self.gain) * if want > self.gain { 0.7 } else { 0.08 };
            // Its first piece is only the filter warming up.
            if std::mem::take(&mut self.first) {
                out.extend(std::iter::repeat_n(0.0, N));
                continue;
            }
            out.extend(clean.iter().map(|s| (s / 32768.0 * self.gain).clamp(-1.0, 1.0)));
        }
        self.pending.drain(..whole);
    }
}

/// Whether the microphone goes through noise removal (JARVIS_DENOISE=off turns it off, to compare).
fn denoise_on() -> bool {
    std::env::var("JARVIS_DENOISE").map_or(true, |v| v != "off")
}

/// Where captured audio goes: the take buffer (16 kHz mono) and level events.
pub struct Sink {
    buf: Arc<Mutex<Vec<f32>>>,
    tx: Sender<Ev>,
    resampler: Option<Resampler>,
    channels: usize,
    mono: Vec<f32>,
    out: Vec<f32>,
    deaf: Arc<AtomicBool>,
    denoise: Option<Denoiser>,
    clean: Vec<f32>,
}

impl Sink {
    pub fn with_deaf(buf: Arc<Mutex<Vec<f32>>>, tx: Sender<Ev>, deaf: Arc<AtomicBool>) -> Self {
        Sink { buf, tx, resampler: None, channels: 1, mono: Vec::new(), out: Vec::new(), deaf, denoise: None, clean: Vec::new() }
    }

    fn start(&mut self, rate: u32, channels: usize) {
        self.denoise = denoise_on().then(|| Denoiser::new(rate));
        self.resampler = Some(Resampler::new(if self.denoise.is_some() { CLEAN_RATE } else { rate }));
        self.channels = channels.max(1);
    }

    /// Interleaved samples at the rate and channel count given to start().
    pub fn feed(&mut self, data: &[f32]) {
        let ch = self.channels;
        self.mono.clear();
        self.mono.extend(data.chunks(ch).map(|f| f.iter().sum::<f32>() / f.len() as f32));
        if self.mono.is_empty() {
            return;
        }
        if let Some(d) = self.denoise.as_mut() {
            self.clean.clear();
            d.push(&self.mono, &mut self.clean);
            std::mem::swap(&mut self.mono, &mut self.clean);
            if self.mono.is_empty() {
                return; // less than one piece so far
            }
        }
        // The level is the cleaned sound's: a fan no longer looks like someone talking.
        let rms = (self.mono.iter().map(|s| s * s).sum::<f32>() / self.mono.len() as f32).sqrt();
        // Same scale as the Mac helper: about -55 dB is silence, -15 dB is loud speech.
        let level = ((20.0 * rms.max(1e-7).log10() as f64 + 55.0) / 40.0).clamp(0.0, 1.0);
        if self.deaf.load(Ordering::Relaxed) {
            let _ = self.tx.send(Ev::Level(0.0));
            return;
        }
        self.out.clear();
        if let Some(r) = self.resampler.as_mut() {
            r.push(&self.mono, &mut self.out);
        }
        self.buf.lock().unwrap().extend_from_slice(&self.out);
        let _ = self.tx.send(Ev::Level(level));
    }
}

/// Why the microphone didn't open or stopped: "missing", "busy", "blocked", "lost" or "failed", with the
/// system's own words. The app turns the reason into what Jarvis says.
#[derive(Debug, Clone, PartialEq)]
pub struct MicError {
    pub reason: &'static str,
    pub detail: String,
}

impl MicError {
    pub fn new(reason: &'static str, detail: impl Into<String>) -> Self {
        MicError { reason, detail: detail.into() }
    }
}

// E_ACCESSDENIED, which cpal passes on as an unclassified backend error: what a Windows desktop app gets when a
// privacy switch, a policy or security software keeps it off the microphone.
#[cfg(any(windows, target_os = "linux"))]
const ACCESS_DENIED: &str = "(os error -2147024891)";

/// A cpal error as a MicError, or None for a glitch the stream carries on through (a dropped buffer, a refused
/// priority boost, a rerouted default), which must not end the take. `opening`: while starting, not mid-take.
#[cfg(any(windows, target_os = "linux"))]
pub fn mic_problem(e: &cpal::Error, opening: bool) -> Option<MicError> {
    use cpal::ErrorKind::*;
    let detail = e.to_string();
    let reason = match e.kind() {
        Xrun | RealtimeDenied | DeviceChanged => return None,
        PermissionDenied => "blocked",
        _ if detail.contains(ACCESS_DENIED) => "blocked",
        DeviceBusy => "busy",
        DeviceNotAvailable if opening => "missing",
        DeviceNotAvailable | StreamInvalidated => "lost",
        _ => "failed",
    };
    Some(MicError { reason, detail })
}

#[cfg(any(windows, target_os = "linux"))]
fn open_failed(e: cpal::Error) -> MicError {
    mic_problem(&e, true).unwrap_or_else(|| MicError::new("failed", e.to_string()))
}

/// Recording stops when this is dropped.
pub struct Source {
    #[cfg(any(windows, target_os = "linux"))]
    _stream: Option<cpal::Stream>,
    stop: Arc<AtomicBool>,
}

impl Drop for Source {
    fn drop(&mut self) {
        self.stop.store(true, Ordering::Relaxed);
    }
}

pub fn read_wav(path: &Path) -> Result<(Vec<f32>, u32), String> {
    let mut r = hound::WavReader::open(path).map_err(|e| e.to_string())?;
    let spec = r.spec();
    let raw: Vec<f32> = match spec.sample_format {
        hound::SampleFormat::Float => r.samples::<f32>().map(|s| s.unwrap_or(0.0)).collect(),
        hound::SampleFormat::Int => {
            let scale = (1i64 << (spec.bits_per_sample - 1)) as f32;
            r.samples::<i32>().map(|s| s.unwrap_or(0) as f32 / scale).collect()
        }
    };
    let ch = spec.channels.max(1) as usize;
    let mono: Vec<f32> = raw.chunks(ch).map(|f| f.iter().sum::<f32>() / f.len() as f32).collect();
    let mut out = Vec::new();
    Resampler::new(spec.sample_rate).push(&mono, &mut out);
    Ok((out, RATE))
}

/// Dev stand-in for the mic: plays a WAV into the sink at real speed, then silence until stopped.
pub fn play_file(path: &Path, mut sink: Sink) -> Result<Source, String> {
    let (samples, _) = read_wav(path)?;
    sink.start(RATE, 1);
    let stop = Arc::new(AtomicBool::new(false));
    let stop2 = stop.clone();
    std::thread::spawn(move || {
        let chunk = RATE as usize / 50;
        let silence = vec![0.0f32; chunk];
        let mut i = 0;
        while !stop2.load(Ordering::Relaxed) {
            let piece = if i < samples.len() { &samples[i..(i + chunk).min(samples.len())] } else { &silence[..] };
            sink.feed(piece);
            i += chunk;
            std::thread::sleep(std::time::Duration::from_millis(20));
        }
    });
    Ok(Source {
        #[cfg(any(windows, target_os = "linux"))]
        _stream: None,
        stop,
    })
}

#[cfg(any(windows, target_os = "linux"))]
pub fn has_input() -> bool {
    use cpal::traits::HostTrait;
    cpal::default_host().default_input_device().is_some()
}

/// The mic picked in the panel, by name (cpal has no id that survives a replug); None is the default.
pub static CHOSEN: Mutex<Option<String>> = Mutex::new(None);

/// Names once each, in the order listed: the picker can't tell two mics with one name apart anyway.
#[cfg(any(windows, target_os = "linux", test))]
pub fn unique(names: impl IntoIterator<Item = String>) -> Vec<String> {
    let mut seen = std::collections::HashSet::new();
    names.into_iter().filter(|n| !n.is_empty() && seen.insert(n.clone())).collect()
}

#[cfg(any(windows, target_os = "linux"))]
fn name_of(d: &cpal::Device) -> Option<String> {
    use cpal::traits::DeviceTrait;
    d.description().ok().map(|x| x.name().to_owned())
}

/// {"type":"mics"}: every input by name, the default's, and the pick (the panel's mic picker).
#[cfg(any(windows, target_os = "linux"))]
pub fn mics() -> serde_json::Value {
    use cpal::traits::HostTrait;
    let host = cpal::default_host();
    let names = unique(host.input_devices().map(|l| l.filter_map(|d| name_of(&d)).collect::<Vec<_>>()).unwrap_or_default());
    let list: Vec<_> = names.iter().map(|n| serde_json::json!({ "id": n, "name": n })).collect();
    let default = host.default_input_device().and_then(|d| name_of(&d)).unwrap_or_default();
    serde_json::json!({ "type": "mics", "list": list, "default": default, "chosen": CHOSEN.lock().unwrap().clone().unwrap_or_default() })
}

#[cfg(not(any(windows, target_os = "linux")))]
pub fn mics() -> serde_json::Value {
    serde_json::json!({ "type": "mics", "list": [], "default": "", "chosen": "" })
}

/// Every microphone the system lists, the default one, and the format each records in, or why it can't (--devices,
/// for diagnostics reports).
#[cfg(any(windows, target_os = "linux"))]
pub fn devices() -> serde_json::Value {
    use cpal::traits::{DeviceTrait, HostTrait};
    use serde_json::json;
    let host = cpal::default_host();
    let about = |d: &cpal::Device| {
        let name = d.description().map(|x| x.name().to_owned()).unwrap_or_else(|e| format!("(no name: {e})"));
        match d.default_input_config() {
            Ok(c) => json!({ "name": name, "format": format!("{:?} {} Hz {} ch", c.sample_format(), c.sample_rate(), c.channels()) }),
            Err(e) => {
                let p = open_failed(e);
                json!({ "name": name, "error": p.detail, "reason": p.reason })
            }
        }
    };
    let inputs = match host.input_devices() {
        Ok(list) => json!(list.map(|d| about(&d)).collect::<Vec<_>>()),
        Err(e) => json!({ "error": e.to_string() }),
    };
    json!({ "type": "devices", "host": host.id().name(), "default": host.default_input_device().map(|d| about(&d)), "inputs": inputs })
}

#[cfg(not(any(windows, target_os = "linux")))]
pub fn devices() -> serde_json::Value {
    serde_json::json!({ "type": "devices", "unsupported": true })
}

#[cfg(not(any(windows, target_os = "linux")))]
pub fn has_input() -> bool {
    false
}

#[cfg(any(windows, target_os = "linux"))]
pub fn open_mic(mut sink: Sink) -> Result<Source, MicError> {
    use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
    use cpal::{FromSample, SampleFormat, SizedSample, I24, U24};

    fn build<T>(dev: &cpal::Device, cfg: cpal::StreamConfig, mut sink: Sink, err_tx: Sender<Ev>) -> Result<cpal::Stream, cpal::Error>
    where
        T: SizedSample,
        f32: FromSample<T>,
    {
        let mut tmp = Vec::new();
        dev.build_input_stream::<T, _, _>(
            cfg,
            move |data: &[T], _| {
                tmp.clear();
                tmp.extend(data.iter().map(|&s| s.to_sample::<f32>()));
                sink.feed(&tmp);
            },
            move |e| {
                if let Some(p) = mic_problem(&e, false) {
                    let _ = err_tx.send(Ev::AudioFailed(p));
                }
            },
            None,
        )
    }

    // The picked mic while it's plugged in, else the default.
    let host = cpal::default_host();
    let chosen = CHOSEN.lock().unwrap().clone();
    let picked = chosen.and_then(|want| host.input_devices().ok()?.find(|d| name_of(d).as_deref() == Some(want.as_str())));
    let dev = picked.or_else(|| host.default_input_device()).ok_or_else(|| MicError::new("missing", "no default input device"))?;
    let mut supported = dev.default_input_config().map_err(open_failed)?;
    // Noise removal is at its best on 48 kHz sound straight from the system, so that's asked for where it's offered.
    if denoise_on() && supported.sample_rate() != CLEAN_RATE {
        let same = |c: &cpal::SupportedStreamConfigRange| c.channels() == supported.channels() && c.sample_format() == supported.sample_format();
        if let Some(c) = dev.supported_input_configs().ok().and_then(|mut l| l.find(|c| same(c) && (c.min_sample_rate()..=c.max_sample_rate()).contains(&CLEAN_RATE))) {
            supported = c.with_sample_rate(CLEAN_RATE);
        }
    }
    sink.start(supported.sample_rate(), supported.channels() as usize);
    let err_tx = sink.tx.clone();
    let format = supported.sample_format();
    let cfg: cpal::StreamConfig = supported.into();
    let stream = match format {
        SampleFormat::F32 => build::<f32>(&dev, cfg, sink, err_tx),
        SampleFormat::F64 => build::<f64>(&dev, cfg, sink, err_tx),
        SampleFormat::I8 => build::<i8>(&dev, cfg, sink, err_tx),
        SampleFormat::I16 => build::<i16>(&dev, cfg, sink, err_tx),
        // 24-bit mics (some USB and studio interfaces) come through as I24.
        SampleFormat::I24 => build::<I24>(&dev, cfg, sink, err_tx),
        SampleFormat::I32 => build::<i32>(&dev, cfg, sink, err_tx),
        SampleFormat::I64 => build::<i64>(&dev, cfg, sink, err_tx),
        SampleFormat::U8 => build::<u8>(&dev, cfg, sink, err_tx),
        SampleFormat::U16 => build::<u16>(&dev, cfg, sink, err_tx),
        SampleFormat::U24 => build::<U24>(&dev, cfg, sink, err_tx),
        SampleFormat::U32 => build::<u32>(&dev, cfg, sink, err_tx),
        other => return Err(MicError::new("failed", format!("unsupported sample format {other:?}"))),
    }
    .map_err(open_failed)?;
    stream.play().map_err(open_failed)?;
    log("microphone on");
    Ok(Source { _stream: Some(stream), stop: Arc::new(AtomicBool::new(false)) })
}

#[cfg(not(any(windows, target_os = "linux")))]
pub fn open_mic(_sink: Sink) -> Result<Source, MicError> {
    Err(MicError::new("failed", "the microphone is only wired up on Windows and Linux (use --test-audio)"))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Something like speech (a buzzing voice with syllables) and a steady hiss, from a fixed seed.
    fn voice_and_hiss(rate: u32, secs: f32) -> (Vec<f32>, Vec<f32>) {
        let mut seed = 7u32;
        let n = (rate as f32 * secs) as usize;
        let mut voice = Vec::with_capacity(n);
        let mut hiss = Vec::with_capacity(n);
        for i in 0..n {
            let t = i as f32 / rate as f32;
            let syllable = (t * 4.0 * std::f32::consts::PI).sin().max(0.0);
            let pitch = 130.0 + 20.0 * (t * 2.0).sin();
            let buzz: f32 = (1..18).map(|h| (t * pitch * h as f32 * std::f32::consts::TAU).sin() / h as f32).sum();
            voice.push(buzz * syllable * 0.12);
            seed = seed.wrapping_mul(1_664_525).wrapping_add(1_013_904_223);
            hiss.push(((seed >> 16) as f32 / 32768.0 - 1.0) * 0.05);
        }
        (voice, hiss)
    }
    fn rms(s: &[f32]) -> f32 {
        (s.iter().map(|x| x * x).sum::<f32>() / s.len().max(1) as f32).sqrt()
    }

    #[test]
    fn noise_goes_and_the_length_stays() {
        for rate in [48_000, 44_100, 16_000] {
            let (_, hiss) = voice_and_hiss(rate, 6.0);
            let mut out = Vec::new();
            let mut d = Denoiser::new(rate);
            for c in hiss.chunks(441) {
                d.push(c, &mut out);
            }
            assert!((out.len() as i64 - 288_000).abs() <= 960, "{rate}: {}", out.len());
            let (before, after) = (rms(&hiss), rms(&out[144_000..])); // it takes a moment to learn the room
            assert!(after < before * if rate == CLEAN_RATE { 0.1 } else { 0.6 }, "{rate}: hiss {before:.4} -> {after:.4}");
        }
    }

    /// Real speech (one of the app's own recordings, 24 kHz) in a noisy room: the noise falls, the words stay.
    #[test]
    fn a_real_voice_survives_a_noisy_room() {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../sidecar/beats");
        let Some(f) = std::fs::read_dir(dir).ok().and_then(|d| d.flatten().map(|e| e.path()).filter(|p| p.extension().is_some_and(|x| x == "pcm")).min()) else { return };
        let voice: Vec<f32> = std::fs::read(f).unwrap()[..24_000 * 2 * 8].chunks_exact(2).map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0).collect();
        let (_, hiss) = voice_and_hiss(24_000, 8.0);
        let noisy: Vec<f32> = voice.iter().zip(&hiss).map(|(v, h)| v + h * 0.6).collect();
        let clean_of = |s: &[f32]| { let mut o = Vec::new(); Denoiser::new(24_000).push(s, &mut o); o };
        let (out, was) = (clean_of(&noisy), { let mut o = Vec::new(); Upsampler { step: 0.5, at: 0.0, last: 0.0 }.push(&voice, &mut o); o });
        // How loud each tenth of a second is follows the clean recording (RNNoise is one piece late).
        let env = |s: &[f32]| s.chunks(4800).map(rms).collect::<Vec<_>>();
        let (a, b) = (env(&was), env(&out[480..]));
        let (mut loud, mut quiet) = ((0.0, 0.0), (0.0, 0.0));
        let peak = a.iter().cloned().fold(0.0, f32::max);
        for (x, y) in a.iter().zip(&b).skip(5) {
            if *x > peak * 0.3 { loud = (loud.0 + x, loud.1 + y) } else if *x < peak * 0.02 { quiet = (quiet.0 + 0.0173, quiet.1 + y) }
        }
        assert!(loud.1 > loud.0 * 0.6, "the voice keeps its strength: {loud:?}");
        assert!(quiet.0 == 0.0 || quiet.1 < quiet.0 * 0.35, "the gaps between words are quieter: {quiet:?}");
    }

    #[test]
    fn a_steady_hiss_no_longer_counts_as_a_voice() {
        let level = |denoise: bool| {
            let (tx, rx) = std::sync::mpsc::channel();
            let mut s = Sink::with_deaf(Arc::default(), tx, Arc::default());
            s.start(48_000, 1);
            if !denoise {
                s.denoise = None;
            }
            for c in voice_and_hiss(48_000, 6.0).1.chunks(480) {
                s.feed(c);
            }
            let v: Vec<f64> = rx.try_iter().filter_map(|e| if let Ev::Level(l) = e { Some(l) } else { None }).collect();
            v[v.len() / 2..].iter().sum::<f64>() / (v.len() - v.len() / 2) as f64
        };
        let (raw, clean) = (level(false), level(true));
        assert!(raw > 0.3, "loud enough to be taken for speech before: {raw}");
        assert!(clean < 0.15, "below the speech bar now: {clean}");
    }

    #[test]
    fn resamples_48k_to_16k_in_any_chunking() {
        let input: Vec<f32> = (0..48_000).map(|i| (i as f32 * 0.001).sin()).collect();
        let mut whole = Vec::new();
        Resampler::new(48_000).push(&input, &mut whole);
        let mut pieces = Vec::new();
        let mut r = Resampler::new(48_000);
        for c in input.chunks(441) {
            r.push(c, &mut pieces);
        }
        assert!((15_990..=16_000).contains(&whole.len()), "{}", whole.len());
        assert_eq!(whole, pieces);
        // A slow sine survives the box filter almost unchanged.
        assert!((whole[8000] - input[24_000]).abs() < 0.01);
    }

    #[test]
    fn resamples_44k1_and_passes_16k_through() {
        let mut out = Vec::new();
        Resampler::new(44_100).push(&vec![0.5; 44_100], &mut out);
        assert!((15_990..=16_000).contains(&out.len()), "{}", out.len());
        assert!(out.iter().all(|s| (s - 0.5).abs() < 1e-6));
        let mut same = Vec::new();
        Resampler::new(16_000).push(&[0.1, 0.2, 0.3], &mut same);
        assert_eq!(same, vec![0.1, 0.2, 0.3]);
    }

    // Each failure gets the reason the user is told; glitches must not end a take ("I can't find a microphone").
    #[cfg(any(windows, target_os = "linux"))]
    #[test]
    fn mic_errors_get_a_reason_and_glitches_are_ignored() {
        use cpal::{Error, ErrorKind};
        for kind in [ErrorKind::Xrun, ErrorKind::RealtimeDenied, ErrorKind::DeviceChanged] {
            assert_eq!(mic_problem(&kind.into(), false), None, "{kind:?} mid-take is a glitch");
        }
        let reason = |e: Error, opening| mic_problem(&e, opening).map(|p| p.reason);
        assert_eq!(reason(ErrorKind::DeviceBusy.into(), true), Some("busy"));
        assert_eq!(reason(ErrorKind::PermissionDenied.into(), true), Some("blocked"));
        // How cpal words E_ACCESSDENIED from WASAPI (an io::Error from the HRESULT).
        let denied = std::io::Error::from_raw_os_error(0x8007_0005_u32 as i32).to_string();
        assert_eq!(reason(Error::with_message(ErrorKind::BackendError, denied), true), Some("blocked"));
        assert_eq!(reason(ErrorKind::DeviceNotAvailable.into(), true), Some("missing"));
        assert_eq!(reason(ErrorKind::DeviceNotAvailable.into(), false), Some("lost"), "unplugged mid-take");
        assert_eq!(reason(ErrorKind::StreamInvalidated.into(), false), Some("lost"));
        let other = mic_problem(&Error::with_message(ErrorKind::BackendError, "boom"), true).expect("a failure");
        assert_eq!((other.reason, other.detail.as_str()), ("failed", "boom"));
        assert_eq!(open_failed(ErrorKind::Xrun.into()).reason, "failed", "nothing that stops opening is ignored");
    }
}
