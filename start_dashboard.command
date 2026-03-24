#!/bin/bash
# Double-click this file to launch the YouTube Analytics Dashboard
cd "$(dirname "$0")"
echo "Starting YouTube Analytics Dashboard..."
echo "Opening http://localhost:8080/youtube_analytics_dashboard_v2.html"
echo "Press Ctrl+C to stop the server."
echo ""
open "http://localhost:8080/youtube_analytics_dashboard_v2.html"
python3 -m http.server 8080
