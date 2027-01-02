//! Transcribes a 16 kHz mono 16-bit WAV file with TinyASR and prints its words as JSON:
//!
//!     tinyasr --models DIR [--lang auto|CODE] [--threads N] [--beam N] FILE.wav
//!     {"lang":"es","probability":0.98,"words":[{"text":"Hola,","start":0.52,"end":0.9}, ...]}
//!
//! DIR holds silero_vad.onnx, tinylid.bin and the recognizer packs, each named after its languages
//! (en-es-it-pt.tzf). With --lang auto, tinylid picks the language among those of the packs, and the first
//! pack (in name order) that has it transcribes the file. Without speech, or with speech in a language no
//! pack has, "lang" is null and "words" empty. A --lang no pack has falls back to auto, with a warning.

use std::fmt::Write as _;
use std::path::{Path, PathBuf};
use std::process::ExitCode;

use tinyasr::{Models, Transcription, Word, lid};

struct Args {
    models: PathBuf,
    lang: String,
    threads: usize,
    beam: usize,
    file: PathBuf,
}

fn parse_args() -> Result<Args, String> {
    let mut models = None;
    let mut lang = String::from("auto");
    let mut threads = 1;
    let mut beam = tinyasr::DEFAULT_BEAM;
    let mut file = None;
    let mut args = std::env::args().skip(1);
    while let Some(arg) = args.next() {
        let mut value = || args.next().ok_or_else(|| format!("{arg} needs a value"));
        match arg.as_str() {
            "--models" => models = Some(PathBuf::from(value()?)),
            "--lang" => lang = value()?,
            "--threads" => threads = value()?.parse().map_err(|_| "--threads must be a number")?,
            "--beam" => beam = value()?.parse().map_err(|_| "--beam must be a number")?,
            _ if arg.starts_with("--") => return Err(format!("unknown option {arg}")),
            _ => file = Some(PathBuf::from(arg)),
        }
    }
    Ok(Args {
        models: models.ok_or("--models is required")?,
        lang,
        threads: threads.max(1),
        beam: beam.max(1),
        file: file.ok_or("the WAV file is required")?,
    })
}

/// Samples of a 16 kHz mono 16-bit PCM WAV file, as floats in [-1, 1].
fn read_wav(path: &Path) -> Result<Vec<f32>, String> {
    let bytes = std::fs::read(path).map_err(|e| format!("{}: {e}", path.display()))?;
    if bytes.len() < 12 || &bytes[0..4] != b"RIFF" || &bytes[8..12] != b"WAVE" {
        return Err("not a WAV file".into());
    }
    let mut format_ok = false;
    let mut pos = 12;
    while pos + 8 <= bytes.len() {
        let id = &bytes[pos..pos + 4];
        let size = u32::from_le_bytes(bytes[pos + 4..pos + 8].try_into().unwrap()) as usize;
        let body = &bytes[pos + 8..(pos + 8 + size).min(bytes.len())];
        if id == b"fmt " && body.len() >= 16 {
            let format = u16::from_le_bytes([body[0], body[1]]);
            let channels = u16::from_le_bytes([body[2], body[3]]);
            let rate = u32::from_le_bytes(body[4..8].try_into().unwrap());
            let bits = u16::from_le_bytes([body[14], body[15]]);
            format_ok = format == 1 && channels == 1 && rate == tinyasr::SAMPLE_RATE && bits == 16;
        } else if id == b"data" {
            if !format_ok {
                return Err("expected 16 kHz mono 16-bit PCM".into());
            }
            return Ok(body
                .chunks_exact(2)
                .map(|s| f32::from(i16::from_le_bytes([s[0], s[1]])) / 32768.0)
                .collect());
        }
        pos += 8 + size + (size & 1);
    }
    Err("WAV file without audio".into())
}

/// Recognizer packs in DIR, in name order, with the languages their names list.
fn packs(dir: &Path) -> Result<Vec<(PathBuf, Vec<String>)>, String> {
    let mut found: Vec<(PathBuf, Vec<String>)> = std::fs::read_dir(dir)
        .map_err(|e| format!("{}: {e}", dir.display()))?
        .filter_map(|entry| entry.ok().map(|e| e.path()))
        .filter(|path| path.extension().is_some_and(|ext| ext == "tzf"))
        .filter_map(|path| {
            let stem = path.file_stem()?.to_str()?.to_owned();
            Some((path, stem.split('-').map(str::to_owned).collect()))
        })
        .collect();
    found.sort();
    if found.is_empty() {
        return Err(format!("no .tzf packs in {}", dir.display()));
    }
    Ok(found)
}

fn push_json_string(out: &mut String, text: &str) {
    out.push('"');
    for c in text.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if (c as u32) < 0x20 => {
                let _ = write!(out, "\\u{:04x}", c as u32);
            }
            c => out.push(c),
        }
    }
    out.push('"');
}

fn to_json(lang: Option<&str>, probability: Option<f32>, words: &[Word]) -> String {
    let mut out = String::from("{\"lang\":");
    match lang {
        Some(lang) => push_json_string(&mut out, lang),
        None => out.push_str("null"),
    }
    match probability {
        Some(p) => {
            let _ = write!(out, ",\"probability\":{p:.4}");
        }
        None => out.push_str(",\"probability\":null"),
    }
    out.push_str(",\"words\":[");
    for (i, word) in words.iter().enumerate() {
        if i > 0 {
            out.push(',');
        }
        out.push_str("{\"text\":");
        push_json_string(&mut out, &word.text);
        let _ = write!(
            out,
            ",\"start\":{:.3},\"end\":{:.3},\"join\":{}}}",
            word.start, word.end, word.join
        );
    }
    out.push_str("]}");
    out
}

/// Below this probability among the packs' languages, the speech is taken to be in a language no pack has.
/// tinylid gives a language without a close one among them to "other", so theirs stays low. Measured on
/// MINDS-14 and FLEURS clips (#457): no English or Spanish clip fell below it, and 19 of 20 Russian and
/// Korean ones did. Telephone-quality Spanish went as low as 0.06.
const MIN_LANGUAGE_P: f32 = 0.05;

/// The language spoken in `pcm`, among those of the packs, and how sure tinylid is. None when there is no speech,
/// or when it is in a language no pack has.
fn detect(
    models: &Path,
    vad: &[u8],
    pcm: &[f32],
    candidates: &[&str],
    threads: usize,
) -> Result<Option<(String, f32)>, String> {
    let mut model = lid::Model::from_file(models.join("tinylid.bin"))?;
    model.set_vad(vad)?;
    model.set_threads(threads);
    Ok(model
        .detect(pcm, candidates)
        .filter(|(_, p)| *p >= MIN_LANGUAGE_P))
}

fn run(args: Args) -> Result<String, String> {
    let pcm = read_wav(&args.file)?;
    let packs = packs(&args.models)?;
    let vad_path = args.models.join("silero_vad.onnx");
    let vad = std::fs::read(&vad_path).map_err(|e| format!("{}: {e}", vad_path.display()))?;
    let pack_for = |lang: &str| {
        let base = lang.split(['-', '_']).next().unwrap_or(lang);
        packs.iter().find(|(_, langs)| {
            langs
                .iter()
                .any(|l| l.eq_ignore_ascii_case(lang) || l.eq_ignore_ascii_case(base))
        })
    };

    let mut lang = args.lang.clone();
    if lang != "auto" && pack_for(&lang).is_none() {
        eprintln!("tinyasr: no pack for language {lang}, detecting it instead");
        lang = String::from("auto");
    }
    let (lang, probability) = if lang == "auto" {
        let mut candidates: Vec<&str> = Vec::new();
        for (_, langs) in &packs {
            for lang in langs {
                if !candidates.contains(&lang.as_str()) {
                    candidates.push(lang);
                }
            }
        }
        match detect(&args.models, &vad, &pcm, &candidates, args.threads)? {
            Some((lang, p)) => (lang, Some(p)),
            None => return Ok(to_json(None, None, &[])),
        }
    } else {
        (lang, None)
    };

    let (pack, _) = pack_for(&lang).ok_or_else(|| format!("no pack for language {lang}"))?;
    let mut models = Models::load_file(pack, &vad_path)?;
    models.set_threads(args.threads);
    let mut transcription = Transcription::new(&models, &lang, args.beam)?;
    transcription.push(&pcm);
    transcription.finish();
    let words: Vec<Word> = transcription.by_ref().flatten().collect();
    Ok(to_json(Some(transcription.lang()), probability, &words))
}

fn main() -> ExitCode {
    let result = parse_args().and_then(run);
    match result {
        Ok(json) => {
            println!("{json}");
            ExitCode::SUCCESS
        }
        Err(message) => {
            eprintln!("tinyasr: {message}");
            ExitCode::FAILURE
        }
    }
}
