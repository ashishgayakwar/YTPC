#!/bin/bash
# Double-click this file to launch the YouTube Analytics Dashboard
cd "$(dirname "$0")"
echo "Starting YouTube Analytics Dashboard..."
echo "Opening http://localhost:8080/youtube_analytics_dashboard_v2.html"
echo "Press Ctrl+C to stop the server."
echo ""
open "http://localhost:8080/youtube_analytics_dashboard_v2.html"
if [ -x ".venv/bin/python" ]; then
  .venv/bin/python dashboard_server.py
else
  python3 dashboard_server.py
fi
