import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi_app.services.official_media_store import OfficialMediaStore


def test_ingest_deep_creator_metrics_and_idempotency(tmp_path):
    db_file = tmp_path / "official_media.db"
    store = OfficialMediaStore(db_path=db_file)

    # 1. Ingest Douyin with 5s completion -> auto-derives 5s bounce rate
    dy_payload = {
        "runId": "run-dy-1",
        "platform": "douyin",
        "publicAccountId": "dy_brand_001",
        "accountName": "测试抖音官号",
        "collectorVersion": "1.3.0",
        "works": [
            {
                "workId": "740000000001",
                "title": "抖音深度测试视频",
                "workUrl": "https://www.douyin.com/video/740000000001",
                "publishedAt": "2026-12-01T10:00:00",
                "views": 120000,
                "likes": 4500,
                "comments": 320,
                "shares": 210,
                "favorites": 890,
                "extraMetrics": {
                    "completionRate5s": 62.5,
                    "bounceRate2s": 18.2,
                    "fullPlayRate": 24.8,
                    "avgPlayTimeSec": 19.4,
                    "followCount": 145,
                },
            }
        ],
        "daily": [
            {
                "statDate": "2026-12-01",
                "views": 50000,
                "likes": 2000,
                "comments": 120,
                "shares": 80,
                "followersTotal": 85000,
                "netFollowers": 310,
                "extraMetrics": {"newFollowers": 360, "unfollows": 50, "profileVisits": 1240},
            }
        ],
    }
    receipt1 = store.ingest(dy_payload, sync_to_analytics=True)
    assert receipt1["works"] == {"total": 1, "inserted": 1, "updated": 0}
    assert receipt1["daily"] == {"total": 1, "inserted": 1, "updated": 0}
    assert receipt1["syncedAnalytics"] == 1

    # Re-ingest same work -> idempotent update
    receipt2 = store.ingest(dy_payload, sync_to_analytics=True)
    assert receipt2["works"] == {"total": 1, "inserted": 0, "updated": 1}
    assert receipt2["daily"] == {"total": 1, "inserted": 0, "updated": 1}

    # 2. Check single-work professional diagnostics & derived 5s bounce rate
    detail = store.get_work_detail("douyin", "740000000001")
    assert detail is not None
    assert detail["completionRate5s"] == 62.5
    assert detail["bounceRate5s"] == 37.5
    assert detail["bounceRate2s"] == 18.2
    assert detail["fullPlayRate"] == 24.8
    assert detail["avgPlayTimeSec"] == 19.4
    assert detail["followCount"] == 145
    assert detail["benchmarks"]["sampleSize"] == 1

    # 3. Ingest Channels (real play count + fullPlayRate) & Xiaohongshu (CTR + exposure) & Bilibili (coin/danmaku)
    ch_receipt = store.ingest(
        {
            "platform": "channels",
            "publicAccountId": "sph_test_01",
            "accountName": "测试视频号",
            "works": [
                {
                    "workId": "ch_work_1",
                    "title": "视频号深度视频",
                    "publishedAt": "2026-12-02T09:00:00",
                    "views": 88000,
                    "likes": 1200,
                    "comments": 90,
                    "shares": 650,
                    "favorites": 980,
                    "extraMetrics": {"fullPlayRate": 31.2, "avgPlayTimeSec": 26.5, "followCount": 88},
                }
            ],
            "daily": [],
        },
        sync_to_analytics=True,
    )
    assert ch_receipt["syncedAnalytics"] == 1

    xhs_receipt = store.ingest(
        {
            "platform": "xiaohongshu",
            "publicAccountId": "xhs_01",
            "accountName": "测试小红书",
            "works": [
                {
                    "workId": "note_01",
                    "title": "小红书封面CTR测试",
                    "publishedAt": "2026-12-02T12:00:00",
                    "views": 18500,
                    "likes": 620,
                    "comments": 45,
                    "favorites": 710,
                    "shares": 33,
                    "extraMetrics": {"exposureCount": 95000, "coverCtr": 19.47, "avgPlayTimeSec": 14.2, "followCount": 42},
                }
            ],
            "daily": [],
        },
        sync_to_analytics=True,
    )
    assert xhs_receipt["works"]["inserted"] == 1

    bili_receipt = store.ingest(
        {
            "platform": "bilibili",
            "publicAccountId": "123456",
            "accountName": "测试B站官号",
            "followersTotal": 42000,
            "works": [
                {
                    "workId": "BV1xx411c7mD",
                    "title": "B站硬币弹幕测试",
                    "publishedAt": "2026-12-03T15:00:00",
                    "views": 54000,
                    "likes": 3200,
                    "comments": 210,
                    "shares": 180,
                    "favorites": 1400,
                    "extraMetrics": {"coin": 850, "danmaku": 430, "fullPlayRate": 41.0},
                }
            ],
            "daily": [
                {
                    "statDate": "2026-12-03",
                    "views": 12000,
                    "likes": 600,
                    "netFollowers": 95,
                    "followersTotal": 42000,
                    "extraMetrics": {"coins": 220, "danmaku": 110},
                }
            ],
        },
        sync_to_analytics=True,
    )
    assert bili_receipt["works"]["inserted"] == 1

    # 4. Verify overview aggregations
    ov = store.overview(days=30)
    cc = ov["creator_center"]
    assert cc["accounts_count"] == 4
    assert cc["works_count"] == 4
    assert cc["bounce_5s_covered"] == 1
    assert cc["ctr_covered"] == 1
    assert cc["full_play_covered"] == 3
    assert cc["coin_covered"] == 1
    assert cc["followers_total"] == 127000

    # 5. Verify daily & runs
    daily = store.daily_series(days=30)
    assert len(daily) == 2
    runs = store.list_runs()
    assert len(runs) == 5


def test_daily_series_anchors_to_latest_stat_date_for_exact_n_days(tmp_path):
    """7天窗口按最新有数据的日期回推满 7 天（闭区间），不会因同步滞后只剩 5 栏，也不会在当天有数据时多出第 8 栏。"""
    from datetime import date, timedelta

    store = OfficialMediaStore(db_path=tmp_path / "daily_window.db")
    latest = date.today() - timedelta(days=3)
    daily_rows = [
        {
            "statDate": (latest - timedelta(days=offset)).strftime("%Y-%m-%d"),
            "views": 100 + offset,
            "netFollowers": 10,
        }
        for offset in range(10)
    ]
    store.ingest(
        {
            "platform": "douyin",
            "publicAccountId": "dy_window_test",
            "accountName": "测试抖音号",
            "daily": daily_rows,
        },
        sync_to_analytics=False,
    )

    series_7 = store.daily_series(days=7, platform="douyin", public_account_id="dy_window_test")
    assert len(series_7) == 7
    assert series_7[0]["statDate"] == (latest - timedelta(days=6)).strftime("%Y-%m-%d")
    assert series_7[-1]["statDate"] == latest.strftime("%Y-%m-%d")

    ov_7 = store.overview(days=7, platform="douyin")
    assert ov_7["creator_center"]["daily_days"] == 7
    assert ov_7["creator_center"]["net_followers"] == 70

    # 当最新日期就是今天时，7天也应严格返回 7 天而非 8 天
    today = date.today()
    store.ingest(
        {
            "platform": "douyin",
            "publicAccountId": "dy_today_test",
            "accountName": "测试今日抖音号",
            "daily": [
                {"statDate": (today - timedelta(days=offset)).strftime("%Y-%m-%d"), "views": 50}
                for offset in range(10)
            ],
        },
        sync_to_analytics=False,
    )
    series_today_7 = store.daily_series(days=7, platform="douyin", public_account_id="dy_today_test")
    assert len(series_today_7) == 7
    assert series_today_7[0]["statDate"] == (today - timedelta(days=6)).strftime("%Y-%m-%d")
    assert series_today_7[-1]["statDate"] == today.strftime("%Y-%m-%d")
