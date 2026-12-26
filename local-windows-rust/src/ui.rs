use crate::{
    export::{self, Options},
    model::{ConversationDetail, Entry, safe_filename},
    parsers::visit, scanner,
};
use http::{Method, Request, Response};
use serde::{Deserialize, Serialize};
use serde_json::json;
use std::{
    collections::HashMap, error::Error, hash::{BuildHasher, RandomState},
    io, sync::{Arc, RwLock, atomic::{AtomicU64, Ordering}},
    thread,
};
use tao::{
    dpi::{LogicalSize, PhysicalPosition},
    event::{Event, WindowEvent},
    event_loop::{ControlFlow, EventLoop},
    window::{Icon, WindowBuilder},
};
use wry::{NewWindowResponse, WebContext, WebViewBuilder};

const PAGE: &str = include_str!("../ui/dashboard.html");
const ICON_RGBA: &[u8] = include_bytes!("../assets/icon_64.rgba");
const HOME: &str = "saudalabs://localhost/";
const WIN_HOME: &str = "http://saudalabs.localhost/";

#[derive(Default)]
struct State {
    entries: RwLock<Arc<Vec<Entry>>>,
    generation: AtomicU64,
}

#[derive(Default, Deserialize)]
#[serde(default)]
struct Command {
    id: String,
    ids: Vec<String>,
    q: String,
    sub: bool,
    #[serde(flatten)]
    opts: Options,
}

#[derive(Serialize)]
struct Preview {
    role: &'static str,
    timestamp: String,
    html: String,
    cut: bool,
}

fn preview(entry: &Entry, tools: bool) -> io::Result<Vec<u8>> {
    let mut detail =
        ConversationDetail { meta: &entry.meta, messages: Vec::new() };
    visit(entry, tools, |m| {
let limit = if m.role == "tool" { 3000 } else { 20000 };
let end =
    m.content.char_indices().nth(limit).map_or(m.content.len(),
        |(i, _)| i);
detail.messages.push(Preview {
        role: m.role,
        timestamp: m.timestamp,
        html: export::to_html(&m.content[..end]),
        cut: end != m.content.len(),
    });
                    Ok(())
                })?;
    Ok(serde_json::to_vec(&detail)?)
}

fn save_dialog(items: &[&Entry], opts: Options, batch: bool)
    -> io::Result<Vec<u8>> {
    let (name, ext) =
        if batch {
            (format!("ai-conversations-{}.zip",chrono::Local::now().format("%Y-%m-%d")),
                "zip")
        } else {
            let m = &items[0].meta;
            let ext = opts.format.ext();
            (format!("{}-{}.{ext}",m.app.key(),safe_filename(&m.title)), ext)
        };
    let Some(path) =
        rfd::FileDialog::new().set_file_name(name).add_filter(ext.to_uppercase(),
                &[ext]).save_file() else {
            return Ok(serde_json::to_vec(&json!({"cancelled":true}))?)
        };
    // Never silently replace a different file than the one confirmed in the dialog.
    if !path.extension().is_some_and(|s| s.eq_ignore_ascii_case(ext)) {
        return Err(io::Error::other(format!("Expected .{ext}")))
    }
    if batch {
        export::zip(&path, items, opts)?;
    } else { export::save(&path, items[0], opts)?; }
    Ok(serde_json::to_vec(&json!({"path":path}))?)
}

impl State {
    fn cancel(&self) -> u64 {
        self.generation.fetch_add(1, Ordering::Relaxed) + 1
    }
    fn api(&self, path: &str, body: &[u8], generation: u64)
        -> io::Result<Vec<u8>> {
        let cmd: Command = serde_json::from_slice(body)?;
        if path == "/api/list" {
            let entries = Arc::new(scanner::list());
            *self.entries.write().unwrap() = entries.clone();
            return Ok(serde_json::to_vec(&entries.iter().map(|e| &e.meta).collect::<Vec<_>>())?)
        }
        let entries = self.entries.read().unwrap().clone();
        let missing =
            ||
                io::Error::new(io::ErrorKind::NotFound,
                    "Conversation unavailable");
        match path {
            "/api/search" => {
                let hits =
                    scanner::search(&entries, cmd.q.trim(), cmd.sub,
                        &self.generation, generation);
                Ok(serde_json::to_vec(&hits)?)
            }
            "/api/export-zip" => {
                let by_id: HashMap<_, _> = entries.iter().map(|e| (&e.meta.id, e)).collect();
                let items =
                    cmd.ids.iter().map(|id|
                                    by_id.get(id).copied().ok_or_else(missing)).collect::<io::Result<Vec<_>>>()?;
                if items.is_empty() { return Err(missing()) }
                save_dialog(&items, cmd.opts, true)
            }
            _ => {
                let entry =
                    entries.iter().find(|e| e.meta.id == cmd.id).ok_or_else(missing)?;
                match path {
                    "/api/conversation" => preview(entry, cmd.opts.tools),
                    "/api/export" => save_dialog(&[entry], cmd.opts, false),
                    "/api/copy" => {
                        let text = export::markdown(entry, cmd.opts)?;
                        arboard::Clipboard::new().and_then(|mut clip|
                                        clip.set_text(text)).map_err(io::Error::other)?;
                        Ok(b"{}".to_vec())
                    }
                    "/api/reveal" => {
                        #[cfg(windows)]
                        {
                            let arg = format!("/select,{}", entry.path.display());
                            let _ = std::process::Command::new("explorer.exe").arg(arg).spawn();
                        }
                        #[cfg(not(windows))]
                        {
                            if let Some(dir) = entry.path.parent() {
                                let _ = open::that_detached(dir);
                            }
                        }
                        Ok(b"{}".to_vec())
                    }
                    _ => Err(missing()),
                }
            }
        }
    }
}

fn page() -> Response<Vec<u8>> {
    let nonce =
        format!("{:016x}{:016x}",RandomState::new().hash_one(0),RandomState::new().hash_one(1));
    let policy =
        format!("default-src 'none'; script-src 'nonce-{nonce}'; style-src 'unsafe-inline'; connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'");
    Response::builder()
        .header("Content-Type", "text/html; charset=utf-8")
        .header("Content-Security-Policy", policy)
        .header("Cache-Control", "no-store")
        .body(PAGE.replace("__NONCE__", &nonce).into_bytes())
        .unwrap()
}

fn handle(state: &Arc<State>, req: Request<Vec<u8>>,
    reply: wry::RequestAsyncResponder) {
    let path = req.uri().path();
    if req.uri().host() != Some("localhost") {
        return reply.respond(Response::builder().status(403).body(Vec::<u8>::new()).unwrap())
    }
    if path == "/" && req.method() == Method::GET {
        return reply.respond(page())
    }
    if !path.starts_with("/api/") || req.method() != Method::POST ||
            req.headers().get("X-SaudaLabs").is_none_or(|v| v != "1") {
        return reply.respond(Response::builder().status(404).body(Vec::<u8>::new()).unwrap())
    }
    let state = state.clone();
    let generation = if matches!(path,"/api/search"|"/api/list") {
            state.cancel()
        } else { 0 };
    // WebView2 delivers the request on the GUI thread. Keep dialogs and log I/O off it.
    thread::spawn(move || {
        let (status, body) = match state.api(req.uri().path(), req.body(), generation) {
            Ok(data) => (200, data),
            Err(e) => (500, json!({"error":e.to_string()}).to_string().into_bytes()),
        };
        reply.respond(Response::builder()
            .status(status)
            .header("Content-Type", "application/json; charset=utf-8")
            .header("Cache-Control", "no-store")
            .header("X-Content-Type-Options", "nosniff")
            .body(body).unwrap());
    });
}

fn external(target: &str) {
    if let Ok(url) = url::Url::parse(target) && url.scheme() == "https" &&
                    url.host_str().is_some() && url.username().is_empty() &&
            url.password().is_none() {
        let _ = open::that_detached(url.as_str());
    }
}

pub fn run() -> Result<(), Box<dyn Error>> {

    #[cfg(all(windows,target_env="gnu"))]
    crate::loader::init()?;
    let events = EventLoop::new();
    let window_icon = Icon::from_rgba(ICON_RGBA.to_vec(), 64, 64).ok();
    let window = WindowBuilder::new()
        .with_title("SaudaLabs · Local AI Conversation Exporter")
        .with_window_icon(window_icon)
        .with_inner_size(LogicalSize::new(1280., 840.))
        .with_min_inner_size(LogicalSize::new(680., 500.))
        .with_resizable(true)
        .with_visible(false)
        .build(&events)?;
    if let Some(screen) =
            window.current_monitor().or_else(|| events.primary_monitor()) {
        let (p, s, w) =
            (screen.position(), screen.size(), window.outer_size());
        window.set_outer_position(PhysicalPosition::new(p.x +
                    (s.width.saturating_sub(w.width) / 2) as i32,
                p.y + (s.height.saturating_sub(w.height) / 2) as i32));
    }
    let state = Arc::new(State::default());
    let ipc = state.clone();
    let mut context = WebContext::new(Some(scanner::data_dir().join("WebView2")));
    let builder = WebViewBuilder::new_with_web_context(&mut context)
        .with_asynchronous_custom_protocol("saudalabs".into(), move |_, req, reply| {
            handle(&state, req, reply)
        })
        .with_ipc_handler(move |req| {
            if matches!(req.uri().to_string().as_str(), HOME | WIN_HOME)
                && req.body() == "cancel-search"
            {
                ipc.cancel();
            }
        })
        .with_navigation_handler(|url| {
            if url == HOME || url == WIN_HOME { return true; }
            external(&url);
            false
        })
        .with_new_window_req_handler(|url, _| {
            external(&url);
            NewWindowResponse::Deny
        })
        .with_devtools(false)
        .with_url(HOME);
    #[cfg(windows)]
    let builder = {
        use wry::WebViewBuilderExtWindows;
        builder.with_browser_accelerator_keys(false)
            .with_additional_browser_args(concat!(
                "--disable-background-networking --disable-sync --disable-component-update ",
                "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection"
            ))
    };
    let webview = builder.build(&window)?;
    window.set_visible(true);
    events.run(move |event, _, flow| {
        let _keep_alive = (&window, &webview, &context);
        *flow = ControlFlow::Wait;
        if let Event::WindowEvent { event: WindowEvent::CloseRequested, .. } = event {
            *flow = ControlFlow::Exit;
        }
    })
}
