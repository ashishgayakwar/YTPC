#!/usr/bin/env python3

import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
CHANNELS_YAML = ROOT / "channels.yaml"
CLIENT_SECRET = ROOT / "client_secret.json"
PYTHON_BIN = ROOT / ".venv" / "bin" / "python"
SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]


def safe_slug(value):
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_") or "channel"


def parse_simple_yaml_value(value):
    text = value.strip()
    if not text:
        return ""
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        return text[1:-1]
    if text.lower() in {"true", "false"}:
        return text.lower() == "true"
    return text


def load_channels_config(path=CHANNELS_YAML):
    raw = Path(path).read_text(encoding="utf-8")
    channels = []
    current = None
    in_channels = False

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped == "channels:":
            in_channels = True
            continue
        if not in_channels:
            continue

        item_match = re.match(r"^\s*-\s*(.*)$", line)
        if item_match:
            if current:
                channels.append(current)
            current = {}
            tail = item_match.group(1).strip()
            if tail:
                kv = re.match(r"^([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", tail)
                if kv:
                    current[kv.group(1)] = parse_simple_yaml_value(kv.group(2))
            continue

        kv = re.match(r"^\s*([A-Za-z_][A-Za-z0-9_]*)\s*:\s*(.*)$", line)
        if kv and current is not None:
            current[kv.group(1)] = parse_simple_yaml_value(kv.group(2))

    if current:
        channels.append(current)
    return channels


def dump_channels_yaml(channels):
    lines = ["channels:"]
    ordered_keys = ["name", "slug", "client_secret", "token_file", "channel_id", "start_date", "end_date"]
    for channel in channels:
        lines.append(f"  - name: {channel.get('name', '')}")
        used = {"name"}
        for key in ordered_keys[1:]:
            value = channel.get(key)
            if value is None or value == "":
                continue
            lines.append(f"    {key}: {value}")
            used.add(key)
        for key in sorted(channel.keys()):
            if key in used:
                continue
            value = channel.get(key)
            if value is None or value == "":
                continue
            lines.append(f"    {key}: {value}")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def save_channels_config(channels, path=CHANNELS_YAML):
    Path(path).write_text(dump_channels_yaml(channels), encoding="utf-8")


def validate_date(value):
    if not value:
        return None
    try:
        datetime.strptime(value, "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"Invalid date format: {value}. Use YYYY-MM-DD")
    return value


def run_export(start_date=None, end_date=None):
    python_bin = str(PYTHON_BIN if PYTHON_BIN.exists() else sys.executable)
    cmd = [python_bin, "youtube_analytics_exporter.py", "--channels-config", "channels.yaml"]
    if start_date:
        cmd += ["--start-date", start_date]
    if end_date:
        cmd += ["--end-date", end_date]

    started = time.time()
    proc = subprocess.run(
        cmd,
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    duration = round(time.time() - started, 2)

    stdout_tail = "\n".join(proc.stdout.splitlines()[-80:])
    stderr_tail = "\n".join(proc.stderr.splitlines()[-80:])

    return {
        "ok": proc.returncode == 0,
        "returncode": proc.returncode,
        "durationSec": duration,
        "stdoutTail": stdout_tail,
        "stderrTail": stderr_tail,
    }


def create_unique_slug(base_slug, existing_slugs):
    slug = safe_slug(base_slug)
    if slug not in existing_slugs:
        return slug
    index = 2
    while f"{slug}_{index}" in existing_slugs:
        index += 1
    return f"{slug}_{index}"


def create_unique_token_file(base_name, existing_tokens):
    cleaned = safe_slug(base_name)
    candidate = f"token_{cleaned}.json"
    if candidate not in existing_tokens:
        return candidate
    index = 2
    while f"token_{cleaned}_{index}.json" in existing_tokens:
        index += 1
    return f"token_{cleaned}_{index}.json"


def authenticate_account_and_list_channels(token_file):
    try:
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except Exception as exc:
        raise RuntimeError("Missing Google API libraries in environment") from exc

    if not CLIENT_SECRET.exists():
        raise RuntimeError("client_secret.json not found in project root")

    flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_SECRET), SCOPES)
    creds = flow.run_local_server(port=0)
    token_path = ROOT / token_file
    token_path.write_text(creds.to_json(), encoding="utf-8")

    youtube = build("youtube", "v3", credentials=creds)
    channels = []
    page_token = None
    while True:
        response = youtube.channels().list(
            part="id,snippet",
            mine=True,
            maxResults=50,
            pageToken=page_token,
        ).execute()
        for item in response.get("items", []):
            channels.append(
                {
                    "channel_id": item.get("id"),
                    "name": item.get("snippet", {}).get("title", "Untitled Channel"),
                }
            )
        page_token = response.get("nextPageToken")
        if not page_token:
            break

    if not channels:
        raise RuntimeError("No channels were returned for this Google account")
    return channels


class DashboardHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args, directory=None, **kwargs):
        super().__init__(*args, directory=str(ROOT), **kwargs)

    def _send_json(self, status, payload):
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        body = self.rfile.read(length) if length > 0 else b"{}"
        try:
            return json.loads(body.decode("utf-8")) if body else {}
        except json.JSONDecodeError:
            raise ValueError("Invalid JSON payload")

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path == "/api/ping":
            self._send_json(200, {"ok": True, "service": "dashboard-server"})
            return
        if parsed.path == "/api/channels":
            try:
                channels = load_channels_config(CHANNELS_YAML)
                self._send_json(200, {"ok": True, "channels": channels})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return
        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)

        if parsed.path == "/api/accounts/connect":
            try:
                payload = self._read_json()
                label = str(payload.get("account_label", "")).strip() or "account"

                channels = load_channels_config(CHANNELS_YAML)
                existing_slugs = {str(ch.get("slug", "")) for ch in channels}
                existing_tokens = {str(ch.get("token_file", "")) for ch in channels}
                existing_channel_ids = {str(ch.get("channel_id", "")) for ch in channels}

                token_file = create_unique_token_file(label, existing_tokens)
                discovered = authenticate_account_and_list_channels(token_file)

                added = []
                skipped = []

                for discovered_channel in discovered:
                    channel_id = str(discovered_channel.get("channel_id", "")).strip()
                    channel_name = str(discovered_channel.get("name", "")).strip() or "Untitled Channel"
                    if not channel_id:
                        continue
                    if channel_id in existing_channel_ids:
                        skipped.append({"name": channel_name, "channel_id": channel_id, "reason": "already_exists"})
                        continue

                    slug = create_unique_slug(channel_name, existing_slugs)
                    existing_slugs.add(slug)
                    existing_channel_ids.add(channel_id)

                    entry = {
                        "name": channel_name,
                        "slug": slug,
                        "client_secret": "client_secret.json",
                        "token_file": token_file,
                        "channel_id": channel_id,
                    }
                    channels.append(entry)
                    added.append(entry)

                save_channels_config(channels, CHANNELS_YAML)

                self._send_json(
                    200,
                    {
                        "ok": True,
                        "token_file": token_file,
                        "added": added,
                        "skipped": skipped,
                        "message": f"Connected account. Added {len(added)} channel(s).",
                    },
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        if parsed.path == "/api/channels/add":
            try:
                payload = self._read_json()
                name = str(payload.get("name", "")).strip()
                if not name:
                    self._send_json(400, {"ok": False, "error": "Channel name is required"})
                    return

                channels = load_channels_config(CHANNELS_YAML)
                base_slug = safe_slug(payload.get("slug") or name)
                slug = base_slug
                taken_slugs = {str(ch.get("slug", "")) for ch in channels}
                counter = 2
                while slug in taken_slugs:
                    slug = f"{base_slug}_{counter}"
                    counter += 1

                token_file = str(payload.get("token_file", "")).strip() or f"token_{slug}.json"
                taken_tokens = {str(ch.get("token_file", "")) for ch in channels}
                if token_file in taken_tokens:
                    token_file = f"token_{slug}.json"

                entry = {
                    "name": name,
                    "slug": slug,
                    "client_secret": "client_secret.json",
                    "token_file": token_file,
                }

                channel_id = str(payload.get("channel_id", "")).strip()
                if channel_id:
                    entry["channel_id"] = channel_id

                channels.append(entry)
                save_channels_config(channels, CHANNELS_YAML)

                self._send_json(
                    200,
                    {
                        "ok": True,
                        "entry": entry,
                        "message": "Channel added. Authenticate this token on next refresh.",
                    },
                )
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        if parsed.path == "/api/refresh":
            try:
                payload = self._read_json()
                start_date = validate_date(str(payload.get("start_date", "")).strip())
                end_date = validate_date(str(payload.get("end_date", "")).strip())
                if start_date and end_date and start_date > end_date:
                    self._send_json(400, {"ok": False, "error": "start_date must be on or before end_date"})
                    return

                result = run_export(start_date=start_date, end_date=end_date)
                status = 200 if result["ok"] else 500
                self._send_json(status, result)
            except ValueError as exc:
                self._send_json(400, {"ok": False, "error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"ok": False, "error": str(exc)})
            return

        self._send_json(404, {"ok": False, "error": "Unknown endpoint"})


def main():
    port = int(os.environ.get("PORT", "8080"))
    server = ThreadingHTTPServer(("", port), DashboardHandler)
    print(f"Dashboard server running on http://127.0.0.1:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
