use crate::{
    export::{self, Format, Options},
    model::{Entry, epoch},
    scanner,
};
use std::{
    fs::{self, File},
    io::Read, path::PathBuf, sync::atomic::{AtomicU64, Ordering},
};

// Every test has its own synthetic home and cache, even when run in parallel.
struct Fixture(PathBuf);
impl Fixture {
    fn new() -> Self {
        static ID: AtomicU64 = AtomicU64::new(0);
        let dir =
            std::env::temp_dir().join(format!("saudalabs-tests-{}-{}",std::process::id(),ID.fetch_add(1,Ordering::Relaxed)));
        fs::create_dir(&dir).unwrap();
        Self(dir)
    }
    fn write(&self, path: &str, text: &str) {
        let p = self.0.join(path);
        fs::create_dir_all(p.parent().unwrap()).unwrap();
        fs::write(p, text).unwrap();
    }
    fn scan(&self) -> Vec<Entry> {
        scanner::scan(&self.0, &self.0.join("index.json"))
    }
}
impl Drop for Fixture {
    fn drop(&mut self) { let _ = fs::remove_dir_all(&self.0); }
}
const CHAT: &str =
    r#"{"type":"user","timestamp":"2024-01-01T00:00:00Z","message":{"content":"Hello"}}
{"type":"assistant","timestamp":"2024-06-01T12:00:13.500Z","message":{"content":"<script>alert(1)</script>"}}
{"type":"assistant","timestamp":"2024-05-01T00:00:00Z","message":{"content":"Second part"}}
{"type":"custom-title","customTitle":"Chat","timestamp":"2099-12-31T23:59:59Z"}
{"type":"assistant","timestamp":"2099-12-31T23:59:59Z","message":{"content":[{"type":"tool_use","name":"test"}]}}
{"partial":"#;

#[test]
fn last_message_beats_file_time_and_metadata() {
    let f = Fixture::new();
    f.write(".claude/projects/work/new.jsonl", CHAT);
    f.write(".claude/projects/work/old.jsonl",
        &CHAT.replace("2024-", "2023-"));
    let old =
        File::options().write(true).open(f.0.join(".claude/projects/work/old.jsonl")).unwrap();
    old.set_modified(std::time::SystemTime::UNIX_EPOCH +
                std::time::Duration::from_secs(2_000_000_000)).unwrap();
    drop(old);
    let entries = f.scan();
    assert_eq!(entries.len(),2);
    assert_eq!(entries[0].meta.id,"claude:work/new");
    assert_eq!(entries[0].meta.mtime,epoch("2024-06-01T12:00:13.500Z").unwrap());
    assert_eq!(entries[0].meta.title,"Chat");
    assert!(!entries[0].meta.unanswered);
    assert!(f.0.join("index.json").is_file());
    assert_eq!(f.scan()[0].meta.id,entries[0].meta.id);
}

#[test]
fn samples_tail_and_refreshes_incremental_index() {
    let f = Fixture::new();
    let path = ".claude/projects/proj/main.jsonl";
    f.write(path, r#"{"type":"user","message":{"content":"question"}}"#);
    let before = f.scan();
    assert!(before[0].meta.unanswered);
    assert!(before[0].meta.mtime>0.);
    let padding = "{}\n".repeat(180) + &" ".repeat(530000) + "\n";
    f.write(path, &format!("{padding}{CHAT}"));
    let after = f.scan();
    assert_eq!(after[0].meta.mtime,epoch("2024-06-01T12:00:13.5Z").unwrap());
    assert!(!after[0].meta.unanswered);
    f.write("index.json", "{");
    assert_eq!(f.scan()[0].meta.title,"Chat");
}

#[test]
fn subagents_and_external_titles() {
    let f = Fixture::new();
    f.write(".claude/projects/proj/s/subagents/agent-xyz.jsonl", CHAT);
    let side = ".claude/projects/proj/s/subagents/agent-xyz.meta.json";
    f.write(side, r#"{"agentType":"research","description":"Child"}"#);
    f.write(".codex/sessions/2025/12/chat.jsonl",
        r#"{"type":"session_meta","payload":{"id":"a","cwd":"C:\\work\\test","source":{"subagent":{"thread_spawn":{"parent_thread_id":"b","agent_nickname":"Scout"}}}}}
{"type":"response_item","payload":{"type":"message","role":"user","content":[{"text":"Task"}]}}"#);
    f.write(".codex/session_index.jsonl",
        r#"{"id":"a","thread_name":"Name"}"#);
    let entries = f.scan();
    assert_eq!(entries.len(),2);
    assert!(entries.iter().all(|e|e.meta.sub));
    let claude =
        &entries.iter().find(|e| e.meta.agent == "research").unwrap().meta;
    assert_eq!((&*claude.parent,&*claude.title),("claude:proj/s","Child"));
    let codex =
        &entries.iter().find(|e| e.meta.id == "codex:a").unwrap().meta;
    assert_eq!((&*codex.title,&*codex.parent,&*codex.agent,&*codex.project),("Name","codex:b","Scout","test"));
    f.write(side, r#"{"description":"New title"}"#);
    assert!(f.scan().iter().any(|e|e.meta.title=="New title"));
}

#[test]
fn antigravity_app_cli_db_and_fallback() {
    let f = Fixture::new();
    let app = ".gemini/antigravity/brain/app/.system_generated/logs";
    f.write(&format!("{app}/transcript_full.jsonl"),
        r#"{"type":"SYSTEM_MESSAGE","content":"sender=01234567-0123-0123-0123-0123456789ab content=job"}
{"type":"PLANNER_RESPONSE","created_at":"2024-06-01T00:00:00Z","content":"Done"}"#);
    f.write(&format!("{app}/transcript.jsonl"), "{}");
    f.write(".gemini/antigravity-cli/brain/cli/.system_generated/logs/transcript.jsonl",
        r#"{"type":"USER_INPUT","content":"<USER_REQUEST>question</USER_REQUEST>"}"#);
    let entries = f.scan();
    assert_eq!(entries.len(),2);
    assert!(entries.iter().any(|e|e.meta.sub &&
    e.meta.parent.starts_with("antigravity:01234567") &&
    e.meta.title=="job"));
    let path = f.0.join(".gemini/antigravity-cli/conversation_summaries.db");
    assert!(!path.exists());
    let db = rusqlite::Connection::open(&path).unwrap();
    db.execute_batch(r#"CREATE TABLE conversation_summaries(conversation_id,title,agent_name,parent_conversation_id,workspace_uris);
        INSERT INTO conversation_summaries VALUES('cli','Friendly','Scout','app','["file:///C:/My%20Project/"]');"#).unwrap();
    drop(db);
    let entries = f.scan();
    let m =
        &entries.iter().find(|e|
                            e.meta.id == "antigravity:cli").unwrap().meta;
    assert!(m.sub);
    assert_eq!((&*m.parent,&*m.title,&*m.project,&*m.agent),("antigravity:app","Friendly","My Project","Scout"));
}

#[test]
fn markdown_yaml_html_json_and_text() {
    let f = Fixture::new();
    f.write(".claude/projects/proj/s.jsonl", CHAT);
    let mut e = f.scan().remove(0);
    e.meta.title = "A \"quote\" <script>".into();
    let opts = Options { fm: true, ..Options::default() };
    let md = export::markdown(&e, opts).unwrap();
    assert!(md.starts_with("---\ntitle: \"A \\\"quote\\\" <script>\"\n"));
    assert!(md.contains("messages: 2\n---\n\n# A") &&
    md.contains("## Claude Code"));
    assert!(md.contains("<script>alert(1)</script>\n\nSecond part"));
    let path = f.0.join("chat.html");
    export::save(&path, &e,
            Options { format: Format::Html, ..opts }).unwrap();
    let html = fs::read_to_string(&path).unwrap();
    assert!(html.contains("&lt;script&gt;alert(1)&lt;/script&gt;"));
    assert!(!html.contains("<script>"));
    assert!(!export::to_html("[x](javascript:alert(1))").contains("href="));
    export::save(&path, &e,
            Options { format: Format::Json, ..opts }).unwrap();
    let data: serde_json::Value =
        serde_json::from_reader(File::open(&path).unwrap()).unwrap();
    assert_eq!(data["messages"].as_array().unwrap().len(),2);
    assert!(data.get("path").is_none());
    export::save(&path, &e, Options { format: Format::Txt, ..opts }).unwrap();
    assert!(fs::read_to_string(&path).unwrap().contains("[CLAUDE CODE"));
}

#[test]
fn zip_deduplicates_windows_names_on_disk() {
    let f = Fixture::new();
    f.write(".claude/projects/work/a.jsonl", CHAT);
    f.write(".claude/projects/work/b.jsonl", &CHAT.replace("Chat", "chat"));
    let entries = f.scan();
    let dest = f.0.join("chats.zip");
    export::zip(&dest, &entries.iter().collect::<Vec<_>>(),
            Options::default()).unwrap();
    let mut archive =
        zip::ZipArchive::new(File::open(dest).unwrap()).unwrap();
    let names: Vec<_> =
        archive.file_names().map(|n| n.unwrap().to_lowercase()).collect();
    assert_eq!(names.len(),2);
    assert_eq!(names[0],"claude/chat.md");
    assert!(names[1].starts_with("claude/chat ") &&
    names[1].ends_with(".md"));
    assert_ne!(names[0],names[1]);
    let mut body = String::new();
    archive.by_index(1).unwrap().read_to_string(&mut body).unwrap();
    assert!(body.contains("Second part"));
}

#[test]
fn deep_search_case_escapes_and_cancellation() {
    let f = Fixture::new();
    f.write(".claude/projects/p/log.jsonl",
        &CHAT.replace("Second part", r"A\u00c7\u00c3O de teste"));
    let items = f.scan();
    let version = AtomicU64::new(5);
    let hits = scanner::search(&items, "ação", false, &version, 5);
    assert_eq!(hits.len(),1);
    assert!(hits[0].1.contains("AÇÃO"));
    assert!(scanner::search(&items,"ação",false,&version,4).is_empty());
    assert!(scanner::search(&items,"tool_use",false,&version,5).is_empty());
}
