import os
import re
import html
import urllib.request
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timezone, timedelta
from email.utils import parsedate_to_datetime

# ==========================================
# 1. الإعدادات (تقدر تعدّل هنا بسهولة)
# ==========================================

# إيلا درتي المشغّل كل 5 دقائق خليها 6، وإيلا كل 10 دقائق خليها 11
TIME_WINDOW_MINUTES = 6

# العملات اللي بغيتي تراقب (تقدر تزيد ولا تحيّد أي عملة)
COINS = {
    "STRK": ["STRK", "Starknet", "StarkWare"],
    "PHA": ["PHA", "Phala", "Phala Network"],
    "ROSE": ["ROSE", "Oasis Network", "Oasis Protocol"],
    "ATOM": ["ATOM", "Cosmos", "Cosmos Hub"],
}

# قنوات تلغرام العمومية اللي غيراقب (غير اليوزرنيم بلا @)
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

# كلمات "الأخبار الكبيرة" فقط (باش ما يعمّرش الكروب بأخبار عادية)
BIG_NEWS_KEYWORDS = [
    "listing", "listed", "binance", "coinbase", "upbit", "okx", "bybit",
    "partnership", "partner", "collaboration", "integration",
    "mainnet", "upgrade", "hard fork", "v2", "launch", "airdrop",
    "burn", "etf", "sec", "hack", "exploit", "delist", "acquisition",
    "funding", "investment", "whale", "surge", "breakout", "all-time high",
    "ai", "quantum", "إدراج", "شراكة", "تحديث", "حرق", "عاجل", "بينانس"
]

# كلمات "الأحداث القريبة" (كيصيفطها بعلامة 📅 حدث قريب)
EVENT_KEYWORDS = [
    "unlock", "token unlock", "upcoming", "scheduled", "roadmap",
    "snapshot", "tomorrow", "next week", "conference", "summit",
    "vote", "governance", "proposal", "halving", "will list",
    "set to launch", "launching on", "upgrade on", "حدث", "قريب", "فتح قفل"
]

# ==========================================
# 2. ربط تلغرام (كيجيب الأسرار من GitHub Secrets)
# ==========================================
BOT_TOKEN = (
    os.environ.get("TELEGRAM_BOT_TOKEN")
    or os.environ.get("TELEGRAM_TOKEN")
    or os.environ.get("BOT_TOKEN")
)
CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID") or os.environ.get("CHAT_ID")
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; CryptoNewsBot/1.0)"}


def fetch_url(url, timeout=15):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="ignore")


def send_telegram(text):
    if not BOT_TOKEN or not CHAT_ID:
        print("Error: Missing BOT_TOKEN or CHAT_ID in GitHub Secrets.")
        return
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
            print("Telegram sent:", resp.status)
    except Exception as e:
        print("Telegram error:", e)


def has_keyword(text, keywords):
    for kw in keywords:
        if re.search(r"(?<!\w)" + re.escape(kw) + r"(?!\w)", text, re.IGNORECASE):
            return True
    return False


def match_coins(text):
    matched = []
    for symbol, aliases in COINS.items():
        if has_keyword(text, aliases):
            matched.append(symbol)
    return matched


def check_rss(cutoff_time):
    alerts = []
    for source_name, url in RSS_FEEDS.items():
        try:
            xml_data = fetch_url(url)
            root = ET.fromstring(xml_data)
            items = root.findall(".//item")
            for item in items[:20]:
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                desc = re.sub(r"<[^>]+>", " ", item.findtext("description") or "")
                pub_raw = (item.findtext("pubDate") or "").strip()
                if not pub_raw:
                    continue
                try:
                    pub_dt = parsedate_to_datetime(pub_raw)
                    if pub_dt.tzinfo is None:
                        pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                except Exception:
                    continue
                if pub_dt < cutoff_time:
                    continue

                full_text = f"{title} {desc}"
                coins = match_coins(full_text)
                if not coins:
                    continue

                is_event = has_keyword(full_text, EVENT_KEYWORDS)
                is_big = has_keyword(full_text, BIG_NEWS_KEYWORDS)
                if is_event or is_big:
                    alerts.append({
                        "type": "event" if is_event else "news",
                        "coins": coins,
                        "source": source_name,
                        "text": title,
                        "link": link,
                    })
        except Exception as e:
            print(f"RSS error ({source_name}):", e)
    return alerts


def check_telegram_channels(cutoff_time):
    alerts = []
    for channel in TELEGRAM_CHANNELS:
        try:
            page = fetch_url(f"https://t.me/s/{channel}")
            blocks = page.split("tgme_widget_message_wrap")[1:]
            for block in blocks[-15:]:
                time_m = re.search(r'<time[^>]+datetime="([^"]+)"', block)
                if not time_m:
                    continue
                dt_str = time_m.group(1).replace("Z", "+00:00")
                try:
                    pub_dt = datetime.fromisoformat(dt_str)
                except Exception:
                    continue
                if pub_dt < cutoff_time:
                    continue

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

                is_event = has_keyword(clean_text, EVENT_KEYWORDS)
                is_big = has_keyword(clean_text, BIG_NEWS_KEYWORDS)
                if is_event or is_big:
                    post_m = re.search(r'data-post="([^"]+)"', block)
                    link = f"https://t.me/{post_m.group(1)}" if post_m else f"https://t.me/{channel}"
                    alerts.append({
                        "type": "event" if is_event else "news",
                        "coins": coins,
                        "source": f"تلغرام @{channel}",
                        "text": clean_text[:350] + ("..." if len(clean_text) > 350 else ""),
                        "link": link,
                    })
        except Exception as e:
            print(f"Telegram channel error (@{channel}):", e)
    return alerts


def main():
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=TIME_WINDOW_MINUTES)

    all_alerts = check_rss(cutoff) + check_telegram_channels(cutoff)
    if not all_alerts:
        print("No new major news or events found.")
        return

    seen_links = set()
    for alert in all_alerts:
        if alert["link"] in seen_links:
            continue
        seen_links.add(alert["link"])

        badge = "📅 <b>حدث قريب / مرتقب</b>" if alert["type"] == "event" else "🚨 <b>خبر كبير</b>"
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
        send_telegram(msg)


if __name__ == "__main__":
    main()
