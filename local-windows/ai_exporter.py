#!/usr/bin/env python3
"""
SaudaLabs Local AI Conversation Exporter (Windows)
100% local, zero dependencies, zero data collection.
Supports: Claude Code, Antigravity, and Codex.
https://ko-fi.com/saudalabs
"""

import argparse
import datetime
import glob
import html
import json
import os
import re
import shutil
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---------------------------------------------------------------------------
# NEXT STEPS (asked by the owner after testing, not started yet)
#
# 1. Real desktop app in Rust, with no local server and no port. Suggested: `wry` + `tao`
#    with a custom protocol, reusing the HTML page below. WebView2 is already installed on
#    the test PC; there is no MSVC there, only rustup and the MinGW gcc, so use the
#    x86_64-pc-windows-gnu toolchain. Keep this file until the Rust app does all it does.
# 2. Date and order every chat by its last real message, not by the file date (`st_mtime`),
#    because the tools touch old files when they start. Use the last line written by a
#    person or by the model: `timestamp` in Claude Code and Codex, `created_at` in Antigravity.
# 3. Antigravity also stores chats between agents ("Antigravity 4d…", "Antigravity eb9…").
#    Hide them by default and add a switch to show them. Hint: those transcripts start with
#    a SYSTEM_MESSAGE (source SYSTEM) instead of a USER_INPUT with source USER_EXPLICIT.
# 4. Explain on hover: front matter (YAML), MD, TXT, JSON, HTML and how chats are grouped.
# ---------------------------------------------------------------------------

KOFI_URL = "https://ko-fi.com/saudalabs"
HOME = Path(os.path.expanduser("~"))


# Turns a title into something Windows will accept as a file name (it is picky about : and ? and friends).
def safe_filename(name: str, fallback: str = "conversation") -> str:
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', " ", str(name or "")).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)[:80].strip(" .")
    return cleaned or fallback


# Formats a file's modification time as 'YYYY-MM-DD HH:MM'.
def iso_from_stat(st) -> str:
    return datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M")


# Antigravity wraps the real request in <USER_REQUEST> tags; keep only what the human typed.
def strip_xml_wrapper(text: str) -> str:
    if not text:
        return ""
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, flags=re.S)
    if m:
        return m.group(1).strip()
    return text.strip()


# Codex stuffs setup text into the first 'user' messages. Not something you wrote, so we skip it.
def is_codex_boilerplate(text: str) -> bool:
    t = (text or "").lstrip()
    prefixes = (
        "<environment_context>",
        "<permissions instructions>",
        "<collaboration_mode>",
        "# AGENTS.md instructions",
        "<INSTRUCTIONS>",
    )
    return any(t.startswith(p) for p in prefixes)


# Makes a title out of the first message: one line, 78 characters, an ellipsis if we had to cut.
def snippet_title(text: str, fallback: str) -> str:
    clean = re.sub(r"\s+", " ", strip_xml_wrapper(text or "")).strip()
    if not clean:
        return fallback
    return clean[:78] + ("..." if len(clean) > 78 else "")


# ---------- Codex Session Index (Friendly Titles) ----------
# Codex keeps friendly thread names in a separate index file; read them so lists show names, not ids.
def load_codex_titles() -> dict:
    titles = {}
    idx_path = HOME / ".codex" / "session_index.jsonl"
    if not idx_path.is_file():
        return titles
    try:
        with idx_path.open("r", encoding="utf-8", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    obj = json.loads(line)
                except Exception:
                    continue
                sid = obj.get("id") or obj.get("session_id")
                name = obj.get("thread_name") or obj.get("title")
                if sid and name:
                    titles[str(sid)] = str(name).strip()
    except OSError:
        pass
    return titles


# The indexers only read the top of each file (title, folder, first message), which keeps a scan of hundreds of chats quick.
# Results are cached by file (mtime + size), so Refresh only re-reads what actually changed.
# ---------- Fast Metadata Indexers ----------
# Returns the item indexed last time if the file is untouched, so we skip re-reading it.
def cached_item(old: dict, fresh: dict, key: str, sig: tuple):
    """Returns the item indexed last time when the file has not changed (same mtime and size)."""
    hit = old.get(key)
    if hit and hit[0] == sig:
        fresh[key] = hit
        return hit[1]
    return None


# ---------- The index on disk ----------
# What we learned about each chat file (title, folder, date), so the next start only opens the files that changed.
# It never leaves this computer. Delete it whenever you like: we will read everything again, slowly and without hard feelings.
INDEX_VERSION = 1


def index_path() -> Path:
    custom = os.environ.get("SAUDALABS_INDEX")
    if custom:
        return Path(custom)
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CACHE_HOME") or str(HOME / ".cache")
    return Path(base) / "SaudaLabs" / "ai-exporter-index.json"


def load_index() -> dict:
    try:
        data = json.loads(index_path().read_text(encoding="utf-8"))
        if data["version"] != INDEX_VERSION:
            return {}
        return {name: (tuple(sig), item) for name, (sig, item) in data["files"].items()}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def save_index(cache: dict) -> None:
    target = index_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        draft = target.with_suffix(".tmp")
        draft.write_text(json.dumps({"version": INDEX_VERSION, "files": cache}, ensure_ascii=False), encoding="utf-8")
        os.replace(draft, target)  # all or nothing: a half-written index is worse than none
    except OSError:
        pass


# Claude Code: one .jsonl per session under ~/.claude/projects. Sub-agent logs (agent-*) are skipped.
def index_claude_conversations(old: dict = None, fresh: dict = None) -> list:
    items = []
    old = old if old is not None else {}
    fresh = fresh if fresh is not None else {}
    pattern = str(HOME / ".claude" / "projects" / "*" / "*.jsonl")
    for path_str in glob.glob(pattern):
        p = Path(path_str)
        if p.name.startswith("agent-"):
            continue
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size < 40:
            continue
        sig = (st.st_mtime_ns, st.st_size)
        hit = cached_item(old, fresh, path_str, sig)
        if hit:
            items.append(hit)
            continue
        project = p.parent.name
        title = ""
        cwd = ""
        first_user = ""
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f):
                    if i > 180 and first_user:
                        break
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    t = obj.get("type")
                    if not cwd and obj.get("cwd"):
                        cwd = str(obj.get("cwd"))
                    if t == "custom-title" and obj.get("customTitle"):
                        title = str(obj.get("customTitle")).strip()
                    elif t == "ai-title" and not title:
                        title = str(obj.get("aiTitle") or obj.get("title") or "").strip()
                    elif t == "user" and not first_user:
                        msg = obj.get("message") or {}
                        c = msg.get("content")
                        if isinstance(c, str) and c.strip():
                            first_user = c.strip()
                        elif isinstance(c, list):
                            texts = [b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text"]
                            joined = " ".join(x.strip() for x in texts if x and x.strip())
                            if joined:
                                first_user = joined
        except OSError:
            continue

        if not title and not first_user:
            continue
        final_title = title or snippet_title(first_user, f"Claude Session {p.stem[:8]}")
        item = {
            "id": f"claude:{p.parent.name}/{p.stem}",
            "app": "claude",
            "appLabel": "Claude Code",
            "title": final_title,
            "project": Path(cwd).name if cwd else project[-36:],
            "path": str(p),
            "mtime": st.st_mtime,
            "updated": iso_from_stat(st),
            "sizeKb": round(st.st_size / 1024, 1),
        }
        fresh[path_str] = (sig, item)
        items.append(item)
    return items


# Codex: sessions live in dated folders; the title comes from the index file or the first real user message.
def index_codex_conversations(old: dict = None, fresh: dict = None) -> list:
    items = []
    old = old if old is not None else {}
    fresh = fresh if fresh is not None else {}
    titles = load_codex_titles()
    try:
        titles_sig = (HOME / ".codex" / "session_index.jsonl").stat().st_mtime_ns
    except OSError:
        titles_sig = 0
    pattern = str(HOME / ".codex" / "sessions" / "**" / "*.jsonl")
    for path_str in glob.glob(pattern, recursive=True):
        p = Path(path_str)
        try:
            st = p.stat()
        except OSError:
            continue
        if st.st_size < 40:
            continue
        sig = (st.st_mtime_ns, st.st_size, titles_sig)
        hit = cached_item(old, fresh, path_str, sig)
        if hit:
            items.append(hit)
            continue
        sid = ""
        cwd = ""
        first_user = ""
        try:
            with p.open("r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f):
                    if i > 120 and first_user and sid:
                        break
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    t = obj.get("type")
                    payload = obj.get("payload") or {}
                    if t == "session_meta":
                        sid = str(payload.get("id") or payload.get("session_id") or "")
                        cwd = str(payload.get("cwd") or "")
                    elif t == "response_item" and payload.get("type") == "message" and payload.get("role") == "user" and not first_user:
                        parts = payload.get("content") or []
                        texts = [b.get("text", "") for b in parts if isinstance(b, dict) and b.get("text")]
                        joined = "\n".join(texts).strip()
                        if joined and not is_codex_boilerplate(joined):
                            first_user = joined
                    elif t == "event_msg" and payload.get("type") == "user_message" and not first_user:
                        msg = str(payload.get("message") or "").strip()
                        if msg:
                            first_user = msg
        except OSError:
            continue

        title = titles.get(sid) or snippet_title(first_user, f"Codex {p.stem[-12:]}")
        item = {
            "id": f"codex:{p.stem}",
            "app": "codex",
            "appLabel": "Codex",
            "title": title,
            "project": Path(cwd).name if cwd else "Codex",
            "path": str(p),
            "mtime": st.st_mtime,
            "updated": iso_from_stat(st),
            "sizeKb": round(st.st_size / 1024, 1),
        }
        fresh[path_str] = (sig, item)
        items.append(item)
    return items


# Antigravity: one folder per conversation, with a full transcript when available and a compact one otherwise.
def index_antigravity_conversations(old: dict = None, fresh: dict = None) -> list:
    items = []
    old = old if old is not None else {}
    fresh = fresh if fresh is not None else {}
    brain_dir = HOME / ".gemini" / "antigravity" / "brain"
    if not brain_dir.is_dir():
        return items
    for conv_dir in brain_dir.iterdir():
        if not conv_dir.is_dir():
            continue
        logs_dir = conv_dir / ".system_generated" / "logs"
        full_log = logs_dir / "transcript_full.jsonl"
        compact_log = logs_dir / "transcript.jsonl"
        target = full_log if full_log.is_file() else (compact_log if compact_log.is_file() else None)
        if not target:
            continue
        try:
            st = target.stat()
        except OSError:
            continue
        if st.st_size < 40:
            continue
        sig = (st.st_mtime_ns, st.st_size)
        hit = cached_item(old, fresh, str(target), sig)
        if hit:
            items.append(hit)
            continue

        first_user = ""
        try:
            with target.open("r", encoding="utf-8", errors="replace") as f:
                for i, line in enumerate(f):
                    if i > 120:
                        break
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if obj.get("type") == "USER_INPUT" and obj.get("content"):
                        c = obj.get("content")
                        if isinstance(c, str):
                            first_user = c
                            break
        except OSError:
            continue

        title = snippet_title(first_user, f"Antigravity {conv_dir.name[:8]}")
        item = {
            "id": f"antigravity:{conv_dir.name}",
            "app": "antigravity",
            "appLabel": "Antigravity",
            "title": title,
            "project": conv_dir.name[:8],
            "path": str(target),
            "mtime": st.st_mtime,
            "updated": iso_from_stat(st),
            "sizeKb": round(st.st_size / 1024, 1),
        }
        fresh[str(target)] = (sig, item)
        items.append(item)
    return items


# Runs the indexers, newest first. Pass a cache dict to make repeat scans cheap.
def list_all_conversations(app_filter: str = "all", cache: dict = None) -> list:
    all_items = []
    old = cache if cache is not None else {}
    fresh = {}
    if app_filter in ("all", "claude"):
        all_items.extend(index_claude_conversations(old, fresh))
    if app_filter in ("all", "codex"):
        all_items.extend(index_codex_conversations(old, fresh))
    if app_filter in ("all", "antigravity"):
        all_items.extend(index_antigravity_conversations(old, fresh))
    if cache is not None and app_filter == "all":
        cache.clear()
        cache.update(fresh)
    all_items.sort(key=lambda x: x["mtime"], reverse=True)
    return all_items


# ---------- Full Conversation Parsers ----------
# Reads a whole Claude Code log. Tool calls and thinking are only included when asked; consecutive assistant chunks are merged.
def parse_claude_file(path: Path, include_tools: bool = False) -> list:
    messages = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type")
            if t not in ("user", "assistant"):
                continue
            msg = obj.get("message") or {}
            role = msg.get("role") or t
            ts = str(obj.get("timestamp") or "")[:19].replace("T", " ")
            content = msg.get("content")
            parts = []

            if isinstance(content, str):
                if content.strip():
                    parts.append(content.strip())
            elif isinstance(content, list):
                for b in content:
                    if not isinstance(b, dict):
                        continue
                    bt = b.get("type")
                    if bt == "text" and b.get("text"):
                        parts.append(str(b["text"]).strip())
                    elif include_tools and bt == "thinking" and b.get("thinking"):
                        parts.append(f"<details><summary>Thinking</summary>\n\n{b['thinking']}\n\n</details>")
                    elif include_tools and bt == "tool_use":
                        tool_name = b.get("name", "tool")
                        tool_in = json.dumps(b.get("input", {}), ensure_ascii=False, indent=2)[:2000]
                        parts.append(f"**Tool call:** `{tool_name}`\n```json\n{tool_in}\n```")
                    elif include_tools and bt == "tool_result":
                        res_txt = b.get("content", "")
                        if not isinstance(res_txt, str):
                            res_txt = json.dumps(res_txt, ensure_ascii=False)[:1500]
                        parts.append(f"**Tool result:**\n```\n{res_txt[:1500]}\n```")

            body = "\n\n".join(p for p in parts if p).strip()
            if not body:
                continue
            # Merge consecutive assistant chunks from same streaming turn
            if messages and messages[-1]["role"] == role and role == "assistant" and not include_tools:
                messages[-1]["content"] += "\n\n" + body
            else:
                messages.append({"role": role, "timestamp": ts, "content": body})
    return messages


# Reads a whole Codex log, optionally with tool calls and their output.
def parse_codex_file(path: Path, include_tools: bool = False) -> list:
    messages = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type")
            ts = str(obj.get("timestamp") or "")[:19].replace("T", " ")
            payload = obj.get("payload") or {}

            if t == "response_item":
                ptype = payload.get("type")
                if ptype == "message":
                    role = payload.get("role")
                    if role not in ("user", "assistant"):
                        continue
                    blocks = payload.get("content") or []
                    texts = [
                        str(b.get("text") or "").strip()
                        for b in blocks
                        if isinstance(b, dict) and b.get("text")
                    ]
                    body = "\n\n".join(x for x in texts if x).strip()
                    if not body:
                        continue
                    if role == "user" and not include_tools and is_codex_boilerplate(body):
                        continue
                    messages.append({"role": role, "timestamp": ts, "content": body})
                elif include_tools and ptype == "custom_tool_call":
                    name = payload.get("name", "tool")
                    inp = str(payload.get("input") or "")[:2000]
                    messages.append({
                        "role": "assistant",
                        "timestamp": ts,
                        "content": f"**Tool call:** `{name}`\n```\n{inp}\n```",
                    })
                elif include_tools and ptype == "custom_tool_call_output":
                    out = str(payload.get("output") or "")[:1500]
                    messages.append({
                        "role": "tool",
                        "timestamp": ts,
                        "content": f"**Tool output:**\n```\n{out}\n```",
                    })
    return messages


# Reads a whole Antigravity transcript: user inputs and planner responses.
def parse_antigravity_file(path: Path, include_tools: bool = False) -> list:
    messages = []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue
            t = obj.get("type")
            ts = str(obj.get("created_at") or "")[:19].replace("T", " ")

            if t == "USER_INPUT":
                raw = obj.get("content")
                if isinstance(raw, str):
                    body = strip_xml_wrapper(raw)
                    if body:
                        messages.append({"role": "user", "timestamp": ts, "content": body})
            elif t == "PLANNER_RESPONSE":
                parts = []
                if include_tools and obj.get("thinking"):
                    parts.append(f"<details><summary>Thinking</summary>\n\n{obj['thinking']}\n\n</details>")
                if obj.get("content"):
                    parts.append(str(obj["content"]).strip())
                if include_tools and obj.get("tool_calls"):
                    tc = json.dumps(obj["tool_calls"], ensure_ascii=False, indent=2)[:2000]
                    parts.append(f"**Tool calls:**\n```json\n{tc}\n```")
                body = "\n\n".join(p for p in parts if p).strip()
                if body:
                    messages.append({"role": "assistant", "timestamp": ts, "content": body})
    return messages


# Picks the right parser for the item and returns the item plus its messages.
def load_conversation_detail(item: dict, include_tools: bool = False) -> dict:
    p = Path(item["path"])
    if item["app"] == "claude":
        msgs = parse_claude_file(p, include_tools=include_tools)
    elif item["app"] == "codex":
        msgs = parse_codex_file(p, include_tools=include_tools)
    else:
        msgs = parse_antigravity_file(p, include_tools=include_tools)
    return {**item, "messages": msgs}


# ---------- Formatters ----------
# Exporters. The English labels (User, Project, Updated...) are part of the file format on purpose.
def render_markdown(conv: dict, frontmatter: bool = False) -> str:
    lines = []
    if frontmatter:
        lines.extend([
            "---",
            f'title: "{conv["title"].replace(chr(34), "")}"',
            f'app: {conv["appLabel"]}',
            f'project: "{conv.get("project", "")}"',
            f'updated: "{conv.get("updated", "")}"',
            f'messages: {len(conv["messages"])}',
            "---",
            "",
        ])
    lines.extend([
        f'# {conv["title"]}',
        "",
        f'- **App:** {conv["appLabel"]}',
        f'- **Project:** {conv.get("project", "")}',
        f'- **Updated:** {conv.get("updated", "")}',
        f'- **Messages:** {len(conv["messages"])}',
        "",
        "---",
        "",
    ])
    for m in conv["messages"]:
        role = "User" if m["role"] == "user" else (conv["appLabel"] if m["role"] == "assistant" else "Tool")
        ts = f' ({m["timestamp"]})' if m.get("timestamp") else ""
        lines.append(f"## {role}{ts}")
        lines.append("")
        lines.append(m["content"])
        lines.append("")
        lines.append("---")
        lines.append("")
    return "\n".join(lines)


# Plain text: [ROLE (time)] headings and dashed separators.
def render_txt(conv: dict) -> str:
    lines = [
        f'{conv["title"]} [{conv["appLabel"]}]',
        f'Project: {conv.get("project", "")} | Updated: {conv.get("updated", "")}',
        "=" * 60,
        "",
    ]
    for m in conv["messages"]:
        role = m["role"].upper()
        ts = f' ({m["timestamp"]})' if m.get("timestamp") else ""
        lines.append(f"[{role}{ts}]")
        lines.append(m["content"])
        lines.append("")
        lines.append("-" * 60)
        lines.append("")
    return "\n".join(lines)


# JSON export. The local file path is left out: it is nobody's business but ours.
def render_json(conv: dict) -> str:
    out = {k: v for k, v in conv.items() if k != "path"}
    return json.dumps(out, ensure_ascii=False, indent=2)


# A standalone HTML page; open it and press Ctrl+P for a PDF.
def render_html(conv: dict) -> str:
    blocks = []
    for m in conv["messages"]:
        role = "User" if m["role"] == "user" else (conv["appLabel"] if m["role"] == "assistant" else "Tool")
        cls = "user" if m["role"] == "user" else "assistant"
        ts = f' · {html.escape(m["timestamp"])}' if m.get("timestamp") else ""
        body = html.escape(m["content"]).replace("\n", "<br>")
        blocks.append(
            f'<section class="msg {cls}"><div class="role">{html.escape(role)}{ts}</div><div class="body">{body}</div></section>'
        )
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>{html.escape(conv["title"])}</title>
<style>
  body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; max-width: 860px; margin: 32px auto; padding: 0 20px; color: #181c24; line-height: 1.58; }}
  header {{ border-bottom: 2px solid #e5e7eb; padding-bottom: 12px; margin-bottom: 22px; }}
  h1 {{ margin: 0 0 6px; font-size: 22px; }}
  .meta {{ font-size: 13px; color: #5b6476; }}
  .msg {{ border: 1px solid #e5e7eb; border-radius: 12px; padding: 14px 16px; margin-bottom: 12px; }}
  .msg.user {{ background: #f8fafc; border-left: 4px solid #2563eb; }}
  .msg.assistant {{ background: #fff; border-left: 4px solid #4f46e5; }}
  .role {{ font-size: 11.5px; font-weight: 700; text-transform: uppercase; color: #475569; margin-bottom: 6px; }}
  .body {{ font-size: 14px; word-break: break-word; }}
  @media print {{ body {{ margin: 0; }} .msg {{ break-inside: avoid; }} }}
</style>
</head>
<body>
  <header>
    <h1>{html.escape(conv["title"])}</h1>
    <div class="meta">{html.escape(conv["appLabel"])} · {html.escape(conv.get("project", ""))} · {html.escape(conv.get("updated", ""))}</div>
  </header>
  {"".join(blocks)}
</body>
</html>"""


# Maps a format name to (content, MIME type, extension). Unknown formats quietly become Markdown.
def format_export(conv: dict, fmt: str, frontmatter: bool = False):
    fmt = fmt.lower()
    if fmt == "txt":
        return render_txt(conv), "text/plain; charset=utf-8", "txt"
    if fmt == "json":
        return render_json(conv), "application/json; charset=utf-8", "json"
    if fmt == "html":
        return render_html(conv), "text/html; charset=utf-8", "html"
    return render_markdown(conv, frontmatter=frontmatter), "text/markdown; charset=utf-8", "md"


# ---------- Local Web Dashboard HTML ----------
# The whole web page, in one string, so the app stays a single file with no dependencies.
# It is plain HTML + JS, translated by the small en/pt dictionary near the top of its script.
DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>SaudaLabs · Local AI Conversation Exporter</title>
<style>
  * { box-sizing: border-box; }
  body { margin: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; background: #f4f6fa; color: #161b26; height: 100vh; display: flex; flex-direction: column; }
  header { background: #111827; color: #fff; padding: 12px 20px; display: flex; align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
  .brand { font-weight: 700; font-size: 15.5px; display: flex; align-items: center; gap: 10px; }
  .tag { font-size: 11px; background: rgba(255,255,255,0.14); padding: 3px 8px; border-radius: 999px; font-weight: 600; }
  .kofi-top { text-decoration: none; background: #29abe0; color: #fff; font-size: 12px; font-weight: 600; padding: 6px 11px; border-radius: 8px; }
  .kofi-top:hover { filter: brightness(0.95); }
  .lang-btn { border: 1px solid rgba(255,255,255,0.35); background: transparent; color: #fff; font-size: 11px; font-weight: 700; padding: 3px 9px; border-radius: 999px; cursor: pointer; }
  .lang-btn:hover { background: rgba(255,255,255,0.16); }
  .head-right { display: flex; align-items: center; gap: 10px; }

  .layout { flex: 1; display: grid; grid-template-columns: 360px 1fr; min-height: 0; }
  .sidebar { background: #fff; border-right: 1px solid #e2e8f0; display: flex; flex-direction: column; min-height: 0; }
  .side-top { padding: 12px; border-bottom: 1px solid #e2e8f0; display: flex; flex-direction: column; gap: 8px; }
  .tabs { display: flex; gap: 4px; flex-wrap: wrap; }
  .tab { border: 1px solid #d5dce6; background: #fff; color: #334155; font-size: 12px; font-weight: 600; padding: 5px 9px; border-radius: 999px; cursor: pointer; }
  .tab.active { background: #111827; border-color: #111827; color: #fff; }
  .search { width: 100%; padding: 8px 10px; border: 1px solid #cfd8e3; border-radius: 8px; font-size: 13px; }
  .side-actions { display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: #5b6577; gap: 6px; }
  .list { flex: 1; overflow-y: auto; padding: 8px; display: flex; flex-direction: column; gap: 6px; }
  /* content-visibility: rows off screen cost nothing until you scroll to them */
  .item { content-visibility: auto; contain-intrinsic-size: auto 62px; flex-shrink: 0; padding: 10px 11px; border: 1px solid #e7ecf3; border-radius: 10px; cursor: pointer; background: #fff; transition: background 0.1s; }
  .item:hover { background: #f8fafc; border-color: #cbd5e1; }
  .item.selected { background: #eef2ff; border-color: #4f46e5; }
  .item-title { font-size: 13px; font-weight: 600; color: #0f172a; margin-bottom: 4px; display: -webkit-box; -webkit-line-clamp: 2; -webkit-box-orient: vertical; overflow: hidden; }
  .item-meta { font-size: 11px; color: #64748b; display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
  .pill { font-weight: 700; font-size: 10.5px; padding: 1px 6px; border-radius: 999px; color: #fff; }
  .pill.claude { background: #c96442; }
  .pill.codex { background: #0f766e; }
  .pill.antigravity { background: #4f46e5; }

  .main { display: flex; flex-direction: column; min-height: 0; }
  .toolbar { background: #fff; border-bottom: 1px solid #e2e8f0; padding: 10px 18px; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
  .btn-group { display: flex; gap: 6px; flex-wrap: wrap; align-items: center; }
  .btn { border: 1px solid #cfd8e3; background: #fff; color: #161b26; font-size: 12px; font-weight: 600; padding: 6px 10px; border-radius: 8px; cursor: pointer; }
  .btn:hover:not(:disabled) { background: #eef2f7; }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }
  .btn-primary { background: #4f46e5; border-color: #4f46e5; color: #fff; }
  .btn-primary:hover:not(:disabled) { background: #4338ca; }
  .chk { font-size: 12px; display: inline-flex; align-items: center; gap: 5px; cursor: pointer; color: #334155; }
  .help-bar { background: #f8fafc; border-bottom: 1px solid #e2e8f0; padding: 7px 18px; font-size: 11.5px; line-height: 1.4; color: #475569; display: flex; flex-direction: column; gap: 2px; }
  .help-title { font-weight: 700; color: #1e293b; font-size: 11.5px; }

  .viewer { flex: 1; overflow-y: auto; padding: 18px 22px; }
  .empty { text-align: center; padding: 60px 20px; color: #64748b; font-size: 14px; }
  .msg { content-visibility: auto; contain-intrinsic-size: auto 150px; background: #fff; border: 1px solid #e2e8f0; border-radius: 12px; padding: 13px 16px; margin-bottom: 10px; }
  .msg.user { border-left: 4px solid #2563eb; background: #fbfdff; }
  .msg.assistant { border-left: 4px solid #4f46e5; }
  .msg-role { font-size: 11px; font-weight: 700; text-transform: uppercase; color: #475569; margin-bottom: 6px; }
  .msg-body { font-size: 13.5px; line-height: 1.55; white-space: pre-wrap; word-break: break-word; }

  footer { background: #fff; border-top: 1px solid #e2e8f0; padding: 8px 18px; display: flex; justify-content: space-between; align-items: center; font-size: 12px; color: #64748b; flex-wrap: wrap; gap: 8px; }
  footer a { color: #1d8ec2; text-decoration: none; font-weight: 600; }
  @media (max-width: 820px) { .layout { grid-template-columns: 1fr; } .sidebar { max-height: 40vh; } }
</style>
</head>
<body>
  <header>
    <div class="brand">
      Local AI Conversation Exporter
      <span class="tag">Claude Code · Antigravity · Codex</span>
      <span class="tag" data-i18n="tag_private">100% Offline &amp; Private</span>
    </div>
    <div class="head-right">
      <button class="lang-btn" id="langBtn" type="button">PT</button>
      <a class="kofi-top" href="https://ko-fi.com/saudalabs" target="_blank" rel="noopener noreferrer" data-i18n="kofi_top">☕ Support SaudaLabs on Ko-fi ↗</a>
    </div>
  </header>

  <div class="layout">
    <aside class="sidebar">
      <div class="side-top">
        <div class="tabs" id="appTabs">
          <button class="tab active" data-app="all" data-i18n="tab_all">All</button>
          <button class="tab" data-app="claude">Claude Code</button>
          <button class="tab" data-app="antigravity">Antigravity</button>
          <button class="tab" data-app="codex">Codex</button>
        </div>
        <input class="search" id="searchInput" type="search" data-i18n-ph="search_ph" placeholder="Search titles or projects...">
        <div class="side-actions">
          <span id="countLabel">Loading...</span>
          <button class="btn" id="zipBtn" data-i18n="zip_btn">Export Filtered ZIP</button>
        </div>
      </div>
      <div class="list" id="convList"></div>
    </aside>

    <main class="main">
      <div class="toolbar">
        <div class="btn-group">
          <label class="chk"><input type="checkbox" id="toolsChk"> <span data-i18n="chk_tools">Include thinking &amp; tools</span></label>
          <label class="chk"><input type="checkbox" id="fmChk"> <span data-i18n="chk_fm">YAML Frontmatter</span></label>
          <button class="btn" id="refreshBtn" data-i18n="refresh">Refresh Index</button>
        </div>
        <div class="btn-group">
          <button class="btn btn-primary" id="copyMdBtn" data-i18n="copy_md" disabled>Copy MD</button>
          <button class="btn" id="dlMdBtn" disabled>.md</button>
          <button class="btn" id="dlTxtBtn" disabled>.txt</button>
          <button class="btn" id="dlJsonBtn" disabled>.json</button>
          <button class="btn" id="dlHtmlBtn" disabled>.html</button>
        </div>
      </div>
      <div class="help-bar" id="helpBar">
        <div class="help-title" id="helpTitle"></div>
        <div id="helpBody"></div>
      </div>
      <div class="viewer" id="viewer">
        </div>
    </main>
  </div>

  <footer>
    <span data-i18n="footer_local">Runs 100% locally on 127.0.0.1 · Zero telemetry · Reads only local app folders</span>
    <a href="https://ko-fi.com/saudalabs" target="_blank" rel="noopener noreferrer" data-i18n="footer_kofi">☕ 100% free &amp; private by SaudaLabs — Support or request features on Ko-fi ↗</a>
  </footer>

<script>
// The page's state lives in a handful of globals. No framework was harmed in the making of this dashboard.
let allItems = [];
let activeApp = 'all';
let selectedId = null;
let currentDetail = null;
let selSeq = 0;

// ---------- Tiny in-page dictionary (en / pt) ----------
// The dictionary. Add a language by adding a block here; tr() falls back to English for missing keys.
const I18N = {
  en: {
    tag_private: '100% Offline & Private',
    kofi_top: '☕ Support SaudaLabs on Ko-fi ↗',
    tab_all: 'All',
    search_ph: 'Search titles or projects...',
    zip_btn: 'Export Filtered ZIP',
    zip_tip: 'Export all currently filtered conversations as a ZIP archive',
    chk_tools: 'Include thinking & tools',
    chk_fm: 'YAML Frontmatter',
    refresh: 'Refresh Index',
    copy_md: 'Copy MD',
    copied: 'Copied!',
    failed: 'Failed',
    footer_local: 'Runs 100% locally on 127.0.0.1 · Zero telemetry · Reads only local app folders',
    footer_kofi: '☕ 100% free & private by SaudaLabs — Support or request features on Ko-fi ↗',
    lang_switch: 'Mudar para português',
    viewer_initial: 'Select any local conversation on the left to preview, copy, or export.',
    viewer_loading: 'Loading conversation...',
    viewer_error: 'Could not read conversation file.',
    msg_cut: '[…] Cut on screen because it is very long. The exported file has all of it.',
    viewer_empty_log: 'No user/assistant text messages found in this log (try toggling "Include thinking & tools").',
    count_scanning: 'Scanning local folders...',
    count_error: 'Could not scan local folders.',
    count_n: '{1} conversations',
    role_user: 'User',
    role_tool: 'Tool',
    tools_on: 'including thinking & tool calls',
    tools_off: 'clean User + Assistant messages only',
    fm_copy: ', with YAML frontmatter',
    fm_md: ' + YAML frontmatter',
    help_copy_title: 'Copy Markdown ({1} messages)',
    help_copy_body: 'Copies the conversation ({1}{2}) straight to your clipboard to paste into Obsidian, Notion, or Docs.',
    help_md_title: 'Markdown file (.md) — {1} messages',
    help_md_body: 'Best for Obsidian, Notion, or knowledge bases. Includes title, app, project, date, and {1}{2}.',
    help_txt_title: 'Plain Text (.txt) — {1} messages',
    help_txt_body: 'Lightweight text file with [USER] / [ASSISTANT] labels separated by dashed lines ({1}). Opens in Notepad or Word.',
    help_json_title: 'Structured JSON (.json) — {1} messages',
    help_json_body: 'Full structured backup with metadata, timestamps, roles, and exact content ({1}). Best for scripts or archiving.',
    help_html_title: 'Standalone Printable Webpage (.html) — {1} messages',
    help_html_body: 'Self-contained offline webpage with styled User/Assistant cards ({1}). Open in any browser or press Ctrl+P to save as a neat PDF.',
    help_zip_title: 'Batch Export Filtered ZIP ({1} conversations)',
    help_zip_body: 'Exports all {1} currently filtered conversations as clean .md files organized into folders by app (claude/, antigravity/, codex/), {2}.',
    help_ready_title: 'Ready to export "{1}" ({2} messages)',
    help_select: 'Select a conversation on the left',
    help_hover: 'Hover over Copy MD, .md, .txt, .json, .html, or Export Filtered ZIP to see what format each option produces.'
  },
  pt: {
    tag_private: '100% offline e privado',
    kofi_top: '☕ Apoie a SaudaLabs no Ko-fi ↗',
    tab_all: 'Todos',
    search_ph: 'Buscar títulos ou projetos...',
    zip_btn: 'Exportar ZIP filtrado',
    zip_tip: 'Exporta todas as conversas filtradas agora em um arquivo ZIP',
    chk_tools: 'Incluir raciocínio e ferramentas',
    chk_fm: 'Frontmatter YAML',
    refresh: 'Atualizar índice',
    copy_md: 'Copiar MD',
    copied: 'Copiado!',
    failed: 'Falhou',
    footer_local: 'Roda 100% local em 127.0.0.1 · Sem telemetria · Lê só as pastas locais dos apps',
    footer_kofi: '☕ 100% grátis e privado, por SaudaLabs — Apoie ou peça recursos no Ko-fi ↗',
    lang_switch: 'Switch to English',
    viewer_initial: 'Escolha uma conversa local à esquerda para ver, copiar ou exportar.',
    viewer_loading: 'Carregando conversa...',
    viewer_error: 'Não foi possível ler o arquivo da conversa.',
    msg_cut: '[…] Cortado na tela porque é muito longo. O arquivo exportado tem tudo.',
    viewer_empty_log: 'Nenhuma mensagem de texto de usuário/assistente neste registro (tente ligar "Incluir raciocínio e ferramentas").',
    count_scanning: 'Procurando nas pastas locais...',
    count_error: 'Não foi possível varrer as pastas locais.',
    count_n: '{1} conversas',
    role_user: 'Você',
    role_tool: 'Ferramenta',
    tools_on: 'com raciocínio e chamadas de ferramentas',
    tools_off: 'só as mensagens limpas do usuário e do assistente',
    fm_copy: ', com frontmatter YAML',
    fm_md: ' + frontmatter YAML',
    help_copy_title: 'Copiar Markdown ({1} mensagens)',
    help_copy_body: 'Copia a conversa ({1}{2}) direto para a área de transferência, para colar no Obsidian, Notion ou Docs.',
    help_md_title: 'Arquivo Markdown (.md) — {1} mensagens',
    help_md_body: 'Ideal para Obsidian, Notion ou bases de conhecimento. Inclui título, app, projeto, data e {1}{2}.',
    help_txt_title: 'Texto simples (.txt) — {1} mensagens',
    help_txt_body: 'Arquivo de texto leve com marcadores [USER] / [ASSISTANT] separados por linhas tracejadas ({1}). Abre no Bloco de Notas ou no Word.',
    help_json_title: 'JSON estruturado (.json) — {1} mensagens',
    help_json_body: 'Backup estruturado completo, com metadados, horários, papéis e o conteúdo exato ({1}). Ótimo para scripts ou arquivamento.',
    help_html_title: 'Página web para impressão (.html) — {1} mensagens',
    help_html_body: 'Página offline independente, com cartões de mensagens estilizados ({1}). Abra em qualquer navegador ou aperte Ctrl+P para salvar em um PDF bonito.',
    help_zip_title: 'Exportar ZIP filtrado ({1} conversas)',
    help_zip_body: 'Exporta as {1} conversas filtradas agora como arquivos .md limpos, organizados em pastas por app (claude/, antigravity/, codex/), {2}.',
    help_ready_title: 'Pronto para exportar "{1}" ({2} mensagens)',
    help_select: 'Escolha uma conversa à esquerda',
    help_hover: 'Passe o mouse sobre Copiar MD, .md, .txt, .json, .html ou Exportar ZIP filtrado para ver o formato de cada opção.'
  }
};
let lang = localStorage.getItem('ai_exporter_lang') || ((navigator.language || 'en').toLowerCase().startsWith('pt') ? 'pt' : 'en');
let indexState = 'scanning';
let viewerKey = 'viewer_initial';

// Looks up a text and fills {1}, {2}... with the extra arguments.
function tr(key, ...args) {
  const text = (I18N[lang] && I18N[lang][key]) || I18N.en[key] || key;
  return text.replace(/\{(\d+)\}/g, (_, i) => (args[i - 1] === undefined ? '' : args[i - 1]));
}

const convList = document.getElementById('convList');
const countLabel = document.getElementById('countLabel');
const searchInput = document.getElementById('searchInput');
const viewer = document.getElementById('viewer');
const toolsChk = document.getElementById('toolsChk');
const fmChk = document.getElementById('fmChk');
const copyMdBtn = document.getElementById('copyMdBtn');
const dlMdBtn = document.getElementById('dlMdBtn');
const dlTxtBtn = document.getElementById('dlTxtBtn');
const dlJsonBtn = document.getElementById('dlJsonBtn');
const dlHtmlBtn = document.getElementById('dlHtmlBtn');
const zipBtn = document.getElementById('zipBtn');
const helpTitle = document.getElementById('helpTitle');
const helpBody = document.getElementById('helpBody');

// Text for the help bar: what each export button would produce right now.
function getFormatHelp(kind) {
  const msgCount = currentDetail && currentDetail.messages ? currentDetail.messages.length : 0;
  const toolsNote = toolsChk.checked ? tr('tools_on') : tr('tools_off');
  if (kind === 'copy_md') return {
    title: tr('help_copy_title', msgCount),
    body: tr('help_copy_body', toolsNote, fmChk.checked ? tr('fm_copy') : '')
  };
  if (kind === 'md') return {
    title: tr('help_md_title', msgCount),
    body: tr('help_md_body', toolsNote, fmChk.checked ? tr('fm_md') : '')
  };
  if (kind === 'txt') return { title: tr('help_txt_title', msgCount), body: tr('help_txt_body', toolsNote) };
  if (kind === 'json') return { title: tr('help_json_title', msgCount), body: tr('help_json_body', toolsNote) };
  if (kind === 'html') return { title: tr('help_html_title', msgCount), body: tr('help_html_body', toolsNote) };
  if (kind === 'zip') {
    const n = filteredItems().length;
    return { title: tr('help_zip_title', n), body: tr('help_zip_body', n, toolsNote) };
  }
  return {
    title: currentDetail ? tr('help_ready_title', currentDetail.title, msgCount) : tr('help_select'),
    body: tr('help_hover')
  };
}

// Shows a one-line message in the viewer, remembering which one so a language switch can redraw it.
function setViewerMessage(key) {
  viewerKey = key;
  viewer.replaceChildren();
  const box = document.createElement('div');
  box.className = 'empty';
  box.textContent = tr(key);
  viewer.appendChild(box);
}

// The little 'N conversations' label, or the scanning / error state.
function renderCount() {
  if (indexState === 'scanning') countLabel.textContent = tr('count_scanning');
  else if (indexState === 'error') countLabel.textContent = tr('count_error');
  else countLabel.textContent = tr('count_n', filteredItems().length);
}

function showHelp(kind) {
  const info = getFormatHelp(kind);
  helpTitle.textContent = info.title;
  helpBody.textContent = info.body;
}

[['copy_md', copyMdBtn], ['md', dlMdBtn], ['txt', dlTxtBtn], ['json', dlJsonBtn], ['html', dlHtmlBtn], ['zip', zipBtn]].forEach(([k, btn]) => {
  btn.addEventListener('mouseenter', () => { btn.title = getFormatHelp(k).body; showHelp(k); });
  btn.addEventListener('focus', () => showHelp(k));
  btn.addEventListener('mouseleave', () => showHelp(null));
});

// Applies the app tab and the search box to the list.
function filteredItems() {
  const q = searchInput.value.trim().toLowerCase();
  return allItems.filter(it => {
    if (activeApp !== 'all' && it.app !== activeApp) return false;
    if (q && !(it.title.toLowerCase().includes(q) || (it.project || '').toLowerCase().includes(q))) return false;
    return true;
  });
}

// Draws the sidebar list (the first 300 matches; your browser will thank us).
function renderList() {
  const items = filteredItems();
  indexState = 'done';
  renderCount();
  convList.replaceChildren();
  const frag = document.createDocumentFragment();
  for (const it of items.slice(0, 300)) {
    const div = document.createElement('div');
    div.className = 'item' + (it.id === selectedId ? ' selected' : '');
    div.onclick = () => selectConversation(it.id);

    const t = document.createElement('div');
    t.className = 'item-title';
    t.textContent = it.title;

    const meta = document.createElement('div');
    meta.className = 'item-meta';
    const pill = document.createElement('span');
    pill.className = `pill ${it.app}`;
    pill.textContent = it.appLabel;
    const info = document.createElement('span');
    info.textContent = `${it.updated} · ${it.sizeKb} KB`;
    meta.append(pill, info);

    div.append(t, meta);
    frag.appendChild(div);
  }
  convList.appendChild(frag);
}

function setExportEnabled(enabled) {
  [copyMdBtn, dlMdBtn, dlTxtBtn, dlJsonBtn, dlHtmlBtn].forEach(b => b.disabled = !enabled);
}

// Loads one conversation. The sequence number drops answers from older clicks that arrive late.
async function selectConversation(id) {
  selectedId = id;
  const my = ++selSeq;
  renderList();
  setExportEnabled(false);
  setViewerMessage('viewer_loading');
  const params = new URLSearchParams({ id, tools: toolsChk.checked ? '1' : '0' });
  try {
    const res = await fetch('/api/conversation?' + params.toString());
    if (my !== selSeq) return;
    if (!res.ok) {
      setViewerMessage('viewer_error');
      return;
    }
    const detail = await res.json();
    if (my !== selSeq) return;
    currentDetail = detail;
    renderViewer();
  } catch (_) {
    if (my !== selSeq) return;
    setViewerMessage('viewer_error');
  }
}

const SCREEN_LIMIT = 30000; // characters per message

// Draws the messages of the selected conversation.
function renderViewer() {
  if (!currentDetail) return;
  viewer.replaceChildren();
  const msgs = currentDetail.messages || [];
  setExportEnabled(msgs.length > 0);
  if (!msgs.length) {
    setViewerMessage('viewer_empty_log');
    return;
  }
  viewerKey = null;
  const frag = document.createDocumentFragment();
  for (const m of msgs) {
    const box = document.createElement('div');
    box.className = 'msg ' + (m.role === 'user' ? 'user' : 'assistant');
    const role = document.createElement('div');
    role.className = 'msg-role';
    role.textContent = (m.role === 'user' ? tr('role_user') : (m.role === 'assistant' ? currentDetail.appLabel : tr('role_tool'))) + (m.timestamp ? ' · ' + m.timestamp : '');
    const body = document.createElement('div');
    body.className = 'msg-body';
    // A single tool answer can be several megabytes long. The screen gets the start, the export gets everything.
    body.textContent = m.content.length > SCREEN_LIMIT ? m.content.slice(0, SCREEN_LIMIT) + '\n\n' + tr('msg_cut') : m.content;
    box.append(role, body);
    frag.appendChild(box);
  }
  viewer.appendChild(frag);
  showHelp(null);
}

// Builds the /api/export URL for a format with the current options.
function exportUrl(fmt) {
  const params = new URLSearchParams({
    id: selectedId,
    format: fmt,
    tools: toolsChk.checked ? '1' : '0',
    fm: fmChk.checked ? '1' : '0',
  });
  return '/api/export?' + params.toString();
}

copyMdBtn.onclick = async () => {
  if (!selectedId) return;
  try {
    const res = await fetch(exportUrl('md'));
    if (!res.ok) throw new Error('bad response');
    await navigator.clipboard.writeText(await res.text());
    copyMdBtn.textContent = tr('copied');
  } catch (_) {
    copyMdBtn.textContent = tr('failed');
  }
  setTimeout(() => copyMdBtn.textContent = tr('copy_md'), 1400);
};
dlMdBtn.onclick = () => { if (selectedId) location.href = exportUrl('md') + '&download=1'; };
dlTxtBtn.onclick = () => { if (selectedId) location.href = exportUrl('txt') + '&download=1'; };
dlJsonBtn.onclick = () => { if (selectedId) location.href = exportUrl('json') + '&download=1'; };
dlHtmlBtn.onclick = () => { if (selectedId) location.href = exportUrl('html') + '&download=1'; };

zipBtn.onclick = () => {
  const params = new URLSearchParams({
    app: activeApp,
    q: searchInput.value.trim(),
    tools: toolsChk.checked ? '1' : '0',
    fm: fmChk.checked ? '1' : '0',
  });
  location.href = '/api/export-zip?' + params.toString();
};

document.querySelectorAll('#appTabs .tab').forEach(btn => {
  btn.onclick = () => {
    activeApp = btn.dataset.app;
    document.querySelectorAll('#appTabs .tab').forEach(b => b.classList.toggle('active', b === btn));
    renderList();
  };
});

let typing = 0;
searchInput.oninput = () => {
  clearTimeout(typing);
  typing = setTimeout(renderList, 120); // once you pause, not once per letter
};
toolsChk.onchange = () => { if (selectedId) selectConversation(selectedId); };
document.getElementById('refreshBtn').onclick = () => loadIndex(true);

// Asks the server for the conversation list (refresh=1 forces a re-scan).
async function loadIndex(refresh = false) {
  indexState = 'scanning';
  renderCount();
  try {
    const res = await fetch('/api/list' + (refresh ? '?refresh=1' : ''));
    if (!res.ok) throw new Error('bad response');
    allItems = await res.json();
    renderList();
  } catch (_) {
    indexState = 'error';
    renderCount();
  }
}

// Paints every translatable bit of the page in the current language.
function applyLang() {
  document.documentElement.lang = lang === 'pt' ? 'pt-BR' : 'en';
  document.querySelectorAll('[data-i18n]').forEach(n => { n.textContent = tr(n.dataset.i18n); });
  document.querySelectorAll('[data-i18n-ph]').forEach(n => { n.placeholder = tr(n.dataset.i18nPh); });
  zipBtn.title = tr('zip_tip');
  const langBtn = document.getElementById('langBtn');
  langBtn.textContent = lang === 'pt' ? 'EN' : 'PT';
  langBtn.title = tr('lang_switch');
  renderCount();
  if (viewerKey) setViewerMessage(viewerKey); else renderViewer();
  showHelp(null);
  if (allItems.length) renderList();
}

document.getElementById('langBtn').onclick = () => {
  lang = lang === 'pt' ? 'en' : 'pt';
  try { localStorage.setItem('ai_exporter_lang', lang); } catch (_) {}
  applyLang();
};

applyLang();
loadIndex();
</script>
</body>
</html>
"""


# Holds the conversation index in memory. Refreshing is guarded: a second request during a scan gets the current list instead of starting another scan.
class ExporterState:
    def __init__(self):
        self.items = []
        self.by_id = {}
        self.lock = threading.Lock()
        self.scan_lock = threading.Lock()
        self.cache = load_index()
        self.refresh()

    def refresh(self):
        # A scan already running? Hand back what we have instead of piling up a second one.
        if not self.scan_lock.acquire(blocking=False):
            return self.items
        try:
            before = dict(self.cache)
            items = list_all_conversations("all", self.cache)
            if self.cache != before:
                save_index(self.cache)
            with self.lock:
                self.items = items
                self.by_id = {it["id"]: it for it in items}
            return items
        finally:
            self.scan_lock.release()


# Builds the HTTP handler. Everything here is read-only and answers only to 127.0.0.1 / localhost.
def make_handler(state: ExporterState):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        # Sends a response. File names go out in two forms: a plain ASCII one for old clients and a UTF-8 one for the rest.
        def send_head(self, size: int, content_type: str, status: int = 200, filename: str = ""):
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            if filename:
                ascii_name = re.sub(r'["\\\x00-\x1f\x7f]', "", filename.encode("ascii", "ignore").decode()).strip() or "export"
                self.send_header(
                    "Content-Disposition",
                    f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{urllib.parse.quote(filename, safe='')}",
                )
            self.end_headers()

        def send_bytes(self, data: bytes, content_type: str, status: int = 200, filename: str = ""):
            self.send_head(len(data), content_type, status, filename)
            self.wfile.write(data)

        def do_GET(self):
            # Only answer to our own loopback name, so a rebound hostname cannot read the chats
            port = self.server.server_address[1]
            host = (self.headers.get("Host") or "").lower()
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                self.send_bytes(b"Forbidden", "text/plain", 403)
                return
            parsed = urllib.parse.urlparse(self.path)
            qs = urllib.parse.parse_qs(parsed.query)

            if parsed.path == "/":
                self.send_bytes(DASHBOARD_HTML.encode("utf-8"), "text/html; charset=utf-8")
                return

            if parsed.path == "/api/list":
                if qs.get("refresh") == ["1"]:
                    state.refresh()
                pub = [{k: v for k, v in it.items() if k != "path"} for it in state.items]
                self.send_bytes(json.dumps(pub, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
                return

            if parsed.path == "/api/conversation":
                cid = (qs.get("id") or [""])[0]
                include_tools = (qs.get("tools") or ["0"])[0] == "1"
                item = state.by_id.get(cid)
                if not item:
                    self.send_bytes(b'{"error":"not found"}', "application/json", 404)
                    return
                detail = load_conversation_detail(item, include_tools=include_tools)
                pub = {k: v for k, v in detail.items() if k != "path"}
                self.send_bytes(json.dumps(pub, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")
                return

            if parsed.path == "/api/export":
                cid = (qs.get("id") or [""])[0]
                fmt = (qs.get("format") or ["md"])[0]
                include_tools = (qs.get("tools") or ["0"])[0] == "1"
                fm = (qs.get("fm") or ["0"])[0] == "1"
                download = (qs.get("download") or ["0"])[0] == "1"
                item = state.by_id.get(cid)
                if not item:
                    self.send_bytes(b"Not found", "text/plain", 404)
                    return
                detail = load_conversation_detail(item, include_tools=include_tools)
                content, mime, ext = format_export(detail, fmt, frontmatter=fm)
                fname = f'{item["app"]}-{safe_filename(item["title"])}.{ext}' if download else ""
                self.send_bytes(content.encode("utf-8"), mime, 200, filename=fname)
                return

            if parsed.path == "/api/export-zip":
                app_f = (qs.get("app") or ["all"])[0]
                if app_f not in ("all", "claude", "codex", "antigravity"):
                    app_f = "all"
                q = (qs.get("q") or [""])[0].strip().lower()
                include_tools = (qs.get("tools") or ["0"])[0] == "1"
                fm = (qs.get("fm") or ["0"])[0] == "1"

                # Built on disk, not in memory: a thousand chats are heavier than they look.
                with tempfile.TemporaryFile() as buf:
                    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                        used_names = set()
                        for it in state.items:
                            if app_f != "all" and it["app"] != app_f:
                                continue
                            if q and not (q in it["title"].lower() or q in (it.get("project") or "").lower()):
                                continue
                            detail = load_conversation_detail(it, include_tools=include_tools)
                            if not detail["messages"]:
                                continue
                            md = render_markdown(detail, frontmatter=fm)
                            base = f'{it["app"]}/{safe_filename(it["title"])}'
                            name = f"{base}.md"
                            n = 2
                            while name in used_names:
                                name = f"{base}-{n}.md"
                                n += 1
                            used_names.add(name)
                            zf.writestr(name, md.encode("utf-8"))

                    stamp = datetime.datetime.now().strftime("%Y-%m-%d")
                    self.send_head(buf.seek(0, os.SEEK_END), "application/zip", 200, filename=f"ai-conversations-{app_f}-{stamp}.zip")
                    buf.seek(0)
                    shutil.copyfileobj(buf, self.wfile, 1 << 20)
                return

            self.send_bytes(b"Not found", "text/plain", 404)

    return Handler


# Command-line mode: list conversations or export them all to a folder, no browser involved.
def run_cli(args):
    items = list_all_conversations(args.app)
    if args.list:
        print(f"Found {len(items)} local conversations (app={args.app}):\n")
        for it in items[: args.limit]:
            print(f'[{it["appLabel"]:11}] {it["updated"]} | {it["sizeKb"]:6.1f} KB | {it["title"]}')
        return

    if args.export_all:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        exported = 0
        for it in items:
            detail = load_conversation_detail(it, include_tools=args.include_tools)
            if not detail["messages"]:
                continue
            content, _, ext = format_export(detail, args.format, frontmatter=args.frontmatter)
            sub = out_dir / it["app"]
            sub.mkdir(parents=True, exist_ok=True)
            fname = f'{safe_filename(it["title"])}_{abs(hash(it["id"])) % 10000}.{ext}'
            (sub / fname).write_text(content, encoding="utf-8")
            exported += 1
        print(f"Exported {exported} conversations to {out_dir.resolve()} (.{args.format})")
        return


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


# Entry point: CLI options, or the local dashboard on 127.0.0.1 (opened in your browser unless told otherwise).
def main():
    parser = argparse.ArgumentParser(
        description="SaudaLabs Local AI Conversation Exporter (Claude Code, Antigravity, Codex)"
    )
    parser.add_argument("--list", action="store_true", help="List discovered local conversations in terminal")
    parser.add_argument("--export-all", action="store_true", help="Batch export local conversations to disk")
    parser.add_argument("--app", choices=["all", "claude", "codex", "antigravity"], default="all")
    parser.add_argument("--format", choices=["md", "txt", "json", "html"], default="md")
    parser.add_argument("--out", default="exports", help="Output folder for --export-all")
    parser.add_argument("--limit", type=int, default=40, help="Max items to print with --list")
    parser.add_argument("--include-tools", action="store_true", help="Include thinking and tool calls")
    parser.add_argument("--frontmatter", action="store_true", help="Include YAML frontmatter in Markdown")
    parser.add_argument("--port", type=int, default=8765, help="Local web UI port (default 8765)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser")
    args = parser.parse_args()

    if args.list or args.export_all:
        run_cli(args)
        return

    server = None
    for port in range(args.port, args.port + 10):
        try:
            server = LocalServer(("127.0.0.1", port), BaseHTTPRequestHandler)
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
    print("Reading the list of your conversations (the first time can take a few seconds)...")
    state = ExporterState()
    server.RequestHandlerClass = make_handler(state)
    url = f"http://127.0.0.1:{port}/"
    print(f"SaudaLabs Local AI Conversation Exporter running at {url}")
    print(f"Indexed {len(state.items)} local conversations (Claude Code, Antigravity, Codex).")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
        server.server_close()


# If you read this far, congratulations: you have seen every line of this app, which is more than most of its users will.
if __name__ == "__main__":
    main()
