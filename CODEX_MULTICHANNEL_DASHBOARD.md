# Codex Prompt — Multi-Channel YouTube Analytics Dashboard

---

## Context (give this to Codex first)

```
I run a YouTube network with 5 channels:
- Mens Health
- Piles
- Urology
- Laparo
- Insurance Channel

I want to build a single analytics dashboard that shows performance across
all 5 channels with the ability to drill into one channel and then into
individual videos.

The dashboard should have 3 levels of view:
1. Network view  — all channels combined, daily trends
2. Channel view  — one channel selected, daily + traffic source + videos
3. Video view    — one video, growth by days since publish + search keywords
```

---

## Codex Prompt — Database Schema

```
Create schema.sql with these tables for a multi-channel YouTube analytics system.

-- Master channel list
CREATE TABLE IF NOT EXISTS channels (
  id SERIAL PRIMARY KEY,
  name TEXT NOT NULL,
  slug TEXT NOT NULL UNIQUE   -- e.g. 'piles', 'mens_health'
);

-- Network-level daily (all channels combined)
CREATE TABLE IF NOT EXISTS network_daily (
  id SERIAL PRIMARY KEY,
  date DATE NOT NULL,
  total_views INT,
  total_engaged_views INT,
  total_subscribers INT,
  total_likes INT,
  UNIQUE(date)
);

-- Per-channel daily metrics
CREATE TABLE IF NOT EXISTS channel_daily (
  id SERIAL PRIMARY KEY,
  channel_id INT REFERENCES channels(id),
  date DATE NOT NULL,
  views INT,
  engaged_views INT,
  subscribers_added INT,
  UNIQUE(channel_id, date)
);

-- Per-channel daily traffic source breakdown
CREATE TABLE IF NOT EXISTS channel_traffic_daily (
  id SERIAL PRIMARY KEY,
  channel_id INT REFERENCES channels(id),
  date DATE NOT NULL,
  feed_views INT,
  search_views INT,
  other_views INT,
  UNIQUE(channel_id, date)
);

-- Video master list
CREATE TABLE IF NOT EXISTS videos (
  id SERIAL PRIMARY KEY,
  video_id TEXT NOT NULL UNIQUE,  -- YouTube video ID
  channel_id INT REFERENCES channels(id),
  title TEXT,
  published_date DATE
);

-- Per-video performance in a date range
CREATE TABLE IF NOT EXISTS video_performance (
  id SERIAL PRIMARY KEY,
  video_id TEXT REFERENCES videos(video_id),
  range_start DATE NOT NULL,
  range_end DATE NOT NULL,
  total_views INT,
  feed_views INT,
  search_views INT,
  other_views INT,
  first_24hr_views INT,
  UNIQUE(video_id, range_start, range_end)
);

-- Video daily growth (D1, D2, D3... days since publish)
CREATE TABLE IF NOT EXISTS video_daily_growth (
  id SERIAL PRIMARY KEY,
  video_id TEXT REFERENCES videos(video_id),
  day_number INT NOT NULL,   -- 1 = first day after publish, 2 = second day, etc.
  views INT,
  UNIQUE(video_id, day_number)
);

-- Search keyword performance per channel
CREATE TABLE IF NOT EXISTS search_keywords (
  id SERIAL PRIMARY KEY,
  channel_id INT REFERENCES channels(id),
  keyword TEXT NOT NULL,
  impressions INT,
  ctr NUMERIC(5,2),         -- percentage e.g. 8.00
  top_video_id TEXT REFERENCES videos(video_id),
  views_from_keyword INT,
  range_start DATE,
  range_end DATE,
  UNIQUE(channel_id, keyword, range_start, range_end)
);

-- Seed the 5 channels
INSERT INTO channels (name, slug) VALUES
  ('Mens Health',       'mens_health'),
  ('Piles',             'piles'),
  ('Urology',           'urology'),
  ('Laparo',            'laparo'),
  ('Insurance Channel', 'insurance')
ON CONFLICT (slug) DO NOTHING;
```

---

## Codex Prompt — API Routes

```
Create the following Next.js API routes in pages/api/multichannel/

1. pages/api/multichannel/network.js
   Query: SELECT date, total_views, total_engaged_views, total_subscribers, total_likes
          FROM network_daily ORDER BY date ASC
   Returns: { rows: [...] }

2. pages/api/multichannel/channels.js
   Query: SELECT c.id, c.name, c.slug,
                 SUM(cd.views) as total_views,
                 SUM(cd.engaged_views) as total_engaged,
                 SUM(cd.subscribers_added) as total_subs
          FROM channels c
          LEFT JOIN channel_daily cd ON cd.channel_id = c.id
          WHERE cd.date BETWEEN $1 AND $2
          GROUP BY c.id, c.name, c.slug
          ORDER BY total_views DESC
   Accepts query params: ?from=2026-03-01&to=2026-03-09
   Returns: { rows: [...] }

3. pages/api/multichannel/channel-daily.js
   Query: SELECT cd.date, cd.views, cd.engaged_views, cd.subscribers_added,
                 COALESCE(ct.feed_views,0) as feed_views,
                 COALESCE(ct.search_views,0) as search_views,
                 COALESCE(ct.other_views,0) as other_views
          FROM channel_daily cd
          LEFT JOIN channel_traffic_daily ct
            ON ct.channel_id = cd.channel_id AND ct.date = cd.date
          WHERE cd.channel_id = $1
            AND cd.date BETWEEN $2 AND $3
          ORDER BY cd.date ASC
   Accepts query params: ?channel_id=2&from=2026-03-01&to=2026-03-09
   Returns: { rows: [...] }

4. pages/api/multichannel/videos.js
   Query: SELECT v.video_id, v.title, v.published_date,
                 vp.total_views, vp.feed_views, vp.search_views,
                 vp.other_views, vp.first_24hr_views
          FROM videos v
          LEFT JOIN video_performance vp ON vp.video_id = v.video_id
            AND vp.range_start = $2 AND vp.range_end = $3
          WHERE v.channel_id = $1
          ORDER BY vp.total_views DESC
   Accepts query params: ?channel_id=2&from=2026-03-01&to=2026-03-09
   Returns: { rows: [...] }

5. pages/api/multichannel/video-growth.js
   Query: SELECT day_number, views
          FROM video_daily_growth
          WHERE video_id = $1
          ORDER BY day_number ASC
   Accepts query params: ?video_id=VIDEO_ID
   Returns: { rows: [...] }

6. pages/api/multichannel/keywords.js
   Query: SELECT keyword, impressions, ctr, top_video_id, views_from_keyword
          FROM search_keywords
          WHERE channel_id = $1
            AND range_start = $2 AND range_end = $3
          ORDER BY views_from_keyword DESC
   Accepts query params: ?channel_id=2&from=2026-03-01&to=2026-03-09
   Returns: { rows: [...] }

All routes:
- Use @vercel/postgres sql template tag
- Return 405 for non-GET requests
- Return 500 with error message on failure
- Set Cache-Control: s-maxage=1800, stale-while-revalidate
```

---

## Codex Prompt — Dashboard HTML

```
Create a new file public/multichannel_dashboard.html

This is a standalone HTML file (no React, no build step) that uses
Chart.js 4.4.1 from CDN. It shows a 3-level YouTube analytics dashboard.

LEVEL 1 — Network View (default on load)
  Top section:
  - 4 KPI cards: Total Views, Total Engaged, Total Subscribers, Total Likes
  - Each KPI card shows trend arrow vs previous period (compare first half vs second half)

  Charts:
  - Line chart: Daily total views across the network (with 7-day moving average)
  - Bar chart: Views by channel (stacked, one colour per channel)
  - Bar chart: Subscribers by channel per day (stacked)

  Channel cards below charts:
  - One card per channel showing: name, total views, total subs, top traffic source
  - Clicking a card drills into LEVEL 2 for that channel

LEVEL 2 — Channel View (when a channel is selected)
  Header: channel name + back button to return to Level 1

  IMPORTANT: All Level 2 data requires BOTH filters to be set:
  - Channel filter (which channel)
  - Date range filter (from / to)
  Show a "from / to" date picker prominently at the top of Level 2.
  Do not fetch any Level 2 data until both are set.
  Show a placeholder "Select a date range to load data" if dates not chosen.

  KPI cards: Views, Engaged Views, Subscribers, Feed %, Search %

  Charts:
  - Line chart: Daily views with feed/search/other as stacked areas
  - Bar chart: Traffic source breakdown (feed vs search vs other)

  Video performance table:
  Columns: Video Title | Published | First 24h Views | Total Views | Feed | Search | Other
  Sorted by Total Views desc
  Clicking a row drills into LEVEL 3 for that video

  Search keywords table:
  Columns: Keyword | Impressions | CTR | Top Video | Views

LEVEL 3 — Video View (when a video is selected)
  Header: video title + back buttons (→ Channel → Network)

  KPI cards: First 24h Views, Total Views in Range, Feed %, Search %

  Charts:
  - Line chart: Views by D1, D2, D3... (days since publish)
    X axis: D1, D2, D3...
    Y axis: views
    Show a benchmark line: average D1/D2/D3 across all videos on this channel

STYLES:
- Dark theme by default, same as existing dashboard:
  --bg: #0f0f0f; --card: #1a1a2e; --accent: #ff0050; --accent2: #00d4ff
- Responsive (mobile friendly)
- Back navigation must work cleanly without page reload

DATA LOADING:
- On init: fetch /api/multichannel/network → renders Level 1
- Level 1 also shows traffic source summary per channel using date range
  (default to last 30 days, user can change)

- When channel selected (Level 2):
  - Require BOTH channel + date range before fetching
  - Fetch in parallel:
    /api/multichannel/channel-daily?channel_id=X&from=Y&to=Z
    /api/multichannel/videos?channel_id=X&from=Y&to=Z
    /api/multichannel/keywords?channel_id=X&from=Y&to=Z
  - If date range not yet set, show "Pick a date range above to load channel data"

- When video row clicked (Level 3):
  - Fetch /api/multichannel/video-growth?video_id=X
  - Also show keyword rows that map to this video (filter from already-loaded keywords)

- Show loading spinner between all transitions
- Preserve selected channel + date range in URL params so page can be bookmarked
```

---

## Codex Prompt — Python Exporter Extension

```
Extend youtube_analytics_exporter.py to also fetch and upsert
multi-channel data into the new schema tables.

The exporter currently handles one channel (Health Insurance Guide India).
Add a CHANNELS config at the top of the file:

CHANNELS = [
  { "name": "Mens Health",       "slug": "mens_health",  "channel_id": "UC_REPLACE_1" },
  { "name": "Piles",             "slug": "piles",        "channel_id": "UC_REPLACE_2" },
  { "name": "Urology",           "slug": "urology",      "channel_id": "UC_REPLACE_3" },
  { "name": "Laparo",            "slug": "laparo",       "channel_id": "UC_REPLACE_4" },
  { "name": "Insurance Channel", "slug": "insurance",    "channel_id": "UC_REPLACE_5" },
]

Add these new functions:

1. fetch_network_daily(service, start_date, end_date)
   → Sum views, engagedViews, subscribersGained, likes across all channels
   → Upsert into network_daily

2. fetch_channel_daily(service, channel_id, db_channel_id, start_date, end_date)
   → dimensions="day", metrics="views,engagedViews,subscribersGained"
   → filters="channel==CHANNEL_ID"
   → Upsert into channel_daily

3. fetch_channel_traffic_daily(service, channel_id, db_channel_id, start_date, end_date)
   → dimensions="day,insightTrafficSourceType"
   → metrics="views"
   → Group Feed (BROWSE, SHORTS, SUBSCRIPTIONS) vs Search (YT_SEARCH) vs Other
   → Upsert into channel_traffic_daily

4. fetch_video_first24h(service, video_id, published_date)
   → dimensions="day", filters="video==VIDEO_ID"
   → metrics="views"
   → Find the row where day == published_date, return views
   → Upsert into video_performance.first_24hr_views

5. fetch_video_growth_by_day_number(service, video_id, published_date, days=30)
   → Fetch daily views for this video for 30 days from published_date
   → Convert calendar date → day_number (D1=1, D2=2...)
   → Upsert into video_daily_growth

Loop over CHANNELS and call functions 2, 3 for each channel.
Loop over all videos in each channel and call functions 4, 5.

Print progress: "📺 Processing channel: Piles..."
Print: "✅ Upserted N rows → channel_daily (Piles)"
```

---

## What to implement first (suggested order)

1. Schema SQL → run it
2. API routes → deploy and test with curl
3. Seed some test data manually to verify API responses
4. Dashboard HTML → test against live API
5. Exporter extension → replace test data with real data
6. Update GitHub Actions to run extended exporter
