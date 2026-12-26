use chrono::{DateTime, Local, NaiveDateTime, TimeZone};
use regex::Regex;
use serde::{Deserialize, Serialize};
use std::{
    fs::{self, File},
    io, path::Path, sync::{LazyLock, atomic::{AtomicU64, Ordering}},
};

#[derive(Clone, Copy, Debug, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all="lowercase")]
pub enum App { Claude, Codex, Antigravity, }

impl App {
    pub fn key(self) -> &'static str {
        match self {
            Self::Claude => "claude",
            Self::Codex => "codex",
            Self::Antigravity => "antigravity",
        }
    }
    pub fn label(self) -> &'static str {
        match self {
            Self::Claude => "Claude Code",
            Self::Codex => "Codex",
            Self::Antigravity => "Antigravity",
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
#[serde(rename_all="camelCase")]
pub struct ConversationMeta {
    pub id: String,
    pub app: App,
    pub app_label: String,
    pub title: String,
    pub project: String,
    pub mtime: f64,
    pub updated: String,
    pub size_kb: f64,
    pub sub: bool,
    pub parent: String,
    pub agent: String,
    pub unanswered: bool,
}

impl ConversationMeta {
    pub fn new(app: App, id: &str) -> Self {
        Self {
            app,
            app_label: app.label().into(),
            id: format!("{}:{id}",app.key()),
            title: String::new(),
            project: String::new(),
            mtime: 0.,
            updated: String::new(),
            size_kb: 0.,
            sub: false,
            parent: String::new(),
            agent: String::new(),
            unanswered: true,
        }
    }
}

// Paths stay on the native side, including when serializing a full conversation.
#[derive(Clone, Debug)]
pub struct Entry {
    pub meta: ConversationMeta,
    pub path: std::path::PathBuf,
}

#[derive(Debug, Serialize)]
pub struct Message {
    pub role: &'static str,
    pub timestamp: String,
    pub content: String,
}

#[derive(Serialize)]
pub struct ConversationDetail<'a, T = Message> {
    #[serde(flatten)]
    pub meta: &'a ConversationMeta,
    pub messages: Vec<T>,
}

#[derive(Serialize, Debug)]
pub struct SearchHit(pub String, pub String);

pub fn safe_filename(name: &str) -> String {
    let cleaned =
        name.replace(|c: char| c.is_control() || r#"<>:"/\|?*"#.contains(c),
            " ");
    let cleaned: String =
        cleaned.split_whitespace().collect::<Vec<_>>().join(" ").chars().take(80).collect();
    let name = cleaned.trim_matches([' ', '.']);
    if name.is_empty() { return "conversation".into() }
    let base =
        name.split('.').next().unwrap_or_default().trim_end().to_ascii_uppercase();
    let device =
        matches!(base.as_str(),"CON"|"PRN"|"AUX"|"NUL"|"CONIN$"|"CONOUT$") ||
            ["COM",
                            "LPT"].iter().any(|p| base.strip_prefix(p).is_some_and(|n|
                            matches!(n,"0"|"1"|"2"|"3"|"4"|"5"|"6"|"7"|"8"|"9"|"¹"|"²"|"³")));
    if device { format!("_{name}") } else { name.into() }
}

pub fn epoch(stamp: &str) -> Option<f64> {
    let ms =
        DateTime::parse_from_rfc3339(stamp).map(|t| t.timestamp_millis()).ok().or_else(||
                    {
                        let naive =
                            NaiveDateTime::parse_from_str(stamp,
                                            "%Y-%m-%dT%H:%M:%S%.f").or_else(|_|
                                            NaiveDateTime::parse_from_str(stamp,
                                                "%Y-%m-%d %H:%M:%S%.f")).ok()?;
                        Some(Local.from_local_datetime(&naive).earliest()?.timestamp_millis())
                    })?;
    Some(ms as f64 / 1000.)
}

pub fn local_time(seconds: f64) -> String {
    Local.timestamp_millis_opt((seconds * 1000.).round() as
                        i64).single().map(|d|
                d.format("%Y-%m-%d %H:%M").to_string()).unwrap_or_default()
}

pub fn is_image_placeholder_title(s: &str) -> bool {
    s.starts_with("🖼️ ")
}

/// Extracts a clean human-readable chat title, stripping noisy Codex/image attachment wrappers.
pub fn snippet_title(s: &str) -> String {
    static IMG_MARKER: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(
            r#"(?is)<image\b[^>]*>(?:\s*\[image\]\s*)?</image>|<image\b[^>]*/?>|\[external unsupported block:\s*image\]|\[Imagem:\s*([^\]]+)\]|\[(\d+)\s+imagens?\s+anexadas?\]|\[Imagem anexada\]|\[image\]"#
        ).unwrap()
    });

    let mut first_img: Option<String> = None;
    let mut img_count: usize = 0;
    for c in IMG_MARKER.captures_iter(s) {
        if let Some(m) = c.get(1) {
            let name = m.as_str().split(" — ").next().unwrap_or("").trim();
            if first_img.is_none() && !name.is_empty() {
                first_img = Some(name.to_string());
            }
            img_count += 1;
        } else if let Some(n) = c.get(2) {
            img_count += n.as_str().parse::<usize>().unwrap_or(1);
        } else {
            img_count += 1;
        }
    }

    let stripped = IMG_MARKER.replace_all(s, " ");
    let mut out = String::new();
    for ch in
        stripped.split_whitespace().flat_map(|w| w.chars().chain([' '])).take(96) {
        out.push(ch);
    }
    let clean = out.trim_end();
    if clean.is_empty() {
        if img_count > 0 {
            return match (img_count, first_img) {
                (1, Some(name)) => format!("🖼️ {name}"),
                (n, Some(name)) => format!("🖼️ {name} (+{} imagens)", n - 1),
                (1, None) => "🖼️ Imagem anexada".into(),
                (n, None) => format!("🖼️ {n} imagens anexadas"),
            };
        }
        return String::new();
    }

    let mut chars = clean.chars();
    let mut title: String = chars.by_ref().take(90).collect();
    if chars.next().is_some() { title.push_str("..."); }
    title
}

pub fn fence(s: &str, lang: &str) -> String {
    let mut longest = 2;
    let mut run = 0;
    for b in s.bytes() {
        if b == 96 { run += 1; longest = longest.max(run) } else { run = 0 }
    }
    let ticks = String::from_utf8(vec![96;longest+1]).unwrap();
    format!("{ticks}{lang}\n{s}\n{ticks}")
}

// Write alongside the destination. A failed scan or ZIP never replaces a complete file.
pub fn atomic_file<T>(path: &Path,
    write: impl FnOnce(&mut File) -> io::Result<T>) -> io::Result<T> {
    static SEQ: AtomicU64 = AtomicU64::new(0);
    if let Some(parent) = path.parent() { fs::create_dir_all(parent)?; }
    let (tmp, mut file) =
        loop {
            let tmp =
                path.with_file_name(format!(".saudalabs-{}-{}.tmp",std::process::id(),SEQ.fetch_add(1,Ordering::Relaxed)));
            match File::create_new(&tmp) {
                Ok(file) => break (tmp, file),
                Err(e) if e.kind() == io::ErrorKind::AlreadyExists =>
                    continue,
                Err(e) => return Err(e),
            }
        };
    let result =
        write(&mut file).and_then(|value| { file.sync_all()?; Ok(value) });
    drop(file);
    let result =
        result.and_then(|value| { fs::rename(&tmp, path)?; Ok(value) });
    if result.is_err() { let _ = fs::remove_file(tmp); }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn windows_names() {
        assert_eq!(safe_filename(" .a<>:\"/\\|?*\nb ."),"a b");
        for s in
            ["CON", "NUL", "com1.txt", "Prn", "aux.a", "LPT9", "lpt2 .md"] {
            assert_eq!(safe_filename(s),format!("_{s}"));
        }
        assert_eq!(safe_filename(".. "),"conversation");
        assert_eq!(safe_filename("COM10"),"COM10");
    }

    #[test]
    fn snippet_title_skips_codex_image_noise() {
        assert_eq!(
            snippet_title("[external unsupported block: image] [external unsupported block: image] Considerando o projeto Sauda Labs"),
            "Considerando o projeto Sauda Labs"
        );
        assert_eq!(
            snippet_title("<image name=[Image #1] path=\"ang6.png\"> [image] </image> aprovar"),
            "aprovar"
        );
        assert_eq!(
            snippet_title("[Imagem: ang6.png] [Imagem: ang7.png]"),
            "🖼️ ang6.png (+1 imagens)"
        );
    }
}
