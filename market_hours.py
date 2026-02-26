"""
Deteksi jam buka/tutup market XAU/USD (Gold Forex) dalam WIB (UTC+7).

Jadwal pasar (berdasarkan WIB UTC+7):
  BUKA  : Senin 05:00 WIB  (= Sunday 22:00 UTC — Sydney open)
  TUTUP : Sabtu 05:00 WIB  (= Friday 22:00 UTC — New York close)

  Sabtu   → tutup dari 05:00 WIB ke atas
  Minggu  → tutup sepanjang hari (WIB)
  Senin   → buka dari 05:00 WIB ke atas
  Sel-Jum → buka sepanjang hari
"""

from datetime import datetime, timezone, timedelta

WIB = timezone(timedelta(hours=7))
MARKET_OPEN_HOUR  = 5   # Senin 05:00 WIB
MARKET_CLOSE_HOUR = 5   # Sabtu 05:00 WIB


def now_wib() -> datetime:
    return datetime.now(WIB)


def now_wib_str() -> str:
    """Waktu sekarang dalam format WIB untuk pesan Telegram."""
    return now_wib().strftime("%d %b %Y  %H:%M WIB")


def is_market_open() -> bool:
    """
    True  → market XAU/USD sedang buka
    False → market tutup (akhir pekan)
    """
    now  = now_wib()
    day  = now.weekday()          # 0=Sen, 1=Sel, ..., 5=Sab, 6=Min
    mins = now.hour * 60 + now.minute

    if day == 5:   # Sabtu — tutup sejak 05:00 WIB
        return mins < MARKET_CLOSE_HOUR * 60

    if day == 6:   # Minggu — tutup seharian
        return False

    if day == 0:   # Senin — buka mulai 05:00 WIB
        return mins >= MARKET_OPEN_HOUR * 60

    return True    # Selasa–Jumat — selalu buka


def seconds_until_open() -> int:
    """Berapa detik sampai market buka berikutnya. 0 jika sudah buka."""
    if is_market_open():
        return 0

    now  = now_wib()
    day  = now.weekday()

    if day == 0:   # Senin tapi belum 05:00
        next_open = now.replace(hour=MARKET_OPEN_HOUR, minute=0, second=0, microsecond=0)
    else:
        # Hitung hari sampai Senin berikutnya
        days_to_monday = (7 - day) % 7
        if days_to_monday == 0:
            days_to_monday = 7
        next_open = (now + timedelta(days=days_to_monday)).replace(
            hour=MARKET_OPEN_HOUR, minute=0, second=0, microsecond=0
        )

    return max(0, int((next_open - now).total_seconds()))


def market_status_str() -> str:
    """Label status market dalam WIB."""
    if is_market_open():
        return "🟢 Market BUKA"
    secs  = seconds_until_open()
    hours = secs // 3600
    mins  = (secs % 3600) // 60
    return f"🔴 Market TUTUP — buka ~{hours}j {mins}m lagi"
