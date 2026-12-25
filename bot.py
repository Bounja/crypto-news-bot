import html
import json
import os
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import requests

TELEGRAM_TOKEN = os.environ["TELEGRAM_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]
IS_MANUAL_TEST = os.environ.get("GITHUB_EVENT_NAME") == "workflow_dispatch"

STATE_FILE = "sent_news.json"

COINS = {
    "PHA": '"Phala Network" OR "PHA token" OR "PHA crypto"',
    "FHE": '"Mind Network" OR "FHE token" OR "FHE crypto"',
    "RLC": '"iExec" OR "RLC token" OR "RLC crypto"',
    "NIL": '"Nillion" OR "NIL token" OR "NIL crypto"',
    "ROSE": '"Oasis Network" OR "ROSE token" OR "ROSE crypto"',
}

# قنوات Telegram العمومية الرسمية (تُقرأ عبر t.me/s/<channel>)
TELEGRAM_CHANNELS = {
    "BINANCE": "binance_announcements",
    "PHA": "phalanetwork",
    "FHE": "mindnetwork_announcements",
    "RLC": "iexec_rlc_official",
    "NIL": "nillionnetwork",
    "ROSE": "oasisprotocolcommunity",
}

IMPORTANT_KEYWORDS = [
    "listing", "listed", "delist", "binance", "upbit", "coinbase", "bithumb", "okx",
    "mainnet", "launch", "partnership", "partner", "unlock", "burn", "staking",
    "payment", "upgrade", "integration", "airdrop", "roadmap", "fund", "raise",
    "hack", "exploit", "quantum", "privana", "redpill", "nox", "covenants",
    "surge", "rally", "spike", "breakout", "announcement", "ai agent", "pump", "whale"
]

BINANCE_SYMBOLS = ["PHAUSDT", "NILUSDT", "RLCUSDT", "ROSEUSDT", "FHEUSDT"]

# إعدادات رادار شمعة 15 دقيقة (لقط السيولة المفاجئة)
VOL_MULTIPLIER = 3.5        # تنبيه إيلا ضرب فوليوم 15 دقيقة أكثر من 3.5x المعدل العادي
MIN_15M_VOL_USDT = 15_000   # أقل سيولة فـ 15 دقيقة باش ما يصدّعكش بتداولات صغار
CANDLE_MOVE_PCT = 3.0       # أو إيلا تحرك السعر بـ +3% أو -3% فـ 15 دقيقة وحدة
COOLDOWN_MINUTES = 60       # مدة الانتظار قبل ما يعاود ينبّهك على نفس العملة


def load_state():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, list):
                return {"sent_news": data, "last_spike": {}}
            if isinstance(data, dict):
                return {
                    "sent_news": data.get("sent_news", []),
                    "last_spike": data.get("last_spike", {}),
                }
        except Exception:
            pass
    return {"sent_news": [], "last_spike": {}}


def save_state(state):
    state["sent_news"] = state["sent_news"][-350:]
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def is_important(title):
    t = title.lower()
    return any(kw in t for kw in IMPORTANT_KEYWORDS)


def fetch_news(sent_links):
    alerts = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=12)
    headers = {"User-Agent": "Mozilla/5.0"}

    for coin, query in COINS.items():
        full_q = f"({query}) when:1d"
        url = (
            "https://news.google.com/rss/search?"
            f"q={urllib.parse.quote(full_q)}&hl=en-US&gl=US&ceid=US:en"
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
                alerts.append({"coin": coin, "source": "News", "title": title, "link": link})
                sent_links.append(link)

    return alerts


def fetch_telegram_channels(sent_links):
    alerts = []
    headers = {"User-Agent": "Mozilla/5.0"}
    coin_tokens = ["pha", "phala", "fhe", "mind network", "rlc", "iexec", "nil", "nillion", "rose", "oasis"]

    for tag, channel in TELEGRAM_CHANNELS.items():
        url = f"https://t.me/s/{channel}"
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            html_text = resp.text
        except Exception as e:
            print(f"Error fetching Telegram channel {channel}: {e}")
            continue

        posts = re.findall(
            r'data-post="([^"]+)"[\s\S]*?<div class="tgme_widget_message_text[^"]*"[^>]*>([\s\S]*?)</div>',
            html_text,
        )

        for post_id, raw_msg in posts[-8:]:
            link = f"https://t.me/{post_id}"
            if link in sent_links:
                continue

            clean_text = re.sub(r"<br\s*/?>", " ", raw_msg)
            clean_text = re.sub(r"<[^>]+>", " ", clean_text)
            clean_text = html.unescape(clean_text)
            clean_text = re.sub(r"\s+", " ", clean_text).strip()

            if not clean_text:
                continue

            lower_msg = clean_text.lower()
            if tag == "BINANCE":
                relevant = any(tok in lower_msg for tok in coin_tokens) and is_important(clean_text)
            else:
                relevant = is_important(clean_text)

            if relevant:
                snippet = clean_text[:180] + ("..." if len(clean_text) > 180 else "")
                alerts.append({"coin": tag, "source": "TG", "title": snippet, "link": link})
                sent_links.append(link)

    return alerts


def check_volume_radar(last_spike):
    spikes = []
    summary = []
    now_ts = time.time()

    for sym in BINANCE_SYMBOLS:
        coin = sym.replace("USDT", "")
        try:
            r = requests.get(
                f"https://data-api.binance.vision/api/v3/klines?symbol={sym}&interval=15m&limit=21",
                timeout=10,
            )
            if r.status_code != 200:
                continue
            klines = r.json()
            if not isinstance(klines, list) or len(klines) < 5:
                continue

            hist_vols = [float(k[7]) for k in klines[:-2]]
            avg_vol = sum(hist_vols) / len(hist_vols) if hist_vols else 0.0

            curr = klines[-1]
            prev = klines[-2]

            curr_open, curr_close, curr_vol = float(curr[1]), float(curr[4]), float(curr[7])
            prev_open, prev_close, prev_vol = float(prev[1]), float(prev[4]), float(prev[7])

            curr_chg = ((curr_close - curr_open) / curr_open * 100) if curr_open > 0 else 0.0
            prev_chg = ((prev_close - prev_open) / prev_open * 100) if prev_open > 0 else 0.0

            curr_ratio = (curr_vol / avg_vol) if avg_vol > 0 else 0.0
            prev_ratio = (prev_vol / avg_vol) if avg_vol > 0 else 0.0

            if curr_ratio >= prev_ratio:
                price, chg, vol, ratio, label = curr_close, curr_chg, curr_vol, curr_ratio, "شمعة 15د الحالية"
            else:
                price, chg, vol, ratio, label = prev_close, prev_chg, prev_vol, prev_ratio, "آخر شمعة 15د"

            summary.append(
                f"• <b>{coin}</b>: <code>${price:g}</code> | 15m: {chg:+.2f}% | Vol: ${vol:,.0f} ({ratio:.1f}x)"
            )

            vol_triggered = (vol >= MIN_15M_VOL_USDT and ratio >= VOL_MULTIPLIER)
            price_triggered = (abs(chg) >= CANDLE_MOVE_PCT and vol >= 10_000)

            if vol_triggered or price_triggered:
                prev_alert_ts = last_spike.get(coin, 0)
                if (now_ts - prev_alert_ts) >= COOLDOWN_MINUTES * 60:
                    tag = "🚀" if chg >= 0 else "🔻"
                    spikes.append(
                        f"{tag} <b>{coin}</b> ({label})\n"
                        f"   السعر: <code>${price:g}</code> ({chg:+.2f}%)\n"
                        f"   السيولة: <b>${vol:,.0f}</b> (<b>{ratio:.1f}x</b> المعدل العادي)"
                    )
                    last_spike[coin] = now_ts
        except Exception as e:
            print(f"Error fetching klines for {sym}: {e}")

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
    state = load_state()
    news_alerts = fetch_news(state["sent_news"])
    tg_alerts = fetch_telegram_channels(state["sent_news"])
    all_alerts = tg_alerts + news_alerts
    spikes, summary = check_volume_radar(state["last_spike"])

    parts = []

    if spikes:
        parts.append("⚡ <b>انفجار سيولة / حركة مفاجئة (Binance 15m):</b>\n" + "\n\n".join(spikes))

    if all_alerts:
        lines = ["🚨 <b>خبر عاجل مهم (Telegram + News):</b>"]
        for n in all_alerts[:10]:
            safe_title = html.escape(n["title"])
            safe_link = html.escape(n["link"], quote=True)
            lines.append(f'• <b>[{n["coin"]}/{n["source"]}]</b> <a href="{safe_link}">{safe_title}</a>')
        parts.append("\n".join(lines))

    if IS_MANUAL_TEST:
        if not parts:
            parts.append("✅ <b>الرادار السريع خدام مزيان!</b>\nما كاينة حتى حركة مفاجئة أو خبر عاجل فهاد اللحظة.")
        if summary:
            parts.append("📡 <b>قراءة شمعة 15 دقيقة دابا:</b>\n" + "\n".join(summary))

    if parts:
        send_telegram("\n\n".join(parts))
        save_state(state)


if __name__ == "__main__":
    main()
