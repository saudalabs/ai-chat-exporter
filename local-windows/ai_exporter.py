#!/usr/bin/env python3
"""
SaudaLabs Local AI Conversation Exporter (Windows)
100% local, zero dependencies, zero data collection. Your chats are only read, never changed.
Supports: Claude Code, Antigravity (app and CLI) and Codex.
https://ko-fi.com/saudalabs
"""

import argparse
import datetime
import glob
import hashlib
import html
import json
import os
import re
import secrets
import shutil
import sqlite3
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOME = Path.home()
CLAUDE = HOME / ".claude" / "projects"
LABELS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity"}
PAGE = Path(__file__).with_name("dashboard.html")
FORMATS = {
    "md": "text/markdown; charset=utf-8",
    "txt": "text/plain; charset=utf-8",
    "json": "application/json; charset=utf-8",
    "html": "text/html; charset=utf-8",
}


# ---------- Small helpers ----------
# Turns a title into something Windows will accept as a file name (it is picky about : and ? and CON and friends).
def safe_filename(name: str, fallback: str = "conversation") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f\ud800-\udfff]+', " ", str(name or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()[:80].strip(" .")
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)(\..*)?", cleaned):
        cleaned = "_" + cleaned
    return cleaned or fallback


# The logs keep UTC; people live in local time. Returns epoch seconds, or 0 when the text is not a date.
def epoch(stamp) -> float:
    try:
        return datetime.datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).timestamp()
    except (ValueError, OSError):
        return 0.0


def local_time(seconds: float) -> str:
    return datetime.datetime.fromtimestamp(seconds).strftime("%Y-%m-%d %H:%M") if seconds else ""


def snippet_title(text: str) -> str:
    clean = re.sub(r"\s+", " ", text or "").strip()
    return clean[:78] + ("..." if len(clean) > 78 else "")


# A code block whose fence is longer than any run of backticks inside it, so the content cannot break out.
def fence(text: str, lang: str = "") -> str:
    longest = max((len(run) for run in re.findall(r"`{3,}", text)), default=2)
    ticks = "`" * (longest + 1)
    return f"{ticks}{lang}\n{text}\n{ticks}"


# Tool results may be text, a list of blocks or anything else. Pictures become a short note instead of megabytes of base64.
def flat(value) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(flat(v) for v in value)
    if isinstance(value, dict):
        if value.get("type") in ("image", "input_image"):
            return "[image]"
        if isinstance(value.get("text"), str):
            return value["text"]
    return json.dumps(value, ensure_ascii=False, indent=2)


# ---------- One log line -> one message ----------
# Each reader takes a decoded line and returns {"role", "timestamp", "content"} or None when it is not part of the talk.
# In subagent chats the "user" is another AI, so that role becomes "main_agent".
NOISE = re.compile(
    r"<(system-reminder|task-notification|local-command-caveat|local-command-stdout|local-command-stderr"
    r"|command-message|ide_opened_file|ide_selection)\b[^>]*>.*?</\1>",
    re.S,
)
CODEX_SETUP = (
    "<environment_context>", "<permissions instructions>", "<collaboration_mode>",
    "# AGENTS.md instructions", "<INSTRUCTIONS>", "<user_instructions>",
)


# Removes what the apps slip into "your" messages, and keeps a typed slash command readable.
def clean_claude(text: str) -> str:
    if text.lstrip().startswith("[SYSTEM NOTIFICATION"):
        return ""
    return re.sub(r"</?command-(?:name|args)>", " ", NOISE.sub("", text)).strip()


def message(role, stamp, parts):
    body = "\n\n".join(p.strip("\n") for p in parts if p and p.strip())
    return {"role": role, "timestamp": local_time(epoch(stamp)), "content": body} if body else None


def claude_message(obj: dict, tools: bool, sub: bool):
    kind = obj.get("type")
    if kind not in ("user", "assistant") or (obj.get("isSidechain") and not sub):
        return None
    if not tools and (obj.get("isMeta") or obj.get("isCompactSummary")):
        return None
    content = (obj.get("message") or {}).get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else (content or [])
    parts, spoken = [], False
    for b in blocks:
        if not isinstance(b, dict):
            continue
        bt = b.get("type")
        if bt == "text" and b.get("text"):
            text = b["text"] if tools or kind == "assistant" else clean_claude(b["text"])
            spoken = spoken or bool(text.strip())
            parts.append(text)
        elif bt == "image":
            parts.append("[image]")
            spoken = True
        elif tools and bt == "thinking" and b.get("thinking"):
            parts.append("**Thinking**\n" + fence(b["thinking"], "text"))
        elif tools and bt == "tool_use":
            args = json.dumps(b.get("input", {}), ensure_ascii=False, indent=2)
            parts.append(f"**Tool call:** `{b.get('name', 'tool')}`\n" + fence(args, "json"))
        elif tools and bt == "tool_result":
            parts.append("**Tool result**\n" + fence(flat(b.get("content", ""))))
    role = kind if kind == "assistant" or spoken else "tool"
    return message("main_agent" if sub and role == "user" else role, obj.get("timestamp"), parts)


def codex_message(obj: dict, tools: bool, sub: bool):
    if obj.get("type") != "response_item":
        return None
    p, stamp = obj.get("payload") or {}, obj.get("timestamp")
    kind = p.get("type")
    if kind == "message" and p.get("role") in ("user", "assistant"):
        texts = [flat(b) for b in p.get("content") or [] if isinstance(b, dict)]
        if p["role"] == "user" and not tools:
            texts = [x for x in texts if not x.lstrip().startswith(CODEX_SETUP)]
        return message("main_agent" if sub and p["role"] == "user" else p["role"], stamp, texts)
    if not tools:
        return None
    if kind == "reasoning" and p.get("summary"):
        return message("assistant", stamp, ["**Thinking**\n" + fence(flat(p["summary"]), "text")])
    if kind in ("custom_tool_call", "function_call"):
        args = flat(p.get("input") or p.get("arguments") or "")
        return message("assistant", stamp, [f"**Tool call:** `{p.get('name', 'tool')}`\n" + fence(args)])
    if kind in ("custom_tool_call_output", "function_call_output"):
        return message("tool", stamp, ["**Tool result**\n" + fence(flat(p.get("output") or ""))])
    return None


def antigravity_message(obj: dict, tools: bool, sub: bool):
    kind, stamp, content = obj.get("type"), obj.get("created_at"), obj.get("content")
    text = content if isinstance(content, str) else ""
    if kind == "USER_INPUT":
        wrapped = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, re.S)
        return message("main_agent" if sub else "user", stamp, [wrapped.group(1) if wrapped else text])
    if kind == "SYSTEM_MESSAGE":
        task = re.search(r"\bcontent=(.*)", text, re.S)
        return message("main_agent" if sub else "tool", stamp, [task.group(1) if task else text]) if sub or tools else None
    if kind == "PLANNER_RESPONSE":
        parts = []
        if tools and obj.get("thinking"):
            parts.append("**Thinking**\n" + fence(str(obj["thinking"]), "text"))
        parts.append(text)
        if tools and obj.get("tool_calls"):
            parts.append("**Tool calls**\n" + fence(json.dumps(obj["tool_calls"], ensure_ascii=False, indent=2), "json"))
        return message("assistant", stamp, parts)
    if tools and text:
        return message("tool", stamp, [f"**{str(kind).replace('_', ' ').capitalize()}**\n" + fence(text)])
    return None


READERS = {"claude": claude_message, "codex": codex_message, "antigravity": antigravity_message}


def decode(line: bytes):
    try:
        obj = json.loads(line)
        return obj if isinstance(obj, dict) else None
    except ValueError:  # a half-written last line, usually
        return None


# Reads one chat, a line at a time: the log may have hundreds of MB, and we only keep the words.
def load_messages(item: dict, tools: bool = False) -> list:
    read, out = READERS[item["app"]], []
    with open(item["path"], "rb") as f:
        for line in f:
            obj = decode(line)
            msg = read(obj, tools, item["sub"]) if obj else None
            if not msg:
                continue
            # One answer often arrives in many pieces. Glue them back together.
            if out and not tools and msg["role"] == "assistant" == out[-1]["role"]:
                out[-1]["pieces"].append(msg["content"])
            else:
                out.append({**msg, "pieces": [msg["content"]]})
    for msg in out:
        msg["content"] = "\n\n".join(msg.pop("pieces"))
    return out


def load_conversation(item: dict, tools: bool = False) -> dict:
    return {**{k: v for k, v in item.items() if k != "path"}, "messages": load_messages(item, tools)}


# ---------- Finding the chats ----------
# Only the start and the end of each file are read: the start says what the chat is about, the end says when it last spoke.
HEAD_LINES = 180
TAIL_BYTES = 512 * 1024


# Returns (first lines, last lines, whether that was the whole file).
def peek(path: str, size: int):
    head, tail = [], []
    with open(path, "rb") as f:
        for line in f:
            obj = decode(line)
            if obj:
                head.append(obj)
            if len(head) >= HEAD_LINES:
                break
        else:
            return head, tail, True
        done = f.tell()
        start = max(done, size - TAIL_BYTES)
        f.seek(start)
        lines = f.read().split(b"\n")
        if start > done:
            lines = lines[1:]  # we landed in the middle of this one
        tail = [o for o in map(decode, lines) if o]
    return head, tail, start == done


# What every app has in common: title from the first request, date from the last real message, and whether anybody answered.
def describe(app: str, path: str, st, sub: bool, head: list, tail: list, whole: bool) -> dict:
    first, answered, last = "", not whole, 0.0
    for obj in head + tail:
        msg = READERS[app](obj, False, sub)
        if not msg:
            continue
        last = max(last, epoch(obj.get("timestamp") or obj.get("created_at")))
        if msg["role"] == "assistant":
            answered = True
        elif not first:
            first = msg["content"]
    when = last or st.st_mtime
    return {
        "app": app, "appLabel": LABELS[app], "path": path, "title": snippet_title(first), "project": "",
        "mtime": when, "updated": local_time(when), "sizeKb": round(st.st_size / 1024, 1),
        "sub": sub, "parent": "", "agent": "", "unanswered": not answered, "empty": not first and not answered,
    }


def read_claude(path: str, st) -> dict:
    p = Path(path)
    parts = p.relative_to(CLAUDE).parts
    sub = p.name.startswith("agent-")
    head, tail, whole = peek(path, st.st_size)
    item = describe("claude", path, st, sub, head, tail, whole)
    item["id"] = "claude:" + "/".join(parts)[:-len(".jsonl")]
    cwd = next((o["cwd"] for o in head if o.get("cwd")), "")
    item["project"] = Path(cwd).name if cwd else parts[0][-36:]
    names = {
        o["type"]: o.get("customTitle") or o.get("aiTitle") or o.get("title")
        for o in head + tail if o.get("type") in ("custom-title", "ai-title")
    }
    item["title"] = str(names.get("custom-title") or names.get("ai-title") or item["title"]).strip()
    if sub:
        session = parts[1] if len(parts) > 2 else next((o["sessionId"] for o in head if o.get("sessionId")), "")
        item["parent"] = f"claude:{parts[0]}/{session}"
        try:
            meta = json.loads(p.with_name(p.stem + ".meta.json").read_text(encoding="utf-8"))
            item["agent"] = str(meta.get("agentType") or "")
            item["title"] = str(meta.get("description") or item["title"])
        except (OSError, ValueError):
            pass
    return item


def read_codex(path: str, st) -> dict:
    head, tail, whole = peek(path, st.st_size)
    meta = next((o.get("payload") or {} for o in head if o.get("type") == "session_meta"), {})
    source = meta.get("source")
    spawn = source.get("subagent") if isinstance(source, dict) else None
    item = describe("codex", path, st, bool(spawn), head, tail, whole)
    item["id"] = "codex:" + str(meta.get("id") or Path(path).stem)
    item["project"] = Path(str(meta.get("cwd") or "Codex")).name
    info = spawn.get("thread_spawn") if isinstance(spawn, dict) else None
    if isinstance(info, dict):
        item["parent"] = f"codex:{info['parent_thread_id']}" if info.get("parent_thread_id") else ""
        item["agent"] = str(info.get("agent_nickname") or info.get("agent_role") or "")
    return item


def read_antigravity(path: str, st) -> dict:
    head, tail, whole = peek(path, st.st_size)
    first = head[0] if head else {}
    sub = first.get("type") == "SYSTEM_MESSAGE"
    item = describe("antigravity", path, st, sub, head, tail, whole)
    item["id"] = "antigravity:" + Path(path).parents[2].name
    sender = re.search(r"\bsender=([0-9a-f-]{36})", str(first.get("content"))) if sub else None
    item["parent"] = f"antigravity:{sender.group(1)}" if sender else ""
    return item


# Codex keeps friendly thread names in a separate file.
def codex_titles() -> dict:
    titles = {}
    try:
        with open(HOME / ".codex" / "session_index.jsonl", "rb") as f:
            for obj in filter(None, map(decode, f)):
                key, name = obj.get("id") or obj.get("session_id"), obj.get("thread_name") or obj.get("title")
                if key and name:
                    titles[f"codex:{key}"] = str(name).strip()
    except OSError:
        pass
    return titles


# Antigravity keeps titles, folders and "who started whom" in a small database. We open it read-only.
def antigravity_details(base: Path) -> dict:
    uri = (base / "conversation_summaries.db").as_uri() + "?mode=ro"
    sql = "SELECT conversation_id, title, agent_name, parent_conversation_id, workspace_uris FROM conversation_summaries"
    try:
        with closing(sqlite3.connect(uri, uri=True, timeout=2)) as db:
            rows = db.execute(sql).fetchall()
    except sqlite3.Error:  # older version, or the file is not there: the logs alone still work
        return {}
    out = {}
    for cid, title, agent, parent, folders in rows:
        try:
            folder = urllib.parse.unquote(json.loads(folders)[0]).rstrip("/").rsplit("/", 1)[-1]
        except (ValueError, IndexError, KeyError, TypeError, AttributeError):
            folder = ""
        found = {"title": title, "agent": agent if parent else "", "parent": f"antigravity:{parent}" if parent else "", "project": folder}
        out[f"antigravity:{cid}"] = {k: v for k, v in found.items() if v}
    return out


# Yields (log file, function that reads it) for every chat of every app.
def find_files():
    for path in glob.iglob(str(CLAUDE / "**" / "*.jsonl"), recursive=True):
        parts = Path(path).relative_to(CLAUDE).parts
        if len(parts) == 2 or ("subagents" in parts and parts[-1].startswith("agent-")):
            yield path, read_claude
    for path in glob.iglob(str(HOME / ".codex" / "sessions" / "**" / "*.jsonl"), recursive=True):
        yield path, read_codex
    for base in ("antigravity", "antigravity-cli"):
        for chat in glob.iglob(str(HOME / ".gemini" / base / "brain" / "*")):
            for name in ("transcript_full.jsonl", "transcript.jsonl"):
                path = os.path.join(chat, ".system_generated", "logs", name)
                if os.path.isfile(path):
                    yield path, read_antigravity
                    break


# ---------- The index on disk ----------
# What we learned about each chat file, so the next start only opens the files that changed.
# It never leaves this computer. Delete it whenever you like: we will read everything again, slowly and without hard feelings.
INDEX_VERSION = 2


def index_path() -> Path:
    if os.environ.get("SAUDALABS_INDEX"):
        return Path(os.environ["SAUDALABS_INDEX"])
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or str(HOME / ".cache")
    return Path(base) / "SaudaLabs" / "ai-exporter-index.json"


def load_index() -> dict:
    try:
        data = json.loads(index_path().read_text(encoding="utf-8"))
        return data["files"] if data["version"] == INDEX_VERSION else {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def save_index(files: dict) -> None:
    target = index_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_suffix(".tmp")
        draft.write_text(json.dumps({"version": INDEX_VERSION, "files": files}), encoding="utf-8")
        os.replace(draft, target)  # all or nothing: a half-written index is worse than none
    except OSError:
        pass


# Every chat, newest first. Uses the index for files that did not change.
def list_conversations() -> list:
    old, fresh, items = load_index(), {}, {}
    for path, read in find_files():
        try:
            st = os.stat(path)
            sig = [st.st_mtime_ns, st.st_size]
            hit = old.get(path)
            fresh[path] = hit if hit and hit[0] == sig else [sig, read(path, st)]
        except OSError:
            continue
        item = dict(fresh[path][1])
        if not item.pop("empty"):
            items.setdefault(item["id"], item)
    if fresh != old:
        save_index(fresh)

    extra = {cid: {"title": title} for cid, title in codex_titles().items()}
    for base in ("antigravity", "antigravity-cli"):
        extra.update(antigravity_details(HOME / ".gemini" / base))
    for cid, item in items.items():
        item.update(extra.get(cid, {}))
        item["sub"] = item["sub"] or bool(item["parent"])
        item["title"] = item["title"] or f"{item['appLabel']} {re.split('[:/]', cid)[-1][:8]}"
    return sorted(items.values(), key=lambda it: it["mtime"], reverse=True)


# ---------- Export formats ----------
# The English labels (User, Project, Updated...) are part of the file format on purpose.
def role_name(conv: dict, role: str) -> str:
    return {"user": "User", "assistant": conv["appLabel"], "main_agent": "Main agent"}.get(role, "Tool")


def render_markdown(conv: dict, frontmatter: bool = False) -> str:
    lines = []
    if frontmatter:
        fields = {
            "title": conv["title"], "app": conv["appLabel"], "project": conv["project"], "agent": conv["agent"],
            "updated": conv["updated"], "messages": len(conv["messages"]),
        }
        # A JSON string is also a valid YAML string, backslashes and quotes included.
        lines += ["---", *(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fields.items() if v != ""), "---", ""]
    lines += [
        f"# {conv['title']}", "", f"- **App:** {conv['appLabel']}", f"- **Project:** {conv['project']}",
        f"- **Updated:** {conv['updated']}", f"- **Messages:** {len(conv['messages'])}", "", "---", "",
    ]
    for m in conv["messages"]:
        when = f" ({m['timestamp']})" if m["timestamp"] else ""
        lines += [f"## {role_name(conv, m['role'])}{when}", "", m["content"], "", "---", ""]
    return "\n".join(lines)


def render_txt(conv: dict) -> str:
    lines = [f"{conv['title']} [{conv['appLabel']}]", f"Project: {conv['project']} | Updated: {conv['updated']}", "=" * 60, ""]
    for m in conv["messages"]:
        when = f" ({m['timestamp']})" if m["timestamp"] else ""
        lines += [f"[{role_name(conv, m['role']).upper()}{when}]", m["content"], "", "-" * 60, ""]
    return "\n".join(lines)


# Inline Markdown on text that is ALREADY escaped. Code goes first, so nothing inside it is touched.
def inline(text: str) -> str:
    parts = re.split(r"(`[^`\n]+`)", text)
    for i, part in enumerate(parts):
        if i % 2:
            parts[i] = f"<code>{part[1:-1]}</code>"
            continue
        part = re.sub(
            r"\[([^\]\n]+)\]\((https?://[^\s)<>\"]+)\)",
            r'<a href="\2" target="_blank" rel="noopener noreferrer">\1</a>', part,
        )
        parts[i] = re.sub(r"\*\*([^*\n]+)\*\*", r"<strong>\1</strong>", part)
    return "".join(parts)


# A small and careful Markdown to HTML: everything is escaped first, so a chat about <script> stays a chat about <script>.
def to_html(text: str) -> str:
    out, para, items, code, ticks = [], [], [], None, ""

    def flush():
        if para:
            out.append("<p>" + "<br>".join(para) + "</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{x}</li>" for x in items) + "</ul>")
            items.clear()

    for raw in text.split("\n"):
        line = html.escape(raw.rstrip("\r"))
        if code is not None:
            if re.fullmatch(r"\s*" + ticks + r"`*\s*", line):
                out.append("<pre><code>" + "\n".join(code) + "</code></pre>")
                code = None
            else:
                code.append(line)
            continue
        opened = re.match(r"\s*(`{3,})[^`]*$", line)
        heading = re.match(r"(#{1,6})\s+(.*)", line)
        bullet = re.match(r"\s*(?:[-*+]|(\d+)[.)])\s+(.*)", line)
        if opened:
            flush()
            code, ticks = [], opened.group(1)
        elif heading:
            flush()
            level = min(5, len(heading.group(1)) + 2)
            out.append(f"<h{level}>{inline(heading.group(2))}</h{level}>")
        elif bullet:
            if para:
                flush()
            items.append((bullet.group(1) + ". " if bullet.group(1) else "") + inline(bullet.group(2)))
        elif not line.strip():
            flush()
        else:
            if items:
                flush()
            para.append(inline(line))
    if code is not None:
        out.append("<pre><code>" + "\n".join(code) + "</code></pre>")
    flush()
    return "".join(out)


HTML_STYLE = """
  :root { color-scheme: light dark; --bg:#fff; --soft:#f8fafc; --line:#e5e7eb; --text:#181c24; --mute:#5b6476; --code:#f1f5f9; --user:#2563eb; }
  @media screen and (prefers-color-scheme: dark) { :root { --bg:#12151c; --soft:#1a1f2a; --line:#2b3342; --text:#e6e9f0; --mute:#9aa5b8; --code:#0c0f15; --user:#7fb0ff; } }
  @media print { :root { color-scheme: light; } body { margin:0 !important; } }
  body { font:15px/1.6 -apple-system,"Segoe UI",Roboto,sans-serif; max-width:860px; margin:32px auto; padding:0 20px; background:var(--bg); color:var(--text); }
  h1 { font-size:22px; margin:0 0 6px; }
  .meta { font-size:13px; color:var(--mute); border-bottom:1px solid var(--line); padding-bottom:14px; margin-bottom:20px; }
  .msg { border:1px solid var(--line); border-left:4px solid #6a62ee; border-radius:12px; padding:14px 16px; margin-bottom:12px; overflow-wrap:anywhere; }
  .user, .main_agent { background:var(--soft); border-left-color:var(--user); }
  .role { font-size:12px; font-weight:700; color:var(--mute); margin-bottom:6px; }
  p { margin:0 0 9px; } a { color:var(--user); }
  code { font-family:Consolas,monospace; font-size:.93em; background:var(--code); border-radius:4px; padding:1px 4px; }
  pre { background:var(--code); border:1px solid var(--line); border-radius:8px; padding:10px 12px; white-space:pre-wrap; } pre code { padding:0; background:none; }
"""


# A standalone page; open it and press Ctrl+P for a PDF.
def render_html(conv: dict) -> str:
    esc, blocks = html.escape, []
    for m in conv["messages"]:
        who = esc(role_name(conv, m["role"])) + (" · " + m["timestamp"] if m["timestamp"] else "")
        blocks.append(f'<section class="msg {m["role"]}"><div class="role">{who}</div>{to_html(m["content"])}</section>')
    meta = " · ".join(esc(x) for x in (conv["appLabel"], conv["project"], conv["updated"]) if x)
    return (
        '<!doctype html>\n<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        f'<title>{esc(conv["title"])}</title><style>{HTML_STYLE}</style></head>\n'
        f'<body><h1>{esc(conv["title"])}</h1><div class="meta">{meta}</div>\n' + "\n".join(blocks) + "\n</body></html>"
    )


def render(conv: dict, fmt: str, frontmatter: bool = False) -> bytes:
    if fmt == "txt":
        text = render_txt(conv)
    elif fmt == "json":
        text = json.dumps(conv, ensure_ascii=False, indent=2)
    elif fmt == "html":
        text = render_html(conv)
    else:
        text = render_markdown(conv, frontmatter)
    return text.encode("utf-8", "replace")


# One chat at a time, straight to `write(name, bytes)`, so a thousand chats never sit in memory together.
def export_many(items: list, fmt: str, tools: bool, frontmatter: bool, write) -> int:
    used, done = set(), 0
    for it in items:
        try:
            conv = load_conversation(it, tools)
        except OSError:
            continue
        if not conv["messages"]:
            continue
        name = f"{it['app']}/{safe_filename(it['title'])}"
        if name.lower() in used:  # Windows thinks "Chat" and "chat" are the same file
            name += " " + hashlib.sha1(it["id"].encode()).hexdigest()[:6]
        used.add(name.lower())
        write(f"{name}.{fmt}", render(conv, fmt, frontmatter))
        done += 1
    return done


# ---------- State and search ----------
class ExporterState:
    def __init__(self):
        self.items, self.by_id = [], {}
        self.scan_lock = threading.Lock()
        self.ready = False
        self.search_no = 0

    def refresh(self, force: bool = True):
        with self.scan_lock:  # whoever arrives during a scan waits for it
            if force or not self.ready:
                items = list_conversations()
                self.items, self.by_id, self.ready = items, {it["id"]: it for it in items}, True

    # Looks for `query` in what people and AIs said. Returns [[id, piece of text], ...].
    # Most lines are thrown away by a raw byte check before the slow work of decoding them.
    def search(self, query: str, subs: bool) -> list:
        self.search_no += 1
        mine, wanted, hits = self.search_no, query.lower(), []
        probe = max(re.findall(r"[ -!#-\[\]-~]+", wanted), key=len, default="").encode()
        for it in self.items:
            if mine != self.search_no:  # a newer search started; nobody is waiting for this one
                break
            if it["sub"] and not subs:
                continue
            if wanted in it["title"].lower():
                hits.append([it["id"], ""])
                continue
            try:
                with open(it["path"], "rb") as f:
                    for line in f:
                        if probe not in line.lower():
                            continue
                        obj = decode(line)
                        msg = READERS[it["app"]](obj, False, it["sub"]) if obj else None
                        at = msg["content"].lower().find(wanted) if msg else -1
                        if at >= 0:
                            piece = msg["content"][max(0, at - 60):at + len(query) + 90]
                            hits.append([it["id"], re.sub(r"\s+", " ", piece)])
                            break
            except OSError:
                continue
        return hits


# ---------- Local web page ----------
# Very long messages are cut on screen only; exported files are complete.
def for_screen(msg: dict) -> dict:
    limit = 3000 if msg["role"] == "tool" else 20000
    return {"role": msg["role"], "timestamp": msg["timestamp"], "html": to_html(msg["content"][:limit]), "cut": len(msg["content"]) > limit}


# Everything here is read-only and answers only to this computer.
class Handler(BaseHTTPRequestHandler):
    state = ExporterState()

    def log_message(self, *args):
        pass

    # File names go out in two forms: a plain ASCII one for old clients and a UTF-8 one for the rest.
    def head(self, size: int, kind: str, status: int = 200, filename: str = "", policy: str = "default-src 'none'"):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", policy)
        if filename:
            plain = re.sub(r'["\\\x00-\x1f\x7f]', "", filename.encode("ascii", "ignore").decode()).strip() or "export"
            quoted = urllib.parse.quote(filename, safe="")
            self.send_header("Content-Disposition", f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quoted}")
        self.end_headers()

    def reply(self, data, kind: str = "application/json; charset=utf-8", status: int = 200, **extra):
        body = data if isinstance(data, bytes) else json.dumps(data, ensure_ascii=False).encode("utf-8", "replace")
        self.head(len(body), kind, status, **extra)
        self.wfile.write(body)

    # Only answer to our own name and our own page, so another website cannot reach the chats.
    def allowed(self) -> bool:
        port = self.server.server_address[1]
        hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
        origin = self.headers.get("Origin")
        if (self.headers.get("Host") or "").lower() in hosts and (not origin or origin in [f"http://{h}" for h in hosts]):
            return True
        self.reply(b"Forbidden", "text/plain", 403)
        return False

    def do_GET(self):
        if not self.allowed():
            return
        url = urllib.parse.urlparse(self.path)
        try:
            self.route(url.path, {k: v[0] for k, v in urllib.parse.parse_qs(url.query).items()})
        except ConnectionError:
            pass  # the tab was closed; no hard feelings

    def route(self, path: str, q: dict):
        state = self.state
        if path == "/":
            nonce = secrets.token_urlsafe(16)
            policy = (
                f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; "
                "form-action 'self'; base-uri 'none'; frame-ancestors 'none'"
            )
            page = PAGE.read_text(encoding="utf-8").replace("__NONCE__", nonce)
            self.reply(page.encode("utf-8"), "text/html; charset=utf-8", policy=policy)
        elif path == "/api/list":
            state.refresh(force=q.get("refresh") == "1")
            self.reply([{k: v for k, v in it.items() if k != "path"} for it in state.items])
        elif path == "/api/search":
            words = q.get("q", "").strip()
            self.reply(state.search(words, q.get("sub") == "1") if words else [])
        elif path in ("/api/conversation", "/api/export"):
            item = state.by_id.get(q.get("id", ""))
            try:
                conv = load_conversation(item, q.get("tools") == "1") if item else None
            except OSError:
                conv = None
            if not conv:
                self.reply({"error": "not found"}, status=404)
            elif path == "/api/conversation":
                self.reply({**conv, "messages": [for_screen(m) for m in conv["messages"]]})
            else:
                fmt = q.get("format") if q.get("format") in FORMATS else "md"
                name = f"{item['app']}-{safe_filename(item['title'])}.{fmt}" if q.get("download") == "1" else ""
                self.reply(render(conv, fmt, q.get("fm") == "1"), FORMATS[fmt], filename=name)
        else:
            self.reply(b"Not found", "text/plain", 404)

    def do_POST(self):
        if not self.allowed():
            return
        size = int(self.headers.get("Content-Length") or 0)
        if self.path != "/api/export-zip" or size > 8 << 20:
            self.reply(b"Not found", "text/plain", 404)
            return
        form = {k: v[0] for k, v in urllib.parse.parse_qs(self.rfile.read(size).decode("utf-8", "replace")).items()}
        try:
            items = [self.state.by_id[i] for i in json.loads(form.get("ids", "[]")) if i in self.state.by_id]
        except (ValueError, TypeError):
            items = []
        fmt = form.get("format") if form.get("format") in FORMATS else "md"
        try:
            # Built on disk, not in memory: a thousand chats are heavier than they look.
            with tempfile.TemporaryFile() as buf:
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    export_many(items, fmt, form.get("tools") == "1", form.get("fm") == "1", zf.writestr)
                self.head(buf.seek(0, os.SEEK_END), "application/zip", filename=f"ai-conversations-{datetime.date.today()}.zip")
                buf.seek(0)
                shutil.copyfileobj(buf, self.wfile, 1 << 20)
        except ConnectionError:
            pass


class LocalServer(ThreadingHTTPServer):
    # On Windows, "reuse address" lets two copies answer on the same port, taking turns at random. No, thank you.
    allow_reuse_address = os.name != "nt"
    daemon_threads = True


# Is another window of this very app already answering on that port?
def is_this_app(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as page:
            return b"/api/export-zip" in page.read()
    except (OSError, ValueError):
        return False


# ---------- Command line ----------
def run_cli(args):
    items = [
        it for it in list_conversations()
        if args.app in ("all", it["app"])
        and (args.subagents if it["sub"] else args.unanswered or not it["unanswered"])
    ]
    if args.list:
        print(f"Found {len(items)} local conversations (app={args.app}):\n")
        for it in items[: args.limit]:
            print(f"[{it['appLabel']:11}] {it['updated']} | {it['sizeKb']:8.1f} KB | {it['title']}")
        return
    out = Path(args.out)

    def write(name, data):
        (out / name).parent.mkdir(parents=True, exist_ok=True)
        (out / name).write_bytes(data)

    done = export_many(items, args.format, args.include_tools, args.frontmatter, write)
    print(f"Exported {done} conversations to {out.resolve()} (.{args.format})")


def main():
    parser = argparse.ArgumentParser(description="SaudaLabs Local AI Conversation Exporter (Claude Code, Antigravity, Codex)")
    parser.add_argument("--list", action="store_true", help="List local conversations in the terminal")
    parser.add_argument("--export-all", action="store_true", help="Export local conversations to a folder")
    parser.add_argument("--app", choices=["all", *LABELS], default="all")
    parser.add_argument("--format", choices=list(FORMATS), default="md")
    parser.add_argument("--out", default="exports", help="Output folder for --export-all")
    parser.add_argument("--limit", type=int, default=40, help="Max items to print with --list")
    parser.add_argument("--subagents", action="store_true", help="Also include chats an AI started with another AI")
    parser.add_argument("--unanswered", action="store_true", help="Also include prompts that never got an answer")
    parser.add_argument("--include-tools", action="store_true", help="Include thinking and tool calls")
    parser.add_argument("--frontmatter", action="store_true", help="Include a YAML header in Markdown")
    parser.add_argument("--port", type=int, default=8765, help="Local page port (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the browser")
    args = parser.parse_args()
    if sys.stdout:
        sys.stdout.reconfigure(errors="replace")  # a title with an emoji should not crash an old console

    if args.list or args.export_all:
        run_cli(args)
        return

    server = None
    for port in range(args.port, args.port + 10):
        try:
            server = LocalServer(("127.0.0.1", port), Handler)
            break
        except OSError:  # somebody lives here already. Is it us?
            if is_this_app(port):
                print("The app is already open. Showing it again.")
                if not args.no_browser:
                    webbrowser.open(f"http://127.0.0.1:{port}/")
                return
    if server is None:
        print("Could not find a free port. Close a few programs and try again.")
        return
    url = f"http://127.0.0.1:{port}/"
    print(f"SaudaLabs Local AI Conversation Exporter: {url}")
    print("The first start reads all your chats and can take a while. Close this window to stop.")
    if not args.no_browser:
        threading.Timer(0.3, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


# If you read this far, congratulations: you have seen every line of this app, which is more than most of its users will.
if __name__ == "__main__":
    main()
