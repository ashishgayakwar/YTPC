# YouTube Analytics — Vercel + Postgres Migration
### Codex Instructions (v2 — reviewed and corrected)

> **Assumption:** Next.js project already on Vercel with Vercel Postgres provisioned.
> Run each numbered step in order. Steps marked **[MANUAL]** require you to act, not Codex.

---

## Architecture

```
YouTube Analytics API
        ↓
  youtube_analytics_exporter.py   ← runs daily via GitHub Actions
        ↓  upserts rows
  Vercel Postgres  (22 tables, all prefixed yt_)
        ↓  parallel SQL queries
  /api/analytics/all.js           ← single Next.js API route
        ↓  one JSON fetch
  public/youtube_analytics_dashboard.html  ← static file on Vercel
```

---

## Before You Start  [MANUAL]

**1. Create the Next.js app**
```bash
cd ~
npx create-next-app@latest yt-analytics-app
cd yt-analytics-app
```
When prompted:
- TypeScript → **No**
- ESLint → **Yes**
- Tailwind → **No**
- `src/` directory → **No**
- App Router → **No** *(recommended — the guide uses `pages/api/`, which works with both routers, but Pages Router matches exactly)*
- Import alias → **No**

**2. Copy your files in**
```bash
cp ~/YT/youtube_analytics_exporter.py .
cp ~/YT/youtube_analytics_dashboard.html .
cp ~/YT/client_secret.json .    # keep locally, never commit
cp ~/YT/token.json .            # keep locally, never commit
```
> `client_secret.json` and `token.json` must stay on disk for local testing.
> GitHub Actions recreates them from Secrets at runtime — so they never need to be committed.

**3. Set up `.gitignore`**
```bash
cat >> .gitignore << 'EOF'
.env.local
client_secret.json
token.json
youtube_analytics_export/
__pycache__/
*.pyc
.venv/
EOF
```

**4. Get your DATABASE_URL**
```
Vercel Dashboard → Storage → your DB → .env.local tab → copy POSTGRES_URL
```
Add to your local `.env.local`:
```
DATABASE_URL=postgres://...
```

**5. Install dependencies** (run in your project root):
```bash
npm install @vercel/postgres
pip3 install psycopg2-binary python-dotenv
```
> Use `pip3` not `pip` — same applies throughout this project.

**6. Note your OAuth credentials** — you'll need these for GitHub Secrets later:
- `token.json` → `refresh_token` value
- `client_secret.json` → `installed.client_id` and `installed.client_secret`

---

## STEP 1 — SQL Schema  [MANUAL — run once]

**Run this in: Vercel Dashboard → Storage → your DB → Query tab**
(or `psql $DATABASE_URL -f schema.sql` locally)

**Tell Codex:** Create `schema.sql` in the project root with exactly these 22 tables:

```sql
-- 1. Channel overview totals (one row per daily run)
CREATE TABLE IF NOT EXISTS yt_overview (
  id SERIAL PRIMARY KEY,
  run_date DATE NOT NULL DEFAULT CURRENT_DATE,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  average_view_duration INT, likes INT, comments INT, shares INT,
  subscribers_gained INT, subscribers_lost INT,
  watch_time_hours NUMERIC(10,2), avg_view_duration_str TEXT,
  created_at TIMESTAMPTZ DEFAULT NOW(),
  UNIQUE(run_date)
);

-- 2. Daily watch time (primary table for all date-range filtering)
CREATE TABLE IF NOT EXISTS yt_watch_by_day (
  id SERIAL PRIMARY KEY,
  day DATE NOT NULL,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  average_view_duration INT, watch_time_hours NUMERIC(10,2),
  avg_view_duration_str TEXT,
  UNIQUE(day)
);

-- 3. Daily subscribers
CREATE TABLE IF NOT EXISTS yt_subs_by_day (
  id SERIAL PRIMARY KEY,
  day DATE NOT NULL,
  subscribers_gained INT, subscribers_lost INT,
  UNIQUE(day)
);

-- 4. Traffic source by day
CREATE TABLE IF NOT EXISTS yt_traffic_by_day (
  id SERIAL PRIMARY KEY,
  day DATE NOT NULL, source_type TEXT NOT NULL,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(day, source_type)
);

-- 5. Traffic source overall
CREATE TABLE IF NOT EXISTS yt_traffic_source (
  id SERIAL PRIMARY KEY,
  source_type TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(source_type)
);

-- 6. Video content list
CREATE TABLE IF NOT EXISTS yt_content (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL, title TEXT,
  engaged_views INT, views INT, view_share_pct NUMERIC(6,2),
  watch_time_hours NUMERIC(10,2), subscribers_gained INT,
  avg_view_duration_str TEXT,
  UNIQUE(video_id)
);

-- 7. Per-video engagement
CREATE TABLE IF NOT EXISTS yt_engagement (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL,
  views INT, engaged_views INT, likes INT, comments INT, shares INT,
  estimated_minutes_watched INT, average_view_duration INT,
  watch_time_hours NUMERIC(10,2), avg_view_duration_str TEXT,
  UNIQUE(video_id)
);

-- 8. Per-video views by day
CREATE TABLE IF NOT EXISTS yt_video_by_day (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL, title TEXT, day DATE NOT NULL,
  views INT, estimated_minutes_watched INT, watch_time_hours NUMERIC(10,2),
  UNIQUE(video_id, day)
);

-- 9. Per-video traffic source
CREATE TABLE IF NOT EXISTS yt_video_traffic (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL, title TEXT, source_type TEXT NOT NULL,
  views INT, estimated_minutes_watched INT, watch_time_hours NUMERIC(10,2),
  UNIQUE(video_id, source_type)
);

-- 10. Audience retention curves
CREATE TABLE IF NOT EXISTS yt_retention (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL, title TEXT,
  elapsed_ratio NUMERIC(8,6), watch_ratio NUMERIC(12,8),
  relative_retention NUMERIC(12,8),
  UNIQUE(video_id, elapsed_ratio)
);

-- 11. Country breakdown
CREATE TABLE IF NOT EXISTS yt_country (
  id SERIAL PRIMARY KEY,
  country TEXT NOT NULL,
  views INT, estimated_minutes_watched INT, average_view_duration INT,
  subscribers_gained INT, watch_time_hours NUMERIC(10,2),
  avg_view_duration_str TEXT,
  UNIQUE(country)
);

-- 12. Device type
CREATE TABLE IF NOT EXISTS yt_device (
  id SERIAL PRIMARY KEY,
  device_type TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(device_type)
);

-- 13. Device + OS combined
CREATE TABLE IF NOT EXISTS yt_device_os (
  id SERIAL PRIMARY KEY,
  device_type TEXT NOT NULL, operating_system TEXT NOT NULL,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(device_type, operating_system)
);

-- 14. Operating system
CREATE TABLE IF NOT EXISTS yt_os (
  id SERIAL PRIMARY KEY,
  operating_system TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(operating_system)
);

-- 15. Subscriber vs non-subscriber
CREATE TABLE IF NOT EXISTS yt_sub_status (
  id SERIAL PRIMARY KEY,
  subscribed_status TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  average_view_duration INT, watch_time_hours NUMERIC(10,2),
  avg_view_duration_str TEXT,
  UNIQUE(subscribed_status)
);

-- 16. Search terms
CREATE TABLE IF NOT EXISTS yt_search_detail (
  id SERIAL PRIMARY KEY,
  term TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(term)
);

-- 17. Browse / suggested detail
CREATE TABLE IF NOT EXISTS yt_browse_detail (
  id SERIAL PRIMARY KEY,
  feature TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(feature)
);

-- 18. External referrers
CREATE TABLE IF NOT EXISTS yt_external_detail (
  id SERIAL PRIMARY KEY,
  referrer TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(referrer)
);

-- 19. Sharing services
CREATE TABLE IF NOT EXISTS yt_sharing (
  id SERIAL PRIMARY KEY,
  sharing_service TEXT NOT NULL, shares INT,
  UNIQUE(sharing_service)
);

-- 20. Playback location
CREATE TABLE IF NOT EXISTS yt_playback (
  id SERIAL PRIMARY KEY,
  location_type TEXT NOT NULL,
  engaged_views INT, views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(location_type)
);

-- 21. YouTube product split
CREATE TABLE IF NOT EXISTS yt_product (
  id SERIAL PRIMARY KEY,
  product TEXT NOT NULL,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  watch_time_hours NUMERIC(10,2),
  UNIQUE(product)
);

-- 22. Live vs on demand
CREATE TABLE IF NOT EXISTS yt_live_on_demand (
  id SERIAL PRIMARY KEY,
  type TEXT NOT NULL,
  views INT, engaged_views INT, estimated_minutes_watched INT,
  average_view_duration INT, watch_time_hours NUMERIC(10,2),
  avg_view_duration_str TEXT,
  UNIQUE(type)
);
```

---

## STEP 2 — Modify the Python Exporter

**Tell Codex** (attach `youtube_analytics_exporter.py`):

```
Modify youtube_analytics_exporter.py to upsert into Postgres after each CSV
is written. Keep all CSV writing logic exactly as-is — only ADD the DB calls.

━━━ ADD near the top of the file, after existing imports ━━━

import os
import psycopg2
from psycopg2.extras import execute_values
from dotenv import load_dotenv
load_dotenv()

def get_db_conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        print("⚠️  No DATABASE_URL set — skipping all DB upserts")
        return None
    return psycopg2.connect(url)

def upsert(conn, table, rows, conflict_cols):
    """Bulk upsert a list of dicts into table. Returns row count."""
    if not rows or conn is None:
        return 0
    cols = list(rows[0].keys())
    conflict_str = ", ".join(conflict_cols)
    update_str = ", ".join(
        f"{c} = EXCLUDED.{c}" for c in cols if c not in conflict_cols
    )
    sql = (
        f"INSERT INTO {table} ({', '.join(cols)}) VALUES %s "
        f"ON CONFLICT ({conflict_str}) DO UPDATE SET {update_str}"
    )
    values = [[r.get(c) for c in cols] for r in rows]
    with conn.cursor() as cur:
        execute_values(cur, sql, values)
    conn.commit()
    print(f"✅  Upserted {len(rows)} rows → {table}")
    return len(rows)

def safe_num(v):
    """Convert NaN/None/empty to None for Postgres."""
    try:
        import math
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return None
        return v
    except Exception:
        return None

━━━ THEN after each CSV write, add the matching upsert call below ━━━

The rows list for each upsert must be built by iterating over the
corresponding dataframe and mapping CSV column names → DB column names
as shown. Use safe_num() on all numeric fields.

All upsert calls must be wrapped like this:
    conn = get_db_conn()
    upsert(conn, "yt_tablename", rows, ["conflict_col"])
    if conn: conn.close()

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_overview      CONFLICT: run_date
CSV:   overview_totals.csv
Row mapping (csv_col → db_col):
  run_date           = date.today().isoformat()   ← not from CSV, add manually
  views              → views
  engagedViews       → engaged_views
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration → average_view_duration
  likes              → likes
  comments           → comments
  shares             → shares
  subscribersGained  → subscribers_gained
  subscribersLost    → subscribers_lost
  watch_time_hours   → watch_time_hours
  avg_view_duration  → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_watch_by_day  CONFLICT: day
CSV:   watch_time_by_day.csv
Row mapping:
  day                → day
  views              → views
  engagedViews       → engaged_views
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration → average_view_duration
  watch_time_hours   → watch_time_hours
  avg_view_duration  → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_subs_by_day   CONFLICT: day
CSV:   subscribers_by_day.csv
Row mapping:
  day                → day
  subscribersGained  → subscribers_gained
  subscribersLost    → subscribers_lost

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_traffic_by_day  CONFLICT: day, source_type
CSV:   traffic_source_by_day.csv
Row mapping:
  day                        → day
  insightTrafficSourceType   → source_type
  views                      → views
  engagedViews               → engaged_views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_traffic_source  CONFLICT: source_type
CSV:   insightTrafficSourceType_breakdown.csv
Row mapping:
  insightTrafficSourceType   → source_type
  engagedViews               → engaged_views
  views                      → views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_content  CONFLICT: video_id
CSV:   content_breakdown.csv
Skip rows where video_id is empty/null (the TOTAL row has no video_id)
Row mapping:
  video_id           → video_id
  title              → title
  engaged_views      → engaged_views
  views              → views
  view_share_pct     → view_share_pct
  watch_time_hours   → watch_time_hours
  subscribers_gained → subscribers_gained
  avg_view_duration  → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_engagement  CONFLICT: video_id
CSV:   engagement_by_video.csv
Row mapping:
  video              → video_id    ← NOTE: CSV column is "video", DB is "video_id"
  views              → views
  engagedViews       → engaged_views
  likes              → likes
  comments           → comments
  shares             → shares
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration → average_view_duration
  watch_time_hours   → watch_time_hours
  avg_view_duration  → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_video_by_day  CONFLICT: video_id, day
CSV:   video_views_by_day.csv
Row mapping:
  video              → video_id    ← NOTE: CSV column is "video"
  title              → title
  day                → day
  views              → views
  estimatedMinutesWatched → estimated_minutes_watched
  watch_time_hours   → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_video_traffic  CONFLICT: video_id, source_type
CSV:   video_traffic_source.csv
Row mapping:
  video                      → video_id    ← NOTE: CSV column is "video"
  title                      → title
  insightTrafficSourceType   → source_type
  views                      → views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_retention  CONFLICT: video_id, elapsed_ratio
CSV:   audience_retention_top_videos.csv
Row mapping:
  video_id                     → video_id
  title                        → title
  elapsedVideoTimeRatio        → elapsed_ratio
  audienceWatchRatio           → watch_ratio
  relativeRetentionPerformance → relative_retention

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_country  CONFLICT: country
CSV:   country_breakdown.csv
Row mapping:
  country                 → country
  views                   → views
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration     → average_view_duration
  subscribersGained       → subscribers_gained
  watch_time_hours        → watch_time_hours
  avg_view_duration       → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_device  CONFLICT: device_type
CSV:   deviceType_breakdown.csv
Row mapping:
  deviceType              → device_type
  engagedViews            → engaged_views
  views                   → views
  estimatedMinutesWatched → estimated_minutes_watched
  watch_time_hours        → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_device_os  CONFLICT: device_type, operating_system
CSV:   device_os_breakdown.csv
Row mapping:
  deviceType              → device_type
  operatingSystem         → operating_system
  views                   → views
  engagedViews            → engaged_views
  estimatedMinutesWatched → estimated_minutes_watched
  watch_time_hours        → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_os  CONFLICT: operating_system
CSV:   operatingSystem_breakdown.csv
Row mapping:
  operatingSystem         → operating_system
  engagedViews            → engaged_views
  views                   → views
  estimatedMinutesWatched → estimated_minutes_watched
  watch_time_hours        → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_sub_status  CONFLICT: subscribed_status
CSV:   subscriber_status_breakdown.csv
Row mapping:
  subscribedStatus        → subscribed_status
  engagedViews            → engaged_views
  views                   → views
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration     → average_view_duration
  watch_time_hours        → watch_time_hours
  avg_view_duration       → avg_view_duration_str

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_search_detail  CONFLICT: term
CSV:   traffic_source_detail_search.csv
Row mapping:
  insightTrafficSourceDetail → term
  engagedViews               → engaged_views
  views                      → views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_browse_detail  CONFLICT: feature
CSV:   traffic_source_detail_browse.csv
Row mapping:
  insightTrafficSourceDetail → feature
  engagedViews               → engaged_views
  views                      → views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_external_detail  CONFLICT: referrer
CSV:   traffic_source_detail_external.csv
Row mapping:
  insightTrafficSourceDetail → referrer
  engagedViews               → engaged_views
  views                      → views
  estimatedMinutesWatched    → estimated_minutes_watched
  watch_time_hours           → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_sharing  CONFLICT: sharing_service
CSV:   sharing_service_breakdown.csv
Row mapping:
  sharingService → sharing_service
  shares         → shares

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_playback  CONFLICT: location_type
CSV:   playback_location_breakdown.csv
Row mapping:
  insightPlaybackLocationType → location_type
  engagedViews                → engaged_views
  views                       → views
  estimatedMinutesWatched     → estimated_minutes_watched
  watch_time_hours            → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_product  CONFLICT: product
CSV:   youtube_product_breakdown.csv
Row mapping:
  youtubeProduct          → product
  views                   → views
  engagedViews            → engaged_views
  estimatedMinutesWatched → estimated_minutes_watched
  watch_time_hours        → watch_time_hours

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
TABLE: yt_live_on_demand  CONFLICT: type
CSV:   live_or_on_demand_breakdown.csv
Row mapping:
  liveOrOnDemand          → type
  views                   → views
  engagedViews            → engaged_views
  estimatedMinutesWatched → estimated_minutes_watched
  averageViewDuration     → average_view_duration
  watch_time_hours        → watch_time_hours
  avg_view_duration       → avg_view_duration_str
```

---

## STEP 3 — Create the API Route

**Tell Codex:** Create `pages/api/analytics/all.js` with this exact content:

```javascript
import { sql } from '@vercel/postgres';

export default async function handler(req, res) {
  if (req.method !== 'GET') return res.status(405).end();

  try {
    const [
      overview, watchByDay, subsByDay, trafficByDay, trafficSource,
      content, engagement, videoByDay, videoTraffic, retention,
      country, device, deviceOs, os, subStatus,
      searchDetail, browseDetail, externalDetail,
      sharing, playback, ytProduct, liveOnDemand
    ] = await Promise.all([

      // 1 — overview: dashboard reads .likes .shares .comments (camelCase)
      sql`SELECT views,
            engaged_views       AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration AS "averageViewDuration",
            likes, comments, shares,
            subscribers_gained  AS "subscribersGained",
            subscribers_lost    AS "subscribersLost",
            watch_time_hours,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_overview ORDER BY run_date DESC LIMIT 1`,

      // 2 — watchByDay: dashboard reads .day .views .engagedViews .averageViewDuration etc.
      sql`SELECT day::text, views,
            engaged_views       AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration AS "averageViewDuration",
            watch_time_hours,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_watch_by_day ORDER BY day ASC`,

      // 3 — subsByDay: dashboard reads .subscribersGained .subscribersLost
      sql`SELECT day::text,
            subscribers_gained AS "subscribersGained",
            subscribers_lost   AS "subscribersLost"
          FROM yt_subs_by_day ORDER BY day ASC`,

      // 4 — trafficByDay: dashboard reads .insightTrafficSourceType
      sql`SELECT day::text,
            source_type AS "insightTrafficSourceType",
            views,
            engaged_views AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_traffic_by_day ORDER BY day ASC`,

      // 5 — trafficSource: dashboard reads .insightTrafficSourceType .engagedViews
      sql`SELECT source_type AS "insightTrafficSourceType",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_traffic_source ORDER BY views DESC`,

      // 6 — content: dashboard reads .video_id .title .engaged_views .subscribers_gained .avg_view_duration
      sql`SELECT video_id, title,
            engaged_views, views, view_share_pct,
            watch_time_hours,
            subscribers_gained,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_content ORDER BY views DESC`,

      // 7 — engagement: dashboard reads .video (not .video_id!) .engagedViews .likes .shares
      sql`SELECT video_id AS "video",
            views,
            engaged_views AS "engagedViews",
            likes, comments, shares,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration     AS "averageViewDuration",
            watch_time_hours,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_engagement ORDER BY views DESC`,

      // 8 — videoByDay: dashboard reads .video (not .video_id!) .title .day .views
      sql`SELECT video_id AS "video", title, day::text,
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_video_by_day ORDER BY day ASC`,

      // 9 — videoTrafficSource: dashboard reads .video .insightTrafficSourceType
      sql`SELECT video_id AS "video", title,
            source_type AS "insightTrafficSourceType",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_video_traffic ORDER BY video_id, views DESC`,

      // 10 — retention: dashboard reads .elapsedVideoTimeRatio .audienceWatchRatio .relativeRetentionPerformance
      sql`SELECT video_id, title,
            elapsed_ratio    AS "elapsedVideoTimeRatio",
            watch_ratio      AS "audienceWatchRatio",
            relative_retention AS "relativeRetentionPerformance"
          FROM yt_retention ORDER BY video_id, elapsed_ratio ASC`,

      // 11 — country: dashboard reads .country .views .averageViewDuration .subscribersGained
      sql`SELECT country, views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration     AS "averageViewDuration",
            subscribers_gained        AS "subscribersGained",
            watch_time_hours,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_country ORDER BY views DESC`,

      // 12 — device: dashboard reads .deviceType .engagedViews .views
      sql`SELECT device_type AS "deviceType",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_device ORDER BY views DESC`,

      // 13 — deviceOs: dashboard reads .deviceType .operatingSystem .views .engagedViews
      sql`SELECT device_type       AS "deviceType",
            operating_system   AS "operatingSystem",
            views,
            engaged_views AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_device_os ORDER BY views DESC`,

      // 14 — os: dashboard reads .operatingSystem .engagedViews .views
      sql`SELECT operating_system AS "operatingSystem",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_os ORDER BY views DESC`,

      // 15 — subStatus: dashboard reads .subscribedStatus .engagedViews .views .estimatedMinutesWatched
      sql`SELECT subscribed_status AS "subscribedStatus",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration     AS "averageViewDuration",
            watch_time_hours,
            avg_view_duration_str AS "avg_view_duration"
          FROM yt_sub_status ORDER BY views DESC`,

      // 16 — searchDetail: dashboard reads .insightTrafficSourceDetail .views .engagedViews
      sql`SELECT term AS "insightTrafficSourceDetail",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_search_detail ORDER BY views DESC`,

      // 17 — browseDetail: dashboard reads .insightTrafficSourceDetail
      sql`SELECT feature AS "insightTrafficSourceDetail",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_browse_detail ORDER BY views DESC`,

      // 18 — externalDetail: dashboard reads .insightTrafficSourceDetail
      sql`SELECT referrer AS "insightTrafficSourceDetail",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_external_detail ORDER BY views DESC`,

      // 19 — sharing: dashboard reads .sharingService .shares
      sql`SELECT sharing_service AS "sharingService", shares
          FROM yt_sharing ORDER BY shares DESC`,

      // 20 — playback: dashboard reads .insightPlaybackLocationType .engagedViews .views
      sql`SELECT location_type AS "insightPlaybackLocationType",
            engaged_views AS "engagedViews",
            views,
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_playback ORDER BY views DESC`,

      // 21 — ytProduct: dashboard reads .youtubeProduct .views .engagedViews
      sql`SELECT product AS "youtubeProduct",
            views,
            engaged_views AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            watch_time_hours
          FROM yt_product ORDER BY views DESC`,

      // 22 — liveOnDemand: stored for completeness; not yet rendered in charts
      sql`SELECT type AS "liveOrOnDemand",
            views,
            engaged_views AS "engagedViews",
            estimated_minutes_watched AS "estimatedMinutesWatched",
            average_view_duration     AS "averageViewDuration",
            watch_time_hours
          FROM yt_live_on_demand ORDER BY views DESC`,
    ]);

    // Cache for 30 min on Vercel Edge, serve stale while revalidating
    res.setHeader('Cache-Control', 's-maxage=1800, stale-while-revalidate');

    return res.status(200).json({
      overview:           overview.rows,
      watchByDay:         watchByDay.rows,
      subsByDay:          subsByDay.rows,
      trafficByDay:       trafficByDay.rows,
      trafficSource:      trafficSource.rows,
      content:            content.rows,
      engagement:         engagement.rows,
      videoByDay:         videoByDay.rows,
      videoTrafficSource: videoTraffic.rows,
      retention:          retention.rows,
      country:            country.rows,
      device:             device.rows,
      deviceOs:           deviceOs.rows,
      os:                 os.rows,
      subStatus:          subStatus.rows,
      searchDetail:       searchDetail.rows,
      browseDetail:       browseDetail.rows,
      externalDetail:     externalDetail.rows,
      sharing:            sharing.rows,
      playback:           playback.rows,
      ytProduct:          ytProduct.rows,
      liveOnDemand:       liveOnDemand.rows,
    });
  } catch (e) {
    console.error('[/api/analytics/all]', e.message);
    return res.status(500).json({ error: e.message });
  }
}
```

---

## STEP 4 — Update the Dashboard HTML

**Tell Codex** (attach `youtube_analytics_dashboard.html`):

```
Modify youtube_analytics_dashboard.html to load data from /api/analytics/all
instead of local CSV files. Make only the following changes — touch nothing else.

CHANGE 1: Remove the PapaParse <script> tag from <head>
  Remove: <script src="https://cdnjs.cloudflare.com/ajax/libs/PapaParse/..."></script>

CHANGE 2: Remove these top-level variable declarations entirely:
  const CSV_BASE = ...
  const CSV_FILES = { ... }   (the whole multi-line object)

CHANGE 3: Remove these three functions entirely:
  function parseCSV(text) { ... }
  async function loadCSV(key) { ... }
  async function loadAllData() { ... }

CHANGE 4: Replace the entire init() function body with:

  async function init() {
    setStatus('loading', 'Loading analytics data...');
    try {
      const res = await fetch('/api/analytics/all');
      if (!res.ok) throw new Error('API returned ' + res.status);
      const json = await res.json();

      DATA.overview           = json.overview;
      DATA.watchByDay         = json.watchByDay;
      DATA.subsByDay          = json.subsByDay;
      DATA.trafficByDay       = json.trafficByDay;
      DATA.trafficSource      = json.trafficSource;
      DATA.content            = json.content;
      DATA.contentVid         = json.content;
      DATA.engagement         = json.engagement;
      DATA.videoByDay         = json.videoByDay;
      DATA.videoTrafficSource = json.videoTrafficSource;
      DATA.retention          = json.retention;
      DATA.country            = json.country;
      DATA.device             = json.device;
      DATA.deviceOs           = json.deviceOs;
      DATA.os                 = json.os;
      DATA.subStatus          = json.subStatus;
      DATA.searchDetail       = json.searchDetail;
      DATA.browseDetail       = json.browseDetail;
      DATA.externalDetail     = json.externalDetail;
      DATA.sharing            = json.sharing;
      DATA.playback           = json.playback;
      DATA.ytProduct          = json.ytProduct;
      DATA.liveOnDemand       = json.liveOnDemand;

      const days = json.watchByDay?.length || 0;
      setStatus('ok', `Loaded ${days} days of data from Vercel Postgres`);
      setupDateFilter();
      rebuildAll();
    } catch (e) {
      setStatus('err', 'Failed to load: ' + e.message);
      console.error(e);
    }
  }

CHANGE 5: In the <header> subtitle, change
  "Live from CSV Data"
  to
  "Live from Vercel Postgres"

CHANGE 6: In the status bar initial text, change
  "Loading CSV files..."
  to
  "Loading analytics data..."
```

---

## STEP 5 — Move Dashboard to /public

**Tell Codex:**

```
Copy youtube_analytics_dashboard.html into the public/ folder of this
Next.js project. The path must be:
  public/youtube_analytics_dashboard.html

The fetch('/api/analytics/all') in the HTML uses a relative path, which
works correctly because both files are served from the same Vercel domain.

Do not modify the file — just copy it to that location.
```

---

## STEP 6 — GitHub Actions Workflow

**Tell Codex:**

```
Create .github/workflows/refresh-analytics.yml with this exact content.

IMPORTANT: Use python3 throughout — not python. Ubuntu runners do not
guarantee a `python` alias.

name: Refresh YouTube Analytics

on:
  schedule:
    - cron: '30 1 * * *'   # 07:00 IST daily (01:30 UTC)
  workflow_dispatch:

jobs:
  refresh:
    runs-on: ubuntu-latest
    steps:
      - name: Checkout repo
        uses: actions/checkout@v4

      - name: Set up Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'
          cache: 'pip'

      - name: Install Python dependencies
        run: pip3 install -r requirements.txt

      - name: Recreate token.json
        run: |
          cat > token.json << 'TOKENEOF'
          {
            "token": null,
            "refresh_token": "${{ secrets.YOUTUBE_REFRESH_TOKEN }}",
            "token_uri": "https://oauth2.googleapis.com/token",
            "client_id": "${{ secrets.YOUTUBE_CLIENT_ID }}",
            "client_secret": "${{ secrets.YOUTUBE_CLIENT_SECRET }}",
            "scopes": [
              "https://www.googleapis.com/auth/yt-analytics.readonly",
              "https://www.googleapis.com/auth/youtube.readonly"
            ],
            "expiry": null
          }
          TOKENEOF

      - name: Recreate client_secret.json
        run: |
          cat > client_secret.json << 'SECRETEOF'
          {
            "installed": {
              "client_id": "${{ secrets.YOUTUBE_CLIENT_ID }}",
              "client_secret": "${{ secrets.YOUTUBE_CLIENT_SECRET }}",
              "redirect_uris": ["urn:ietf:wg:oauth:2.0:oob","http://localhost"],
              "auth_uri": "https://accounts.google.com/o/oauth2/auth",
              "token_uri": "https://oauth2.googleapis.com/token"
            }
          }
          SECRETEOF

      - name: Run analytics exporter
        env:
          DATABASE_URL: ${{ secrets.DATABASE_URL }}
        run: python3 youtube_analytics_exporter.py

Also create requirements.txt with:
  google-auth-oauthlib>=1.0.0
  google-auth-httplib2>=0.2.0
  google-api-python-client>=2.0.0
  pandas>=2.0.0
  psycopg2-binary>=2.9.0
  python-dotenv>=1.0.0
```

---

## STEP 7 — Add GitHub Secrets  [MANUAL]

GitHub repo → **Settings → Secrets and variables → Actions → New repository secret**

| Secret name | Value |
|---|---|
| `DATABASE_URL` | Vercel Dashboard → Storage → your DB → `.env.local` tab → `POSTGRES_URL` |
| `YOUTUBE_REFRESH_TOKEN` | Open `token.json` → copy the `refresh_token` string only (no quotes) |
| `YOUTUBE_CLIENT_ID` | Open `client_secret.json` → `installed.client_id` |
| `YOUTUBE_CLIENT_SECRET` | Open `client_secret.json` → `installed.client_secret` |

---

## STEP 8 — Deploy and Verify

```bash
# 1. Create tables (run once)
psql $DATABASE_URL -f schema.sql

# 2. Test exporter locally — must print "✅ Upserted N rows → yt_*" for each table
DATABASE_URL=your_url python3 youtube_analytics_exporter.py

# 3. Push to GitHub — Vercel auto-deploys
git add .
git commit -m "Add Vercel Postgres backend and analytics API"
git push

# 4. Verify the API endpoint returns data
curl https://your-project.vercel.app/api/analytics/all | python3 -m json.tool | head -40

# 5. Open the live dashboard
open https://your-project.vercel.app/youtube_analytics_dashboard.html

# 6. Trigger the GitHub Action manually to test CI
#    GitHub → Actions tab → Refresh YouTube Analytics → Run workflow
```

---

## Quick Fixes for Common Errors

| Error | Fix |
|---|---|
| `relation "yt_watch_by_day" does not exist` | Schema SQL hasn't been run yet |
| Dashboard shows "API returned 500" | Check Vercel function logs; usually a missing env var |
| Dashboard shows "API returned 200" but charts empty | Exporter hasn't run yet — run it locally first |
| GitHub Action fails: `python: command not found` | Ensure all `python` calls in the exporter are `python3` |
| GitHub Action fails on token | Paste just the raw token value as secret — no surrounding quotes |
| `psycopg2.OperationalError: SSL required` | Append `?sslmode=require` to DATABASE_URL |
| Local test: `fetch /api/analytics/all` fails | Run `vercel dev` locally, not a plain static server |
