// foil-server — tiny Axum web server for storing and visualising Foil GPX recordings.
//
// Endpoints:
//   GET  /                   — file list + upload form
//   POST /upload             — multipart .gpx.gz upload
//   POST /upload/error-report — multipart error-report .txt upload
//   GET  /files/{name}       — interactive visualisation
//   GET  /download/{name}    — raw .gpx.gz download
//   GET  /api/data/{name}    — parsed recording as JSON
use axum::{
    Router,
    extract::{Multipart, Path, State},
    http::{HeaderMap, HeaderValue, StatusCode, header},
    response::{Html, IntoResponse, Json, Response},
    routing::{get, post},
};
use clap::Parser;
use std::{path::PathBuf, sync::Arc};
use tokio::fs;
use tracing::info;

mod gpx;

// ── CLI args ──────────────────────────────────────────────────────────────────

#[derive(Parser, Debug)]
#[command(name = "foil-server", about = "Foil GPX recording server")]
struct Args {
    /// Directory where uploaded files are stored
    #[arg(long, default_value = "./uploads")]
    uploads_dir: PathBuf,

    /// TCP port to listen on
    #[arg(long, default_value = "8080")]
    port: u16,
}

// ── App state ─────────────────────────────────────────────────────────────────

#[derive(Clone)]
struct AppState {
    uploads_dir: PathBuf,
    error_reports_dir: PathBuf,
}

// ── Main ──────────────────────────────────────────────────────────────────────

#[tokio::main]
async fn main() {
    tracing_subscriber::fmt()
        .with_env_filter(
            tracing_subscriber::EnvFilter::try_from_default_env()
                .unwrap_or_else(|_| "foil_server=info,tower_http=debug".into()),
        )
        .init();

    let args = Args::parse();
    let error_reports_dir = args.uploads_dir.join("error-reports");

    fs::create_dir_all(&args.uploads_dir)
        .await
        .expect("failed to create uploads directory");
    fs::create_dir_all(&error_reports_dir)
        .await
        .expect("failed to create error reports directory");

    // Resolve to an absolute path so the directory is always found regardless
    // of the working directory the process was started from.
    let uploads_dir = args
        .uploads_dir
        .canonicalize()
        .expect("failed to resolve uploads directory");
    let error_reports_dir = error_reports_dir
        .canonicalize()
        .expect("failed to resolve error reports directory");
    info!("Uploads directory: {}", uploads_dir.display());
    info!("Error reports directory: {}", error_reports_dir.display());

    let state = Arc::new(AppState {
        uploads_dir,
        error_reports_dir,
    });

    let app = Router::new()
        .route("/", get(index_handler))
        .route("/upload", post(upload_handler))
        .route("/upload/error-report", post(error_report_upload_handler))
        .route("/files/:name", get(vis_handler))
        .route("/download/:name", get(download_handler))
        .route("/api/data/:name", get(data_handler))
        .with_state(state);

    let port = args.port;
    let listener = tokio::net::TcpListener::bind(format!("0.0.0.0:{port}"))
        .await
        .unwrap_or_else(|e| panic!("Could not bind to port {port}: {e}"));

    // Print 127.0.0.1 explicitly — "localhost" resolves to ::1 on many systems
    // and browsers won't fall back to IPv4 the way curl does.
    info!("Foil server listening on http://127.0.0.1:{port}");
    axum::serve(listener, app).await.unwrap();
}

// ── Handlers ──────────────────────────────────────────────────────────────────

async fn index_handler(State(state): State<Arc<AppState>>) -> impl IntoResponse {
    let files = list_files(&state.uploads_dir).await;
    Html(render_index(&files))
}

async fn upload_handler(
    State(state): State<Arc<AppState>>,
    multipart: Multipart,
) -> impl IntoResponse {
    save_upload(
        multipart,
        &state.uploads_dir,
        "upload.gpx.gz",
        "Only .gpx.gz files accepted",
        "recording",
        |name| name.ends_with(".gpx.gz"),
    )
    .await
}

async fn error_report_upload_handler(
    State(state): State<Arc<AppState>>,
    multipart: Multipart,
) -> impl IntoResponse {
    save_upload(
        multipart,
        &state.error_reports_dir,
        "1970-01-01T00:00:00-error.txt",
        "Only timestamp-leading or legacy Foil error report .txt files accepted",
        "error report",
        is_error_report_file_name,
    )
    .await
}

fn is_error_report_file_name(name: &str) -> bool {
    is_timestamp_leading_error_report_file_name(name) || is_legacy_error_report_file_name(name)
}

fn is_timestamp_leading_error_report_file_name(name: &str) -> bool {
    name.strip_suffix("-error.txt")
        .map(is_iso_file_timestamp)
        .unwrap_or(false)
}

fn is_legacy_error_report_file_name(name: &str) -> bool {
    name.strip_prefix("Foil-error-")
        .and_then(|suffix| suffix.strip_suffix(".txt"))
        .map(is_iso_file_timestamp)
        .unwrap_or(false)
}

fn is_iso_file_timestamp(value: &str) -> bool {
    let bytes = value.as_bytes();
    if bytes.len() != 19 {
        return false;
    }

    bytes.iter().enumerate().all(|(index, byte)| match index {
        4 | 7 => *byte == b'-',
        10 => *byte == b'T',
        13 | 16 => *byte == b':',
        _ => byte.is_ascii_digit(),
    })
}

async fn vis_handler(
    State(state): State<Arc<AppState>>,
    Path(name): Path<String>,
) -> impl IntoResponse {
    let path = state.uploads_dir.join(&name);
    if !path.exists() {
        return (StatusCode::NOT_FOUND, "File not found").into_response();
    }
    Html(render_vis_page(&name)).into_response()
}

async fn download_handler(
    State(state): State<Arc<AppState>>,
    Path(name): Path<String>,
) -> impl IntoResponse {
    let path = state.uploads_dir.join(&name);
    match fs::read(&path).await {
        Ok(bytes) => {
            let mut headers = HeaderMap::new();
            headers.insert(
                header::CONTENT_TYPE,
                HeaderValue::from_static("application/gzip"),
            );
            headers.insert(
                header::CONTENT_DISPOSITION,
                HeaderValue::from_str(&format!("attachment; filename=\"{name}\"")).unwrap(),
            );
            (headers, bytes).into_response()
        }
        Err(_) => (StatusCode::NOT_FOUND, "File not found").into_response(),
    }
}

async fn data_handler(State(state): State<Arc<AppState>>, Path(name): Path<String>) -> Response {
    let path = state.uploads_dir.join(&name);
    let bytes = match fs::read(&path).await {
        Ok(b) => b,
        Err(_) => return (StatusCode::NOT_FOUND, "File not found").into_response(),
    };
    match gpx::parse_gpx_gz(&bytes) {
        Ok(rec) => Json(rec).into_response(),
        Err(e) => (
            StatusCode::INTERNAL_SERVER_ERROR,
            format!("Parse error: {e}"),
        )
            .into_response(),
    }
}

async fn save_upload<F>(
    mut multipart: Multipart,
    destination_dir: &PathBuf,
    fallback_name: &str,
    invalid_message: &'static str,
    upload_label: &'static str,
    is_valid_name: F,
) -> Response
where
    F: Fn(&str) -> bool,
{
    while let Ok(Some(field)) = multipart.next_field().await {
        let raw_name = field
            .file_name()
            .map(|s| s.to_string())
            .unwrap_or_else(|| fallback_name.to_string());

        // Sanitise: keep only the filename component
        let safe_name = PathBuf::from(&raw_name)
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or(fallback_name)
            .to_string();

        if !is_valid_name(&safe_name) {
            return (StatusCode::BAD_REQUEST, invalid_message).into_response();
        }

        let dest = destination_dir.join(&safe_name);

        match field.bytes().await {
            Ok(bytes) => {
                if let Err(e) = fs::write(&dest, &bytes).await {
                    return (
                        StatusCode::INTERNAL_SERVER_ERROR,
                        format!("Write failed: {e}"),
                    )
                        .into_response();
                }
                info!(
                    "Uploaded {upload_label} {} ({} bytes)",
                    safe_name,
                    bytes.len()
                );
                return (StatusCode::SEE_OTHER, [(header::LOCATION, "/")], "").into_response();
            }
            Err(e) => {
                return (
                    StatusCode::BAD_REQUEST,
                    format!("Failed to read upload: {e}"),
                )
                    .into_response();
            }
        }
    }

    (StatusCode::BAD_REQUEST, "No file field found").into_response()
}

// ── File listing ──────────────────────────────────────────────────────────────

async fn list_files(dir: &PathBuf) -> Vec<String> {
    let mut names = Vec::new();
    if let Ok(mut entries) = fs::read_dir(dir).await {
        while let Ok(Some(entry)) = entries.next_entry().await {
            let fname = entry.file_name();
            let s = fname.to_string_lossy();
            if s.ends_with(".gpx.gz") {
                names.push(s.to_string());
            }
        }
    }
    names.sort();
    names.reverse(); // newest first (lexicographic desc works for Foil-YYYYMMDD-… names)
    names
}

// ── HTML rendering ────────────────────────────────────────────────────────────

fn render_index(files: &[String]) -> String {
    let rows: String = if files.is_empty() {
        "<tr><td colspan=\"3\" class=\"empty\">No recordings yet. Upload one below.</td></tr>"
            .to_string()
    } else {
        files
            .iter()
            .map(|f| {
                format!(
                    r#"<tr>
  <td><a href="/files/{f}">{f}</a></td>
  <td><a class="btn" href="/files/{f}">View</a></td>
  <td><a class="btn secondary" href="/download/{f}">Download</a></td>
</tr>"#
                )
            })
            .collect::<Vec<_>>()
            .join("\n")
    };

    format!(
        r#"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Foil Recordings</title>
{COMMON_STYLE}
</head>
<body>
<h1>🏃 Foil Recordings</h1>
<table>
<thead><tr><th>File</th><th></th><th></th></tr></thead>
<tbody>{rows}</tbody>
</table>

<h2>Upload a recording</h2>
<form method="post" action="/upload" enctype="multipart/form-data">
  <input type="file" name="file" accept=".gpx.gz" required>
  <button type="submit">Upload</button>
</form>

<h2>Upload an error report</h2>
<form method="post" action="/upload/error-report" enctype="multipart/form-data">
  <input type="file" name="file" accept=".txt,text/plain" required>
  <button type="submit">Upload</button>
</form>
<p style="color:#888">Accepted filenames: <code>2026-05-06T08:21:35-error.txt</code> (legacy <code>Foil-error-2026-05-06T08:21:35.txt</code> still accepted). Error reports are stored separately from recordings.</p>
</body>
</html>"#
    )
}

fn render_vis_page(name: &str) -> String {
    format!(
        r#"<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{name}</title>
{COMMON_STYLE}
<style>{UPLOT_CSS}</style>
<style>
/* Dark-theme overrides for uPlot */
.uplot {{ width: 100% !important; }}
.u-over  {{ background: transparent !important; }}
.u-under {{ background: #1a1a1a !important; }}
.u-legend {{ background: transparent; color: #c9d1d9; font-size: 0.78em; }}
.u-legend .u-marker {{ width: 10px; height: 2px; }}
.panel {{ margin-bottom: 8px; }}
.panel-title {{ font-size: 0.78em; color: #888; margin: 0 0 2px 6px; }}
.loading {{ color: #888; padding: 2em; text-align: center; }}
#ref-bar {{ font-size: 0.8em; color: #aaa; padding: 2px 0 8px; min-height: 1.2em; }}
</style>
</head>
<body>
<h1 style="font-size:1em;word-break:break-all">{name}</h1>
<p><a href="/">← All recordings</a> &nbsp;|&nbsp; <a href="/download/{name}">Download</a></p>
<div id="ref-bar">Click any chart to set reference time</div>
<div id="charts"><p class="loading">Loading data…</p></div>

{UPLOT_JS}
<script>
(async () => {{
  const resp = await fetch('/api/data/{name}');
  if (!resp.ok) {{
    document.getElementById('charts').innerHTML = '<p style="color:red">Failed to load data.</p>';
    return;
  }}
  const d = await resp.json();

  const container = document.getElementById('charts');
  container.innerHTML = '';

  let refTimeS = null; // reference timestamp in seconds (uPlot x unit)

  // Shared x-range for linked zoom/pan
  let sharedRange = null;

  const charts = [];

  function fmtHMS(s) {{
    const d = new Date(s * 1000);
    const hh = String(d.getUTCHours()).padStart(2, '0');
    const mm = String(d.getUTCMinutes()).padStart(2, '0');
    const ss = String(d.getUTCSeconds()).padStart(2, '0');
    const ms = String(d.getUTCMilliseconds()).padStart(3, '0');
    return `${{hh}}:${{mm}}:${{ss}}.${{ms}}`;
  }}

  function fmtDelta(s) {{
    if (refTimeS === null) return '–';
    const diff = s - refTimeS;
    const sign = diff >= 0 ? '+' : '-';
    const abs  = Math.abs(diff);
    const ms   = Math.round(abs * 1000) % 1000;
    const sec  = Math.floor(abs) % 60;
    const min  = Math.floor(abs / 60);
    return `${{sign}}${{min}}:${{String(sec).padStart(2,'0')}}.${{String(ms).padStart(3,'0')}}`;
  }}

  function makeChart(title, color, lineWidth, xs, ys) {{
    if (!xs || xs.length === 0) return;

    const wrap = document.createElement('div');
    wrap.className = 'panel';
    const lbl = document.createElement('div');
    lbl.className = 'panel-title';
    lbl.textContent = title;
    wrap.appendChild(lbl);
    container.appendChild(wrap);

    const rangeKw = sharedRange ? {{ min: sharedRange[0], max: sharedRange[1] }} : {{}};

    const u = new uPlot({{
      width:  container.clientWidth || (window.innerWidth - 40),
      height: 200,
      cursor: {{ sync: {{ key: 'foil' }} }},
      scales: {{ x: {{ time: false, ...rangeKw }} }},
      axes: [
        {{
          values: (_u, ticks) => ticks.map(fmtHMS),
          size: 70,
          stroke: '#888',
          ticks:  {{ stroke: '#444', size: 4 }},
          grid:   {{ stroke: '#2a2a2a', width: 1 }},
        }},
        {{
          size:   65,
          stroke: '#888',
          ticks:  {{ stroke: '#444', size: 4 }},
          grid:   {{ stroke: '#2a2a2a', width: 1 }},
        }},
      ],
      series: [
        {{
          label: 'time',
          value: (_u, v) => v == null ? '–' : `${{fmtHMS(v)}}  Δ${{fmtDelta(v)}}`,
        }},
        {{
          label: title,
          stroke: color,
          width: lineWidth,
          value: (_u, v) => v == null ? '–' : v.toFixed(3),
        }},
      ],
    }}, [xs, ys], wrap);

    // Capture shared range from the first chart
    if (!sharedRange) {{
      sharedRange = [xs[0], xs[xs.length - 1]];
    }}

    // Click → set reference time
    wrap.addEventListener('click', () => {{
      const idx = u.cursor.idx;
      if (idx != null && xs[idx] != null) {{
        refTimeS = xs[idx];
        document.getElementById('ref-bar').textContent =
          `Reference: ${{fmtHMS(refTimeS)}}  (hover shows Δt from here)`;
        // Force tooltip redraw on all charts
        charts.forEach(c => c.redraw());
      }}
    }});

    charts.push(u);
    return u;
  }}

  function makeMultiChart(title, seriesDefs, xs, ysArrays) {{
    if (!xs || xs.length === 0) return;

    const wrap = document.createElement('div');
    wrap.className = 'panel';
    const lbl = document.createElement('div');
    lbl.className = 'panel-title';
    lbl.textContent = title;
    wrap.appendChild(lbl);
    container.appendChild(wrap);

    const rangeKw = sharedRange ? {{ min: sharedRange[0], max: sharedRange[1] }} : {{}};

    const u = new uPlot({{
      width:  container.clientWidth || (window.innerWidth - 40),
      height: 200,
      cursor: {{ sync: {{ key: 'foil' }} }},
      scales: {{ x: {{ time: false, ...rangeKw }} }},
      axes: [
        {{
          values: (_u, ticks) => ticks.map(fmtHMS),
          size: 70,
          stroke: '#888',
          ticks:  {{ stroke: '#444', size: 4 }},
          grid:   {{ stroke: '#2a2a2a', width: 1 }},
        }},
        {{
          size:   65,
          stroke: '#888',
          ticks:  {{ stroke: '#444', size: 4 }},
          grid:   {{ stroke: '#2a2a2a', width: 1 }},
        }},
      ],
      series: [
        {{
          label: 'time',
          value: (_u, v) => v == null ? '–' : `${{fmtHMS(v)}}  Δ${{fmtDelta(v)}}`,
        }},
        ...seriesDefs.map(s => ({{
          label: s.label,
          stroke: s.color,
          width: s.lineWidth,
          value: (_u, v) => v == null ? '–' : v.toFixed(3),
        }})),
      ],
    }}, [xs, ...ysArrays], wrap);

    if (!sharedRange) {{
      sharedRange = [xs[0], xs[xs.length - 1]];
    }}

    wrap.addEventListener('click', () => {{
      const idx = u.cursor.idx;
      if (idx != null && xs[idx] != null) {{
        refTimeS = xs[idx];
        document.getElementById('ref-bar').textContent =
          `Reference: ${{fmtHMS(refTimeS)}}  (hover shows Δt from here)`;
        charts.forEach(c => c.redraw());
      }}
    }});

    charts.push(u);
    return u;
  }}

  // Convert ms → seconds (uPlot x unit)
  const ms2s = arr => arr.map(v => v / 1000);

  // ── Speed ────────────────────────────────────────────────────────────────
  if (d.locations && d.locations.length > 0) {{
    makeChart('Speed (km/h)', 'steelblue', 1.5,
      ms2s(d.locations.map(l => l.time_ms)),
      d.locations.map(l => l.speed_kmh));

    const withEle = d.locations.filter(l => l.ele != null);
    if (withEle.length > 0) {{
      makeChart('Altitude (m)', 'saddlebrown', 1.5,
        ms2s(withEle.map(l => l.time_ms)),
        withEle.map(l => l.ele));
    }}
  }}

  // ── Heart Rate ───────────────────────────────────────────────────────────
  if (d.heart_rates && d.heart_rates.length > 0) {{
    makeChart('Heart Rate (bpm)', 'crimson', 1.5,
      ms2s(d.heart_rates.map(r => r.time_ms)),
      d.heart_rates.map(r => r.bpm));
  }}

  // ── Acceleration ─────────────────────────────────────────────────────────
  if (d.accelerations && d.accelerations.length > 0) {{
    const t = ms2s(d.accelerations.map(a => a.time_ms));
    makeMultiChart('Acceleration (g)', [
      {{ label: 'X', color: 'steelblue',  lineWidth: 0.8 }},
      {{ label: 'Y', color: 'darkorange', lineWidth: 0.8 }},
      {{ label: 'Z', color: 'seagreen',   lineWidth: 0.8 }},
    ], t, [
      d.accelerations.map(a => a.x),
      d.accelerations.map(a => a.y),
      d.accelerations.map(a => a.z),
    ]);
    makeChart('|a| (g)',     'mediumpurple', 0.8, t, d.accelerations.map(a => a.mag));

    if (d.rms_times_ms && d.rms_times_ms.length > 0) {{
      makeChart('RMS ≈0.5 s (g)', 'darkcyan', 1.5,
        ms2s(d.rms_times_ms), d.rms_values);
    }}
  }}

  if (charts.length === 0) {{
    container.innerHTML = '<p style="color:#888">No plottable data in this file.</p>';
    return;
  }}

  // Resize all charts together
  window.addEventListener('resize', () => {{
    const w = container.clientWidth || (window.innerWidth - 40);
    charts.forEach(c => c.setSize({{ width: w, height: 200 }}));
  }});
}})();
</script>
</body>
</html>"#
    )
}

// ── Embedded assets ───────────────────────────────────────────────────────────

const COMMON_STYLE: &str = r#"<style>
*{box-sizing:border-box}
body{font-family:system-ui,sans-serif;margin:0;padding:16px 20px;background:#0f0f0f;color:#e0e0e0}
h1,h2{margin:0 0 12px}
h2{font-size:1em;color:#aaa;margin-top:24px}
table{width:100%;border-collapse:collapse;margin-bottom:16px}
th,td{text-align:left;padding:6px 8px;border-bottom:1px solid #2a2a2a}
th{font-size:0.8em;color:#888}
.empty{color:#666;font-style:italic}
a{color:#58a6ff}
a:hover{text-decoration:none}
.btn{display:inline-block;padding:3px 10px;border-radius:4px;background:#1f6feb;color:#fff;text-decoration:none;font-size:0.85em}
.btn:hover{background:#388bfd}
.btn.secondary{background:#21262d;color:#c9d1d9}
.btn.secondary:hover{background:#30363d}
form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
input[type=file]{color:#e0e0e0}
button{padding:6px 14px;background:#1f6feb;color:#fff;border:none;border-radius:4px;cursor:pointer}
button:hover{background:#388bfd}
</style>"#;

// uPlot v1.6.31 — minified JS and CSS bundled so the server needs no external deps.
// Source: https://github.com/leeoniya/uPlot  (MIT licence)
const UPLOT_CSS: &str = include_str!("../assets/uplot.min.css");
const UPLOT_JS: &str = include_str!("../assets/uplot.iife.min.js.html");
