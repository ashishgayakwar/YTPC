# YouTube Analytics Dashboard (Multi-Channel)

Local web dashboard + API server for pulling YouTube Analytics data across multiple channels and viewing it in a single UI.

## What To Deploy

Deploy these files/folders together:

- `dashboard_server.py`
- `youtube_analytics_dashboard_v2.html`
- `youtube_analytics_exporter.py`
- `channels.yaml`
- `client_secret.json`
- `token_*.json` (all channel tokens)
- `dashboard_channels.json` (optional but recommended)
- `youtube_analytics_export/`
- `youtube_analytics_export_channels/`

## Server Setup

```bash
cd /path/to/app
python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install pandas google-api-python-client google-auth-oauthlib google-auth-httplib2 google-auth
```

## Start Server

```bash
cd /path/to/app
PORT=8080 .venv/bin/python dashboard_server.py
```

Open:

- `http://<server-ip>:8080/youtube_analytics_dashboard_v2.html`

## Run In Background

```bash
cd /path/to/app
nohup env PORT=8080 .venv/bin/python dashboard_server.py > dashboard.log 2>&1 &
```

## OAuth / Authentication Notes

- Refresh and account-connect actions use Google OAuth.
- On headless servers, browser OAuth usually cannot complete directly.
- Recommended flow:
  1. Authenticate locally first to generate/update `token_*.json`.
  2. Copy token files to the server.
  3. Keep `client_secret.json` and `channels.yaml` in sync.

## How Refresh Works

- UI `Refresh Data` calls `POST /api/refresh`.
- Server runs:

```bash
python youtube_analytics_exporter.py --channels-config channels.yaml [--start-date YYYY-MM-DD --end-date YYYY-MM-DD]
```

- Per-channel CSVs are written in `youtube_analytics_export_channels/<slug>/`.
- Combined CSVs are written in `youtube_analytics_export/`.

## Common Issues

- `Missing Google API libraries in environment`:
  - install packages from **Server Setup**.
- `redirect_uri_mismatch` during OAuth:
  - check OAuth client type (`Desktop App`) and use correct `client_secret.json`.
- Empty data for some channels:
  - token/account may not have analytics data for selected dates, or channel has no data in that window.

