#![cfg_attr(all(not(debug_assertions), target_os = "windows"),
windows_subsystem = "windows")]

mod export;
#[cfg(all(windows, target_env = "gnu"))]
mod loader;
mod model;
mod parsers;
mod scanner;
mod ui;
#[cfg(test)]
mod tests;

use std::{env, error::Error, path::PathBuf, process::ExitCode};
use export::Options;

const HELP: &str =
    "SaudaLabs · Local AI Conversation Exporter

SaudaLabs-AI-Exporter.exe [--list | --export-all] [options]
  --list             List local conversations
  --export-all       Write files in one subfolder per app
  --app APP          all (default), claude, codex, antigravity
  --format FORMAT    md (default), txt, json, html
  --out DIRECTORY    Output folder (default: exports)
  --limit N          Max rows to print with --list (default: 40)
  --subagents        Include conversations between agents
  --unanswered       Include unanswered prompts
  --include-tools    Include thinking and tool calls/results
  --frontmatter      Add YAML properties to Markdown
  -h, --help         Show help
Run without arguments to open the desktop app.";

fn cli(args: Vec<String>) -> Result<(), Box<dyn Error>> {
    if args.iter().any(|arg| matches!(arg.as_str(),"-h"|"--help")) {
        println!("{HELP}");
        return Ok(())
    }
    let (mut list, mut export_all, mut subagents, mut unanswered) =
        (false, false, false, false);
    let mut app = String::from("all");
    let mut out = PathBuf::from("exports");
    let mut limit: usize = 40;
    let mut opts = Options::default();
    let mut args = args.into_iter();
    while let Some(arg) = args.next() {
        let (flag, inline) =
            arg.split_once('=').map_or((arg.as_str(), None),
                |(k, v)| (k, Some(v)));
        let mut value =
            ||
                inline.map(str::to_owned).or_else(||
                                args.next()).filter(|s| !s.is_empty() &&
                                !s.starts_with("--")).ok_or_else(||
                        format!("Missing value for {flag}"));
        match flag {
            "--app" => {
                app = value()?;
                if !matches!(app.as_str(),"all"|"claude"|"codex"|"antigravity")
                    {
                    return Err(format!("Unknown app: {app}").into())
                }
            }
            "--out" => out = PathBuf::from(value()?),
            "--limit" => limit = value()?.parse()?,
            "--format" =>
                opts.format =
                    serde_json::from_value(serde_json::Value::String(value()?))?,
            _ if inline.is_some() =>
                return Err(format!("Unexpected argument: {arg}").into()),
            "--list" => list = true,
            "--export-all" => export_all = true,
            "--subagents" => subagents = true,
            "--unanswered" => unanswered = true,
            "--frontmatter" => opts.fm = true,
            "--include-tools" => opts.tools = true,
            _ =>
                return Err(format!("Unknown option: {flag}. See --help.").into()),
        }
    }
    if !list && !export_all {
        return Err("Expected --list or --export-all. See --help.".into())
    }
    let mut entries = scanner::list();
    entries.retain(|e|
            {
                let m = &e.meta;
                (app == "all" || m.app.key() == app) &&
                    if m.sub { subagents } else { unanswered || !m.unanswered }
            });
    if list {
        println!("Found {} local conversations (app={app}):\n",entries.len());
        for e in entries.iter().take(limit) {
            let m = &e.meta;
            println!("[{:11}] {} | {:8.1} KB | {}",m.app_label,m.updated,m.size_kb,m.title);
        }
    } else {
        let done = export::folder(&out, &entries, opts)?;
        println!("Exported {done} conversations to {} (.{})",std::path::absolute(out)?.display(),opts.format.ext());
    }
    Ok(())
}

fn main() -> ExitCode {
    let args: Vec<_> = env::args().skip(1).collect();
    let result = if args.is_empty() {
            ui::run()
        } else {

            #[cfg(windows)]
            {
                use windows_sys::Win32::System::Console::{
                    AttachConsole, ATTACH_PARENT_PROCESS,
                };
                // Debug builds and redirected shells may already have a console.
                unsafe { AttachConsole(ATTACH_PARENT_PROCESS); }
            }
            cli(args)
        };
    match result {
        Ok(()) => ExitCode::SUCCESS,
        Err(e) => { eprintln!("SaudaLabs: {e}"); ExitCode::FAILURE }
    }
}
