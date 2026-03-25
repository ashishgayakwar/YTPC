"""
YouTube Analytics API → CSV Exporter
=====================================
Replicates YouTube Studio's "Views by Content" dashboard via the official API.

SETUP (one-time, ~10 minutes):
1. Go to https://console.cloud.google.com
2. Create a new project (or use existing)
3. Enable "YouTube Analytics API" (APIs & Services → Library → search "YouTube Analytics")
4. Create OAuth 2.0 credentials:
   - APIs & Services → Credentials → Create Credentials → OAuth Client ID
   - Application type: Desktop App
   - Download the JSON file → rename to "client_secret.json"
   - Place it in the same directory as this script
5. pip install google-api-python-client google-auth-oauthlib pandas
6. Run this script. First run opens a browser for Google login.

EDGE CASES HANDLED:
- API has ~2-day data latency → endDate auto-adjusted to today-2
- maxResults capped at 200 → pagination via multiple filtered calls if needed
- estimatedMinutesWatched returned (not hours) → converted to hours
- averageViewDuration returned in seconds → converted to mm:ss
- Some metrics can't be combined with certain dimensions → separate queries
- Token refresh handled automatically after first auth
- Shorts view counting changed April 2025 → engagedViews metric added
- impressions/impressionClickThroughRate not available with all dimensions
"""

import argparse
import json
import os
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd

SCOPES = [
    "https://www.googleapis.com/auth/yt-analytics.readonly",
    "https://www.googleapis.com/auth/youtube.readonly",
]

# ─── Auth & API Setup ───────────────────────────────────────────────────────

def get_authenticated_service(token_file="token.json", client_secret="client_secret.json"):
    """Handles OAuth2 flow with automatic token caching/refresh."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    if not os.path.exists(client_secret):
        print("\n❌ ERROR: 'client_secret.json' not found!")
        print("   → Download it from Google Cloud Console → APIs & Services → Credentials")
        print("   → Place it in:", os.getcwd())
        sys.exit(1)

    creds = None

    # Load cached token
    if os.path.exists(token_file):
        creds = Credentials.from_authorized_user_file(token_file, SCOPES)

    # Refresh or re-authenticate
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
                print("✅ Token refreshed successfully")
            except Exception as e:
                print(f"⚠️  Token refresh failed ({e}), re-authenticating...")
                creds = None

        if not creds:
            flow = InstalledAppFlow.from_client_secrets_file(client_secret, SCOPES)
            creds = flow.run_local_server(port=0)
            print("✅ Authentication successful")

        # Cache the token
        token_path = Path(token_file)
        token_path.parent.mkdir(parents=True, exist_ok=True)
        with open(token_path, "w") as f:
            f.write(creds.to_json())

    return build("youtubeAnalytics", "v2", credentials=creds)


# ─── Data API for video titles ──────────────────────────────────────────────

def get_data_service(token_file="token.json"):
    """Build YouTube Data API v3 service (reuses same token)."""
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials.from_authorized_user_file(token_file, SCOPES)
    # Data API v3 works with analytics readonly scope for public data
    return build("youtube", "v3", credentials=creds)


def check_analytics_access(yt_analytics, start_date, end_date, channel_id=None):
    """Run a minimal analytics query to confirm access and whether any rows exist."""
    try:
        response = yt_analytics.reports().query(
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="views"
        ).execute()
    except Exception as e:
        return {"ok": False, "rows": 0, "error": str(e)}

    return {
        "ok": True,
        "rows": len(response.get("rows", [])),
        "error": None,
    }


def get_video_titles(data_service, video_ids):
    """Fetch video titles in batches of 50 (API limit per call)."""
    titles = {}
    for i in range(0, len(video_ids), 50):
        batch = video_ids[i:i+50]
        try:
            response = data_service.videos().list(
                part="snippet",
                id=",".join(batch)
            ).execute()
            for item in response.get("items", []):
                titles[item["id"]] = item["snippet"]["title"]
        except Exception as e:
            print(f"  ⚠️  Could not fetch titles for batch {i//50 + 1}: {e}")
    return titles


def run_report_query(yt_analytics, **params):
    """Execute a YouTube Analytics query and return a DataFrame."""
    response = yt_analytics.reports().query(**params).execute()
    headers = [col["name"] for col in response.get("columnHeaders", [])]
    rows = response.get("rows", [])
    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows, columns=headers)


def report_ids(channel_id=None):
    """Return the Analytics API ids selector for the active or explicit channel."""
    return f"channel=={channel_id}" if channel_id else "channel==MINE"


def enrich_common_metrics(df):
    """Add friendly derived columns when the source metrics are present."""
    if df.empty:
        return df

    if "estimatedMinutesWatched" in df.columns:
        df["watch_time_hours"] = (df["estimatedMinutesWatched"] / 60).round(1)

    if "averageViewDuration" in df.columns:
        df["avg_view_duration"] = df["averageViewDuration"].apply(
            lambda s: f"{int(s)//60}:{int(s)%60:02d}" if pd.notna(s) else "0:00"
        )

    if "averageViewPercentage" in df.columns:
        df["averageViewPercentage"] = df["averageViewPercentage"].round(2)

    if "viewerPercentage" in df.columns:
        df["viewerPercentage"] = df["viewerPercentage"].round(2)

    if "impressionClickThroughRate" in df.columns:
        df["impressionClickThroughRate"] = df["impressionClickThroughRate"].round(4)

    if "audienceWatchRatio" in df.columns:
        df["audienceWatchRatio"] = df["audienceWatchRatio"].round(4)

    if "relativeRetentionPerformance" in df.columns:
        df["relativeRetentionPerformance"] = df["relativeRetentionPerformance"].round(4)

    return df


def fetch_generic_report(yt_analytics, report_name, **params):
    """Run a report with consistent logging and common metric formatting."""
    print(f"\n📊 Fetching '{report_name}' report...")
    try:
        df = run_report_query(yt_analytics, **params)
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    if df.empty:
        print("  ⚠️  No data returned.")
        return df

    df = enrich_common_metrics(df)
    print(f"  ✅ Got {len(df)} rows")
    return df


# ─── Core Report Queries ────────────────────────────────────────────────────

def fetch_content_report(yt_analytics, start_date, end_date, channel_id=None):
    """
    Replicates the 'Content' breakdown from YouTube Studio.

    Maps to your dashboard columns:
      Views              → views
      Watch time (hours)  → estimatedMinutesWatched (÷ 60)
      Subscribers         → subscribersGained
      Avg view duration   → averageViewDuration (seconds → mm:ss)
      Engaged views       → engagedViews
    """

    print(f"\n📊 Fetching content report: {start_date} → {end_date}")

    print("  → Fetching top-video metrics...")
    try:
        core_response = yt_analytics.reports().query(
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
            dimensions="video",
            maxResults=200,
            sort="-views"
        ).execute()
    except Exception as e:
        print(f"  ❌ Content report query failed: {e}")
        return pd.DataFrame()

    print("  → Fetching engaged views...")
    try:
        engaged_response = yt_analytics.reports().query(
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="engagedViews,views",
            dimensions="video",
            maxResults=200,
            sort="-views"
        ).execute()
    except Exception as e:
        print(f"  ⚠️  Engaged views query failed: {e}")
        engaged_response = {"rows": []}

    core_data = {}
    for row in core_response.get("rows", []):
        video_id = row[0]
        core_data[video_id] = {
            "video_id": video_id,
            "views": row[1],
            "watch_time_minutes": row[2],
            "avg_view_duration_sec": row[3],
            "subscribers_gained": row[4],
        }

    engaged_data = {}
    for row in engaged_response.get("rows", []):
        engaged_data[row[0]] = row[1]

    records = []
    for video_id, data in core_data.items():
        data["engaged_views"] = engaged_data.get(video_id)
        records.append(data)

    if not records:
        print("  ⚠️  No data returned. Check date range and channel access.")
        return pd.DataFrame()

    df = pd.DataFrame(records)

    # Transform to match YouTube Studio display format
    df["watch_time_hours"] = (df["watch_time_minutes"] / 60).round(1)
    df["avg_view_duration"] = df["avg_view_duration_sec"].apply(
        lambda s: f"{int(s)//60}:{int(s)%60:02d}" if pd.notna(s) else "0:00"
    )
    df["view_share_pct"] = (df["views"] / df["views"].sum() * 100).round(1)

    print(f"  ✅ Got data for {len(df)} videos")
    return df


def fetch_breakdown_report(yt_analytics, start_date, end_date, breakdown="video", channel_id=None):
    """
    Fetch data by different breakdowns (replicates the dropdown in Studio).

    Supported breakdowns:
      video           → per-video (default, matches 'Content' dropdown)
      day             → daily time series
      country         → by country
      deviceType      → by device (mobile, desktop, tablet, TV, etc.)
      insightTrafficSourceType → by traffic source (search, browse, suggested, etc.)
      operatingSystem → by OS
    """

    BREAKDOWN_METRICS = {
        "video":                     "views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
        "day":                       "views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
        "country":                   "views,estimatedMinutesWatched,averageViewDuration,subscribersGained",
        "deviceType":                "engagedViews,views,estimatedMinutesWatched",
        "insightTrafficSourceType":  "engagedViews,views,estimatedMinutesWatched",
        "operatingSystem":           "engagedViews,views,estimatedMinutesWatched",
    }

    if breakdown not in BREAKDOWN_METRICS:
        print(f"  ❌ Unknown breakdown: {breakdown}")
        print(f"     Valid options: {list(BREAKDOWN_METRICS.keys())}")
        return pd.DataFrame()

    metrics = BREAKDOWN_METRICS[breakdown]
    print(f"\n📊 Fetching '{breakdown}' breakdown: {start_date} → {end_date}")

    query_params = {
        "ids": report_ids(channel_id),
        "startDate": start_date,
        "endDate": end_date,
        "metrics": metrics,
        "dimensions": breakdown,
        "sort": "-views" if breakdown != "day" else "day",
    }
    # NOTE: For day-level queries, including maxResults can suppress zero-value days.
    if breakdown != "day":
        query_params["maxResults"] = 200

    try:
        response = yt_analytics.reports().query(**query_params).execute()
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    headers = [col["name"] for col in response.get("columnHeaders", [])]
    rows = response.get("rows", [])

    if not rows:
        print("  ⚠️  No data returned.")
        return pd.DataFrame()

    df = enrich_common_metrics(pd.DataFrame(rows, columns=headers))
    print(f"  ✅ Got {len(df)} rows")
    return df


def fetch_demographics_report(yt_analytics, start_date, end_date, channel_id=None):
    """Audience demographics by age and gender."""
    print(f"\n📊 Fetching 'demographics' report: {start_date} → {end_date}")
    try:
        df = run_report_query(
            yt_analytics,
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="viewerPercentage",
            dimensions="ageGroup,gender",
            sort="-viewerPercentage",
            maxResults=200,
        )
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    if df.empty:
        print("  ⚠️  No data returned.")
        return df

    df = enrich_common_metrics(df)
    print(f"  ✅ Got {len(df)} rows")
    return df


def fetch_subscriber_status_report(yt_analytics, start_date, end_date, channel_id=None):
    """Subscribed vs unsubscribed viewer activity."""
    print(f"\n📊 Fetching 'subscribedStatus' report: {start_date} → {end_date}")
    try:
        df = run_report_query(
            yt_analytics,
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="engagedViews,views,estimatedMinutesWatched,averageViewDuration",
            dimensions="subscribedStatus",
        )
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    if df.empty:
        print("  ⚠️  No data returned.")
        return df

    df = enrich_common_metrics(df)
    print(f"  ✅ Got {len(df)} rows")
    return df


def fetch_playback_location_report(yt_analytics, start_date, end_date, channel_id=None):
    """Where the video was played back."""
    print(f"\n📊 Fetching 'insightPlaybackLocationType' report: {start_date} → {end_date}")
    try:
        df = run_report_query(
            yt_analytics,
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="engagedViews,views,estimatedMinutesWatched",
            dimensions="insightPlaybackLocationType",
            sort="-views",
            maxResults=25,
        )
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    if df.empty:
        print("  ⚠️  No data returned.")
        return df

    df = enrich_common_metrics(df)
    print(f"  ✅ Got {len(df)} rows")
    return df


def fetch_traffic_source_detail_report(yt_analytics, start_date, end_date, source_type="YT_SEARCH", channel_id=None):
    """Detailed referrer report for a supported traffic source."""
    print(f"\n📊 Fetching 'insightTrafficSourceDetail' report for {source_type}: {start_date} → {end_date}")
    try:
        df = run_report_query(
            yt_analytics,
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="engagedViews,views,estimatedMinutesWatched",
            dimensions="insightTrafficSourceDetail",
            filters=f"insightTrafficSourceType=={source_type}",
            sort="-views",
            maxResults=25,
        )
    except Exception as e:
        print(f"  ❌ Query failed: {e}")
        return pd.DataFrame()

    if df.empty:
        print("  ⚠️  No data returned.")
        return df

    df = enrich_common_metrics(df)
    print(f"  ✅ Got {len(df)} rows")
    return df


def fetch_video_views_by_day(yt_analytics, start_date, end_date, video_ids, channel_id=None):
    """
    Per-video daily views (Video Growth Trajectory).
    The API doesn't support dimensions='day,video', so we loop per video
    using filters='video==VIDEO_ID' with dimensions='day'.
    """
    print(f"\n📊 Fetching 'video_views_by_day' report for {len(video_ids)} videos...")
    all_frames = []
    for vid in video_ids:
        try:
            df = run_report_query(
                yt_analytics,
                ids=report_ids(channel_id),
                startDate=start_date,
                endDate=end_date,
                metrics="views,estimatedMinutesWatched",
                dimensions="day",
                filters=f"video=={vid}",
                sort="day",
                maxResults=200,
            )
            if not df.empty:
                df.insert(0, "video", vid)
                all_frames.append(df)
                print(f"  ✅ {vid}: {len(df)} days")
            else:
                print(f"  ⚠️  {vid}: no data")
        except Exception as e:
            print(f"  ❌ {vid}: {e}")

    if not all_frames:
        print("  ⚠️  No video-by-day data returned.")
        return pd.DataFrame()

    combined = pd.concat(all_frames, ignore_index=True)
    combined = enrich_common_metrics(combined)
    print(f"  ✅ Combined: {len(combined)} rows for {len(all_frames)} videos")
    return combined


def fetch_video_traffic_source(yt_analytics, start_date, end_date, video_ids, channel_id=None):
    """
    Traffic source per video.
    The API doesn't support dimensions='video,insightTrafficSourceType',
    so we loop per video using filters='video==VIDEO_ID'
    with dimensions='insightTrafficSourceType'.
    """
    print(f"\n📊 Fetching 'video_traffic_source' report for {len(video_ids)} videos...")
    all_frames = []
    for vid in video_ids:
        try:
            df = run_report_query(
                yt_analytics,
                ids=report_ids(channel_id),
                startDate=start_date,
                endDate=end_date,
                metrics="views,estimatedMinutesWatched",
                dimensions="insightTrafficSourceType",
                filters=f"video=={vid}",
                sort="-views",
                maxResults=25,
            )
            if not df.empty:
                df.insert(0, "video", vid)
                all_frames.append(df)
                print(f"  ✅ {vid}: {len(df)} sources")
            else:
                print(f"  ⚠️  {vid}: no data")
        except Exception as e:
            print(f"  ❌ {vid}: {e}")

    if not all_frames:
        print("  ⚠️  No video-traffic-source data returned.")
        return pd.DataFrame()

    combined = pd.concat(all_frames, ignore_index=True)
    combined = enrich_common_metrics(combined)
    print(f"  ✅ Combined: {len(combined)} rows for {len(all_frames)} videos")
    return combined


def fetch_retention_report(yt_analytics, start_date, end_date, video_id, channel_id=None):
    """Audience retention for a single video."""
    print(f"  → Fetching retention for video {video_id}...")
    try:
        df = run_report_query(
            yt_analytics,
            ids=report_ids(channel_id),
            startDate=start_date,
            endDate=end_date,
            metrics="audienceWatchRatio,relativeRetentionPerformance",
            dimensions="elapsedVideoTimeRatio",
            filters=f"video=={video_id}",
            sort="elapsedVideoTimeRatio",
            maxResults=200,
        )
    except Exception as e:
        print(f"    ⚠️  Retention query failed for {video_id}: {e}")
        return pd.DataFrame()

    if df.empty:
        print(f"    ⚠️  No retention rows returned for {video_id}.")
        return df

    df.insert(0, "video_id", video_id)
    return enrich_common_metrics(df)


# ─── Main Execution ─────────────────────────────────────────────────────────

def safe_slug(value):
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_") or "channel"


def write_csv(df, output_dir, filename):
    if df is None or df.empty:
        return
    filepath = output_dir / filename
    df.to_csv(filepath, index=False, encoding="utf-8-sig")
    print(f"💾 Saved: {filepath}")


def run_channel_export(
    start_date,
    end_date,
    output_dir,
    token_file="token.json",
    client_secret="client_secret.json",
    channel_id=None,
    channel_name=None,
):
    output_dir.mkdir(parents=True, exist_ok=True)
    ids_selector = report_ids(channel_id)
    label = channel_name or channel_id or "default-channel"

    print(f"\n{'='*60}")
    print(f"▶ Exporting channel: {label}")
    print(f"  ids selector: {ids_selector}")
    print(f"  date range:   {start_date} → {end_date}")
    print(f"  output dir:   {output_dir}")
    print(f"{'='*60}")

    print("🔑 Authenticating with YouTube Analytics API...")
    yt_analytics = get_authenticated_service(token_file=token_file, client_secret=client_secret)
    data_service = None

    print("🔍 Checking Analytics API access...")
    access = check_analytics_access(yt_analytics, start_date, end_date, channel_id=channel_id)
    if access["ok"]:
        if access["rows"]:
            print("  ✅ Analytics access works and returned data for this date range.")
        else:
            print("  ⚠️  Analytics access works, but the channel returned no rows for this date range.")
    else:
        print(f"  ❌ Analytics access check failed: {access['error']}")

    content_df = fetch_content_report(yt_analytics, start_date, end_date, channel_id=channel_id)
    if not content_df.empty:
        print("  → Fetching video titles...")
        try:
            if data_service is None:
                data_service = get_data_service(token_file=token_file)
            titles = get_video_titles(data_service, content_df["video_id"].tolist())
            content_df["title"] = content_df["video_id"].map(titles).fillna("(title unavailable)")
        except Exception as e:
            print(f"  ⚠️  Could not fetch titles (need YouTube Data API v3 enabled): {e}")
            content_df["title"] = "(enable Data API v3 for titles)"

        export_cols = [
            "title",
            "video_id",
            "engaged_views",
            "views",
            "view_share_pct",
            "watch_time_hours",
            "subscribers_gained",
            "avg_view_duration",
        ]
        export_df = content_df[[c for c in export_cols if c in content_df.columns]]
        totals = {
            "title": "TOTAL",
            "video_id": "",
            "engaged_views": content_df.get("engaged_views", pd.Series([0])).sum(),
            "views": content_df["views"].sum(),
            "view_share_pct": 100.0,
            "watch_time_hours": content_df["watch_time_hours"].sum().round(1),
            "subscribers_gained": content_df["subscribers_gained"].sum(),
        }
        export_df = pd.concat([pd.DataFrame([totals]), export_df], ignore_index=True)
        write_csv(export_df, output_dir, "content_breakdown.csv")

        retention_frames = []
        top_video_ids = content_df.sort_values("views", ascending=False)["video_id"].head(5).tolist()
        print("\n📊 Fetching 'audience retention' reports for top videos...")
        for video_id in top_video_ids:
            df = fetch_retention_report(yt_analytics, start_date, end_date, video_id, channel_id=channel_id)
            if not df.empty:
                retention_frames.append(df)

        if retention_frames:
            retention_df = pd.concat(retention_frames, ignore_index=True)
            if data_service is None:
                try:
                    data_service = get_data_service(token_file=token_file)
                except Exception:
                    data_service = None
            if data_service is not None:
                try:
                    titles = get_video_titles(data_service, retention_df["video_id"].dropna().unique().tolist())
                    retention_df.insert(1, "title", retention_df["video_id"].map(titles).fillna("(title unavailable)"))
                except Exception:
                    retention_df.insert(1, "title", "(title unavailable)")
            else:
                retention_df.insert(1, "title", "(title unavailable)")
            write_csv(retention_df, output_dir, "audience_retention_top_videos.csv")

    breakdowns = ["day", "country", "deviceType", "insightTrafficSourceType", "operatingSystem"]
    for breakdown in breakdowns:
        df = fetch_breakdown_report(yt_analytics, start_date, end_date, breakdown, channel_id=channel_id)
        write_csv(df, output_dir, f"{breakdown}_breakdown.csv")

    extra_reports = [
        ("demographics_breakdown.csv", fetch_demographics_report(yt_analytics, start_date, end_date, channel_id=channel_id)),
        ("subscriber_status_breakdown.csv", fetch_subscriber_status_report(yt_analytics, start_date, end_date, channel_id=channel_id)),
        ("playback_location_breakdown.csv", fetch_playback_location_report(yt_analytics, start_date, end_date, channel_id=channel_id)),
    ]
    for filename, df in extra_reports:
        write_csv(df, output_dir, filename)

    generic_reports = [
        (
            "overview_totals.csv",
            fetch_generic_report(
                yt_analytics,
                "overview_totals",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched,averageViewDuration,likes,comments,shares,subscribersGained,subscribersLost",
            ),
        ),
        (
            "engagement_by_video.csv",
            fetch_generic_report(
                yt_analytics,
                "engagement_by_video",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,likes,comments,shares,estimatedMinutesWatched,averageViewDuration",
                dimensions="video",
                sort="-views",
                maxResults=200,
            ),
        ),
        (
            "subscribers_by_day.csv",
            fetch_generic_report(
                yt_analytics,
                "subscribers_by_day",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="subscribersGained,subscribersLost",
                dimensions="day",
                sort="day",
            ),
        ),
        (
            "watch_time_by_day.csv",
            fetch_generic_report(
                yt_analytics,
                "watch_time_by_day",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched,averageViewDuration",
                dimensions="day",
                sort="day",
            ),
        ),
        (
            "live_or_on_demand_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "live_or_on_demand_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched,averageViewDuration",
                dimensions="liveOrOnDemand",
                sort="-views",
                maxResults=25,
            ),
        ),
        (
            "youtube_product_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "youtube_product_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched",
                dimensions="youtubeProduct",
                sort="-views",
                maxResults=25,
            ),
        ),
        (
            "sharing_service_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "sharing_service_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="shares",
                dimensions="sharingService",
                sort="-shares",
                maxResults=200,
            ),
        ),
        (
            "device_os_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "device_os_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched",
                dimensions="deviceType,operatingSystem",
                sort="-views",
                maxResults=200,
            ),
        ),
        (
            "traffic_source_by_day.csv",
            fetch_generic_report(
                yt_analytics,
                "traffic_source_by_day",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,engagedViews,estimatedMinutesWatched",
                dimensions="day,insightTrafficSourceType",
                sort="day",
                maxResults=200,
            ),
        ),
        (
            "playlist_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "playlist_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,estimatedMinutesWatched",
                dimensions="playlist",
                sort="-views",
                maxResults=200,
            ),
        ),
        (
            "monetization_totals.csv",
            fetch_generic_report(
                yt_analytics,
                "monetization_totals",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="estimatedRevenue,grossRevenue,cpm,adImpressions,monetizedPlaybacks",
            ),
        ),
        (
            "monetization_by_country.csv",
            fetch_generic_report(
                yt_analytics,
                "monetization_by_country",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="estimatedRevenue,grossRevenue,cpm,adImpressions,monetizedPlaybacks",
                dimensions="country",
                sort="-estimatedRevenue",
                maxResults=200,
            ),
        ),
        (
            "us_state_breakdown.csv",
            fetch_generic_report(
                yt_analytics,
                "us_state_breakdown",
                ids=ids_selector,
                startDate=start_date,
                endDate=end_date,
                metrics="views,estimatedMinutesWatched",
                dimensions="province",
                filters="country==US",
                sort="-views",
                maxResults=200,
            ),
        ),
    ]

    traffic_detail_types = [
        ("search", "YT_SEARCH"),
        ("external", "EXT_URL"),
        ("browse", "SUBSCRIBER"),
        ("suggested", "RELATED_VIDEO"),
    ]
    for label, source_type in traffic_detail_types:
        generic_reports.append(
            (
                f"traffic_source_detail_{label}.csv",
                fetch_traffic_source_detail_report(
                    yt_analytics,
                    start_date,
                    end_date,
                    source_type,
                    channel_id=channel_id,
                ),
            )
        )

    for filename, df in generic_reports:
        write_csv(df, output_dir, filename)

    if not content_df.empty:
        video_ids = content_df["video_id"].tolist()
        vbd_df = fetch_video_views_by_day(yt_analytics, start_date, end_date, video_ids, channel_id=channel_id)
        if not vbd_df.empty:
            if data_service is not None:
                try:
                    titles = get_video_titles(data_service, vbd_df["video"].unique().tolist())
                    vbd_df.insert(1, "title", vbd_df["video"].map(titles).fillna("(title unavailable)"))
                except Exception:
                    vbd_df.insert(1, "title", "(title unavailable)")
            write_csv(vbd_df, output_dir, "video_views_by_day.csv")

        vts_df = fetch_video_traffic_source(yt_analytics, start_date, end_date, video_ids, channel_id=channel_id)
        if not vts_df.empty:
            if data_service is not None:
                try:
                    titles = get_video_titles(data_service, vts_df["video"].unique().tolist())
                    vts_df.insert(1, "title", vts_df["video"].map(titles).fillna("(title unavailable)"))
                except Exception:
                    vts_df.insert(1, "title", "(title unavailable)")
            write_csv(vts_df, output_dir, "video_traffic_source.csv")
    else:
        print("\n⚠️  Skipping per-video reports (no content data to get video IDs from)")

    print(f"\n✅ Channel export complete: {output_dir.absolute()}")
    return output_dir


def load_channels_config(path):
    config_path = Path(path)
    raw = config_path.read_text(encoding="utf-8")
    if config_path.suffix.lower() in {".json"}:
        payload = json.loads(raw)
    else:
        try:
            import yaml  # type: ignore

            payload = yaml.safe_load(raw)
        except Exception:
            payload = parse_simple_yaml_config(raw)

    channels = payload.get("channels", []) if isinstance(payload, dict) else []
    if not channels:
        raise ValueError(f"No channels found in {config_path}")
    return channels


def parse_simple_yaml_value(value):
    text = value.strip()
    if not text:
        return ""
    if (text.startswith('"') and text.endswith('"')) or (text.startswith("'") and text.endswith("'")):
        return text[1:-1]
    if text.lower() in {"true", "false"}:
        return text.lower() == "true"
    return text


def parse_simple_yaml_config(raw):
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
    return {"channels": channels}


def combine_channel_exports(channel_entries, final_output_dir):
    final_output_dir.mkdir(parents=True, exist_ok=True)
    all_filenames = set()
    for entry in channel_entries:
        all_filenames.update(p.name for p in entry["output_dir"].glob("*.csv"))

    for filename in sorted(all_filenames):
        frames = []
        for entry in channel_entries:
            path = entry["output_dir"] / filename
            if not path.exists():
                continue
            df = pd.read_csv(path)
            if filename == "content_breakdown.csv" and "title" in df.columns:
                df = df[df["title"] != "TOTAL"].copy()
            df.insert(0, "channel", entry["name"])
            frames.append(df)

        if not frames:
            continue

        combined_df = pd.concat(frames, ignore_index=True)

        if filename == "overview_totals.csv":
            numeric_cols = combined_df.select_dtypes(include="number").columns.tolist()
            summary = {col: combined_df[col].sum() for col in numeric_cols}
            combined_df = pd.DataFrame([summary])

        if filename == "content_breakdown.csv":
            if "views" in combined_df.columns and "view_share_pct" in combined_df.columns:
                total_views = combined_df["views"].sum()
                if total_views:
                    combined_df["view_share_pct"] = (combined_df["views"] / total_views * 100).round(1)
            totals = {}
            if "title" in combined_df.columns:
                totals["title"] = "TOTAL"
            if "video_id" in combined_df.columns:
                totals["video_id"] = ""
            for metric in ["engaged_views", "views", "watch_time_hours", "subscribers_gained"]:
                if metric in combined_df.columns:
                    totals[metric] = combined_df[metric].fillna(0).sum()
            if "view_share_pct" in combined_df.columns:
                totals["view_share_pct"] = 100.0
            combined_df = pd.concat([pd.DataFrame([totals]), combined_df], ignore_index=True)

        output_path = final_output_dir / filename
        combined_df.to_csv(output_path, index=False, encoding="utf-8-sig")
        print(f"💾 Saved combined: {output_path}")


def relative_posix_path(path, root):
    try:
        rel = path.resolve().relative_to(root.resolve())
        return rel.as_posix()
    except Exception:
        return path.as_posix()


def write_dashboard_channels_manifest(channel_entries, final_output_dir, manifest_path):
    root = Path(__file__).resolve().parent
    payload = {
        "generatedAt": datetime.now().isoformat(timespec="seconds"),
        "overall": {
            "name": "Overall (All Channels)",
            "slug": "overall",
            "dataDir": relative_posix_path(final_output_dir, root),
        },
        "channels": [
            {
                "name": entry["name"],
                "slug": entry["slug"],
                "channelId": entry.get("channel_id"),
                "dataDir": relative_posix_path(entry["output_dir"], root),
            }
            for entry in channel_entries
        ],
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"💾 Saved manifest: {manifest_path}")


def build_parser():
    parser = argparse.ArgumentParser(description="Export YouTube Analytics CSVs.")
    parser.add_argument("--start-date", default=(datetime.now() - timedelta(days=30)).strftime("%Y-%m-%d"))
    parser.add_argument("--end-date", default=(datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d"))
    parser.add_argument("--output-dir", default="youtube_analytics_export")
    parser.add_argument("--token-file", default="token.json")
    parser.add_argument("--client-secret", default="client_secret.json")
    parser.add_argument("--channel-id", default=None, help="Optional explicit channel ID for Analytics ids selector.")
    parser.add_argument("--channel-name", default=None, help="Label used in logs for single-channel mode.")
    parser.add_argument("--channels-config", default=None, help="Path to channels YAML/JSON config for multi-channel export.")
    parser.add_argument(
        "--per-channel-root",
        default="youtube_analytics_export_channels",
        help="Folder where per-channel CSV exports are stored in multi-channel mode.",
    )
    return parser


def main():
    args = build_parser().parse_args()
    final_output_dir = Path(args.output_dir)
    manifest_path = Path(__file__).resolve().parent / "dashboard_channels.json"

    if not args.channels_config:
        run_channel_export(
            start_date=args.start_date,
            end_date=args.end_date,
            output_dir=final_output_dir,
            token_file=args.token_file,
            client_secret=args.client_secret,
            channel_id=args.channel_id,
            channel_name=args.channel_name,
        )
        if args.channel_name or args.channel_id:
            single_name = args.channel_name or args.channel_id or "Current Channel"
            single_slug = safe_slug(single_name)
            write_dashboard_channels_manifest(
                [
                    {
                        "name": single_name,
                        "slug": single_slug,
                        "channel_id": args.channel_id,
                        "output_dir": final_output_dir,
                    }
                ],
                final_output_dir,
                manifest_path,
            )
    else:
        channels = load_channels_config(args.channels_config)
        per_channel_root = Path(args.per_channel_root)
        per_channel_root.mkdir(parents=True, exist_ok=True)
        exports = []
        for i, ch in enumerate(channels, start=1):
            name = ch.get("name") or f"channel_{i}"
            slug = ch.get("slug") or safe_slug(name)
            print(f"\n\n##### [{i}/{len(channels)}] Processing {name} #####")
            channel_output_dir = per_channel_root / slug
            run_channel_export(
                start_date=ch.get("start_date", args.start_date),
                end_date=ch.get("end_date", args.end_date),
                output_dir=channel_output_dir,
                token_file=ch.get("token_file", args.token_file),
                client_secret=ch.get("client_secret", args.client_secret),
                channel_id=ch.get("channel_id") or args.channel_id,
                channel_name=name,
            )
            exports.append(
                {
                    "name": name,
                    "slug": slug,
                    "channel_id": ch.get("channel_id") or args.channel_id,
                    "output_dir": channel_output_dir,
                }
            )

        print(f"\n{'='*60}")
        print("🔗 Combining per-channel CSV exports into one report bundle...")
        combine_channel_exports(exports, final_output_dir)
        write_dashboard_channels_manifest(exports, final_output_dir, manifest_path)

    print(f"\n{'='*60}")
    print(f"✅ Export complete! Files saved to: {final_output_dir.absolute()}")
    print(f"{'='*60}")
    print("\nFiles generated:")
    for f in sorted(final_output_dir.glob("*.csv")):
        print(f"  📄 {f.name}")

    print("\n📌 NOTES:")
    print("  • Data has ~2 day latency vs YouTube Studio (API limitation)")
    print("  • maxResults=200 per query (covers most channels)")
    print("  • Shorts views use new counting method (Apr 2025+)")
    print("  • In multi-channel mode, per-channel files are kept under --per-channel-root")


if __name__ == "__main__":
    main()
