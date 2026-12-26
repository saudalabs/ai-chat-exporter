use crate::model::{App, Entry, Message, epoch, fence, local_time};
use regex::Regex;
use serde_json::Value;
use std::{
    fs::File, io::{self, BufRead, BufReader},
    path::Path, sync::LazyLock,
};

pub fn field<'a>(v: &'a Value, key: &str) -> &'a str {
    v[key].as_str().unwrap_or_default()
}
pub fn first<'a>(v: &'a Value, keys: &[&str]) -> &'a str {
    keys.iter().map(|k|
                    field(v, k)).find(|s| !s.is_empty()).unwrap_or_default()
}

pub fn decode(bytes: &[u8]) -> Option<Value> {
    serde_json::from_slice::<Value>(bytes.strip_prefix(&[239, 187,
                                    191]).unwrap_or(bytes)).ok().filter(Value::is_object)
}

// Keep one raw line at a time. The callback can stop a search even inside a long file.
pub fn lines(path: &Path, mut visit: impl FnMut(&[u8]) -> io::Result<bool>)
    -> io::Result<()> {
    let mut input = BufReader::with_capacity(65536, File::open(path)?);
    let mut buf = Vec::new();
    while input.read_until(b'\n', &mut buf)? != 0 {
        if !visit(&buf)? { break; }
        buf.clear();
    }
    Ok(())
}

fn pretty(v: &Value) -> String {
    serde_json::to_string_pretty(v).unwrap_or_default()
}
fn flat(v: &Value) -> String {
    match v {
        Value::String(s) => s.clone(),
        Value::Array(a) => a.iter().map(flat).collect::<Vec<_>>().join("\n"),
        Value::Object(_) if
            matches!(field(v,"type"),"image"|"input_image"|"output_image") =>
            "[image]".into(),
        Value::Object(_) if v["text"].is_string() => field(v, "text").into(),
        Value::Null => String::new(),
        _ => pretty(v),
    }
}

/// Converts raw Codex image wrappers (`<image name=[Image #1] path="..."> [image] </image>`
/// and repeated `[external unsupported block: image]`) into clean, human-readable image tags.
pub fn clean_codex_images(s: &str) -> String {
    if !s.contains("<image") && !s.contains("unsupported block: image") && !s.contains("[image]") {
        return s.to_string();
    }
    static IMG_TAG: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"(?is)<image\b([^>]*)>(?:\s*\[image\]\s*)?</image>|<image\b([^>]*)/?>"#).unwrap()
    });
    static PATH_ATTR: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r#"(?i)\bpath\s*=\s*(?:"([^"]+)"|'([^']+)'|([^\s>]+))"#).unwrap()
    });
    static UNSUP_RUN: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?i)(?:\[external unsupported block:\s*image\]\s*)+").unwrap()
    });
    static BARE_IMG_RUN: LazyLock<Regex> = LazyLock::new(|| {
        Regex::new(r"(?i)(?:\[image\]\s*){2,}").unwrap()
    });

    let step1 = IMG_TAG.replace_all(s, |c: &regex::Captures<'_>| {
        let attrs = c.get(1).or_else(|| c.get(2)).map(|m| m.as_str()).unwrap_or("");
        if let Some(pm) = PATH_ATTR.captures(attrs) {
            let full = pm.get(1).or_else(|| pm.get(2)).or_else(|| pm.get(3))
                .map(|m| m.as_str().trim()).unwrap_or("");
            if !full.is_empty() {
                let base = full.rsplit(['\\', '/']).next().unwrap_or(full);
                if full.contains('/') || full.contains('\\') {
                    return format!("[Imagem: {base} — {full}] ");
                }
                return format!("[Imagem: {base}] ");
            }
        }
        "[Imagem anexada] ".into()
    });

    let step2 = UNSUP_RUN.replace_all(&step1, |c: &regex::Captures<'_>| {
        let count = c[0].matches("image]").count().max(1);
        if count == 1 {
            "[Imagem anexada] ".into()
        } else {
            format!("[{count} imagens anexadas] ")
        }
    });

    let step3 = BARE_IMG_RUN.replace_all(&step2, |c: &regex::Captures<'_>| {
        let count = c[0].to_ascii_lowercase().matches("[image]").count().max(2);
        format!("[{count} imagens anexadas] ")
    });

    step3.into_owned()
}

fn clean_claude(s: &str) -> String {
    static NOISE: LazyLock<Vec<Regex>> =
        LazyLock::new(||
                ["system-reminder", "task-notification",
                                    "local-command-caveat", "local-command-stdout",
                                    "local-command-stderr", "command-message",
                                    "ide_opened_file",
                                    "ide_selection"].into_iter().map(|tag|
                            Regex::new(&format!(r"(?s)<{tag}\b[^>]*>.*?</{tag}>")).unwrap()).collect());
    static COMMAND: LazyLock<Regex> =
        LazyLock::new(|| Regex::new("</?command-(name|args)>").unwrap());
    if s.trim_start().starts_with("[SYSTEM NOTIFICATION") {
        return String::new()
    }
    if !s.contains('<') { return s.trim().into() }
    let mut text = s.to_string();
    for re in NOISE.iter() {
        if let std::borrow::Cow::Owned(clean) = re.replace_all(&text, "") {
            text = clean;
        }
    }
    COMMAND.replace_all(&text, " ").trim().into()
}

fn thinking(s: &str) -> String { format!("**Thinking**\n{}",fence(s,"text")) }
fn call(name: &str, args: &str, lang: &str) -> String {
    let name = if name.is_empty() { "tool" } else { name };
    format!("**Tool call:** \x60{name}\x60\n{}",fence(args,lang))
}
fn result(s: &str) -> String { format!("**Tool result**\n{}",fence(s,"")) }

fn claude(v: &Value, tools: bool, sub: bool)
    -> Option<(&'static str, Vec<String>)> {
    let role = match field(v, "type") {
            "user" => "user",
            "assistant" => "assistant",
            _ => return None,
        };
    if (!sub && v["isSidechain"] == true) ||
            (!tools && (v["isMeta"] == true || v["isCompactSummary"] == true))
        {
        return None
    }
    let content = &v["message"]["content"];
    let mut parts = Vec::new();
    let mut spoken = false;
    for b in
        content.as_array().map(Vec::as_slice).unwrap_or(std::slice::from_ref(content))
        {
        let part = match field(b, "type") {
                "text" | "" if b.is_string() || b["text"].is_string() => {
                    let s = b.as_str().unwrap_or_else(|| field(b, "text"));
                    let text = if !tools && role == "user" {
                            clean_claude(s)
                        } else { s.to_string() };
                    spoken |= !text.trim().is_empty();
                    text
                }
                "image" => { spoken = true; "[image]".into() }
                "thinking" if tools && !field(b, "thinking").is_empty() =>
                    thinking(field(b, "thinking")),
                "tool_use" if tools =>
                    call(field(b, "name"), &pretty(&b["input"]), "json"),
                "tool_result" if tools => result(&flat(&b["content"])),
                _ => continue,
            };
        parts.push(part);
    }
    Some((if role == "user" && !spoken { "tool" } else { role }, parts))
}

fn codex(v: &Value, tools: bool) -> Option<(&'static str, Vec<String>)> {
    const SETUP: [&str; 8] =
        ["<environment_context>", "<permissions instructions>",
                "<collaboration_mode>", "# AGENTS.md instructions",
                "<INSTRUCTIONS>", "<user_instructions>",
                "<system-reminder>", "Codex could not read the local image"];
    if field(v, "type") != "response_item" { return None }
    let p = &v["payload"];
    Some(match field(p, "type") {
            "message" => {
                let role = match field(p, "role") {
                        "user" => "user",
                        "assistant" => "assistant",
                        _ => return None,
                    };
                let content = &p["content"];
                let raw_parts: Vec<String> =
                    content.as_array().map(Vec::as_slice).unwrap_or(std::slice::from_ref(content)).iter().map(flat).filter(|s|
                                tools || role != "user" ||
                                    !SETUP.iter().any(|prefix|
                                                s.trim_start().starts_with(prefix))).collect();
                let joined = raw_parts.join("\n");
                let cleaned = if !tools { clean_codex_images(&joined) } else { joined };
                (role, vec![cleaned])
            }
            "reasoning" if tools && !flat(&p["summary"]).is_empty() =>
                ("assistant", vec![thinking(&flat(&p["summary"]))]),
            "function_call" | "custom_tool_call" if tools => {
                let args = if p["input"].is_null() {
                        &p["arguments"]
                    } else { &p["input"] };
                ("assistant", vec![call(field(p,"name"),&flat(args),"")])
            }
            "function_call_output" | "custom_tool_call_output" if tools =>
                ("tool", vec![result(&flat(&p["output"]))]),
            _ => return None,
        })
}

fn antigravity(v: &Value, tools: bool, sub: bool)
    -> Option<(&'static str, Vec<String>)> {
    let text = field(v, "content");
    Some(match field(v, "type") {
            "USER_INPUT" => {
                let request =
                    text.split_once("<USER_REQUEST>").and_then(|(_, s)|
                                    s.split_once("</USER_REQUEST>")).map(|(s, _)|
                                s.trim()).unwrap_or(text);
                ("user", vec![request.into()])
            }
            "SYSTEM_MESSAGE" if sub || tools => {
                let task = text.split_once("content=").map_or(text, |(_, s)| s);
                (if sub { "main_agent" } else { "tool" }, vec![task.into()])
            }
            "PLANNER_RESPONSE" => {
                let mut parts = Vec::new();
                if tools && !field(v, "thinking").is_empty() {
                    parts.push(thinking(field(v, "thinking")));
                }
                parts.push(text.into());
                if tools && !v["tool_calls"].is_null() &&
                        !v["tool_calls"].as_array().is_some_and(Vec::is_empty) {
                    parts.push(format!("**Tool calls**\n{}",fence(&pretty(&v["tool_calls"]),"json")));
                }
                ("assistant", parts)
            }
            kind if tools && !text.is_empty() => {
                let mut label = kind.replace('_', " ").to_ascii_lowercase();
                if let Some(first) = label.get_mut(..1) {
                    first.make_ascii_uppercase()
                }
                ("tool", vec![format!("**{label}**\n{}",fence(text,""))])
            }
            _ => return None,
        })
}

pub fn message(app: App, v: &Value, tools: bool, sub: bool)
    -> Option<Message> {
    let (role, parts) =
        match app {
                App::Claude => claude(v, tools, sub),
                App::Codex => codex(v, tools),
                App::Antigravity => antigravity(v, tools, sub),
            }?;
    let content =
        parts.iter().map(|s| s.trim_matches('\n')).filter(|s|
                        !s.trim().is_empty()).collect::<Vec<_>>().join("\n\n");
    if content.is_empty() { return None }
    Some(Message {
            role: if sub && role == "user" { "main_agent" } else { role },
            timestamp: String::new(),
            content,
        })
}

pub fn stamp(v: &Value) -> Option<f64> {
    epoch(first(v, &["timestamp", "created_at"]))
}

// Only keep adjacent assistant pieces pending. Tool results are passed straight to the sink.
pub fn visit(entry: &Entry, tools: bool,
    mut sink: impl FnMut(Message) -> io::Result<()>) -> io::Result<()> {
    let mut pending: Option<Message> = None;
    lines(&entry.path, |line| {
        let Some(v) = decode(line) else { return Ok(true) };
        let Some(mut m) =
            message(entry.meta.app, &v, tools,
                entry.meta.sub) else { return Ok(true) };
        if !tools && m.role == "assistant" &&
                let Some(prev) = pending.as_mut() {
            prev.content.push_str("\n\n");
            prev.content.push_str(&m.content);
            return Ok(true)
        }
        if let Some(prev) = pending.take() { sink(prev)?; }
        m.timestamp = stamp(&v).map(local_time).unwrap_or_default();
        if !tools && m.role == "assistant" {
            pending = Some(m)
        } else { sink(m)?; }
        Ok(true)
    })?;
    if let Some(prev) = pending { sink(prev)?; }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;
    #[test]
    fn claude_noise_sidechain_and_tools() {
        let v =
            json!({"type":"user","isSidechain":true,"message":{"content":"<system-reminder id='x'>a\nb</system-reminder>Olá<ide_selection>debug</ide_selection>"}});
        assert!(message(App::Claude,&v,false,false).is_none());
        let m = message(App::Claude, &v, false, true).unwrap();
        assert_eq!((m.role,m.content.as_str()),("main_agent","Olá"));
        let v =
            json!({"type":"user","message":{"content":[{"type":"tool_result","content":[{"type":"image","data":"hidden"}]}]}});
        assert!(message(App::Claude,&v,false,false).is_none());
        let m = message(App::Claude, &v, true, false).unwrap();
        assert_eq!(m.role,"tool");
        assert!(m.content.contains("[image]") &&
        !m.content.contains("hidden"));
    }
    #[test]
    fn codex_setup_reasoning_and_clean_images() {
        let v =
            json!({"type":"response_item","payload":{"type":"message","role":"user","content":[{"text":"# AGENTS.md instructions"},{"text":"Pergunta"}]}});
        assert_eq!(message(App::Codex,&v,false,false).unwrap().content,"Pergunta");
        let v =
            json!({"type":"response_item","payload":{"type":"reasoning","summary":[{"text":"notes"}]}});
        assert!(message(App::Codex,&v,false,false).is_none());
        assert!(message(App::Codex,&v,true,false).unwrap().content.contains("notes"));
        let v = json!({"type":"response_item","payload":{"type":"message","role":"user","content":[
            {"text":"<image name=[Image #1] path=\"D:/Area de Trabalho/impressora 3d/angelica2.png\"> [image] </image>"},
            {"text":"[external unsupported block: image] [external unsupported block: image] Melhore esta foto"}
        ]}});
        let cleaned = message(App::Codex, &v, false, false).unwrap().content;
        assert!(cleaned.contains("[Imagem: angelica2.png — D:/Area de Trabalho/impressora 3d/angelica2.png]"));
        assert!(cleaned.contains("[2 imagens anexadas]"));
        assert!(cleaned.contains("Melhore esta foto"));
        assert!(!cleaned.contains("<image name="));
    }
    #[test]
    fn antigravity_wrappers() {
        let v =
            json!({"type":"USER_INPUT","content":"abc<USER_REQUEST>  tarefa\n </USER_REQUEST>xyz"});
        assert_eq!(message(App::Antigravity,&v,false,false).unwrap().content,"tarefa");
        let v =
            json!({"type":"SYSTEM_MESSAGE","content":"sender=x content=child task"});
        let m = message(App::Antigravity, &v, false, true).unwrap();
        assert_eq!((m.role,m.content.as_str()),("main_agent","child task"));
    }
}
