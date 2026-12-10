//! Loopback dashboard for local 02 agent status, approvals, tokens, evidence, and memory layer.
//!
//! The listener is `127.0.0.1` only. All state is read from the private local
//! `~/.local/share/02-agent` directory and stays strictly on this machine.

use agent_core::{paths::StoragePaths, AgentError, Result};
use agent_memory::MemoryStore;
use serde_json::{json, Value};
use std::fs::{self, OpenOptions};
use std::io::{Read, Write};
use std::net::{IpAddr, Ipv4Addr, SocketAddr, TcpListener, TcpStream};
use std::os::unix::fs::{MetadataExt, OpenOptionsExt, PermissionsExt};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::thread;
use std::time::Duration;

pub const LOOPBACK_ADDR: &str = "127.0.0.1:8732";
const MAX_DASHBOARD_WORKERS: usize = 16;
const MAX_STATUS_FILE_BYTES: u64 = 4 * 1024 * 1024;
const MAX_WATCHED_FILE_BYTES: u64 = 1024 * 1024;
const MAX_DASHBOARD_MEMORIES: usize = 60;

struct WorkerGuard(Arc<AtomicUsize>);

impl Drop for WorkerGuard {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::SeqCst);
    }
}

pub fn execute() -> Result<()> {
    let listener = bind_dashboard(LOOPBACK_ADDR)
        .map_err(|err| AgentError::General(format!("dashboard listen failed: {err}")))?;
    let bound = listener
        .local_addr()
        .map_err(|err| AgentError::General(err.to_string()))?;
    println!("02 dashboard http://{bound}");
    let active_workers = Arc::new(AtomicUsize::new(0));
    for incoming in listener.incoming() {
        match incoming {
            Ok(mut stream) => {
                if active_workers.load(Ordering::SeqCst) >= MAX_DASHBOARD_WORKERS {
                    let _ = write_response_with_type(
                        &mut stream,
                        503,
                        "text/plain; charset=utf-8",
                        "Dashboard busy",
                        false,
                    );
                    continue;
                }
                active_workers.fetch_add(1, Ordering::SeqCst);
                let guard = WorkerGuard(Arc::clone(&active_workers));
                thread::spawn(move || {
                    let _guard = guard;
                    if let Err(err) = handle_client(&mut stream) {
                        eprintln!("dashboard request failed: {err}");
                    }
                });
            }
            Err(err) => eprintln!("dashboard connection failed: {err}"),
        }
    }
    Ok(())
}

pub fn bind_dashboard(addr: &str) -> std::io::Result<TcpListener> {
    let parsed: SocketAddr = addr
        .parse()
        .map_err(|err| std::io::Error::new(std::io::ErrorKind::InvalidInput, err))?;
    if parsed.ip() != IpAddr::V4(Ipv4Addr::LOCALHOST) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "dashboard listens on 127.0.0.1 only",
        ));
    }
    let listener = TcpListener::bind(parsed)?;
    let bound = listener.local_addr()?;
    if bound.ip() != IpAddr::V4(Ipv4Addr::LOCALHOST) {
        return Err(std::io::Error::new(
            std::io::ErrorKind::InvalidInput,
            "dashboard listener is not loopback",
        ));
    }
    Ok(listener)
}

fn parse_method_and_route(line: &str) -> Option<(&str, &str)> {
    let mut parts = line.split_whitespace();
    let method = parts.next()?;
    let target = parts.next().unwrap_or("/");
    let route = target.split('?').next().unwrap_or(target);
    Some((method, route))
}

fn handle_client(stream: &mut TcpStream) -> std::io::Result<()> {
    let request = read_request(stream)?;
    let line = request.lines().next().unwrap_or("");
    let Some((method, route)) = parse_method_and_route(line) else {
        return write_response(
            stream,
            404,
            "<!DOCTYPE html><title>02 dashboard</title><p>Not found.</p>",
        );
    };
    let head_only = method.eq_ignore_ascii_case("HEAD");
    if !head_only && !method.eq_ignore_ascii_case("GET") {
        return write_response_with_type(
            stream,
            405,
            "text/plain; charset=utf-8",
            "Method Not Allowed",
            false,
        );
    }
    let path = status_path().unwrap_or_else(|_| PathBuf::from("status.json"));
    match route {
        "/" | "/index.html" => {
            let page = render_page(&path);
            write_response_with_type(stream, 200, "text/html; charset=utf-8", &page, head_only)
        }
        "/api/status.json" | "/status.json" => {
            let body = render_status_json(&path);
            write_response_with_type(
                stream,
                200,
                "application/json; charset=utf-8",
                &body,
                head_only,
            )
        }
        _ => write_response_with_type(
            stream,
            404,
            "text/html; charset=utf-8",
            "<!DOCTYPE html><title>02 dashboard</title><p>Not found.</p>",
            head_only,
        ),
    }
}

fn status_path() -> Result<PathBuf> {
    Ok(StoragePaths::data_dir()?.join("status.json"))
}

fn read_request(stream: &mut TcpStream) -> std::io::Result<String> {
    stream.set_read_timeout(Some(Duration::from_secs(2)))?;
    stream.set_write_timeout(Some(Duration::from_secs(2)))?;
    let mut buf = [0u8; 1024];
    let mut collected = Vec::new();
    loop {
        let read = stream.read(&mut buf)?;
        if read == 0 {
            break;
        }
        collected.extend_from_slice(&buf[..read]);
        if collected.windows(4).any(|window| window == b"\r\n\r\n") || collected.len() >= 8192 {
            break;
        }
    }
    Ok(String::from_utf8_lossy(&collected).into_owned())
}

fn write_response(stream: &mut TcpStream, status: u16, page: &str) -> std::io::Result<()> {
    write_response_with_type(stream, status, "text/html; charset=utf-8", page, false)
}

fn write_response_with_type(
    stream: &mut TcpStream,
    status: u16,
    content_type: &str,
    body: &str,
    head_only: bool,
) -> std::io::Result<()> {
    let reason = match status {
        200 => "OK",
        405 => "Method Not Allowed",
        503 => "Service Unavailable",
        _ => "Not Found",
    };
    let header = format!(
        "HTTP/1.1 {status} {reason}\r\nContent-Type: {content_type}\r\nContent-Length: {}\r\nConnection: close\r\nCache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\nContent-Security-Policy: default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; connect-src 'self'; img-src 'self' data:\r\n\r\n",
        body.len()
    );
    stream.write_all(header.as_bytes())?;
    if !head_only {
        stream.write_all(body.as_bytes())?;
    }
    stream.flush()
}

fn render_page(path: &Path) -> String {
    match read_snapshot(path) {
        Ok(snapshot) => page_from(&snapshot, ""),
        Err(message) => {
            let mut fallback = Snapshot {
                index_phase: "idle".to_string(),
                watched_count: "0".to_string(),
                ..Default::default()
            };
            if let Some(dir) = path.parent() {
                fallback.watched_repos = read_watched_repos(dir);
                fallback.memories = read_local_memories(dir);
            }
            page_from(&fallback, &message)
        }
    }
}

fn render_status_json(path: &Path) -> String {
    match read_snapshot(path) {
        Ok(snapshot) => snapshot_to_json(&snapshot, None).to_string(),
        Err(message) => {
            let mut fallback = Snapshot {
                index_phase: "idle".to_string(),
                watched_count: "0".to_string(),
                ..Default::default()
            };
            if let Some(dir) = path.parent() {
                fallback.watched_repos = read_watched_repos(dir);
                fallback.memories = read_local_memories(dir);
            }
            snapshot_to_json(&fallback, Some(&message)).to_string()
        }
    }
}

fn snapshot_to_json(snapshot: &Snapshot, error: Option<&str>) -> Value {
    let mut obj = json!({
        "index_phase": snapshot.index_phase,
        "watched_count": snapshot.watched_count,
        "watched_repos": snapshot.watched_repos,
        "agents": snapshot.agents.iter().map(|(id, name)| json!({"id": id, "name": name})).collect::<Vec<_>>(),
        "token_counts": snapshot.token_counts.iter().map(|(id, prompt, completion)| json!({"id": id, "prompt": prompt, "completion": completion})).collect::<Vec<_>>(),
        "approvals": snapshot.approvals.iter().map(|(id, decision, args_hash)| json!({"id": id, "decision": decision, "args_hash": args_hash})).collect::<Vec<_>>(),
        "evidence": snapshot.evidence.iter().map(|(id, summary)| json!({"id": id, "summary": summary})).collect::<Vec<_>>(),
        "memories": snapshot.memories.iter().map(|m| json!({
            "id": m.id,
            "repo_id": m.repo_id,
            "kind": m.kind,
            "status": m.status,
            "claim": m.claim,
            "evidence_count": m.evidence_count,
        })).collect::<Vec<_>>(),
    });
    if let (Some(err), Some(map)) = (error, obj.as_object_mut()) {
        map.insert("error".to_string(), json!(err));
    }
    obj
}

#[derive(Default)]
struct MemoryRow {
    id: String,
    repo_id: String,
    kind: String,
    status: String,
    claim: String,
    evidence_count: usize,
}

#[derive(Default)]
struct Snapshot {
    index_phase: String,
    watched_count: String,
    watched_repos: Vec<String>,
    agents: Vec<(String, String)>,
    token_counts: Vec<(String, String, String)>,
    approvals: Vec<(String, String, String)>,
    evidence: Vec<(String, String)>,
    memories: Vec<MemoryRow>,
}

fn read_snapshot(path: &Path) -> std::result::Result<Snapshot, String> {
    let meta = fs::symlink_metadata(path).map_err(|_| "status file is absent".to_string())?;
    if meta.file_type().is_symlink() {
        return Err("status file is a symlink".into());
    }
    if !meta.is_file() {
        return Err("status file is not a regular file".into());
    }
    if meta.permissions().mode() & 0o077 != 0 {
        return Err("status file is not private".into());
    }
    let file = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(path)
        .map_err(|_| "status file is unreadable".to_string())?;
    let opened = file
        .metadata()
        .map_err(|_| "status file is unreadable".to_string())?;
    if !opened.is_file()
        || opened.dev() != meta.dev()
        || opened.ino() != meta.ino()
        || (opened.permissions().mode() & 0o077 != 0)
    {
        return Err("status file is not private".into());
    }
    let mut text = String::new();
    file.take(MAX_STATUS_FILE_BYTES)
        .read_to_string(&mut text)
        .map_err(|_| "status file is unreadable".to_string())?;
    let value: Value =
        serde_json::from_str(&text).map_err(|_| "status file is not json".to_string())?;
    let mut snapshot = snapshot_from(&value);
    if let Some(dir) = path.parent() {
        snapshot.watched_repos = read_watched_repos(dir);
        snapshot.memories = read_local_memories(dir);
    }
    Ok(snapshot)
}

fn read_watched_repos(data_dir: &Path) -> Vec<String> {
    let path = data_dir.join("watched_repos.json");
    let Ok(meta) = fs::symlink_metadata(&path) else {
        return Vec::new();
    };
    if meta.file_type().is_symlink() || !meta.is_file() {
        return Vec::new();
    }
    let Ok(file) = OpenOptions::new()
        .read(true)
        .custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK)
        .open(&path)
    else {
        return Vec::new();
    };
    let mut text = String::new();
    if file
        .take(MAX_WATCHED_FILE_BYTES)
        .read_to_string(&mut text)
        .is_err()
    {
        return Vec::new();
    }
    let Ok(val) = serde_json::from_str::<Value>(&text) else {
        return Vec::new();
    };
    let mut out = val
        .get("repositories")
        .and_then(|v| v.as_array())
        .map(|items| {
            items
                .iter()
                .filter_map(|item| item.as_str().map(str::to_string))
                .collect::<Vec<_>>()
        })
        .unwrap_or_default();
    out.sort();
    out
}

fn read_local_memories(data_dir: &Path) -> Vec<MemoryRow> {
    let repos_dir = data_dir.join("repos");
    let Ok(entries) = fs::read_dir(&repos_dir) else {
        return Vec::new();
    };
    let mut rows = Vec::new();
    for entry in entries.flatten() {
        if rows.len() >= MAX_DASHBOARD_MEMORIES {
            break;
        }
        let repo_dir = entry.path();
        if !repo_dir.is_dir() {
            continue;
        }
        let repo_id = entry.file_name().to_string_lossy().to_string();
        let mem_file = repo_dir.join("memories.jsonl");
        let store = MemoryStore::new(mem_file);
        if let Ok(records) = store.load_all() {
            for rec in records {
                if rows.len() >= MAX_DASHBOARD_MEMORIES {
                    break;
                }
                rows.push(MemoryRow {
                    id: rec.id,
                    repo_id: repo_id.clone(),
                    kind: format!("{:?}", rec.kind).to_lowercase(),
                    status: format!("{:?}", rec.status).to_lowercase(),
                    claim: rec.claim,
                    evidence_count: rec.evidence.len(),
                });
            }
        }
    }
    rows
}

fn snapshot_from(value: &Value) -> Snapshot {
    let index_phase = text_at(value, "index_phase");
    let watched_count = match value.get("watched_count") {
        Some(Value::Number(number)) => number.to_string(),
        Some(Value::String(text)) => text.clone(),
        _ => "0".to_string(),
    };
    Snapshot {
        index_phase: if index_phase.is_empty() {
            "idle".to_string()
        } else {
            index_phase
        },
        watched_count,
        watched_repos: Vec::new(),
        agents: rows(value.get("agents"), |item| {
            (text_at(item, "id"), text_at(item, "name"))
        }),
        token_counts: token_rows(value.get("token_counts")),
        approvals: rows(value.get("approvals"), |item| {
            (
                text_at(item, "id"),
                text_at(item, "decision"),
                text_at(item, "args_hash"),
            )
        }),
        evidence: evidence_rows(value.get("evidence")),
        memories: Vec::new(),
    }
}

fn token_rows(value: Option<&Value>) -> Vec<(String, String, String)> {
    match value {
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| {
                (
                    first_text(item, &["agent_id", "id"]),
                    first_text(item, &["prompt", "prompt_tokens"]),
                    first_text(item, &["completion", "completion_tokens"]),
                )
            })
            .collect(),
        Some(Value::Object(map)) => map
            .iter()
            .map(|(key, item)| (key.clone(), scalar(item), String::new()))
            .collect(),
        _ => Vec::new(),
    }
}

fn evidence_rows(value: Option<&Value>) -> Vec<(String, String)> {
    match value {
        Some(Value::Array(items)) => items
            .iter()
            .map(|item| match item {
                Value::String(text) => (String::new(), text.clone()),
                _ => (text_at(item, "id"), first_text(item, &["summary", "text"])),
            })
            .collect(),
        _ => Vec::new(),
    }
}

fn rows<T>(value: Option<&Value>, map: impl Fn(&Value) -> T) -> Vec<T> {
    match value {
        Some(Value::Array(items)) => items.iter().map(map).collect(),
        _ => Vec::new(),
    }
}

fn text_at(value: &Value, key: &str) -> String {
    value.get(key).map(scalar).unwrap_or_default()
}

fn first_text(value: &Value, keys: &[&str]) -> String {
    keys.iter()
        .find_map(|key| value.get(*key).map(scalar))
        .unwrap_or_default()
}

fn scalar(value: &Value) -> String {
    match value {
        Value::String(text) => text.clone(),
        Value::Number(number) => number.to_string(),
        Value::Bool(flag) => flag.to_string(),
        _ => String::new(),
    }
}

fn phase_css_class(phase: &str) -> &'static str {
    match phase {
        "indexing" => "phase-indexing",
        "complete" => "phase-complete",
        "stale" => "phase-stale",
        _ => "phase-idle",
    }
}

fn page_from(snapshot: &Snapshot, notice: &str) -> String {
    let phase = if snapshot.index_phase.is_empty() {
        "idle"
    } else {
        snapshot.index_phase.as_str()
    };
    let phase_cls = phase_css_class(phase);
    let pending_count = snapshot
        .approvals
        .iter()
        .filter(|(_, decision, _)| decision == "pending" || decision == "ask")
        .count();
    let total_tokens: u64 = snapshot
        .token_counts
        .iter()
        .map(|(_, p, c)| p.parse::<u64>().unwrap_or(0) + c.parse::<u64>().unwrap_or(0))
        .sum();
    let fresh_memories = snapshot
        .memories
        .iter()
        .filter(|m| m.status == "fresh")
        .count();

    let mut body = String::with_capacity(14_000);
    body.push_str(
        r#"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>02 dashboard</title>
<style>
:root {
  --bg: #080d16;
  --surface: rgba(15, 22, 34, 0.88);
  --surface-2: rgba(21, 31, 48, 0.78);
  --border: rgba(148, 163, 184, 0.16);
  --border-cyan: rgba(56, 189, 248, 0.36);
  --text: #edf2f9;
  --muted: #94a3b8;
  --cyan: #38bdf8;
  --cyan-strong: #0ea5e9;
  --emerald: #34d399;
  --amber: #fbbf24;
  --rose: #fb7185;
  --mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace;
  --sans: "Inter", system-ui, -apple-system, sans-serif;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  font-family: var(--sans);
  color: var(--text);
  background:
    radial-gradient(900px 420px at 14% -8%, rgba(14, 165, 233, 0.16), transparent 60%),
    radial-gradient(760px 380px at 88% 0%, rgba(56, 189, 248, 0.10), transparent 55%),
    var(--bg);
  min-height: 100vh;
  line-height: 1.5;
}
.shell {
  max-width: 1180px;
  margin: 0 auto;
  padding: 28px 24px 56px;
}
.topbar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  padding: 18px 22px;
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 18px;
  box-shadow: 0 16px 40px rgba(0, 0, 0, 0.35);
}
.brand {
  display: flex;
  align-items: center;
  gap: 14px;
}
.logo {
  width: 44px;
  height: 44px;
  border-radius: 13px;
  background: linear-gradient(145deg, rgba(14, 165, 233, 0.24), rgba(56, 189, 248, 0.08));
  border: 1px solid var(--border-cyan);
  display: grid;
  place-items: center;
  font-weight: 800;
  font-size: 18px;
  letter-spacing: -0.02em;
  color: var(--cyan);
  box-shadow: 0 0 22px rgba(14, 165, 233, 0.22);
}
h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 700;
  letter-spacing: -0.02em;
}
.sub {
  margin: 2px 0 0;
  font-size: 13px;
  color: var(--muted);
}
.header-meta {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 10px;
}
.pill {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  padding: 6px 12px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: rgba(255, 255, 255, 0.05);
  border: 1px solid var(--border);
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: 999px;
  background: var(--muted);
}
.phase-idle .dot { background: #94a3b8; }
.phase-indexing .dot { background: var(--cyan); box-shadow: 0 0 10px var(--cyan); }
.phase-complete .dot { background: var(--emerald); box-shadow: 0 0 10px var(--emerald); }
.phase-stale .dot { background: var(--amber); box-shadow: 0 0 10px var(--amber); }
.btn {
  appearance: none;
  border: 1px solid var(--border);
  background: rgba(255, 255, 255, 0.05);
  color: var(--text);
  border-radius: 10px;
  padding: 7px 12px;
  font-size: 12px;
  font-weight: 600;
  cursor: pointer;
  transition: border-color 140ms, background-color 140ms;
}
.btn:hover {
  border-color: var(--border-cyan);
  background: rgba(56, 189, 248, 0.14);
}
.notice {
  margin-top: 16px;
  padding: 12px 16px;
  border-radius: 12px;
  background: rgba(251, 191, 36, 0.10);
  border: 1px solid rgba(251, 191, 36, 0.34);
  color: #fde68a;
  font-size: 13px;
}
.kpis {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(210px, 1fr));
  gap: 14px;
  margin-top: 18px;
}
.kpi {
  padding: 16px 18px;
  border-radius: 15px;
  background: var(--surface);
  border: 1px solid var(--border);
}
.kpi-label {
  font-size: 12px;
  color: var(--muted);
  text-transform: uppercase;
  letter-spacing: 0.06em;
}
.kpi-value {
  margin-top: 6px;
  font-size: 26px;
  font-weight: 800;
  letter-spacing: -0.02em;
}
.kpi-sub {
  margin-top: 4px;
  font-size: 12px;
  color: var(--muted);
}
.grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(340px, 1fr));
  gap: 16px;
  margin-top: 18px;
}
.card {
  padding: 18px 20px;
  border-radius: 16px;
  background: var(--surface);
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  gap: 12px;
}
.card-wide {
  grid-column: 1 / -1;
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
h2 {
  margin: 0;
  font-size: 15px;
  font-weight: 700;
  letter-spacing: -0.01em;
}
.count-tag {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(56, 189, 248, 0.14);
  color: var(--cyan);
}
.list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.item {
  padding: 10px 12px;
  border-radius: 11px;
  background: var(--surface-2);
  border: 1px solid rgba(255, 255, 255, 0.06);
  font-size: 13px;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.empty {
  padding: 14px;
  border-radius: 11px;
  border: 1px dashed var(--border);
  color: var(--muted);
  font-size: 13px;
}
.mono {
  font-family: var(--mono);
  font-size: 12px;
}
.badge {
  font-size: 11px;
  font-weight: 700;
  padding: 2px 8px;
  border-radius: 999px;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
.b-allow, .b-fresh { background: rgba(52, 211, 153, 0.16); color: var(--emerald); }
.b-pending, .b-ask, .b-stale, .b-degraded { background: rgba(251, 191, 36, 0.16); color: var(--amber); }
.b-deny, .b-invalidated { background: rgba(251, 113, 133, 0.16); color: var(--rose); }
.b-info { background: rgba(56, 189, 248, 0.15); color: var(--cyan); }
.cmd-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(250px, 1fr));
  gap: 10px;
}
.cmd-box {
  padding: 11px 13px;
  border-radius: 11px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.cmd-title {
  font-size: 11px;
  color: var(--muted);
  margin-bottom: 3px;
}
.cmd-code {
  font-family: var(--mono);
  font-size: 12px;
  color: var(--cyan);
  word-break: break-all;
}
.sr-status {
  margin-top: 10px;
  font-size: 12px;
  color: var(--muted);
}
</style>
</head>
<body>
<main class="shell">
  <header class="topbar">
    <div class="brand">
      <div class="logo">02</div>
      <div>
        <h1>02 dashboard</h1>
        <p class="sub">Local status. This page stays on this machine.</p>
      </div>
    </div>
    <div class="header-meta">
      <span id="phase-pill" class="pill "#,
    );
    body.push_str(phase_cls);
    body.push_str(r#""><span class="dot"></span><span id="phase-text">Phase "#);
    body.push_str(&escape(phase));
    body.push_str(
        r#"</span></span>
      <span class="pill">127.0.0.1:8732 · Loopback only</span>
      <button id="refresh-btn" class="btn" type="button">Refresh</button>
    </div>
  </header>
"#,
    );

    if !notice.is_empty() {
        body.push_str(r#"  <div id="notice-banner" class="notice">"#);
        body.push_str(&escape(notice));
        body.push_str("</div>\n");
    } else {
        body.push_str(r#"  <p id="status-line" class="sr-status">Phase "#);
        body.push_str(&escape(phase));
        body.push_str(". Watched repositories ");
        body.push_str(&escape(&snapshot.watched_count));
        body.push_str(".</p>\n");
    }

    // KPI strip
    body.push_str(r#"  <section class="kpis">"#);
    body.push_str(&format!(
        r#"<div class="kpi"><div class="kpi-label">Indexer Phase</div><div id="kpi-phase" class="kpi-value">{}</div><div class="kpi-sub">Live local workspace daemon</div></div>"#,
        escape(phase)
    ));
    body.push_str(&format!(
        r#"<div class="kpi"><div class="kpi-label">Watched Repos</div><div id="kpi-repos" class="kpi-value">{}</div><div class="kpi-sub">Run <span class="mono">02 watch .</span> in a repo</div></div>"#,
        escape(&snapshot.watched_count)
    ));
    body.push_str(&format!(
        r#"<div class="kpi"><div class="kpi-label">Token Usage</div><div id="kpi-tokens" class="kpi-value">{}</div><div class="kpi-sub">Prompt + completion across tools</div></div>"#,
        total_tokens
    ));
    body.push_str(&format!(
        r#"<div class="kpi"><div class="kpi-label">Memory &amp; Approvals</div><div id="kpi-mem" class="kpi-value">{} / {}</div><div class="kpi-sub">{} fresh memories · {} pending approvals</div></div>"#,
        snapshot.memories.len(),
        pending_count,
        fresh_memories,
        pending_count
    ));
    body.push_str("</section>\n");

    body.push_str(r#"  <section class="grid">"#);

    // 1. Agents
    body.push_str(r#"<article class="card"><div class="card-head"><h2>Agents</h2><span id="cnt-agents" class="count-tag">"#);
    body.push_str(&snapshot.agents.len().to_string());
    body.push_str(r#"</span></div><ul id="list-agents" class="list">"#);
    if snapshot.agents.is_empty() {
        body.push_str(r#"<li class="empty">No active agent sessions recorded yet. Connect a coding harness below to share context &amp; memory.</li>"#);
    } else {
        for (id, name) in &snapshot.agents {
            body.push_str(r#"<li class="item"><span class="mono">"#);
            body.push_str(&escape(id));
            body.push_str("</span><span> ");
            body.push_str(&escape(name));
            body.push_str("</span></li>");
        }
    }
    body.push_str("</ul></article>");

    // 2. Token counts
    body.push_str(r#"<article class="card"><div class="card-head"><h2>Token counts</h2><span id="cnt-tokens" class="count-tag">"#);
    body.push_str(&snapshot.token_counts.len().to_string());
    body.push_str(r#"</span></div><ul id="list-tokens" class="list">"#);
    if snapshot.token_counts.is_empty() {
        body.push_str(r#"<li class="empty">No tool token telemetry yet. Tokens appear once MCP context calls run against a watched repo.</li>"#);
    } else {
        for (agent, prompt, completion) in &snapshot.token_counts {
            body.push_str(r#"<li class="item"><strong class="mono">"#);
            body.push_str(&escape(agent));
            body.push_str("</strong><span class=\"mono\"> prompt ");
            body.push_str(&escape(prompt));
            body.push_str(" completion ");
            body.push_str(&escape(completion));
            body.push_str("</span></li>");
        }
    }
    body.push_str("</ul></article>");

    // 3. Approvals
    body.push_str(r#"<article class="card"><div class="card-head"><h2>Approvals</h2><span id="cnt-approvals" class="count-tag">"#);
    body.push_str(&snapshot.approvals.len().to_string());
    body.push_str(r#"</span></div><ul id="list-approvals" class="list">"#);
    if snapshot.approvals.is_empty() {
        body.push_str(r#"<li class="empty">No pending or recorded desktop approvals.</li>"#);
    } else {
        for (id, decision, hash) in &snapshot.approvals {
            let cls = match decision.as_str() {
                "allow" => "b-allow",
                "deny" => "b-deny",
                _ => "b-pending",
            };
            body.push_str(r#"<li class="item"><span class="mono">"#);
            body.push_str(&escape(id));
            body.push_str(r#" </span><span class="badge "#);
            body.push_str(cls);
            body.push_str(r#"">"#);
            body.push_str(&escape(decision));
            body.push_str(r#"</span><span class="mono"> "#);
            body.push_str(&escape(hash));
            body.push_str("</span></li>");
        }
    }
    body.push_str("</ul></article>");

    // 4. Evidence
    body.push_str(r#"<article class="card"><div class="card-head"><h2>Evidence</h2><span id="cnt-evidence" class="count-tag">"#);
    body.push_str(&snapshot.evidence.len().to_string());
    body.push_str(r#"</span></div><ul id="list-evidence" class="list">"#);
    if snapshot.evidence.is_empty() {
        body.push_str(r#"<li class="empty">No compiled evidence packages yet.</li>"#);
    } else {
        for (id, summary) in &snapshot.evidence {
            body.push_str(r#"<li class="item"><span class="mono">"#);
            body.push_str(&escape(id));
            body.push_str(" </span><span>");
            body.push_str(&escape(summary));
            body.push_str("</span></li>");
        }
    }
    body.push_str("</ul></article>");

    // 5. Local Memory Layer & Watched Repositories
    body.push_str(r#"<article class="card card-wide"><div class="card-head"><h2>Memory Layer &amp; Watched Repositories</h2><span id="cnt-memories" class="count-tag">"#);
    body.push_str(&format!(
        "{} repos · {} memories",
        snapshot.watched_repos.len(),
        snapshot.memories.len()
    ));
    body.push_str(r#"</span></div><ul id="list-repos" class="list">"#);
    if snapshot.watched_repos.is_empty() {
        body.push_str(r#"<li class="empty">No repositories watched yet. Run <span class="mono">02 watch /path/to/repo</span> to build a live local AST + FTS5 + memory graph.</li>"#);
    } else {
        for repo in &snapshot.watched_repos {
            body.push_str(r#"<li class="item"><span class="mono">"#);
            body.push_str(&escape(repo));
            body.push_str(r#"</span><span class="badge b-info">watched</span></li>"#);
        }
    }
    body.push_str(r#"</ul><ul id="list-memories" class="list">"#);
    for mem in &snapshot.memories {
        let cls = match mem.status.as_str() {
            "fresh" => "b-fresh",
            "invalidated" => "b-invalidated",
            _ => "b-stale",
        };
        body.push_str(r#"<li class="item"><div><strong class="mono">"#);
        body.push_str(&escape(&mem.id));
        body.push_str(r#"</strong> <span>"#);
        body.push_str(&escape(&mem.claim));
        body.push_str(r#"</span></div><div><span class="badge b-info">"#);
        body.push_str(&escape(&mem.kind));
        body.push_str(r#"</span> <span class="badge "#);
        body.push_str(cls);
        body.push_str(r#"">"#);
        body.push_str(&escape(&mem.status));
        body.push_str(&format!(
            r#"</span> <span class="mono">{} ev</span></div></li>"#,
            mem.evidence_count
        ));
    }
    body.push_str("</ul></article>");

    // 6. Connect Harnesses (MCP)
    body.push_str(
        r#"<article class="card card-wide">
      <div class="card-head"><h2>Connect Local Harnesses (MCP)</h2><span class="count-tag">02 mcp</span></div>
      <div class="cmd-grid">
        <div class="cmd-box"><div><div class="cmd-title">Watch current repository</div><div class="cmd-code">02 watch .</div></div><button class="btn copy-btn" data-copy="02 watch ." type="button">Copy</button></div>
        <div class="cmd-box"><div><div class="cmd-title">Connect Codex CLI</div><div class="cmd-code">02 connect codex --write</div></div><button class="btn copy-btn" data-copy="02 connect codex --write" type="button">Copy</button></div>
        <div class="cmd-box"><div><div class="cmd-title">Connect Claude Code</div><div class="cmd-code">02 connect claude --write</div></div><button class="btn copy-btn" data-copy="02 connect claude --write" type="button">Copy</button></div>
        <div class="cmd-box"><div><div class="cmd-title">Connect Gemini / Cursor / OpenCode</div><div class="cmd-code">02 connect gemini --write</div></div><button class="btn copy-btn" data-copy="02 connect gemini --write" type="button">Copy</button></div>
      </div>
    </article>"#,
    );

    body.push_str(
        r#"  </section>
</main>
<script>
(function () {
  function esc(v) {
    return String(v ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
  }
  function bindCopy() {
    document.querySelectorAll('.copy-btn').forEach(btn => {
      if (btn.dataset.bound) return;
      btn.dataset.bound = '1';
      btn.addEventListener('click', async () => {
        try {
          await navigator.clipboard.writeText(btn.dataset.copy || '');
          const orig = btn.textContent;
          btn.textContent = 'Copied';
          setTimeout(() => { btn.textContent = orig; }, 1200);
        } catch (_e) {}
      });
    });
  }
  async function refresh() {
    try {
      const res = await fetch('/api/status.json', { cache: 'no-store' });
      if (!res.ok) return;
      const d = await res.json();
      const phase = d.index_phase || 'idle';
      const pill = document.getElementById('phase-pill');
      if (pill) pill.className = 'pill phase-' + (['idle','indexing','complete','stale'].includes(phase) ? phase : 'idle');
      const pt = document.getElementById('phase-text');
      if (pt) pt.textContent = 'Phase ' + phase;
      const kp = document.getElementById('kpi-phase');
      if (kp) kp.textContent = phase;
      const kr = document.getElementById('kpi-repos');
      if (kr) kr.textContent = String(d.watched_count ?? 0);
      const tokens = (d.token_counts || []).reduce((acc, r) => acc + (Number(r.prompt)||0) + (Number(r.completion)||0), 0);
      const kt = document.getElementById('kpi-tokens');
      if (kt) kt.textContent = String(tokens);
      const mems = d.memories || [];
      const pending = (d.approvals || []).filter(r => r.decision === 'pending' || r.decision === 'ask').length;
      const km = document.getElementById('kpi-mem');
      if (km) km.textContent = mems.length + ' / ' + pending;
      const sl = document.getElementById('status-line');
      if (sl) sl.textContent = 'Phase ' + phase + '. Watched repositories ' + (d.watched_count ?? 0) + '.';
      const setList = (id, cntId, items, emptyHtml, render) => {
        const el = document.getElementById(id);
        const ce = document.getElementById(cntId);
        if (ce) ce.textContent = String(items.length);
        if (!el) return;
        el.innerHTML = items.length ? items.map(render).join('') : '<li class="empty">' + emptyHtml + '</li>';
      };
      setList('list-agents', 'cnt-agents', d.agents || [],
        'No active agent sessions recorded yet. Connect a coding harness below to share context &amp; memory.',
        a => '<li class="item"><span class="mono">' + esc(a.id) + '</span><span> ' + esc(a.name) + '</span></li>');
      setList('list-tokens', 'cnt-tokens', d.token_counts || [],
        'No tool token telemetry yet. Tokens appear once MCP context calls run against a watched repo.',
        t => '<li class="item"><strong class="mono">' + esc(t.id) + '</strong><span class="mono"> prompt ' + esc(t.prompt) + ' completion ' + esc(t.completion) + '</span></li>');
      setList('list-approvals', 'cnt-approvals', d.approvals || [],
        'No pending or recorded desktop approvals.',
        r => '<li class="item"><span class="mono">' + esc(r.id) + ' </span><span class="badge ' + (r.decision==='allow'?'b-allow':r.decision==='deny'?'b-deny':'b-pending') + '">' + esc(r.decision) + '</span><span class="mono"> ' + esc(r.args_hash) + '</span></li>');
      setList('list-evidence', 'cnt-evidence', d.evidence || [],
        'No compiled evidence packages yet.',
        e => '<li class="item"><span class="mono">' + esc(e.id) + ' </span><span>' + esc(e.summary) + '</span></li>');
      const repos = d.watched_repos || [];
      const repEl = document.getElementById('list-repos');
      if (repEl) repEl.innerHTML = repos.length
        ? repos.map(p => '<li class="item"><span class="mono">' + esc(p) + '</span><span class="badge b-info">watched</span></li>').join('')
        : '<li class="empty">No repositories watched yet. Run <span class="mono">02 watch /path/to/repo</span> to build a live local AST + FTS5 + memory graph.</li>';
      const memEl = document.getElementById('list-memories');
      if (memEl) memEl.innerHTML = mems.map(m => '<li class="item"><div><strong class="mono">' + esc(m.id) + '</strong> <span>' + esc(m.claim) + '</span></div><div><span class="badge b-info">' + esc(m.kind) + '</span> <span class="badge ' + (m.status==='fresh'?'b-fresh':m.status==='invalidated'?'b-invalidated':'b-stale') + '">' + esc(m.status) + '</span> <span class="mono">' + esc(m.evidence_count) + ' ev</span></div></li>').join('');
      const cm = document.getElementById('cnt-memories');
      if (cm) cm.textContent = repos.length + ' repos · ' + mems.length + ' memories';
    } catch (_e) {}
  }
  bindCopy();
  const btn = document.getElementById('refresh-btn');
  if (btn) btn.addEventListener('click', refresh);
  setInterval(refresh, 4000);
})();
</script>
</body>
</html>"#,
    );
    body
}

fn escape(text: &str) -> String {
    text.replace('&', "&amp;")
        .replace('<', "&lt;")
        .replace('>', "&gt;")
        .replace('"', "&quot;")
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::{Read, Write};
    use std::os::unix::fs::PermissionsExt;
    use std::thread;

    #[test]
    fn dashboard_binary_listener_is_loopback() {
        let rejected = bind_dashboard("0.0.0.0:9").expect_err("public bind");
        assert!(rejected.to_string().contains("127.0.0.1"));
        assert!(bind_dashboard("[::1]:0").is_err());
        assert!(bind_dashboard("127.0.0.2:0").is_err());
        assert_eq!(LOOPBACK_ADDR, "127.0.0.1:8732");
        let listener = bind_dashboard("127.0.0.1:0").expect("loopback");
        let bound = listener.local_addr().expect("addr");
        assert_eq!(bound.ip(), IpAddr::V4(Ipv4Addr::LOCALHOST));
    }

    #[test]
    fn dashboard_page_reads_the_private_status_file() {
        let dir = tempfile::tempdir().expect("temp");
        let path = dir.path().join("status.json");
        fs::write(
            &path,
            r#"{"index_phase":"idle","watched_count":1,"agents":[{"id":"local","name":"02"}],"token_counts":[{"agent_id":"local","prompt":3,"completion":1}],"approvals":[{"id":"a1","decision":"allow","args_hash":"abcd"}],"evidence":[{"id":"e1","summary":"<fact>"}]}"#,
        )
        .expect("write");
        let mut permissions = fs::metadata(&path).expect("meta").permissions();
        permissions.set_mode(0o600);
        fs::set_permissions(&path, permissions).expect("mode");

        let page = render_page(&path);
        assert!(page.contains("<h2>Agents</h2>"));
        assert!(page.contains("<h2>Token counts</h2>"));
        assert!(page.contains("<h2>Approvals</h2>"));
        assert!(page.contains("<h2>Evidence</h2>"));
        assert!(page.contains("local"));
        assert!(page.contains("prompt 3"));
        assert!(page.contains("allow"));
        assert!(page.contains("&lt;fact&gt;"));
        assert!(!page.contains("<fact>"));

        let listener = bind_dashboard("127.0.0.1:0").expect("bind");
        let addr = listener.local_addr().expect("addr");
        let served = page.clone();
        let handle = thread::spawn(move || {
            let (mut stream, _) = listener.accept().expect("accept");
            let _ = read_request(&mut stream);
            write_response(&mut stream, 200, &served).expect("write");
        });
        let mut client = TcpStream::connect(addr).expect("connect");
        client
            .write_all(b"GET / HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
            .expect("request");
        let mut body = String::new();
        client.read_to_string(&mut body).expect("read");
        assert!(body.contains("Token counts"));
        assert!(body.contains("abcd"));
        handle.join().expect("server");

        permissions = fs::metadata(&path).expect("meta").permissions();
        permissions.set_mode(0o644);
        fs::set_permissions(&path, permissions).expect("mode");
        let loose = render_page(&path);
        assert!(loose.contains("status file is not private"));
        assert!(loose.contains("<h2>Agents</h2>"));
    }

    #[test]
    fn dashboard_page_escapes_watched_repos_and_includes_memory_section() {
        let dir = tempfile::tempdir().expect("temp");
        let path = dir.path().join("status.json");
        fs::write(&path, r#"{"index_phase":"complete","watched_count":1}"#).expect("write");
        let mut permissions = fs::metadata(&path).expect("meta").permissions();
        permissions.set_mode(0o600);
        fs::set_permissions(&path, permissions).expect("mode");
        fs::write(
            dir.path().join("watched_repos.json"),
            r#"{"repositories":["/home/user/<script>repo"]}"#,
        )
        .expect("watched");

        let page = render_page(&path);
        assert!(page.contains("Memory Layer"));
        assert!(page.contains("&lt;script&gt;repo"));
        assert!(!page.contains("<script>repo"));

        let status_json: Value =
            serde_json::from_str(&render_status_json(&path)).expect("valid json");
        assert_eq!(status_json["index_phase"], "complete");
        assert_eq!(status_json["watched_repos"][0], "/home/user/<script>repo");
    }
}
