<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Foil Recordings</title>
{{!common_style}}
</head>
<body data-theme="zenburn">
<h1>🏃 Foil Recordings</h1>
<h2>Recordings</h2>
<table>
<thead><tr><th>File</th><th></th><th></th><th></th></tr></thead>
<tbody>
% if recordings:
%   for file_name in recordings:
<tr>
  <td><a href="/files/{{quote(file_name)}}">{{file_name}}</a></td>
  <td><a class="btn" href="/files/{{quote(file_name)}}">View</a></td>
  <td><a class="btn secondary" href="/download/{{quote(file_name)}}">Download</a></td>
  <td>{{!render_delete_form(f"/delete/{quote(file_name)}", confirm_message=f"Delete recording {file_name}?")}}</td>
</tr>
%   end
% else:
<tr><td colspan="4" class="empty">No recordings yet. Upload one below.</td></tr>
% end
</tbody>
</table>

<h2>Error reports</h2>
<table>
<thead><tr><th>File</th><th></th><th></th><th></th></tr></thead>
<tbody>
% if error_reports:
%   for file_name in error_reports:
<tr>
  <td><a href="/errors/{{quote(file_name)}}">{{file_name}}</a></td>
  <td><a class="btn" href="/errors/{{quote(file_name)}}">View</a></td>
  <td><a class="btn secondary" href="/download/error-report/{{quote(file_name)}}">Download</a></td>
  <td>{{!render_delete_form(f"/delete/error-report/{quote(file_name)}")}}</td>
</tr>
%   end
% else:
<tr><td colspan="4" class="empty">No error reports yet.</td></tr>
% end
</tbody>
</table>

<h2>Upload a recording</h2>
<form method="post" action="/upload" enctype="multipart/form-data">
  <input type="file" name="file" accept=".gpx.gz" required>
  <button type="submit">Upload</button>
</form>
<p class="note">Accepted filenames: <code>2026-05-11T10:00:05.gpx.gz</code>.</p>

<h2>Upload an error report</h2>
<form method="post" action="/upload/error-report" enctype="multipart/form-data">
  <input type="file" name="file" accept=".txt,text/plain" required>
  <button type="submit">Upload</button>
</form>
<p class="note">Accepted filenames: <code>2026-05-06T08:21:35-error.txt</code> (legacy <code>Foil-error-2026-05-06T08:21:35.txt</code> still accepted). Error reports are stored separately from recordings.</p>
</body>
</html>
