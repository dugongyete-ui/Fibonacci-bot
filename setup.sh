#!/usr/bin/env bash
# ╔══════════════════════════════════════════════════════════════╗
# ║         XAU/USD Signal Bot — Auto Setup Script              ║
# ║  Jalankan: bash setup.sh                                    ║
# ╚══════════════════════════════════════════════════════════════╝

set -e

CYAN='\033[0;36m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
NC='\033[0m'

log()  { echo -e "${CYAN}[SETUP]${NC} $1"; }
ok()   { echo -e "${GREEN}[OK]${NC} $1"; }
warn() { echo -e "${YELLOW}[WARN]${NC} $1"; }
fail() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

echo ""
echo -e "${CYAN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${CYAN}║   XAU/USD Fibonacci Scalping Bot — Setup    ║${NC}"
echo -e "${CYAN}╚══════════════════════════════════════════════╝${NC}"
echo ""

# ── 1. Cek Python ─────────────────────────────────────────────
log "Memeriksa Python..."
PYTHON=$(command -v python3 || command -v python || fail "Python tidak ditemukan!")
PY_VER=$($PYTHON --version 2>&1)
ok "Ditemukan: $PY_VER ($PYTHON)"

# ── 2. Cek pip ────────────────────────────────────────────────
log "Memeriksa pip..."
PIP=$(command -v pip3 || command -v pip || fail "pip tidak ditemukan!")
ok "Ditemukan: $PIP"

# ── 3. Install dependencies ───────────────────────────────────
log "Menginstall dependencies dari requirements.txt..."
$PIP install -r requirements.txt --quiet --no-warn-script-location \
    && ok "Dependencies berhasil diinstall" \
    || fail "Gagal install dependencies"

# ── 4. Fix konflik package telegram vs python-telegram-bot ────
log "Memeriksa konflik package telegram..."

TELEGRAM_INIT=$(python3 -c "import telegram; print(telegram.__file__)" 2>/dev/null || echo "")

if [ -z "$TELEGRAM_INIT" ]; then
    warn "Package telegram tidak ditemukan, skip fix."
else
    # Cek apakah __init__.py adalah stub yang salah
    IS_STUB=$(python3 -c "
import telegram, inspect
try:
    from telegram import Bot
    print('OK')
except ImportError:
    print('STUB')
" 2>/dev/null)

    if [ "$IS_STUB" = "STUB" ]; then
        warn "Ditemukan konflik package telegram stub — sedang memperbaiki..."

        # Hapus dist-info stub jika ada
        SITE_PACKAGES=$(python3 -c "import site; print(site.getsitepackages()[0])" 2>/dev/null || \
                        python3 -c "import site; print(site.getusersitepackages())")
        STUB_DIST="$SITE_PACKAGES/telegram-0.0.1.dist-info"
        if [ -d "$STUB_DIST" ]; then
            rm -rf "$STUB_DIST"
            log "Stub dist-info dihapus"
        fi

        # Download dan restore __init__.py yang benar dari PyPI wheel
        log "Mengunduh python-telegram-bot wheel dari PyPI..."
        python3 - <<'PYEOF'
import urllib.request, zipfile, io, sys, os

WHEEL_URL = "https://files.pythonhosted.org/packages/e7/69/285c31caff09a10ce932711a63835775ed7c503783bd808a837ce803f055/python_telegram_bot-20.7-py3-none-any.whl"

try:
    print("  Downloading wheel...")
    with urllib.request.urlopen(WHEEL_URL, timeout=60) as r:
        data = r.read()
    print(f"  Downloaded {len(data):,} bytes")

    with zipfile.ZipFile(io.BytesIO(data)) as z:
        content = z.read("telegram/__init__.py")

    import telegram
    dest = os.path.join(os.path.dirname(telegram.__file__), "__init__.py")
    with open(dest, "wb") as f:
        f.write(content)

    # Hapus pyc cache
    pycache = os.path.join(os.path.dirname(telegram.__file__), "__pycache__")
    for fname in os.listdir(pycache):
        if fname.startswith("__init__"):
            os.remove(os.path.join(pycache, fname))

    print(f"  Restored: {dest} ({len(content):,} bytes)")

except Exception as e:
    print(f"  ERROR: {e}")
    sys.exit(1)
PYEOF

        # Verifikasi ulang
        IS_FIXED=$(python3 -c "
try:
    from telegram import Bot, Update
    print('FIXED')
except:
    print('FAILED')
" 2>/dev/null)

        if [ "$IS_FIXED" = "FIXED" ]; then
            ok "Konflik package berhasil diperbaiki!"
        else
            fail "Gagal memperbaiki konflik package telegram"
        fi
    else
        ok "Package telegram tidak ada konflik"
    fi
fi

# ── 5. Verifikasi semua import ────────────────────────────────
log "Memverifikasi semua module..."
python3 - <<'PYEOF'
import sys
modules = [
    ("telegram",           "from telegram import Bot, Update"),
    ("telegram.ext",       "from telegram.ext import Application, CommandHandler"),
    ("telegram.error",     "from telegram.error import TelegramError"),
    ("websockets",         "import websockets"),
    ("pandas",             "import pandas"),
    ("numpy",              "import numpy"),
    ("matplotlib",         "import matplotlib"),
    ("PIL",                "from PIL import Image"),
    ("aiohttp",            "import aiohttp"),
    ("flask",              "from flask import Flask, jsonify"),
    ("dotenv",             "from dotenv import load_dotenv"),
    ("config",             "from config import SYMBOLS, TELEGRAM_BOT_TOKEN"),
    ("deriv_ws",           "from deriv_ws import DerivClient"),
    ("fibonacci",          "from fibonacci import check_entry_signal, analyze_htf_trend, get_current_fib_analysis, get_rolling_swing"),
    ("chart_maker",        "from chart_maker import generate_chart, generate_status_chart"),
    ("web_app",            "import web_app"),
    ("market_hours",       "from market_hours import is_market_open, now_wib_str"),
]

all_ok = True
for name, stmt in modules:
    try:
        exec(stmt)
        print(f"  ✓ {name}")
    except Exception as e:
        print(f"  ✗ {name}: {e}")
        all_ok = False

if not all_ok:
    sys.exit(1)
PYEOF

ok "Semua module OK"

# ── 6. Cek environment variables ──────────────────────────────
log "Memeriksa environment variables..."
python3 - <<'PYEOF'
import os

required = {
    "TELEGRAM_BOT_TOKEN": "Token bot Telegram dari BotFather",
    "TELEGRAM_CHAT_ID":   "Chat ID tujuan sinyal",
    "DERIV_API_TOKEN":    "Token API Deriv untuk akses XAU/USD data",
}

missing = []
for key, desc in required.items():
    val = os.getenv(key, "")
    if val:
        masked = val[:6] + "..." + val[-4:] if len(val) > 10 else "***"
        print(f"  ✓ {key} = {masked}")
    else:
        print(f"  ✗ {key} — {desc}")
        missing.append(key)

if missing:
    print(f"\n  [PERINGATAN] Variabel berikut belum diset: {', '.join(missing)}")
    print("  Pastikan sudah diset di Replit Secrets sebelum menjalankan bot.")
PYEOF

# ── Selesai ───────────────────────────────────────────────────
echo ""
echo -e "${GREEN}╔══════════════════════════════════════════════╗${NC}"
echo -e "${GREEN}║        Setup selesai! Bot siap dijalankan.  ║${NC}"
echo -e "${GREEN}║                                              ║${NC}"
echo -e "${GREEN}║  Jalankan dengan: python3 main.py           ║${NC}"
echo -e "${GREEN}╚══════════════════════════════════════════════╝${NC}"
echo ""
