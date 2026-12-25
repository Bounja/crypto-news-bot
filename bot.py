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
MAX_NEWS_PER_RUN = 5
NEWS_MAX_AGE_HOURS = 24

# True = ما يصيفطش أخبار العملة إلا إيلا كان فيها تحرّك فوليوم أو سعر دابا
# False = يصيفط الأخبار ديما ومعاها حالة الفوليوم
ONLY_NEWS_WITH_VOLUME = True

# شروط "تحرّك الفوليوم" باش يتصيفط الخبر
NEWS_MIN_VOLUME_RATIO = 1.5     # الفوليوم يكون على الأقل 1.5x المعدل
NEWS_MIN_PRICE_MOVE = 0.7       # أو السعر تحرك بـ 0.7% على الأقل فـ 5 دقايق

# شروط "تنبيه الفوليوم المباشر 🔥" (حتى بلا خبر)
VOLUME_SPIKE_MULTIPLIER = 1.8   # تنبيه مباشر إيلا الفوليوم وصل 1.8x المعدل
PRICE_MOVE_PERCENT = 0.8        # أو السعر تحرك بـ 0.8% أو كثر فـ 5 دقايق

# العملات الـ 7 المراقبة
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

BIG_NEWS_KEYWORDS = [
    "listing", "listed", "binance", "coinbase", "upbit", "okx", "bybit",
    "partnership", "partner", "collaboration", "integration",
    "mainnet", "upgrade", "hard fork", "v2", "launch", "airdrop",
    "burn", "etf", "sec", "hack", "exploit", "delist", "acquisition",
    "funding", "investment", "whale", "surge", "breakout", "all-time high",
    "ai", "quantum", "إدراج", "شراكة", "تحديث", "حرق", "عاجل", "بينانس"
]

EVENT_KEYWORDS = [
    "unlock", "token unlock", "upcoming", "scheduled", "roadmap",
    "snapshot", "tomorrow", "next week", "conference", "summit",
    "vote", "governance", "proposal", "halving", "will list",
    "set to launch", "launching on", "upgrade on", "حدث", "قريب", "فتح قفل"
]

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


def fmt_price(p):
    return f"${p:.4f}" if p >= 1 else f"${p:.5f}"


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
# 3. فحص السعر والفوليوم أولاً (Binance + MEXC)
# ==========================================

def fetch_klines(pair):
    sources = [
        ("Binance", f"https://data-api.binance.vision/api/v3/klines?symbol={pair}&interval=5m&limit=13"),
        ("MEXC", f"https://api.mexc.com/api/v3/klines?symbol={pair}&interval=5m&limit=13"),
        ("Binance Futures", f"https://fapi.binance.com/fapi/v1/klines?symbol={pair}&interval=5m&limit=13"),
    ]
    for exchange_name, url in sources:
        try:
            data = json.loads(fetch_url(url))
            if isinstance(data, list) and len(data) >= 5:
                return exchange_name, data
        except Exception:
            continue
    return None, None


def fetch_market_data():
    market = {}
    for symbol, cfg in COINS.items():
        pair = cfg["pair"]
        exchange_name, klines = fetch_klines(pair)
        if not klines:
            print(f"[NO DATA] {symbol} ({pair})")
            continue

        try:
            prev_candles = klines[:-2]
            avg_vol = sum(float(k[7]) for k in prev_candles) / len(prev_candles)

            closed = klines[-2]
            live = klines[-1]

            c_open, c_close, c_vol = float(closed[1]), float(closed[4]), float(closed[7])
            l_open, l_close, l_vol = float(live[1]), float(live[4]), float(live[7])

            c_chg = ((c_close - c_open) / c_open * 100) if c_open > 0 else 0.0
            l_chg = ((l_close - l_open) / l_open * 100) if l_open > 0 else 0.0

            c_ratio = (c_vol / avg_vol) if avg_vol > 0 else 0.0
            l_ratio = (l_vol / avg_vol) if avg_vol > 0 else 0.0

            # إيلا الشمعة الحالية بدات كتنفجر دابا، ناخدو الأرقام ديالها نيشان
            if l_ratio >= VOLUME_SPIKE_MULTIPLIER or abs(l_chg) >= PRICE_MOVE_PERCENT:
                candle_time = live[0]
                active_vol = l_vol
                active_ratio = l_ratio
                active_chg = l_chg
            else:
                candle_time = closed[0]
                active_vol = c_vol
                active_ratio = c_ratio
                active_chg = c_chg

            is_moving_for_news = (
                active_ratio >= NEWS_MIN_VOLUME_RATIO or abs(active_chg) >= NEWS_MIN_PRICE_MOVE
            )
            is_spike = (
                active_ratio >= VOLUME_SPIKE_MULTIPLIER or abs(active_chg) >= PRICE_MOVE_PERCENT
            )

            market[symbol] = {
                "exchange": exchange_name,
                "pair": pair,
                "open_time": candle_time,
                "price": l_close,
                "change_pct": active_chg,
                "vol_usdt": active_vol,
                "vol_ratio": active_ratio,
                "is_moving": is_moving_for_news,
                "is_spike": is_spike,
            }
            print(
                f"[{exchange_name}] {symbol}: {fmt_price(l_close)} | "
                f"5m: {active_chg:+.2f}% | Vol: ${active_vol:,.0f} ({active_ratio:.2f}x) | "
                f"Moving={is_moving_for_news} Spike={is_spike}"
            )
        except Exception as e:
            print(f"Market parse error ({pair}):", e)
    return market


# ==========================================
# 4. جلب الأخبار (Google News + RSS + تلغرام)
# ==========================================

def check_google_news(cutoff_time, seen_set, active_symbols):
    alerts = []
    for symbol in active_symbols:
        cfg = COINS[symbol]
        query_terms = " OR ".join(f'"{q}"' for q in cfg["queries"])
        q = urllib.parse.quote(f"({query_terms}) crypto")
        url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
        try:
            xml_data = fetch_url(url)
            root = ET.fromstring(xml_data)
            for item in root.findall(".//item")[:6]:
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


def check_rss(cutoff_time, seen_set, active_symbols):
    alerts = []
    active_set = set(active_symbols)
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
                coins = [c for c in match_coins(full_text) if c in active_set]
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


def check_telegram_channels(cutoff_time, seen_set, active_symbols):
    alerts = []
    active_set = set(active_symbols)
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
                coins = [c for c in match_coins(clean_text) if c in active_set]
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
# 5. التشغيل الرئيسي
# ==========================================

def main():
    history = load_history()
    seen_set = set(history)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=NEWS_MAX_AGE_HOURS)

    # 1) نجيبو حالة الفوليوم والسعر للعملات الـ 7
    market = fetch_market_data()
    sent_anything = False

    # 2) نصيفطو تنبيه فوري لأي عملة فيها انفجار فوليوم أو حركة سعر قوية
    for symbol, m in market.items():
        if not m["is_spike"]:
            continue
        spike_id = f"spike_{m['pair']}_{m['open_time']}"
        if spike_id in seen_set:
            continue
        direction = "صعود قوي 📈" if m["change_pct"] >= 0 else "هبوط قوي 📉"
        msg = (
            f"🔥 <b>تحرّك فوليوم فـ {m['exchange']}</b>\n"
            f"🪙 العملة: <b>#{symbol}</b> ({m['pair']})\n"
            f"💵 السعر: <code>{fmt_price(m['price'])}</code>\n"
            f"⚡ التغيّر (5 دقايق): <b>{m['change_pct']:+.2f}%</b> ({direction})\n"
            f"📊 الفوليوم: <b>${m['vol_usdt']:,.0f}</b> (<b>{m['vol_ratio']:.1f}x</b> المعدل)"
        )
        if send_telegram(msg):
            history.append(spike_id)
            seen_set.add(spike_id)
            sent_anything = True

    # 3) نحددو العملات اللي مسموح تجيب أخبارهم (إما غير اللي تحرك فيهم الفوليوم أو الكل)
    if ONLY_NEWS_WITH_VOLUME:
        active_symbols = [s for s, m in market.items() if m["is_moving"]]
    else:
        active_symbols = list(COINS.keys())

    # 4) نجيبو الأخبار ونلصقو مع كل خبر حالة السعر والفوليوم ديالو
    if active_symbols:
        raw_alerts = (
            check_google_news(cutoff, seen_set, active_symbols)
            + check_rss(cutoff, seen_set, active_symbols)
            + check_telegram_channels(cutoff, seen_set, active_symbols)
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
                badge = "📅 <b>حدث قريب + حركة فوليوم</b>"
            elif alert["type"] == "big":
                badge = "🚨 <b>خبر كبير + حركة فوليوم</b>"
            else:
                badge = "📰 <b>خبر مع تحرّك فوليوم</b>"

            tags = " ".join(f"#{c}" for c in alert["coins"])
            market_lines = []
            for c in alert["coins"]:
                if c in market:
                    m = market[c]
                    market_lines.append(
                        f"📊 {c}: <code>{fmt_price(m['price'])}</code> | "
                        f"{m['change_pct']:+.2f}% | فوليوم <b>{m['vol_ratio']:.1f}x</b> (${m['vol_usdt']:,.0f})"
                    )
            market_block = ("\n" + "\n".join(market_lines)) if market_lines else ""

            msg = (
                f"{badge}\n"
                f"🪙 العملات: {tags}\n"
                f"📡 المصدر: {html.escape(alert['source'])}"
                f"{market_block}\n\n"
                f"{html.escape(alert['text'])}\n\n"
                f"🔗 <a href=\"{alert['link']}\">قراءة التفاصيل</a>"
            )
            if send_telegram(msg):
                history.append(alert["id"])
                seen_set.add(alert["id"])
                sent_news_count += 1
                sent_anything = True

    save_history(history)

    if not sent_anything:
        print("Done: No volume movement or qualifying news this run.")


if __name__ == "__main__":
    main()
