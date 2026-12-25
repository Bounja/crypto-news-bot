import os
import re
import json
import html
import time
import urllib.request
import urllib.parse
import urllib.error
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

# ==========================================
# 1. الإعدادات والعملات الـ 7
# ==========================================

HISTORY_FILE = "sent_news.json"
MAX_NEWS_PER_RUN = 5          # أقصى عدد أخبار فـ كل تشغيل باش ما يبلوكيكش تلغرام
NEWS_MAX_AGE_HOURS = 24       # يجيب غير أخبار آخر 24 ساعة وما يعاودش يصيفط اللي دازو

# إيلا بغيتي يوصلك تقرير الأسعار كل 5 دقايق ديما حتى بلا أخبار، بدّل False لـ True
SEND_PRICE_SUMMARY_ALWAYS = False

# جميع العملات المراقبة
COINS = {
    "STRK": {"pair": "STRKUSDT", "queries": ["STRK", "Starknet", "StarkWare"]},
    "PHA":  {"pair": "PHAUSDT",  "queries": ["PHA", "Phala Network", "Phala"]},
    "ROSE": {"pair": "ROSEUSDT", "queries": ["ROSE", "Oasis Network", "Oasis Protocol"]},
    "ATOM": {"pair": "ATOMUSDT", "queries": ["ATOM", "Cosmos Hub", "Cosmos"]},
    "NIL":  {"pair": "NILUSDT",  "queries": ["NIL", "Nillion"]},
    "FHE":  {"pair": "FHEUSDT",  "queries": ["FHE", "Mind Network"]},
    "RLC":  {"pair": "RLCUSDT",  "queries": ["RLC", "iExec", "iExec RLC"]},
}

# قنوات تلغرام العمومية
TELEGRAM_CHANNELS = [
    "WatcherGuru",
    "WuBlockchain",
    "binance_announcements",
    "Cointelegraph",
]

# مواقع الأخبار العالمية (RSS)
RSS_FEEDS = {
    "CoinTelegraph": "https://cointelegraph.com/rss",
    "CoinDesk": "https://www.coindesk.com/arc/outboundfeeds/rss/",
    "Decrypt": "https://decrypt.co/feed",
    "CryptoSlate": "https://cryptoslate.com/feed/",
}

# كلمات الأخبار الكبيرة
BIG_NEWS_KEYWORDS = [
    "listing", "listed", "binance", "coinbase", "upbit", "okx", "bybit",
    "partnership", "partner", "collaboration", "integration",
    "mainnet", "upgrade", "hard fork", "v2", "launch", "airdrop",
    "burn", "etf", "sec", "hack", "exploit", "delist", "acquisition",
    "funding", "investment", "whale", "surge", "breakout", "all-time high",
    "ai", "quantum", "إدراج", "شراكة", "تحديث", "حرق", "عاجل", "بينانس"
]

# كلمات الأحداث القريبة
EVENT_KEYWORDS = [
    "unlock", "token unlock", "upcoming", "scheduled", "roadmap",
    "snapshot", "tomorrow", "next week", "conference", "summit",
    "vote", "governance", "proposal", "halving", "will list",
    "set to launch", "launching on", "upgrade on", "حدث", "قريب", "فتح قفل"
]

# إعدادات تنبيهات الفوليوم والسعر (شمعة 5 دقائق)
VOLUME_SPIKE_MULTIPLIER = 2.5   # تنبيه إيلا الفوليوم ضرب فـ 2.5 مرة مقارنة بالمعدل
PRICE_MOVE_PERCENT = 1.5        # تنبيه إيلا السعر تحرك بـ 1.5% أو كثر فـ 5 دقايق

# ==========================================
# 2. الربط مع تلغرام وملف الأرشيف
# ==========================================

BOT_TOKEN = (
    os.environ.get("TELEGRAM_TOKEN")
    or os.environ.get("TELEGRAM_BOT_TOKEN")
    or os.environ.get("BOT_TOKEN")
    or ""
).strip()

CHAT_ID = (
    os.environ.get("TELEGRAM_CHAT_ID")
    or os.environ.get("CHAT_ID")
    or ""
).strip().lstrip("#")

HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}


def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, list):
                return [str(x) for x in data]
            if isinstance(data, dict):
                return [str(k) for k in data.keys()]
    except Exception as e:
        print("History load warning:", e)
    return []


def save_history(history_list):
    try:
        with open(HISTORY_FILE, "w", encoding="utf-8") as f:
            json.dump(history_list[-600:], f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("History save error:", e)


def fetch_url(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("Missing TELEGRAM_TOKEN or TELEGRAM_CHAT_ID in GitHub Secrets.")
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            print("Telegram OK:", resp.status)
            time.sleep(0.5)
            return True
    except urllib.error.HTTPError as e:
        print("Telegram HTTP error:", e.code, e.read().decode("utf-8", errors="ignore"))
        return False
    except Exception as e:
        print("Telegram error:", e)
        return False


def has_keyword(text, keywords, smart_case=False):
    for kw in keywords:
        # الرموز المختصرة بحال ROSE و NIL كتتطابق غير بحروف كبيرة باش ما يتغالطش مع الكلمات الإنجليزية العادية
        flags = 0 if (smart_case and kw.isupper()) else re.IGNORECASE
        if re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", text, flags):
            return True
    return False


def match_coins(text):
    matched = []
    for symbol, cfg in COINS.items():
        if has_keyword(text, cfg["queries"], smart_case=True):
            matched.append(symbol)
    return matched


def classify_news(text):
    if has_keyword(text, EVENT_KEYWORDS):
        return "event"
    if has_keyword(text, BIG_NEWS_KEYWORDS):
        return "big"
    return "normal"


# ==========================================
# 3. جلب الأخبار (Google News + RSS + تلغرام)
# ==========================================

def check_google_news(cutoff_time, seen_set):
    alerts = []
    for symbol, cfg in COINS.items():
        query_terms = " OR ".join(f'"{q}"' for q in cfg["queries"])
        q = urllib.parse.quote(f"({query_terms}) crypto")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
        try:
            xml_data = fetch_url(url)
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:8]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                pub_raw = (item.findtext("pubDate") or "").strip()
                if not link or link in seen_set or not title:
                    continue
                if pub_raw:
                    try:
                        pub_dt = parsedate_to_datetime(pub_raw)
                        if pub_dt.tzinfo is None:
                            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                        if pub_dt < cutoff_time:
                            continue
                    except Exception:
                        pass
                alerts.append({
                    "id": link,
                    "type": classify_news(title),
                    "coins": [symbol],
                    "source": "Google News",
                    "text": title,
                    "link": link,
                })
        except Exception as e:
            print(f"Google News error ({symbol}):", e)
    return alerts


def check_rss(cutoff_time, seen_set):
    alerts = []
    for source_name, url in RSS_FEEDS.items():
        try:
            xml_data = fetch_url(url)
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:20]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
                pub_raw = (item.findtext("pubDate") or "").strip()
                if not link or link in seen_set:
                    continue
                if pub_raw:
                    try:
                        pub_dt = parsedate_to_datetime(pub_raw)
                        if pub_dt.tzinfo is None:
                            pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                        if pub_dt < cutoff_time:
                            continue
                    except Exception:
                        pass
                full_text = f"{title} {desc}"
                coins = match_coins(full_text)
                if not coins:
                    continue
                alerts.append({
                    "id": link,
                    "type": classify_news(full_text),
                    "coins": coins,
                    "source": source_name,
                    "text": title,
                    "link": link,
                })
        except Exception as e:
            print(f"RSS error ({source_name}):", e)
    return alerts


def check_telegram_channels(cutoff_time, seen_set):
    alerts = []
    for channel in TELEGRAM_CHANNELS:
        try:
            page = fetch_url(f"https://t.me/s/{channel}")
            blocks = page.split("tgme_widget_message_wrap")[1:]
            for block in blocks[-15:]:
                post_m = re.search(r'data-post="([^"]+)"', block)
                if not post_m:
                    continue
                link = f"https://t.me/{post_m.group(1)}"
                if link in seen_set:
                    continue
                time_m = re.search(r'<time[^>]+datetime="([^"]+)"', block)
                if time_m:
                    try:
                        pub_dt = datetime.fromisoformat(time_m.group(1).replace("Z", "+00:00"))
                        if pub_dt < cutoff_time:
                            continue
                    except Exception:
                        pass
                text_m = re.search(
                    r'<div class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>',
                    block,
                    re.S,
                )
                if not text_m:
                    continue
                raw_text = re.sub(r"<br\s*/?>", "\n", text_m.group(1))
                clean_text = html.unescape(re.sub(r"<[^>]+>", "", raw_text)).strip()
                coins = match_coins(clean_text)
                if not coins:
                    continue
                alerts.append({
                    "id": link,
                    "type": classify_news(clean_text),
                    "coins": coins,
                    "source": f"تلغرام @{channel}",
                    "text": clean_text[:350] + ("..." if len(clean_text) > 350 else ""),
                    "link": link,
                })
        except Exception as e:
            print(f"Telegram channel error (@{channel}):", e)
    return alerts


# ==========================================
# 4. مراقبة الفوليوم والسعر (Binance Spot / Futures + MEXC)
# ==========================================

def fetch_klines(pair):
    sources = [
        ("Binance", f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval=5m&limit=13"),
        ("Binance Futures", f"https://fapi.binance.com/fapi/v1/klines?symbol={pair}&interval=5m&limit=13"),
        ("MEXC", f"https://api.mexc.com/api/v3/klines?symbol={pair}&interval=5m&limit=13"),
    ]
    for exchange_name, url in sources:
        try:
            data = json.loads(fetch_url(url))
            if isinstance(data, list) and len(data) >= 5:
                return exchange_name, data
        except Exception:
            continue
    return None, None


def check_market_activity(seen_set):
    spike_messages = []
    summary_lines = []

    for symbol, cfg in COINS.items():
        pair = cfg["pair"]
        exchange_name, klines = fetch_klines(pair)
        if not klines:
            print(f"Market data unavailable for {pair}")
            continue

        try:
            closed = klines[-2]
            prev_candles = klines[:-2]

            open_time = closed[0]
            open_p = float(closed[1])
            close_p = float(closed[4])
            vol_usdt = float(closed[7])
            avg_vol = sum(float(k[7]) for k in prev_candles) / len(prev_candles)

            change_pct = ((close_p - open_p) / open_p * 100) if open_p > 0 else 0.0
            vol_ratio = (vol_usdt / avg_vol) if avg_vol > 0 else 0.0

            live_price = float(klines[-1][4])
            arrow = "🟢" if change_pct >= 0 else "🔴"
            summary_lines.append(f"{arrow} <b>{symbol}</b>: <code>${live_price:.5f}</code> ({change_pct:+.2f}%)")

            spike_id = f"spike_{pair}_{open_time}"
            if spike_id not in seen_set and (
                vol_ratio >= VOLUME_SPIKE_MULTIPLIER or abs(change_pct) >= PRICE_MOVE_PERCENT
            ):
                direction = "صعود قوي 📈" if change_pct >= 0 else "هبوط قوي 📉"
                msg = (
                    f"🔥 <b>تنبيه حركة / فوليوم فـ {exchange_name}</b>\n"
                    f"🪙 العملة: <b>#{symbol}</b> ({pair})\n"
                    f"💵 السعر الحالي: <code>${live_price:.5f}</code>\n"
                    f"⚡ التغيّر (5 دقايق): <b>{change_pct:+.2f}%</b> ({direction})\n"
                    f"📊 الفوليوم: <b>${vol_usdt:,.0f}</b> (<b>{vol_ratio:.1f}x</b> المعدل)"
                )
                spike_messages.append((spike_id, msg))
        except Exception as e:
            print(f"Market parse error ({pair}):", e)

    return spike_messages, summary_lines


# ==========================================
# 5. التشغيل الرئيسي
# ==========================================

def main():
    history = load_history()
    seen_set = set(history)

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=NEWS_MAX_AGE_HOURS)

    sent_anything = False

    # 1) فحص الفوليوم وحركة السعر
    spikes, summary_lines = check_market_activity(seen_set)
    for spike_id, msg in spikes:
        if send_telegram(msg):
            history.append(spike_id)
            seen_set.add(spike_id)
            sent_anything = True

    # 2) فحص الأخبار (Google News + RSS + قنوات تلغرام)
    raw_alerts = (
        check_google_news(cutoff, seen_set)
        + check_rss(cutoff, seen_set)
        + check_telegram_channels(cutoff, seen_set)
    )

    priority = {"event": 0, "big": 1, "normal": 2}
    raw_alerts.sort(key=lambda x: priority.get(x["type"], 2))

    sent_news_count = 0
    for alert in raw_alerts:
        if sent_news_count >= MAX_NEWS_PER_RUN:
            break
        if alert["id"] in seen_set:
            continue

        if alert["type"] == "event":
            badge = "📅 <b>حدث قريب / مرتقب</b>"
        elif alert["type"] == "big":
            badge = "🚨 <b>خبر كبير</b>"
        else:
            badge = "📰 <b>خبر جديد</b>"

        tags = " ".join(f"#{c}" for c in alert["coins"])
        safe_text = html.escape(alert["text"])
        safe_source = html.escape(alert["source"])

        msg = (
            f"{badge}\n"
            f"🪙 العملات: {tags}\n"
            f"📡 المصدر: {safe_source}\n\n"
            f"{safe_text}\n\n"
            f"🔗 <a href=\"{alert['link']}\">قراءة التفاصيل</a>"
        )

        if send_telegram(msg):
            history.append(alert["id"])
            seen_set.add(alert["id"])
            sent_news_count += 1
            sent_anything = True

    # 3) إرسال ملخص الأسعار كل 5 دقايق إيلا كانت الميزة مفعّلة
    if SEND_PRICE_SUMMARY_ALWAYS and not sent_anything and summary_lines:
        summary_msg = "📊 <b>تحديث الأسعار (كل 5 دقايق):</b>\n\n" + "\n".join(summary_lines)
        send_telegram(summary_msg)
        sent_anything = True

    save_history(history)

    if not sent_anything:
        print("Done: No new news or volume spikes this run.")


if __name__ == "__main__":
    main()
