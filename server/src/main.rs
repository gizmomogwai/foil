// foil-server — tiny Axum web server for storing and visualising Foil GPX recordings.
//
// Endpoints:
//   GET  /                   — file list + upload form
//   POST /upload             — multipart .gpx.gz upload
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
use std::{
    path::PathBuf,
    sync::Arc,
};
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

    fs::create_dir_all(&args.uploads_dir)
        .await
        .expect("failed to create uploads directory");

    let state = Arc::new(AppState { uploads_dir: args.uploads_dir });

    let app = Router::new()
        .route("/", get(index_handler))
        .route("/upload", post(upload_handler))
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
    mut multipart: Multipart,
) -> impl IntoResponse {
    while let Ok(Some(field)) = multipart.next_field().await {
        let name = field
            .file_name()
            .map(|s| s.to_string())
            .unwrap_or_else(|| "upload.gpx.gz".to_string());

        if !name.ends_with(".gpx.gz") {
            return (StatusCode::BAD_REQUEST, "Only .gpx.gz files accepted").into_response();
        }

        // Sanitise: keep only the filename component
        let safe_name = PathBuf::from(&name)
            .file_name()
            .and_then(|n| n.to_str())
            .unwrap_or("upload.gpx.gz")
            .to_string();

        let dest = state.uploads_dir.join(&safe_name);

        match field.bytes().await {
            Ok(bytes) => {
                if let Err(e) = fs::write(&dest, &bytes).await {
                    return (
                        StatusCode::INTERNAL_SERVER_ERROR,
                        format!("Write failed: {e}"),
                    )
                        .into_response();
                }
                info!("Uploaded {} ({} bytes)", safe_name, bytes.len());
                return (
                    StatusCode::SEE_OTHER,
                    [(header::LOCATION, "/")],
                    "",
                )
                    .into_response();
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

async fn data_handler(
    State(state): State<Arc<AppState>>,
    Path(name): Path<String>,
) -> Response {
    let path = state.uploads_dir.join(&name);
    let bytes = match fs::read(&path).await {
        Ok(b) => b,
        Err(_) => return (StatusCode::NOT_FOUND, "File not found").into_response(),
    };
    match gpx::parse_gpx_gz(&bytes) {
        Ok(rec) => Json(rec).into_response(),
        Err(e) => (StatusCode::INTERNAL_SERVER_ERROR, format!("Parse error: {e}")).into_response(),
    }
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
<style>
#ref-bar{{font-size:0.8em;color:#aaa;padding:4px 0 10px;min-height:1.4em}}
.loading{{color:#888;padding:2em;text-align:center}}
</style>
</head>
<body>
<h1 style="font-size:1em;word-break:break-all">{name}</h1>
<p><a href="/">← All recordings</a> &nbsp;|&nbsp; <a href="/download/{name}">Download</a></p>
<div id="ref-bar">Click any chart to set reference time</div>
<div id="charts"><p class="loading">Loading data…</p></div>

{PLOTLY_JS}
<script>
(async () => {{
  const resp = await fetch('/api/data/{name}');
  if (!resp.ok) {{ document.getElementById('charts').innerHTML = '<p style="color:red">Failed to load data.</p>'; return; }}
  const d = await resp.json();

  const container = document.getElementById('charts');
  container.innerHTML = '';

  // Build panel list: {{ title, ylabel, x: [...dates], y: [...numbers], color, width }}
  const panels = [];

  const ms2date = ms => new Date(ms);

  if (d.locations && d.locations.length > 0) {{
    panels.push({{
      title: 'Speed', ylabel: 'km/h',
      x: d.locations.map(l => ms2date(l.time_ms)),
      y: d.locations.map(l => l.speed_kmh),
      color: 'steelblue', width: 1.5,
    }});
    const withEle = d.locations.filter(l => l.ele != null);
    if (withEle.length > 0) {{
      panels.push({{
        title: 'Altitude', ylabel: 'm',
        x: withEle.map(l => ms2date(l.time_ms)),
        y: withEle.map(l => l.ele),
        color: 'saddlebrown', width: 1.5,
      }});
    }}
  }}

  if (d.heart_rates && d.heart_rates.length > 0) {{
    panels.push({{
      title: 'Heart Rate', ylabel: 'bpm',
      x: d.heart_rates.map(r => ms2date(r.time_ms)),
      y: d.heart_rates.map(r => r.bpm),
      color: 'crimson', width: 1.5, markers: true,
    }});
  }}

  if (d.accelerations && d.accelerations.length > 0) {{
    const ax = d.accelerations.map(a => ms2date(a.time_ms));
    for (const [key, color, label] of [
      ['x','steelblue','Acceleration X'],
      ['y','darkorange','Acceleration Y'],
      ['z','seagreen','Acceleration Z'],
    ]) {{
      panels.push({{ title: label, ylabel: 'g', x: ax, y: d.accelerations.map(a => a[key]), color, width: 0.8 }});
    }}
    panels.push({{
      title: 'Acceleration |a|', ylabel: 'g',
      x: ax, y: d.accelerations.map(a => a.mag),
      color: 'mediumpurple', width: 0.8,
    }});
    if (d.rms_times_ms && d.rms_times_ms.length > 0) {{
      panels.push({{
        title: 'RMS ≈0.5 s', ylabel: 'g',
        x: d.rms_times_ms.map(ms2date), y: d.rms_values,
        color: 'darkcyan', width: 1.5,
      }});
    }}
  }}

  if (panels.length === 0) {{
    container.innerHTML = '<p style="color:#888">No plottable data in this file.</p>';
    return;
  }}

  const N = panels.length;
  const PANEL_H = 220;
  const GAP = 0.025;
  const usable = 1 - GAP * (N - 1);
  const rowH = usable / N;

  const traces = [];
  const layout = {{
    height: N * PANEL_H,
    hovermode: 'x unified',
    showlegend: false,
    margin: {{ l: 60, r: 20, t: 20, b: 40 }},
    paper_bgcolor: '#0f0f0f',
    plot_bgcolor: '#1a1a1a',
    font: {{ color: '#e0e0e0', size: 11 }},
  }};

  panels.forEach((p, i) => {{
    const ax = i === 0 ? '' : `${{i + 1}}`;
    const yTop = 1 - i * (rowH + GAP);
    const yBot = yTop - rowH;

    layout[`xaxis${{ax}}`] = {{
      domain: [0, 1],
      anchor: `y${{ax}}`,
      gridcolor: '#2a2a2a',
      zerolinecolor: '#444',
      tickfont: {{ size: 10 }},
      ...(i > 0 ? {{ matches: 'x', showticklabels: i === N - 1 }} : {{}}),
    }};
    layout[`yaxis${{ax}}`] = {{
      domain: [yBot, yTop],
      anchor: `x${{ax}}`,
      title: {{ text: p.ylabel, font: {{ size: 10 }} }},
      gridcolor: '#2a2a2a',
      zerolinecolor: '#444',
      tickfont: {{ size: 10 }},
    }};

    // Panel title as annotation
    layout.annotations = layout.annotations || [];
    layout.annotations.push({{
      text: p.title,
      xref: 'paper', yref: 'paper',
      x: 0.01, y: yTop - 0.005,
      xanchor: 'left', yanchor: 'top',
      showarrow: false,
      font: {{ size: 10, color: '#888' }},
    }});

    traces.push({{
      x: p.x, y: p.y,
      type: 'scatter',
      mode: p.markers ? 'lines+markers' : 'lines',
      marker: {{ size: 4, color: p.color }},
      line: {{ color: p.color, width: p.width }},
      xaxis: `x${{ax}}`,
      yaxis: `y${{ax}}`,
      hovertemplate: `%{{x|%H:%M:%S.%L}}<br>%{{y:.3f}} ${{p.ylabel}}<extra>${{p.title}}</extra>`,
    }});
  }});

  // Reference-time vertical line (shape, initially hidden)
  layout.shapes = [{{
    type: 'line', xref: 'x', yref: 'paper',
    x0: panels[0].x[0], x1: panels[0].x[0],
    y0: 0, y1: 1,
    line: {{ color: 'tomato', dash: 'dash', width: 1.5 }},
    visible: false,
  }}];

  const config = {{
    responsive: true,
    displayModeBar: true,
    modeBarButtonsToRemove: ['lasso2d', 'select2d'],
  }};

  Plotly.newPlot(container, traces, layout, config);

  // Click → set reference time marker
  container.on('plotly_click', evt => {{
    if (!evt.points || !evt.points.length) return;
    const pt = evt.points[0];
    const refDate = new Date(pt.x);
    const refBar = document.getElementById('ref-bar');

    Plotly.relayout(container, {{
      'shapes[0].x0': pt.x,
      'shapes[0].x1': pt.x,
      'shapes[0].visible': true,
    }});

    refBar.textContent = `Reference: ${{refDate.toISOString().replace('T',' ').slice(0,23)}}  (click another point to measure Δt)`;
    container._refTime = refDate.getTime();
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

// Plotly.js v2.35.2 — minified, bundled so the server has no external deps.
// Source: https://plotly.com/javascript/  (MIT licence)
const PLOTLY_JS: &str = include_str!("../assets/plotly.min.js.html");
