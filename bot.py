import html
import json
import os
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
IS_MANUAL_TEST = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"

# إيلا بغيتي تقرير 5 مرات فالنهار حتى يلا ما كاينش خبر جديد، بدّل False لـ True
SEND_EVEN_IF_EMPTY = False

HISTORY_FILE = "sent_news.json"

COINS = {
    "PHA": '"Phala Network" OR "PHA token" OR "PHA crypto"',
    "FHE": '"Mind Network" OR "FHE token" OR "FHE crypto"',
    "RLC": '"iExec" OR "RLC token" OR "RLC crypto"',
    "NIL": '"Nillion" OR "NIL token" OR "NIL crypto"',
    "ROSE": '"Oasis Network" OR "ROSE token" OR "ROSE crypto"',
}

IMPORTANT_KEYWORDS = [
    "listing", "listed", "delist", "binance", "upbit", "coinbase", "bithumb", "okx",
    "mainnet", "launch", "partnership", "partner", "unlock", "burn", "staking",
    "payment", "upgrade", "integration", "airdrop", "roadmap", "fund", "raise",
    "hack", "exploit", "quantum", "privana", "redpill", "nox", "covenants",
    "surge", "rally", "spike", "breakout", "announcement", "ai agent"
]

BINANCE_SYMBOLS = ["PHAUSDT", "NILUSDT", "RLCUSDT", "ROSEUSDT"]
VOLUME_ALERT_USDT = 1_500_000   # تنبيه إيلا فاتت سيولة Spot 1.5 مليون دولار
PRICE_CHANGE_ALERT = 6.0        # تنبيه إيلا تحرك السعر بـ +6% أو -6%


def load_history():
    if os.path.exists(HISTORY_FILE):
        try:
            with open(HISTORY_FILE, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return []
    return []


def save_history(items):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(items[-200:], f, ensure_ascii=False, indent=2)


def is_important(title):
    t = title.lower()
    return any(kw in t for kw in IMPORTANT_KEYWORDS)


def fetch_news(sent_links):
    alerts = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=36)
    headers = {"User-Agent": "Mozilla/5.0"}

    for coin, query in COINS.items():
        url = (
            "https://news.google.com/rss/search?"
            f"q={urllib.parse.quote(query)}&hl=en-US&gl=US&ceid=US:en"
        )
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            root = ET.fromstring(resp.content)
        except Exception as e:
            print(f"Error fetching news for {coin}: {e}")
            continue

        for item in root.findall("./channel/item")[:10]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date_raw = item.findtext("pubDate")

            if not title or not link or link in sent_links:
                continue

            if pub_date_raw:
                try:
                    pub_dt = parsedate_to_datetime(pub_date_raw)
                    if pub_dt.tzinfo is None:
                        pub_dt = pub_dt.replace(tzinfo=timezone.utc)
                    if pub_dt < cutoff:
                        continue
                except Exception:
                    pass

            if is_important(title):
                alerts.append({"coin": coin, "title": title, "link": link})
                sent_links.append(link)

    return alerts


def check_binance_spikes():
    spikes = []
    summary = []

    for sym in BINANCE_SYMBOLS:
        coin = sym.replace("USDT", "")
        try:
            r = requests.get(
                f"https://data-api.binance.vision/api/v3/ticker/24hr?symbol={sym}",
                timeout=10,
            )
            r.raise_for_status()
            data = r.json()
            price = float(data["lastPrice"])
            change = float(data["priceChangePercent"])
            vol = float(data["quoteVolume"])

            line = f"• <b>{coin}</b>: <code>${price:g}</code> ({change:+.2f}%) | Vol: ${vol:,.0f}"
            summary.append(line)

            if abs(change) >= PRICE_CHANGE_ALERT or vol >= VOLUME_ALERT_USDT:
                tag = "🚀" if change > 0 else "🔻"
                spikes.append(f"{tag} {line}")
        except Exception as e:
            print(f"Error fetching Binance ticker for {sym}: {e}")

    return spikes, summary


def send_telegram(text):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": True,
    }
    r = requests.post(url, json=payload, timeout=15)
    r.raise_for_status()


def main():
    sent_links = load_history()
    news_alerts = fetch_news(sent_links)
    spikes, summary = check_binance_spikes()

    parts = []

    if news_alerts:
        lines = ["🚨 <b>أخبار مهمة تحرك السوق:</b>"]
        for n in news_alerts[:10]:
            safe_title = html.escape(n["title"])
            safe_link = html.escape(n["link"], quote=True)
            lines.append(f'• <b>[{n["coin"]}]</b> <a href="{safe_link}">{safe_title}</a>')
        parts.append("\n".join(lines))

    if spikes:
        parts.append("⚡ <b>حركة قوية أو دخول سيولة (Binance Spot):</b>\n" + "\n".join(spikes))

    if IS_MANUAL_TEST or (SEND_EVEN_IF_EMPTY and not parts):
        header = "✅ <b>البوت خدام مزيان!</b>\n" if IS_MANUAL_TEST else "📊 <b>تقرير دوري (السوق هادئ):</b>\n"
        if not parts:
            parts.append(header + "ما كاين حتى خبر تقيل جديد دابا.")
        if summary:
            parts.append("📈 <b>الحالة دابا فـ Binance Spot:</b>\n" + "\n".join(summary))

    if parts:
        send_telegram("\n\n".join(parts))

    save_history(sent_links)


if __name__ == "__main__":
    main()
