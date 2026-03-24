# What I Understood — Multi-Channel YouTube Analytics Data Model

---

## The Big Picture

This is a **multi-channel YouTube analytics system** tracking 5 channels:

| Channel | Short Name |
|---|---|
| Mens Health | mens_health |
| Piles | piles |
| Urology | urology |
| Laparo | laparo |
| Insurance Channel | insurance |

Data flows at **3 levels**:
```
Network Level  →  all 5 channels combined, daily metrics
Channel Level  →  one channel at a time, daily + traffic source
Video Level    →  one video at a time, growth from publish date
```

---

## Level 1 — Network Daily Summary

One row per day. Covers the full network (all 5 channels combined).

| Column | Example |
|---|---|
| date | 1-March-2026 |
| total_views | 4100 |
| total_engaged_views | 1230 |
| total_subscribers_added | 97 |
| total_likes | 164 |

**Trend observed:** Views grew from 4,100 on Mar 1 → 17,618 on Mar 9 (+330% in 9 days). Subscribers grew from 97 → 420 in same window. Strong growth signal.

---

## Level 2 — Channel Daily Breakdown

Same daily rows but split by channel for each metric:

**Views by channel per day:**
| date | mens_health | piles | urology | laparo | insurance |
|---|---|---|---|---|---|
| 1-Mar | 1800 | 1100 | 400 | 500 | 300 |
| … | … | … | … | … | … |

Same shape tables exist for:
- `engaged_views` per channel per day
- `subscribers_added` per channel per day

**Traffic source summary (for the date range):**
Each channel has a total breakdown:
| channel | views | feed_views | search_views | other_views |
|---|---|---|---|---|
| Mens Health | 10800 | 2378 | 6480 | 1541 |
| Piles | 34066 | 11923 | 20439 | 1704 |
| … | … | … | … | … |

**Channel-level daily traffic source (when one channel is filtered):**
Piles example:
| date | views | feed_views | search_views | other_views |
|---|---|---|---|---|
| 1-Mar | 1100 | 385 | 660 | 55 |
| 2-Mar | 1929 | 675 | 1157 | 97 |

---

## How Filters Work

The dashboard has two active filters at all times:
- **Channel filter** — which of the 5 channels you're looking at (or "All")
- **Date range filter** — from/to dates

These two filters together gate what data is shown at each level:

| Filter state | What's visible |
|---|---|
| No channel, any date | Network daily totals, all-channel traffic summary |
| Channel selected + date range | Daily traffic breakdown, video list, keyword table, D1/D2 growth |
| Channel + date range + video clicked | Single video D1/D2 chart |

The traffic source summary table (Feed/Search/Others per channel) uses the **date range filter only** — it shows all 5 channels side by side for that period.

The Piles daily traffic, video performance, keyword, and D1/D2 tables all use **both filters together** (Channel = Piles + Date range = 1-Mar to 9-Mar in the sample data).

---

## Level 3 — Video Performance (within a channel + date range)

When you filter to a specific channel + date range, you see each video:

| Column | Meaning |
|---|---|
| video_title | e.g. "Video-1" |
| published_date | When it was posted |
| first_24hr_views | Views in first 24 hours after publish |
| total_views_in_range | Views in the selected date range |
| feed_views | From Shorts feed / browse |
| search_views | From YouTube search |
| other_views | External / direct |

**Key insight:** `first_24hr_views` is a strong early signal — Video-6 got 2379 first-day views vs Video-4 which got only 689.

---

## Level 4 — Search Keyword Performance (within a channel)

| Column | Meaning |
|---|---|
| keyword | Search term e.g. "Piles ka ilaj" |
| impressions | How many times shown in search |
| ctr | Click-through rate e.g. 8% |
| top_video_title | Which video captures this keyword |
| views_from_keyword | Views driven |

Example:
- "Piles ka ilaj" → 4413 impressions, 8% CTR → Video-1 → 353 views
- "Fissure treatment" → 3565, 7% CTR → Video-3 → 249 views

---

## Level 5 — Video Growth Trajectory (D1, D2, D3…)

This is the most unique dimension. Instead of calendar dates, views are tracked by **days since the video was published**.

| video | D1 | D2 | D3 | D4 | D5 | D6 |
|---|---|---|---|---|---|---|
| Video-1 | 1024 | 512 | 256 | 128 | 64 | 32 |
| Video-2 | 163 | 264 | 128 | 256 | 512 | — |

This lets you compare how fast different videos grow regardless of when they were published. Classic "video velocity" analysis.

---

## What's New Compared to Current Dashboard

The current dashboard (single channel — Health Insurance Guide India) tracks:
- One channel, daily views, traffic sources, per-video breakdown

**This new dataset adds:**

| New capability | What it enables |
|---|---|
| 5 channels in one system | Cross-channel comparison |
| Channel filter UI | Drill down into one channel |
| `first_24hr_views` per video | Predict video success early |
| Search keyword → CTR → video mapping | SEO performance by keyword |
| D1/D2/D3 growth by days-since-publish | Compare video velocity across age groups |
| Network-level daily KPIs | See the whole business in one view |

---

## Proposed Data Schema (New Tables Needed)

```
channels              → id, name, slug
network_daily         → date, views, engaged_views, subscribers, likes
channel_daily         → channel_id, date, views, engaged_views, subscribers
channel_traffic_daily → channel_id, date, feed_views, search_views, other_views
videos                → video_id, channel_id, title, published_date
video_performance     → video_id, date_range_start, date_range_end, total_views, feed_views, search_views, other_views, first_24hr_views
video_daily_growth    → video_id, day_number (1,2,3...), views
search_keywords       → channel_id, keyword, impressions, ctr, top_video_id, views
```

---

## Open Questions

1. Is this data coming from YouTube Analytics API or a manual export?
2. Are these 5 real channel names or anonymised for this sample?
3. Should the existing single-channel dashboard be merged into this, or built as a separate multi-channel dashboard?
4. The D1/D2 data for Video-3 through Video-8 is blank — is that because the videos are too new, or data not yet collected?
