use crate::{
    model::{
        App, ConversationMeta, Entry, SearchHit, atomic_file, is_image_placeholder_title,
        local_time, snippet_title,
    },
    parsers::{decode, field, first, lines, message, stamp},
};
use rayon::prelude::*;
use regex::Regex;
use rusqlite::{Connection, OpenFlags};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::{
    collections::{HashMap, HashSet},
    env, fs::{self, File},
    io::{self, BufRead, BufReader, BufWriter, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    sync::{LazyLock, atomic::{AtomicU64, Ordering}},
    time::{Duration, SystemTime},
};
use walkdir::WalkDir;

const HEAD_LINES: usize = 180;
const TAIL_BYTES: u64 = 512 * 1024;
// Bumped to 2 so existing caches refresh cleaned Codex titles without raw <image> wrappers.
const INDEX_VERSION: u32 = 3;

fn home() -> PathBuf {
    env::var_os("USERPROFILE").map(PathBuf::from).or_else(std::env::home_dir).unwrap_or_default()
}
pub fn data_dir() -> PathBuf {
    env::var_os("LOCALAPPDATA").map(PathBuf::from).unwrap_or_else(||
                home().join(".cache")).join("SaudaLabs")
}
fn index_path() -> PathBuf {
    env::var_os("SAUDALABS_INDEX").filter(|s| !s.is_empty()).map(PathBuf::from).unwrap_or_else(||
            data_dir().join("ai-exporter-rust-index.json"))
}
fn name(p: &Path) -> &str {
    p.file_name().and_then(|s| s.to_str()).unwrap_or_default()
}
fn folder(s: &str) -> &str {
    s.trim_end_matches(['\\',
                            '/']).rsplit(['\\', '/']).next().unwrap_or_default()
}

#[derive(Serialize, Deserialize)]
struct Index {
    version: u32,
    files: HashMap<PathBuf, Cached>,
}
#[derive(Clone, Serialize, Deserialize)]
struct Cached {
    modified: SystemTime,
    size: u64,
    meta: Option<ConversationMeta>,
}

struct Source {
    app: App,
    path: PathBuf,
    root: PathBuf,
}

fn discover(home: &Path) -> Vec<Source> {
    let mut files = Vec::new();
    for (app, root) in
        [(App::Claude, home.join(".claude/projects")),
                (App::Codex, home.join(".codex/sessions"))] {
        for entry in WalkDir::new(&root).into_iter().flatten() {
            let path = entry.path();
            if !entry.file_type().is_file() ||
                    path.extension().is_none_or(|s| s != "jsonl") {
                continue
            }
            if app == App::Claude &&
                        path.components().any(|p| p.as_os_str() == "subagents") &&
                    !name(path).starts_with("agent-") {
                continue
            }
            files.push(Source { app, path: path.into(), root: root.clone() });
        }
    }
    for base in ["antigravity", "antigravity-cli"] {
        let root = home.join(".gemini").join(base);
        for dir in
            fs::read_dir(root.join("brain")).into_iter().flatten().flatten() {
            let logs = dir.path().join(".system_generated/logs");
            for file in ["transcript_full.jsonl", "transcript.jsonl"] {
                let path = logs.join(file);
                if path.is_file() {
                    files.push(Source {
                            app: App::Antigravity,
                            path,
                            root: root.clone(),
                        });
                    break;
                }
            }
        }
    }
    files
}

// Do not collect the head into a Vec<Value>: even one image record can be very large.
fn peek(source: &Source, st: &fs::Metadata)
    -> io::Result<Option<ConversationMeta>> {
    let path = &source.path;
    let stem = path.file_stem().unwrap_or_default().to_string_lossy();
    let rel =
        path.strip_prefix(&source.root).unwrap_or(path).with_extension("").to_string_lossy().replace('\\',
            "/");
    let mut meta = ConversationMeta::new(source.app, &stem);
    match source.app {
        App::Claude => {
            meta.id = format!("claude:{rel}");
            let project = rel.split('/').next().unwrap_or_default();
            meta.project =
                project.chars().skip(project.chars().count().saturating_sub(36)).collect();
            meta.sub = stem.starts_with("agent-");
            if meta.sub &&
                    let Some((parent, _)) = rel.split_once("/subagents/") {
                meta.parent = format!("claude:{parent}");
            }
        }
        App::Codex => meta.project = "Codex".into(),
        App::Antigravity => {
            if let Some(dir) = path.ancestors().nth(3) {
                meta.id = format!("antigravity:{}",name(dir));
            }
        }
    }
    let mut input = BufReader::new(File::open(path)?);
    let mut buf = Vec::new();
    let (mut custom, mut ai) = (String::new(), String::new());
    let (mut saw_record, mut saw_session, mut saw_cwd) =
        (false, false, false);
    let mut latest: Option<f64> = None;
    let mut whole = true;
    for n in 0.. {
        if n == HEAD_LINES {
            let pos = input.stream_position()?;
            let tail = st.len().saturating_sub(TAIL_BYTES);
            if tail > pos {
                whole = false;
                input.seek(SeekFrom::Start(tail - 1))?;
                input.skip_until(b'\n')?;
            }
        }
        buf.clear();
        if input.read_until(b'\n', &mut buf)? == 0 { break }
        let Some(v) = decode(&buf) else { continue };
        let kind = field(&v, "type");
        match source.app {
            App::Claude => {
                if !saw_cwd && !field(&v, "cwd").is_empty() {
                    meta.project = folder(field(&v, "cwd")).into();
                    saw_cwd = true;
                }
                if meta.sub && meta.parent.is_empty() &&
                        !field(&v, "sessionId").is_empty() {
                    meta.parent =
                        format!("claude:{}/{}",rel.split('/').next().unwrap_or_default(),field(&v,"sessionId"));
                }
                let title = first(&v, &["customTitle", "aiTitle", "title"]).trim();
                match kind {
                    "custom-title" => custom = title.into(),
                    "ai-title" => ai = title.into(),
                    _ => {}
                }
            }
            App::Codex if kind == "session_meta" && !saw_session => {
                saw_session = true;
                let p = &v["payload"];
                if let Some(id) = p["id"].as_str().filter(|s| !s.is_empty()) {
                    meta.id = format!("codex:{id}");
                }
                if !field(p, "cwd").is_empty() {
                    meta.project = folder(field(p, "cwd")).into();
                }
                let spawn = &p["source"]["subagent"];
                meta.sub = !spawn.is_null() && spawn != false;
                let info = &spawn["thread_spawn"];
                if let Some(id) =
                        info["parent_thread_id"].as_str().filter(|s| !s.is_empty())
                    {
                    meta.parent = format!("codex:{id}");
                }
                meta.agent =
                    first(info, &["agent_nickname", "agent_role"]).into();
            }
            App::Antigravity if !saw_record && kind == "SYSTEM_MESSAGE" => {
                static SENDER: LazyLock<Regex> =
                    LazyLock::new(||
                            Regex::new(r"\bsender=([0-9a-fA-F-]{36})").unwrap());
                meta.sub = true;
                if let Some(c) = SENDER.captures(field(&v, "content")) {
                    meta.parent = format!("antigravity:{}",&c[1]);
                }
            }
            _ => {}
        }
        saw_record = true;
        if let Some(m) = message(source.app, &v, false, meta.sub) {
            if let Some(t) = stamp(&v) {
                latest = Some(latest.map_or(t, |last| last.max(t)));
            }
            if m.role == "assistant" {
                meta.unanswered = false;
            } else if meta.title.is_empty() || is_image_placeholder_title(&meta.title) {
                let candidate = snippet_title(&m.content);
                if !candidate.is_empty() && (!is_image_placeholder_title(&candidate) || meta.title.is_empty()) {
                    meta.title = candidate;
                }
            }
        }
    }
    // As in the Python reader, avoid dropping a response in the unsampled middle.
    if !whole { meta.unanswered = false; }
    if meta.title.is_empty() && meta.unanswered { return Ok(None) }
    if !custom.is_empty() {
        meta.title = custom;
    } else if !ai.is_empty() { meta.title = ai; }
    meta.size_kb = (st.len() as f64 / 1024. * 10.).round() / 10.;
    meta.mtime =
        latest.unwrap_or_else(||
                st.modified().ok().and_then(|t|
                                t.duration_since(SystemTime::UNIX_EPOCH).ok()).unwrap_or_default().as_secs_f64());
    Ok(Some(meta))
}

fn codex_titles(home: &Path) -> HashMap<String, String> {
    let mut titles = HashMap::new();
    let _ = lines(&home.join(".codex/session_index.jsonl"), |line| {
            if let Some(v) = decode(line) {
                let id = first(&v, &["id", "session_id"]);
                let raw_title = first(&v, &["thread_name", "title"]).trim();
                let title = snippet_title(raw_title);
                if !id.is_empty() && !title.is_empty() && !is_image_placeholder_title(&title) {
                    titles.insert(format!("codex:{id}"), title);
                }
            }
            Ok(true)
        });
    titles
}

struct Summary {
    title: String,
    agent: String,
    parent: String,
    project: String,
}
fn summaries(base: &Path) -> rusqlite::Result<HashMap<String, Summary>> {
    let db =
        Connection::open_with_flags(base.join("conversation_summaries.db"),
                OpenFlags::SQLITE_OPEN_READ_ONLY)?;
    db.busy_timeout(Duration::from_millis(150))?;
    let mut stmt =
        db.prepare("SELECT conversation_id,title,agent_name,parent_conversation_id,workspace_uris FROM conversation_summaries")?;
    let rows = stmt.query_map([], |row| {
let get = |i: usize| row.get::<_, String>(i).unwrap_or_default();
let uris = serde_json::from_str::<Value>(&get(4)).unwrap_or_default();
let uri =
    uris[0].as_str().unwrap_or_default().replace('+',
            "%2B").replace('&', "%26");
let project =
    url::form_urlencoded::parse(format!("p={uri}").as_bytes()).next().map(|(_,
                    s)| folder(&s).to_owned()).unwrap_or_default();
Ok((format!("antigravity:{}",get(0)),
        Summary {
            title: get(1),
            agent: get(2),
            parent: get(3),
            project,
        }))
                    })?;
    rows.collect()
}

fn enrich(source: &Source, m: &mut ConversationMeta,
    titles: &HashMap<String, String>,
    db: &HashMap<PathBuf, HashMap<String, Summary>>) {
    match m.app {
        App::Claude if m.sub => {
            if let Some(side) =
                    File::open(source.path.with_extension("meta.json")).ok().and_then(|f|
                            serde_json::from_reader::<_, Value>(BufReader::new(f)).ok())
                {
                m.agent = field(&side, "agentType").into();
                if !field(&side, "description").is_empty() {
                    m.title = field(&side, "description").into();
                }
            }
        }
        App::Codex =>
            if let Some(title) = titles.get(&m.id) {
                m.title.clone_from(title);
            },
        App::Antigravity =>
            if let Some(s) =
                    db.get(&source.root).and_then(|summaries|
                            summaries.get(&m.id)) {
                if !s.title.is_empty() { m.title.clone_from(&s.title); }
                m.project.clone_from(&s.project);
                if !s.parent.is_empty() {
                    m.parent = format!("antigravity:{}",s.parent);
                    m.agent.clone_from(&s.agent);
                }
            },
        _ => {}
    }
    m.sub |= !m.parent.is_empty();
    if m.title.is_empty() {
        m.title =
            format!("{} {}",m.app.label(),m.id.rsplit([':',
                '/']).next().unwrap_or_default().chars().take(8).collect::<String>());
    }
    m.updated = local_time(m.mtime);
}

pub(crate) fn scan(home: &Path, index: &Path) -> Vec<Entry> {
    let old = File::open(index).ok()
        .and_then(|file| serde_json::from_reader::<_, Index>(BufReader::new(file)).ok())
        .filter(|index| index.version == INDEX_VERSION)
        .map(|index| index.files)
        .unwrap_or_default();
    let sources = discover(home);
    let rows: Vec<_> = sources.par_iter().filter_map(|source| {
        let st = source.path.metadata().ok()?;
        let modified = st.modified().ok()?;
        let size = st.len();
        if let Some(cached) = old.get(&source.path).filter(|cached| {
            cached.modified == modified && cached.size == size
                && cached.meta.as_ref().is_none_or(|m| m.app == source.app)
        }) {
            return Some((source, cached.clone(), false));
        }
        let cached = Cached { modified, size, meta: peek(source, &st).ok()? };
        Some((source, cached, true))
    }).collect();
    let changed = rows.len() != old.len() || rows.iter().any(|r| r.2);
    let mut fresh = Index { version: INDEX_VERSION, files: HashMap::new() };
    let titles = codex_titles(home);
    let mut db = HashMap::new();
    let mut items = Vec::new();
    let mut ids = HashSet::new();
    for (source, cached, _) in rows {
        if let Some(mut m) = cached.meta.clone() && ids.insert(m.id.clone()) {
            if source.app == App::Antigravity {
                db.entry(source.root.clone()).or_insert_with(||
                        summaries(&source.root).unwrap_or_default());
            }
            enrich(source, &mut m, &titles, &db);
            items.push(Entry { meta: m, path: source.path.clone() });
        }
        if changed { fresh.files.insert(source.path.clone(), cached); }
    }
    if changed {
        let _ = atomic_file(index, |file| {
                let mut out = BufWriter::new(file);
                serde_json::to_writer(&mut out, &fresh)?;
                out.flush()
            });
    }
    items.sort_by(|a, b|
            b.meta.mtime.total_cmp(&a.meta.mtime).then_with(||
                    a.meta.id.cmp(&b.meta.id)));
    items
}

pub fn list() -> Vec<Entry> { scan(&home(), &index_path()) }

pub fn search(items: &[Entry], query: &str, subs: bool,
    generation: &AtomicU64, mine: u64) -> Vec<SearchHit> {
    let cancelled = || generation.load(Ordering::Relaxed) != mine;
    let Ok(pattern) =
        Regex::new(&format!("(?i){}",regex::escape(query))) else {
            return vec![]
        };
    let probe =
        query.split(|c: char|
                        c.is_control() || matches!(c,'"'|'\\') ||
                            c.is_whitespace()).max_by_key(|s| s.len()).unwrap_or_default();
    // A Unicode escape could encode any letter, so decode such lines even without a literal match.
    let Ok(raw) =
        regex::bytes::Regex::new(&format!(r"(?i){}|\\u",regex::escape(probe))) else {
            return vec![]
        };
    items.par_iter().filter_map(|entry| {
        let m = &entry.meta;
        if cancelled() || (m.sub && !subs) { return None; }
        if pattern.is_match(&m.title) {
            return Some(SearchHit(m.id.clone(), String::new()));
        }
        let mut hit = None;
        let _ = lines(&entry.path, |line| {
            if cancelled() { return Ok(false); }
            if raw.is_match(line)
                && let Some(v) = decode(line)
                && let Some(msg) = message(m.app, &v, false, m.sub)
                && let Some(found) = pattern.find(&msg.content)
            {
                let start = msg.content[..found.start()].char_indices().rev()
                    .nth(59).map_or(0, |(i, _)| i);
                let end = msg.content[found.end()..].char_indices()
                    .nth(90).map_or(msg.content.len(), |(i, _)| found.end() + i);
                let snippet = msg.content[start..end].split_whitespace().collect::<Vec<_>>().join(" ");
                hit = Some(SearchHit(m.id.clone(), snippet));
                return Ok(false);
            }
            Ok(true)
        });
        hit
    }).collect()
}
