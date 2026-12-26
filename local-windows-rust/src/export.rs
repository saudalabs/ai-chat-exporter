use crate::{
    model::{ConversationMeta, Entry, Message, atomic_file, safe_filename},
    parsers::visit,
};
use regex::Regex;
use serde::Deserialize;
use std::{
    collections::HashSet, io::{self, BufWriter, Write},
    path::Path, sync::LazyLock,
};
use zip::{ZipWriter, write::SimpleFileOptions};

#[derive(Clone, Copy, Default, Deserialize, PartialEq, Eq)]
#[serde(rename_all="lowercase")]
pub enum Format {

    #[default]
    Md,
    Txt,
    Json,
    Html,
}
impl Format {
    pub fn ext(self) -> &'static str {
        match self {
            Self::Md => "md",
            Self::Txt => "txt",
            Self::Json => "json",
            Self::Html => "html",
        }
    }
}

#[derive(Clone, Copy, Default, Deserialize)]
#[serde(default)]
pub struct Options {
    pub format: Format,
    pub tools: bool,
    pub fm: bool,
}

fn esc(s: &str) -> String {
    s.replace('&',
                        "&amp;").replace('<',
                    "&lt;").replace('>',
                "&gt;").replace('"', "&quot;").replace('\'', "&#39;")
}

// Match tokens once on escaped text. Never run markup substitutions on generated attributes.
fn inline(line: &str) -> String {
    static TOKEN: LazyLock<Regex> =
        LazyLock::new(||
                Regex::new(r"\x60([^\x60\n]+)\x60|\[([^\]\n]+)\]\((https?://[^\s)]+)\)|\*\*([^*\n]+)\*\*|\[Imagem:\s*([^\]]+)\]|\[(\d+\s+imagens?\s+anexadas?|Imagem anexada)\]").unwrap());
    TOKEN.replace_all(line,
            |c: &regex::Captures<'_>|
                {
                    if let Some(code) = c.get(1) {
                        format!("<code>{}</code>",code.as_str())
                    } else if let Some(link) = c.get(3) {
                        format!(r#"<a href="{}" target="_blank" rel="noopener noreferrer">{}</a>"#,link.as_str(),&c[2])
                    } else if let Some(bold) = c.get(4) {
                        format!("<strong>{}</strong>",bold.as_str())
                    } else if let Some(img) = c.get(5) {
                        let raw = img.as_str();
                        let (label, tip) = raw.split_once(" — ").unwrap_or((raw, raw));
                        format!(r#"<span class="img-chip" title="{tip}">🖼️ {label}</span>"#)
                    } else {
                        let label = c.get(6).map(|m| m.as_str()).unwrap_or("Imagem");
                        format!(r#"<span class="img-chip">🖼️ {label}</span>"#)
                    }
                }).into_owned()
}

pub fn to_html(text: &str) -> String {
    static HEADING: LazyLock<Regex> =
        LazyLock::new(|| Regex::new(r"^(#{1,6})\s+(.*)").unwrap());
    static BULLET: LazyLock<Regex> =
        LazyLock::new(||
                Regex::new(r"^\s*(?:[-*+]|(\d+)[.)])\s+(.*)").unwrap());
    let mut out = String::new();
    let mut close = "";
    let mut fence = 0;
    let mut first = false;
    for raw in text.split('\n') {
        let line = esc(raw.trim_end_matches('\r'));
        let trimmed = line.trim();
        let rest = trimmed.trim_start_matches(char::from(96));
        let ticks = trimmed.len() - rest.len();
        if fence > 0 {
            if ticks >= fence && rest.is_empty() {
                out.push_str("</code></pre>");
                fence = 0;
            } else {
                if !first { out.push('\n'); }
                out.push_str(&line);
                first = false;
            }
            continue
        }
        let opened = ticks >= 3 && !rest.contains(char::from(96));
        let heading = HEADING.captures(&line);
        let bullet = BULLET.captures(&line);
        let next = if opened || heading.is_some() || trimmed.is_empty() {
                ""
            } else if bullet.is_some() { "</ul>" } else { "</p>" };
        if next != close {
            out.push_str(close);
            close = next;
            out.push_str(match close {
                    "</ul>" => "<ul>",
                    "</p>" => "<p>",
                    _ => "",
                });
        } else if close == "</p>" { out.push_str("<br>"); }
        if opened {
            out.push_str("<pre><code>");
            fence = ticks;
            first = true;
        } else if let Some(h) = heading {
            let level = (h[1].len() + 2).min(5);
            out.push_str(&format!("<h{level}>{}</h{level}>",inline(&h[2])));
        } else if let Some(b) = bullet {
            out.push_str("<li>");
            if let Some(num) = b.get(1) {
                out.push_str(num.as_str());
                out.push_str(". ");
            }
            out.push_str(&inline(&b[2]));
            out.push_str("</li>");
        } else if !trimmed.is_empty() { out.push_str(&inline(&line)); }
    }
    if fence > 0 { out.push_str("</code></pre>"); }
    out.push_str(close);
    out
}

fn markdown_header(out: &mut impl Write, m: &ConversationMeta, fm: bool,
    count: usize) -> io::Result<()> {
    if fm {
        writeln!(out,"---")?;
        for (key, value) in
            [("title", &m.title), ("app", &m.app_label),
                    ("project", &m.project), ("agent", &m.agent),
                    ("updated", &m.updated)] {
            if !value.is_empty() {
                writeln!(out,"{key}: {}",serde_json::to_string(value)?)?;
            }
        }
        writeln!(out,"messages: {count}\n---\n")?;
    }
    writeln!(out,"# {}\n\n- **App:** {}\n- **Project:** {}\n- **Updated:** {}\n- **Messages:** {count}\n\n---\n",m.title,m.app_label,m.project,m.updated)
}

fn header(out: &mut impl Write, m: &ConversationMeta, opts: Options,
    count: usize) -> io::Result<()> {
    match opts.format {
        Format::Md => markdown_header(out, m, opts.fm, count),
        Format::Txt =>
            writeln!(out,"{} [{}]\nProject: {} | Updated: {}\n{}\n",m.title,m.app_label,m.project,m.updated,"=".repeat(60)),
        Format::Json => {
            let meta = serde_json::to_string_pretty(m)?;
            write!(out,"{},\n  \"messages\": [",meta.trim_end_matches('}').trim_end())
        }
        Format::Html => {
            let title = esc(&m.title);
            let meta =
                [&m.app_label, &m.project,
                                            &m.updated].into_iter().filter(|s| !s.is_empty()).map(|s|
                                esc(s)).collect::<Vec<_>>().join(" · ");
            writeln!(out,r#"<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>{title}</title><style>{}</style></head>
<body><h1>{title}</h1><div class="meta">{meta}</div>"#,include_str!("../ui/print.css"))
        }
    }
}

fn write_message(out: &mut impl Write, meta: &ConversationMeta, m: Message,
    fmt: Format, first: bool) -> io::Result<()> {
    let role = match m.role {
            "user" => "User",
            "assistant" => &meta.app_label,
            "main_agent" => "Main agent",
            _ => "Tool",
        };
    let when = if m.timestamp.is_empty() {
            String::new()
        } else { format!(" ({})",m.timestamp) };
    match fmt {
        Format::Md =>
            writeln!(out,"## {role}{when}\n\n{}\n\n---\n",m.content),
        Format::Txt =>
            writeln!(out,"[{}{when}]\n{}\n\n{}\n",role.to_uppercase(),m.content,"-".repeat(60)),
        Format::Json => {
            if !first { write!(out,",")?; }
            write!(out,"\n    ")?;
            serde_json::to_writer(out, &m)?;
            Ok(())
        }
        Format::Html => {
            let date = if m.timestamp.is_empty() {
                    String::new()
                } else { format!(" · {}",esc(&m.timestamp)) };
            writeln!(out,r#"<section class="msg {}"><div class="role">{}{date}</div>{}</section>"#,esc(m.role),esc(role),to_html(&m.content))
        }
    }
}

// Markdown needs the final count up front. A counting pass keeps tool-heavy exports bounded.
fn render(out: &mut impl Write, entry: &Entry, opts: Options)
    -> io::Result<()> {
    let mut count = 0;
    if opts.format == Format::Md {
        visit(entry, opts.tools, |_| { count += 1; Ok(()) })?;
    }
    header(out, &entry.meta, opts, count)?;
    let mut first = true;
    visit(entry, opts.tools, |msg| {
        write_message(out, &entry.meta, msg, opts.format, first)?;
        first = false;
        Ok(())
    })?;
    match opts.format {
        Format::Json => write!(out,"\n  ]\n}}"),
        Format::Html => writeln!(out,"</body></html>"),
        _ => Ok(()),
    }
}

pub fn markdown(entry: &Entry, opts: Options) -> io::Result<String> {
    let mut buf = Vec::new();
    render(&mut buf, entry, Options { format: Format::Md, ..opts })?;
    String::from_utf8(buf).map_err(io::Error::other)
}

pub fn save(path: &Path, entry: &Entry, opts: Options) -> io::Result<()> {
    atomic_file(path, |file| {
        let mut out = BufWriter::new(file);
        render(&mut out, entry, opts)?;
        out.flush()
    })
}

fn unique_name(m: &ConversationMeta, format: Format,
    used: &mut HashSet<String>) -> String {
    let base = format!("{}/{}",m.app.key(),safe_filename(&m.title));
    let mut name = base.clone();
    let mut salt = 0u32;
    while !used.insert(name.to_lowercase()) {
        let hash =
            m.id.bytes().fold(2166136261u32 ^ salt,
                |h, b| (h ^ u32::from(b)).wrapping_mul(16777619));
        name = format!("{base} {:06x}",hash & 0xffffff);
        salt = salt.wrapping_add(1);
    }
    format!("{name}.{}",format.ext())
}

pub fn folder(path: &Path, items: &[Entry], opts: Options)
    -> io::Result<usize> {
    let mut used = HashSet::new();
    let mut done = 0;
    for entry in items {
        let name = unique_name(&entry.meta, opts.format, &mut used);
        save(&path.join(name), entry, opts)?;
        done += 1;
    }
    Ok(done)
}

pub fn zip(path: &Path, items: &[&Entry], opts: Options) -> io::Result<()> {
    atomic_file(path, |file| {
        let mut archive = ZipWriter::new(BufWriter::new(file));
        let mut used = HashSet::new();
        let options =
            SimpleFileOptions::default().compression_method(zip::CompressionMethod::Deflated);
        for entry in items {
            archive.start_file(unique_name(&entry.meta, opts.format,
                        &mut used), options)?;
            render(&mut archive, entry, opts)?;
        }
        archive.finish()?.flush()
    })
}
