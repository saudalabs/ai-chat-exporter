# AI Conversation Exporter (Firefox Extension + Local Windows App)

![Privacy: 100% Local](https://img.shields.io/badge/privacy-100%25%20local-2ea44f)
![Data Collection: None](https://img.shields.io/badge/data%20collection-none-blue)
![Firefox 140+](https://img.shields.io/badge/firefox-140%2B-FF7139)
![Native Windows .exe](https://img.shields.io/badge/windows%20app-native%20rust%20.exe-E06C3E)
![Python Stdlib](https://img.shields.io/badge/legacy%20app-python%20stdlib-3776AB)
![License: MIT](https://img.shields.io/badge/license-MIT-lightgrey)

Export and back up your AI conversations — **both from the browser** (ChatGPT, Claude, Gemini, Grok & Perplexity) **and from local Windows coding agents** (Claude Code, Antigravity & Codex) — 100% locally with zero tracking and zero dependencies.

![AI Chat Exporter Preview](docs/screenshot-1-main.png)

## 1. Firefox Extension (`firefox-extension/`)

Supports **ChatGPT**, **Claude**, **Gemini**, **Grok** (`grok.com` & `x.com/i/grok`), and **Perplexity**.

- **Compact 2-tab interface**:
  - **Current Chat**: preview, search, filter User/AI roles, toggle YAML frontmatter, copy or download clean `.md`, `.txt`, `.json`, or standalone printable `.html` (`Ctrl+P` to PDF).
  - **All Chats (Batch)**: list and search all your **ChatGPT** and **Claude** conversations in one tab, select multiple (or all), and batch-export them in one shot — no opening chats one by one!
- **Natural placement**: high-contrast **Export Chat** button next to Share in the top-right header, automatic **Export Chat** entry inside `...` menus, **Export All Chats** in Claude's left sidebar, and 1-click access from the Firefox toolbar icon.
- **Clean Markdown conversion**: preserves fenced code blocks with language tags, headings, lists, blockquotes, links, and tables.

### Load Locally in Firefox

1. Open `about:debugging#/runtime/this-firefox`.
2. Click **Load Temporary Add-on…** and select `firefox-extension/manifest.json`.

## 2. Native Windows App (`local-windows-rust/`) — Recommended

Standalone single-file **Rust + WebView2** Windows desktop app (**zero Python, zero local HTTP server, zero open TCP ports, zero telemetry**). Strictly read-only access to:

![SaudaLabs AI Conversation Exporter — Native Rust Windows App (Dark Mode)](docs/screenshot-rust-dark.png)

<details>
<summary>View Light Mode screenshot</summary>

![SaudaLabs AI Conversation Exporter — Native Rust Windows App (Light Mode)](docs/screenshot-rust-light.png)

</details>

- **Claude Code** (`%USERPROFILE%\.claude\projects`)
- **Antigravity**, app and CLI (`%USERPROFILE%\.gemini\antigravity` and `antigravity-cli`)
- **Codex** (`%USERPROFILE%\.codex\sessions`)

### Highlights (v1.2)
- **Direct download:** [Download `SaudaLabs-AI-Exporter.exe`](https://github.com/saudalabs/ai-chat-exporter/raw/master/local-windows-rust/ENTREGAS/SaudaLabs-AI-Exporter.exe) (uses built-in Windows WebView2) · [Step-by-step Obsidian Export Guide](https://saudalabs.github.io/guides/export-claude-code-codex-chats-obsidian.html).
- **Live in-chat search highlights & `↑ / ↓` jumper (v1.2):** typing a search term live-highlights every occurrence inside the opened conversation (`1 / N matches`) with smooth auto-scroll jumping between hits.
- **One-click `📂 Open folder` (v1.2):** reveals and selects the original `.jsonl` / session file directly in Windows Explorer (strictly read-only).
- **Modern UI + Brand Colors:** custom embedded app icon, light & dark modes, color-coded badges (**Claude** orange, **Antigravity** blue, **Codex** deep charcoal), and a **draggable sidebar splitter** saved across sessions.
- **Full readable titles:** hover any conversation in the sidebar for the complete title, and read the untruncated title in the conversation header. Cleanly parses Codex image attachments as clickable-path chips instead of raw `<image>` tags.
- **Separated search & 3-state filters:** *"Search inside messages"* sits inside the search bar, while **Subagents** and **No AI reply** each support **Hide / Include / Only** filters with tooltips explaining what they show.
- **Exports & CLI:** Markdown (`.md`, optional Obsidian YAML frontmatter), standalone printable `.html` (`Ctrl+P` to PDF), `.json`, `.txt`, bulk `.zip`, and headless CLI:
  ```powershell
  .\SaudaLabs-AI-Exporter.exe --list
  .\SaudaLabs-AI-Exporter.exe --export-all --app all --format md --frontmatter --out exports
  .\SaudaLabs-AI-Exporter.exe --export-all --subagents --include-tools
  ```
- **Build from source:** `cd local-windows-rust && cargo build --release`

## 3. Legacy Python Windows Exporter (`local-windows/`)

Zero-dependency Python 3 app (standard library only) that indexes and exports local transcripts from:

- **Claude Code** (`%USERPROFILE%\.claude\projects`)
- **Antigravity**, app and CLI (`%USERPROFILE%\.gemini\antigravity` and `antigravity-cli`)
- **Codex** (`%USERPROFILE%\.codex\sessions`)

### Usage

- **Local Web Dashboard** (`127.0.0.1:8765`): double-click `local-windows/run.bat`. Filter by app and date, search titles or inside the messages, preview, and export one chat (`.md`, `.txt`, `.json`, `.html`) or many as a **ZIP**. Keep `ai_exporter.py` and `dashboard.html` in the same folder.
- **Subagents hidden by default**: chats that one AI opened with another stay out of the list until you tick *Show subagents*; each main chat links to the ones it opened. Prompts that never got an answer are hidden the same way.
- **Fast restarts**: titles and dates of the chats already read are kept in `%LOCALAPPDATA%\SaudaLabs\ai-exporter-index.json` (only on your computer), so the next start opens just the files that changed. Safe to delete.
- **CLI Mode**:
  ```powershell
  py local-windows/ai_exporter.py --list
  py local-windows/ai_exporter.py --export-all --app all --format md --out exports
  py local-windows/ai_exporter.py --export-all --subagents --include-tools
  ```

## Privacy & Security

- 100% local execution — nothing is sent to external servers (`data_collection_permissions: { required: ["none"] }`).
- Zero `innerHTML` in the extension; zero third-party packages in the Windows app.

## Support

Built by **SaudaLabs** — 100% free & open source.
If it saved you time or you'd like to request a new feature, tweak, or new app: [☕ Support on Ko-fi](https://ko-fi.com/saudalabs)

**Install on Firefox Add-ons (AMO):** https://addons.mozilla.org/en-US/firefox/addon/ai-chat-exporter-saudalabs/

## More Free Open-Source Tools by SaudaLabs

- [Top Posts for Instagram – Sort & Search](https://addons.mozilla.org/en-US/firefox/addon/top-posts-for-instagram/)
- [YouTube Transcript Exporter – Copy & SRT](https://addons.mozilla.org/en-US/firefox/addon/youtube-transcript-exporter/)
- [Bookmarks Search & Export for X (Twitter)](https://addons.mozilla.org/en-US/firefox/addon/x-bookmarks-search-export/)
- [AI Chat Exporter – ChatGPT, Claude & Gemini](https://addons.mozilla.org/en-US/firefox/addon/ai-chat-exporter-saudalabs/)
- [Full Page Capture – PNG, JPG & PDF](https://addons.mozilla.org/en-US/firefox/addon/full-page-capture-png-jpg-pdf/)

Built by **SaudaLabs** — 100% free, local, zero-tracking tools that let you own your data.
Want a new feature, tweak, or new app? [Support or request on Ko-fi](https://ko-fi.com/saudalabs) · [Free DMCA-safe music (WAV + MIDI) on Gumroad](https://saudalabs.gumroad.com)
