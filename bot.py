from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    ContextTypes,
)
from telegram.error import Forbidden, NetworkError, TimedOut
import csv
import requests
import datetime
import logging
from io import StringIO
from typing import List, Dict, Optional
import gspread
from oauth2client.service_account import ServiceAccountCredentials

# =========================
# KONFIGURASI
# =========================
TOKEN = "8484279072:AAHtYAQawBFRIrXidjB7X7FDZl4ayKIEQI0"
CSV_URL = "https://docs.google.com/spreadsheets/d/e/2PACX-1vTra4YRTR3xCE0SWsQ5CBhNK_WKJfx3UKTMMwskNdlG_p7hXn5zvPyT6qbC9US1JzMby8aNC32PIJjV/pub?gid=0&single=true&output=csv"

# GOOGLE SHEETS API CONFIG
SPREADSHEET_ID = "1vTra4YRTR3xCE0SWsQ5CBhNK_WKJfx3UKTMMwskNdlG"  # Ambil dari URL spreadsheet
CREDENTIALS_FILE = "credentials.json"  # Path ke file credentials

# Setup logging
logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    level=logging.INFO
)
logger = logging.getLogger(__name__)

# =========================
# CACHE SISTEM (ANTI LEMOT)
# =========================
CACHE = {
    "data": [],
    "last_update": None,
    "error_count": 0
}

# =========================
# GOOGLE SHEETS API
# =========================
def get_gspread_client():
    """Initialize Google Sheets client"""
    try:
        scope = [
            'https://spreadsheets.google.com/feeds',
            'https://www.googleapis.com/auth/drive'
        ]
        creds = ServiceAccountCredentials.from_json_keyfile_name(CREDENTIALS_FILE, scope)
        client = gspread.authorize(creds)
        return client
    except Exception as e:
        logger.error(f"❌ Error initialize Google Sheets: {e}")
        return None

def update_spreadsheet(telegram_id: str, status: str, timestamp: str) -> bool:
    """
    Update status pekerjaan teknisi di spreadsheet
    
    Args:
        telegram_id: ID telegram teknisi
        status: 'selesai', 'ongoing', atau 'terlambat'
        timestamp: Waktu konfirmasi
    
    Returns:
        True jika berhasil, False jika gagal
    """
    try:
        logger.info(f"📝 Updating spreadsheet untuk telegram_id: {telegram_id}")
        
        client = get_gspread_client()
        if not client:
            logger.error("❌ Google Sheets client tidak tersedia")
            return False
        
        # Buka spreadsheet
        sheet = client.open_by_key(SPREADSHEET_ID).sheet1
        
        # Cari row berdasarkan telegram_id
        all_records = sheet.get_all_records()
        
        for idx, record in enumerate(all_records, start=2):  # Start dari row 2 (row 1 = header)
            if str(record.get('telegram_id')) == str(telegram_id):
                logger.info(f"   📍 Found teknisi di row {idx}: {record.get('nama')}")
                
                # Update kolom status_pekerjaan dan last_notified
                sheet.update_cell(idx, 10, status)  # Kolom 10 = status_pekerjaan
                sheet.update_cell(idx, 11, timestamp)  # Kolom 11 = last_notified
                
                # Update log_status berdasarkan status
                if status == 'selesai':
                    log_message = f"✅ Selesai dikonfirmasi pada {timestamp}"
                elif status == 'terlambat':
                    log_message = f"🔴 TERLAMBAT - Otomatis ditandai pada {timestamp}"
                else:
                    log_message = f"Status: {status} - Update: {timestamp}"
                
                sheet.update_cell(idx, 12, log_message)  # Kolom 12 = log_status
                
                logger.info(f"   ✅ Spreadsheet updated successfully! Status: {status}")
                return True
        
        logger.warning(f"   ⚠️ Teknisi dengan telegram_id {telegram_id} tidak ditemukan")
        return False
        
    except Exception as e:
        logger.error(f"❌ Error update spreadsheet: {e}")
        return False

def mark_as_terlambat(telegram_id: str) -> bool:
    """
    Tandai teknisi sebagai terlambat di spreadsheet
    """
    try:
        client = get_gspread_client()
        if not client:
            return False
        
        sheet = client.open_by_key(SPREADSHEET_ID).sheet1
        all_records = sheet.get_all_records()
        
        for idx, record in enumerate(all_records, start=2):
            if str(record.get('telegram_id')) == str(telegram_id):
                timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
                log_message = f"TERLAMBAT - Tidak konfirmasi pada deadline ({timestamp})"
                
                sheet.update_cell(idx, 12, log_message)  # Kolom 12 = log_status
                
                logger.info(f"✅ Teknisi {record.get('nama')} ditandai TERLAMBAT")
                return True
        
        return False
        
    except Exception as e:
        logger.error(f"❌ Error mark as terlambat: {e}")
        return False

def load_csv_cached(force_refresh: bool = False) -> List[Dict]:
    """
    Load CSV dengan sistem cache 5 menit
    Mengurangi request ke Google Spreadsheet
    
    Args:
        force_refresh: Jika True, abaikan cache dan load ulang
    """
    now = datetime.datetime.now()
    
    # Cek cache masih valid (< 5 menit) dan tidak force refresh
    if not force_refresh and CACHE["last_update"] and (now - CACHE["last_update"]).seconds < 300:
        logger.info("📦 Menggunakan data dari cache")
        return CACHE["data"]
    
    try:
        logger.info("🔄 Mengambil data dari spreadsheet...")
        r = requests.get(CSV_URL, timeout=15)
        r.raise_for_status()
        
        # Parse CSV
        data = list(csv.DictReader(StringIO(r.text)))
        
        # Update cache
        CACHE["data"] = data
        CACHE["last_update"] = now
        CACHE["error_count"] = 0
        
        logger.info(f"✅ Data diperbarui: {len(data)} baris")
        return data
        
    except requests.exceptions.RequestException as e:
        CACHE["error_count"] += 1
        logger.error(f"❌ Error load CSV (attempt {CACHE['error_count']}): {e}")
        
        # Gunakan cache lama jika ada
        if CACHE["data"]:
            logger.warning("⚠️ Menggunakan cache lama karena error")
            return CACHE["data"]
        
        return []

# =========================
# DATA ACCESSOR
# =========================
def get_atasan() -> Optional[Dict]:
    """Ambil data atasan dari spreadsheet"""
    for x in load_csv_cached():
        if x.get("role", "").lower() == "atasan":
            return x
    return None

def get_teknisi() -> List[Dict]:
    """Ambil semua data teknisi dari spreadsheet"""
    return [x for x in load_csv_cached() if x.get("role", "").lower() == "teknisi"]

def get_teknisi_by_id(telegram_id: str) -> Optional[Dict]:
    """Cari teknisi berdasarkan telegram_id"""
    for t in get_teknisi():
        if t.get("telegram_id") == telegram_id:
            return t
    return None

def teknisi_h1() -> List[Dict]:
    """
    Deteksi teknisi yang deadline H-1
    Filter: status_pekerjaan = ongoing & deadline besok
    """
    today = datetime.date.today()
    hasil = []
    
    for t in get_teknisi():
        # Hanya proses yang ongoing
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        # Parse deadline
        try:
            deadline_str = t.get("deadline", "")
            deadline = datetime.datetime.strptime(deadline_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            logger.warning(f"⚠️ Deadline invalid untuk {t.get('nama', 'Unknown')}: {t.get('deadline')}")
            continue
        
        # Cek H-1 (deadline besok)
        days_left = (deadline - today).days
        
        if days_left == 1:
            hasil.append(t)
            logger.info(f"🚨 H-1 Detected: {t.get('nama')} - {t.get('judul_pekerjaan')}")
    
    return hasil

def teknisi_h0() -> List[Dict]:
    """
    Deteksi teknisi yang deadline HARI INI (H-0)
    Filter: status_pekerjaan = ongoing & deadline hari ini
    """
    today = datetime.date.today()
    hasil = []
    
    for t in get_teknisi():
        # Hanya proses yang ongoing
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        # Parse deadline
        try:
            deadline_str = t.get("deadline", "")
            deadline = datetime.datetime.strptime(deadline_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            continue
        
        # Cek H-0 (deadline hari ini)
        if deadline == today:
            hasil.append(t)
            logger.info(f"⚠️ H-0 Detected: {t.get('nama')} - DEADLINE HARI INI!")
    
    return hasil
    """
    Deteksi teknisi yang deadline H-1
    Filter: status_pekerjaan = ongoing & deadline besok
    """
    today = datetime.date.today()
    hasil = []
    
    for t in get_teknisi():
        # Hanya proses yang ongoing
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        # Parse deadline
        try:
            deadline_str = t.get("deadline", "")
            deadline = datetime.datetime.strptime(deadline_str, "%Y-%m-%d").date()
        except (ValueError, TypeError):
            logger.warning(f"⚠️ Deadline invalid untuk {t.get('nama', 'Unknown')}: {t.get('deadline')}")
            continue
        
        # Cek H-1 (deadline besok)
        days_left = (deadline - today).days
        
        if days_left == 1:
            hasil.append(t)
            logger.info(f"🚨 H-1 Detected: {t.get('nama')} - {t.get('judul_pekerjaan')}")
    
    return hasil

def teknisi_terlambat() -> List[Dict]:
    """Deteksi teknisi yang melewati deadline (terlambat)"""
    today = datetime.date.today()
    hasil = []
    
    for t in get_teknisi():
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        try:
            deadline = datetime.datetime.strptime(t.get("deadline", ""), "%Y-%m-%d").date()
            if deadline < today:
                hasil.append(t)
                days_late = (today - deadline).days
                logger.info(f"🔴 Terlambat Detected: {t.get('nama')} - {days_late} hari terlambat")
        except:
            continue
    
    return hasil

def get_statistik() -> Dict:
    """Generate statistik untuk dashboard atasan"""
    teknisi_all = get_teknisi()
    
    ongoing = [t for t in teknisi_all if t.get("status_pekerjaan", "").lower() == "ongoing"]
    selesai = [t for t in teknisi_all if t.get("status_pekerjaan", "").lower() == "selesai"]
    
    return {
        "total": len(teknisi_all),
        "ongoing": len(ongoing),
        "selesai": len(selesai),
        "h1": len(teknisi_h1()),
        "terlambat": len(teknisi_terlambat())
    }

# =========================
# UI COMPONENTS
# =========================
def main_menu():
    """Menu utama dashboard atasan"""
    stats = get_statistik()
    
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(f"🚨 H-1 ({stats['h1']})", callback_data="alert_h1"),
            InlineKeyboardButton(f"🔴 Terlambat ({stats['terlambat']})", callback_data="alert_terlambat")
        ],
        [
            InlineKeyboardButton("👷 Semua Teknisi", callback_data="list_all"),
            InlineKeyboardButton("📊 Statistik", callback_data="statistik")
        ],
        [
            InlineKeyboardButton("🔄 Refresh", callback_data="refresh"),
            InlineKeyboardButton("ℹ️ Info", callback_data="info")
        ]
    ])

def back_button(dest="menu"):
    """Tombol kembali universal"""
    return InlineKeyboardMarkup([
        [InlineKeyboardButton("🔙 Kembali", callback_data=dest)]
    ])

def teknisi_detail_buttons(teknisi_data: Dict, back_to: str = "menu"):
    """Generate tombol untuk detail teknisi"""
    buttons = []
    
    # Tombol ingatkan kembali (hanya untuk teknisi ongoing)
    if teknisi_data.get("status_pekerjaan", "").lower() == "ongoing":
        buttons.append([
            InlineKeyboardButton("🔔 Ingatkan Kembali", callback_data=f"remind_{teknisi_data.get('telegram_id')}")
        ])
    
    # Chat & Call buttons
    row = []
    if teknisi_data.get("username"):
        row.append(InlineKeyboardButton("💬 Chat", url=f"https://t.me/{teknisi_data['username']}"))
    
    if teknisi_data.get("telegram_id"):
        row.append(InlineKeyboardButton("📞 Call", url=f"tg://user?id={teknisi_data['telegram_id']}"))
    
    if row:
        buttons.append(row)
    
    # Back button
    buttons.append([InlineKeyboardButton("🔙 Kembali", callback_data=back_to)])
    
    return InlineKeyboardMarkup(buttons)

# =========================
# COMMAND HANDLERS
# =========================
async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /start command"""
    uid = update.effective_user.id
    atasan = get_atasan()
    
    # Cek apakah user adalah atasan
    if atasan and str(uid) == str(atasan.get("telegram_id")):
        stats = get_statistik()
        
        welcome_text = (
            "👔 *DASHBOARD ATASAN*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📋 Total Teknisi: *{stats['total']}*\n"
            f"🔄 Ongoing: *{stats['ongoing']}*\n"
            f"✅ Selesai: *{stats['selesai']}*\n\n"
            f"🚨 H-1: *{stats['h1']}*\n"
            f"🔴 Terlambat: *{stats['terlambat']}*\n\n"
            "Pilih menu di bawah:"
        )
        
        await update.message.reply_text(
            welcome_text,
            parse_mode="Markdown",
            reply_markup=main_menu()
        )
        
        logger.info(f"✅ Atasan {atasan.get('nama')} membuka dashboard")
        
    else:
        # User adalah teknisi
        teknisi_data = get_teknisi_by_id(str(uid))
        
        if teknisi_data:
            info_text = (
                "👷 *DASHBOARD TEKNISI*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Nama: *{teknisi_data.get('nama', 'N/A')}*\n"
                f"Wilayah: {teknisi_data.get('wilayah', 'N/A')}\n"
                f"Rating: ⭐ {teknisi_data.get('rating', 'N/A')}\n\n"
                f"📋 Pekerjaan: *{teknisi_data.get('judul_pekerjaan', 'N/A')}*\n"
                f"📅 Deadline: *{teknisi_data.get('deadline', 'N/A')}*\n"
                f"📊 Status: *{teknisi_data.get('status_pekerjaan', 'N/A')}*\n\n"
                "💡 Anda akan menerima notifikasi otomatis:\n"
                "• H-1 (Final Reminder)\n"
                "• H-0 (Deadline Hari Ini)"
            )
        else:
            info_text = (
                "👷 *DASHBOARD TEKNISI*\n"
                "━━━━━━━━━━━━━━━━━━━━\n\n"
                "⚠️ Data Anda belum terdaftar dalam sistem.\n"
                "Hubungi atasan untuk registrasi.\n\n"
                "💡 Setelah terdaftar, Anda akan menerima:\n"
                "• Notifikasi otomatis deadline\n"
                "• Reminder H-1 dan H-0\n"
                "• Update status pekerjaan"
            )
        
        await update.message.reply_text(
            info_text,
            parse_mode="Markdown"
        )
        
        logger.info(f"✅ Teknisi {uid} membuka dashboard")

# =========================
# CALLBACK QUERY HANDLERS
# =========================
async def handler(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk semua callback query (tombol)"""
    q = update.callback_query
    await q.answer()
    
    atasan = get_atasan()
    
    # Validasi akses atasan
    if not atasan or str(q.from_user.id) != str(atasan.get("telegram_id")):
        await q.edit_message_text("⛔ *Akses Ditolak*\n\nFitur ini hanya untuk atasan.", parse_mode="Markdown")
        return
    
    # === MENU UTAMA ===
    if q.data == "menu":
        stats = get_statistik()
        
        await q.edit_message_text(
            f"👔 *DASHBOARD ATASAN*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📋 Total: {stats['total']} | 🔄 Ongoing: {stats['ongoing']} | ✅ Selesai: {stats['selesai']}\n"
            f"🚨 H-1: {stats['h1']} | 🔴 Terlambat: {stats['terlambat']}",
            parse_mode="Markdown",
            reply_markup=main_menu()
        )
    
    # === REFRESH DATA ===
    elif q.data == "refresh":
        # FORCE CLEAR CACHE TOTAL
        CACHE["last_update"] = None
        CACHE["data"] = []
        
        # Load data baru dengan force refresh
        load_csv_cached(force_refresh=True)
        
        await q.answer("✅ Data berhasil diperbarui!", show_alert=True)
        
        # Ambil stats FRESH (langsung dari data baru)
        stats = get_statistik()
        
        await q.edit_message_text(
            f"👔 *DASHBOARD ATASAN*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📋 Total: {stats['total']} | 🔄 Ongoing: {stats['ongoing']}\n"
            f"🚨 H-1: {stats['h1']} | 🔴 Terlambat: {stats['terlambat']}\n\n"
            f"✅ *DATA FRESH DARI SERVER*\n"
            f"🕐 Update: {datetime.datetime.now().strftime('%H:%M:%S')}",
            parse_mode="Markdown",
            reply_markup=main_menu()
        )
    
    # === ALERT H-1 ===
    elif q.data == "alert_h1":
        data = teknisi_h1()
        
        if not data:
            await q.edit_message_text(
                "✅ *TIDAK ADA DEADLINE H-1*\n\n"
                "Semua teknisi aman untuk hari ini.",
                parse_mode="Markdown",
                reply_markup=back_button()
            )
            return
        
        text = "🚨 *ALERT DEADLINE H-1*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        
        for idx, t in enumerate(data, 1):
            text += (
                f"{idx}. *{t.get('nama', 'N/A')}*\n"
                f"   📋 {t.get('judul_pekerjaan', 'N/A')}\n"
                f"   📍 {t.get('wilayah', 'N/A')}\n"
                f"   📅 Deadline: {t.get('deadline', 'N/A')}\n\n"
            )
        
        kb = [
            [InlineKeyboardButton("📋 Lihat Detail", callback_data="detail_h1")],
            [InlineKeyboardButton("🔙 Kembali", callback_data="menu")]
        ]
        
        await q.edit_message_text(
            text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )
    
    # === ALERT TERLAMBAT ===
    elif q.data == "alert_terlambat":
        data = teknisi_terlambat()
        
        if not data:
            await q.edit_message_text(
                "✅ *TIDAK ADA YANG TERLAMBAT*\n\n"
                "Semua teknisi sesuai jadwal.",
                parse_mode="Markdown",
                reply_markup=back_button("menu")
            )
            return
        
        text = "🔴 *TEKNISI TERLAMBAT*\n━━━━━━━━━━━━━━━━━━━━\n\n"
        
        for idx, t in enumerate(data, 1):
            try:
                deadline = datetime.datetime.strptime(t['deadline'], "%Y-%m-%d").date()
                days = (datetime.date.today() - deadline).days
                text += (
                    f"{idx}. *{t.get('nama')}*\n"
                    f"   📋 {t.get('judul_pekerjaan')}\n"
                    f"   📅 Deadline: {t.get('deadline')}\n"
                    f"   ⏰ Terlambat: *{days} hari*\n\n"
                )
            except:
                text += f"{idx}. *{t.get('nama')}* - Terlambat\n"
        
        # Tambahkan tombol untuk lihat detail per teknisi
        kb = []
        for t in data:
            kb.append([
                InlineKeyboardButton(
                    f"👷 {t.get('nama')} ({t.get('wilayah')})",
                    callback_data=f"teknisi_{t.get('telegram_id')}_alert_terlambat"
                )
            ])
        
        kb.append([InlineKeyboardButton("🔙 Kembali", callback_data="menu")])
        
        await q.edit_message_text(
            text,
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )
    
    # === LIST TEKNISI H-1 ===
    elif q.data == "detail_h1":
        data = teknisi_h1()
        
        if not data:
            await q.edit_message_text(
                "✅ Tidak ada teknisi H-1",
                reply_markup=back_button("alert_h1")
            )
            return
        
        kb = []
        for t in data:
            kb.append([
                InlineKeyboardButton(
                    f"👷 {t.get('nama')} ({t.get('wilayah')})",
                    callback_data=f"teknisi_{t.get('telegram_id')}_detail_h1"
                )
            ])
        
        kb.append([InlineKeyboardButton("🔙 Kembali", callback_data="alert_h1")])
        
        await q.edit_message_text(
            "📋 *PILIH TEKNISI*\n\nKlik untuk melihat detail dan kontak:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )
    
    # === LIST SEMUA TEKNISI ===
    elif q.data == "list_all":
        teknisi = get_teknisi()
        
        if not teknisi:
            await q.edit_message_text(
                "❌ Tidak ada data teknisi",
                reply_markup=back_button("menu")
            )
            return
        
        kb = []
        # Buat tombol 2 kolom (kiri-kanan)
        for i in range(0, len(teknisi), 2):
            row = []
            for j in range(2):
                if i + j < len(teknisi):
                    t = teknisi[i + j]
                    status_icon = "🔄" if t.get("status_pekerjaan") == "ongoing" else "✅"
                    # Fix: Pastikan callback_data tidak terlalu panjang dan format benar
                    row.append(InlineKeyboardButton(
                        f"{status_icon} {t.get('nama')[:12]}", # Batasi nama 12 karakter
                        callback_data=f"teknisi_{t.get('telegram_id')}_list_all"
                    ))
            kb.append(row)
        
        kb.append([InlineKeyboardButton("🔙 Kembali", callback_data="menu")])
        
        await q.edit_message_text(
            f"👷 *DAFTAR TEKNISI ({len(teknisi)})*\n\n"
            f"🔄 = Ongoing | ✅ = Selesai\n\n"
            f"Klik nama teknisi untuk melihat detail:",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup(kb)
        )
    
    # === DETAIL TEKNISI ===
    elif q.data.startswith("teknisi_"):
        parts = q.data.split("_")
        tid = parts[1]
        back_to = "_".join(parts[2:]) if len(parts) > 2 else "menu"
        
        t = get_teknisi_by_id(tid)
        
        if not t:
            await q.edit_message_text(
                "❌ Data teknisi tidak ditemukan",
                reply_markup=back_button("menu")
            )
            return
        
        # Hitung sisa hari
        try:
            deadline = datetime.datetime.strptime(t.get('deadline', ''), "%Y-%m-%d").date()
            days_left = (deadline - datetime.date.today()).days
            
            if days_left < 0:
                deadline_info = f"🔴 TERLAMBAT {abs(days_left)} hari"
            elif days_left == 0:
                deadline_info = "⚠️ *DEADLINE HARI INI*"
            elif days_left == 1:
                deadline_info = "🚨 *H-1 (BESOK)*"
            else:
                deadline_info = f"📅 {days_left} hari lagi"
        except:
            deadline_info = "N/A"
        
        detail_text = (
            f"👷 *DETAIL TEKNISI*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👤 Nama: *{t.get('nama', 'N/A')}*\n"
            f"📍 Wilayah: {t.get('wilayah', 'N/A')}\n"
            f"⭐ Rating: {t.get('rating', 'N/A')}\n"
            f"🆔 ID Pekerjaan: {t.get('id_pekerjaan', 'N/A')}\n\n"
            f"📋 *PEKERJAAN*\n"
            f"Judul: {t.get('judul_pekerjaan', 'N/A')}\n"
            f"Status: {t.get('status_pekerjaan', 'N/A').upper()}\n"
            f"Deadline: {t.get('deadline', 'N/A')}\n"
            f"Sisa Waktu: {deadline_info}\n\n"
            f"📱 Kontak tersedia di tombol bawah"
        )
        
        await q.edit_message_text(
            detail_text,
            parse_mode="Markdown",
            reply_markup=teknisi_detail_buttons(t, back_to)
        )
    
    # === KONFIRMASI FINAL - SUDAH SELESAI ===
    elif q.data.startswith("final_done_"):
        telegram_id = q.data.split("_")[2]
        teknisi = get_teknisi_by_id(telegram_id)
        
        if not teknisi:
            await q.edit_message_text("❌ Data tidak ditemukan")
            return
        
        # Update ke spreadsheet dengan status selesai
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        success = update_spreadsheet(telegram_id, 'selesai', timestamp)
        
        if success:
            # Force refresh cache
            CACHE["last_update"] = None
            CACHE["data"] = []
            load_csv_cached(force_refresh=True)
            
            await q.edit_message_text(
                f"✅✅✅ *KONFIRMASI DITERIMA!* ✅✅✅\n\n"
                f"Selamat *{teknisi.get('nama')}*!\n\n"
                f"📋 Pekerjaan: *{teknisi.get('judul_pekerjaan')}*\n"
                f"📅 Deadline: *{teknisi.get('deadline')}*\n"
                f"⏰ Selesai tepat waktu!\n\n"
                f"✅ Status: *SELESAI*\n"
                f"🕐 Dikonfirmasi: {timestamp}\n\n"
                f"🎉 Data telah diperbarui di sistem.\n"
                f"Terima kasih atas kerja keras Anda!",
                parse_mode="Markdown"
            )
            
            logger.info(f"✅ {teknisi.get('nama')} konfirmasi SELESAI tepat waktu")
            
            # Notifikasi ke atasan
            atasan = get_atasan()
            if atasan:
                try:
                    await context.bot.send_message(
                        chat_id=int(atasan["telegram_id"]),
                        text=f"✅ <b>PEKERJAAN SELESAI TEPAT WAKTU</b>\n\n"
                             f"Teknisi: <b>{teknisi.get('nama')}</b>\n"
                             f"Pekerjaan: {teknisi.get('judul_pekerjaan')}\n"
                             f"Deadline: {teknisi.get('deadline')}\n"
                             f"Dikonfirmasi: {timestamp}\n\n"
                             f"🎉 Selesai tepat waktu!",
                        parse_mode="HTML"
                    )
                except:
                    pass
        else:
            await q.edit_message_text(
                "❌ *GAGAL UPDATE*\n\n"
                "Terjadi kesalahan saat menyimpan data.\n"
                "Silakan hubungi admin atau atasan.",
                parse_mode="Markdown"
            )
    
    # === KONFIRMASI FINAL - BELUM SELESAI ===
    elif q.data.startswith("final_notdone_"):
        telegram_id = q.data.split("_")[2]
        teknisi = get_teknisi_by_id(telegram_id)
        
        if not teknisi:
            await q.edit_message_text("❌ Data tidak ditemukan")
            return
        
        # Update log di spreadsheet (masih ongoing tapi sudah notifikasi)
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        await q.edit_message_text(
            f"⚠️⚠️⚠️ *PERINGATAN TERAKHIR* ⚠️⚠️⚠️\n\n"
            f"Halo *{teknisi.get('nama')}*,\n\n"
            f"Anda mengkonfirmasi pekerjaan BELUM SELESAI:\n\n"
            f"📋 Pekerjaan: *{teknisi.get('judul_pekerjaan')}*\n"
            f"📅 Deadline: *{teknisi.get('deadline')}* (HARI INI)\n\n"
            f"🔴 *PERHATIAN:*\n"
            f"Jika tidak selesai sampai tengah malam,\n"
            f"status akan OTOMATIS berubah menjadi:\n"
            f"🔴 *TERLAMBAT*\n\n"
            f"💡 *SEGERA:*\n"
            f"• Selesaikan pekerjaan secepatnya\n"
            f"• Hubungi atasan jika ada kendala\n"
            f"• Konfirmasi ulang jika sudah selesai",
            parse_mode="Markdown",
            reply_markup=InlineKeyboardMarkup([
                [InlineKeyboardButton("✅ Sudah Selesai Sekarang", callback_data=f"final_done_{telegram_id}")],
                [InlineKeyboardButton("📞 Hubungi Atasan", url=f"tg://user?id={get_atasan().get('telegram_id')}")]
            ])
        )
        
        logger.info(f"⚠️ {teknisi.get('nama')} konfirmasi BELUM SELESAI - risiko terlambat")
        
        # Notifikasi urgent ke atasan
        atasan = get_atasan()
        if atasan:
            try:
                await context.bot.send_message(
                    chat_id=int(atasan["telegram_id"]),
                    text=f"⚠️ <b>URGENT: PEKERJAAN BELUM SELESAI</b>\n\n"
                         f"Teknisi: <b>{teknisi.get('nama')}</b>\n"
                         f"Pekerjaan: {teknisi.get('judul_pekerjaan')}\n"
                         f"Deadline: {teknisi.get('deadline')} (HARI INI)\n\n"
                         f"❌ Teknisi konfirmasi BELUM SELESAI\n"
                         f"⏰ Waktu konfirmasi: {timestamp}\n\n"
                         f"🔴 <b>RISIKO TERLAMBAT TINGGI!</b>\n"
                         f"Jika tidak selesai sampai tengah malam,\n"
                         f"akan otomatis ditandai TERLAMBAT.\n\n"
                         f"💡 Segera hubungi teknisi!",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup([
                        [
                            InlineKeyboardButton("💬 Chat Teknisi", url=f"https://t.me/{teknisi.get('username')}"),
                            InlineKeyboardButton("📞 Call Teknisi", url=f"tg://user?id={telegram_id}")
                        ]
                    ])
                )
            except:
                pass
    
    # === KONFIRMASI BELUM SELESAI ===
    elif q.data.startswith("confirm_belum_"):
        telegram_id = q.data.split("_")[2]
        teknisi = get_teknisi_by_id(telegram_id)
        
        if not teknisi:
            await q.edit_message_text("❌ Data tidak ditemukan")
            return
        
        await q.edit_message_text(
            f"⚠️ *BELUM SELESAI*\n\n"
            f"Halo *{teknisi.get('nama')}*,\n\n"
            f"Pekerjaan: *{teknisi.get('judul_pekerjaan')}*\n"
            f"Deadline: *{teknisi.get('deadline')}*\n\n"
            f"⚠️ *PERINGATAN:*\n"
            f"Jika tidak selesai hari ini, status akan berubah menjadi TERLAMBAT.\n\n"
            f"💡 Segera hubungi atasan jika ada kendala!",
            parse_mode="Markdown"
        )
        
        # Notifikasi ke atasan
        atasan = get_atasan()
        if atasan:
            try:
                await context.bot.send_message(
                    chat_id=int(atasan["telegram_id"]),
                    text=f"⚠️ <b>PEKERJAAN BELUM SELESAI</b>\n\n"
                         f"Teknisi: <b>{teknisi.get('nama')}</b>\n"
                         f"Pekerjaan: {teknisi.get('judul_pekerjaan')}\n"
                         f"Deadline: {teknisi.get('deadline')}\n\n"
                         f"Status: <b>BELUM SELESAI</b>\n"
                         f"⚠️ Perlu tindak lanjut!",
                    parse_mode="HTML",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("📞 Hubungi Teknisi", url=f"tg://user?id={telegram_id}")]
                    ])
                )
            except:
                pass
    
    # === INGATKAN KEMBALI ===
    elif q.data.startswith("remind_"):
        telegram_id = q.data.split("_")[1]
        teknisi = get_teknisi_by_id(telegram_id)
        
        if not teknisi:
            await q.answer("❌ Data teknisi tidak ditemukan", show_alert=True)
            return
        
        # Hitung sisa waktu
        try:
            deadline = datetime.datetime.strptime(teknisi.get('deadline', ''), "%Y-%m-%d").date()
            days_left = (deadline - datetime.date.today()).days
            
            if days_left < 0:
                status_text = f"🔴 TERLAMBAT {abs(days_left)} hari"
            elif days_left == 0:
                status_text = "⚠️ DEADLINE HARI INI"
            elif days_left == 1:
                status_text = "🚨 H-1 (DEADLINE BESOK)"
            else:
                status_text = f"Sisa waktu: {days_left} hari"
        except:
            status_text = "Status deadline tidak tersedia"
        
        # Kirim reminder ke teknisi
        try:
            reminder_text = (
                f"🔔 *REMINDER DARI ATASAN*\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Halo *{teknisi.get('nama')}*,\n\n"
                f"Atasan mengingatkan tentang pekerjaan Anda:\n\n"
                f"📋 *{teknisi.get('judul_pekerjaan')}*\n"
                f"📅 Deadline: *{teknisi.get('deadline')}*\n"
                f"⏰ {status_text}\n\n"
                f"💡 Segera selesaikan atau hubungi atasan jika ada kendala!"
            )
            
            atasan_data = get_atasan()
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("💬 Chat Atasan", url=f"https://t.me/{atasan_data.get('username')}"),
                    InlineKeyboardButton("📞 Call Atasan", url=f"tg://user?id={atasan_data.get('telegram_id')}")
                ]
            ])
            
            await context.bot.send_message(
                chat_id=int(telegram_id),
                text=reminder_text,
                parse_mode="Markdown",
                reply_markup=keyboard
            )
            
            # Notifikasi sukses dengan CHAT MESSAGE
            success_msg = (
                f"✅ *Pesan Pengingat Terkirim!*\n\n"
                f"Kepada: {teknisi.get('nama')}\n"
                f"Pekerjaan: {teknisi.get('judul_pekerjaan')}\n"
                f"Deadline: {teknisi.get('deadline')}\n\n"
                f"Teknisi akan menerima notifikasi di chat bot."
            )
            
            await q.message.reply_text(
                success_msg,
                parse_mode="Markdown"
            )
            
            # Popup notification juga
            await q.answer("✅ Pesan pengingat terkirim!", show_alert=False)
            
            logger.info(f"🔔 Reminder manual terkirim ke {teknisi.get('nama')}")
            
        except Forbidden as e:
            # Bedakan antara blokir dan belum start
            error_message = str(e).lower()
            
            if "blocked" in error_message or "bot was blocked" in error_message:
                # User MEMBLOKIR bot
                error_msg = (
                    f"🚫 *Bot Diblokir*\n\n"
                    f"Teknisi: {teknisi.get('nama')}\n"
                    f"Username: @{teknisi.get('username', 'tidak ada')}\n\n"
                    f"❌ Teknisi telah memblokir bot ini.\n\n"
                    f"💡 Solusi:\n"
                    f"• Hubungi teknisi via Chat/Call\n"
                    f"• Minta teknisi unblock bot\n"
                    f"• Minta teknisi ketik /start"
                )
                
                await q.message.reply_text(
                    error_msg,
                    parse_mode="Markdown"
                )
                
                await q.answer("🚫 Bot diblokir oleh teknisi", show_alert=False)
                logger.warning(f"🚫 Reminder gagal - {teknisi.get('nama')} MEMBLOKIR bot")
                
            else:
                # User BELUM START bot
                error_msg = (
                    f"⚠️ *Pesan Gagal Terkirim*\n\n"
                    f"Teknisi: {teknisi.get('nama')}\n"
                    f"Username: @{teknisi.get('username', 'tidak ada')}\n\n"
                    f"❌ Teknisi belum pernah membuka bot ini.\n\n"
                    f"💡 Solusi:\n"
                    f"• Hubungi teknisi segera\n"
                    f"• Kirim link bot: @{context.bot.username}\n"
                    f"• Minta teknisi buka bot dan ketik /start"
                )
                
                await q.message.reply_text(
                    error_msg,
                    parse_mode="Markdown"
                )
                
                await q.answer("⚠️ Teknisi belum start bot", show_alert=False)
                logger.warning(f"⚠️ Reminder gagal - {teknisi.get('nama')} BELUM START bot")
            
        except Exception as e:
            # Error lainnya (network, timeout, dll)
            error_msg = (
                f"❌ *Pesan Gagal Terkirim*\n\n"
                f"Teknisi: {teknisi.get('nama')}\n\n"
                f"Error: {str(e)[:100]}\n\n"
                f"💡 Kemungkinan penyebab:\n"
                f"• Masalah koneksi internet\n"
                f"• ID Telegram tidak valid\n"
                f"• Bot sedang maintenance\n\n"
                f"Coba lagi atau hubungi teknisi secara manual."
            )
            
            await q.message.reply_text(
                error_msg,
                parse_mode="Markdown"
            )
            
            await q.answer("❌ Pesan gagal terkirim", show_alert=False)
            logger.error(f"❌ Error kirim reminder ke {teknisi.get('nama')}: {e}")
    
    # === STATISTIK ===
    elif q.data == "statistik":
        stats = get_statistik()
        teknisi = get_teknisi()
        
        # Hitung per wilayah
        wilayah_count = {}
        for t in teknisi:
            w = t.get('wilayah', 'Unknown')
            wilayah_count[w] = wilayah_count.get(w, 0) + 1
        
        stat_text = (
            f"📊 *STATISTIK SISTEM*\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"👥 *TEKNISI*\n"
            f"Total: {stats['total']}\n"
            f"Ongoing: {stats['ongoing']}\n"
            f"Selesai: {stats['selesai']}\n\n"
            f"⏰ *DEADLINE*\n"
            f"H-1: {stats['h1']}\n"
            f"Terlambat: {stats['terlambat']}\n\n"
            f"📍 *PER WILAYAH*\n"
        )
        
        for w, count in sorted(wilayah_count.items()):
            stat_text += f"• {w}: {count}\n"
        
        stat_text += f"\n🕐 Update: {datetime.datetime.now().strftime('%d/%m/%Y %H:%M')}"
        
        await q.edit_message_text(
            stat_text,
            parse_mode="Markdown",
            reply_markup=back_button("menu")
        )
    
    # === INFO SISTEM ===
    elif q.data == "info":
        info_text = (
            "ℹ️ *INFO SISTEM*\n"
            "━━━━━━━━━━━━━━━━━━━━\n\n"
            "🤖 *PingoBot v2.0*\n"
            "Sistem Monitoring Deadline Teknisi\n\n"
            "✨ *FITUR UTAMA*\n"
            "• Auto reminder H-1\n"
            "• Dashboard real-time\n"
            "• Deteksi terlambat otomatis\n"
            "• Data live dari Spreadsheet\n"
            "• Chat & Call via Telegram\n"
            "• Cache system (5 menit)\n\n"
            "⚙️ *TEKNIS*\n"
            "• Python 3.10+\n"
            "• python-telegram-bot v20+\n"
            "• Google Sheets (CSV)\n"
            "• JobQueue untuk auto reminder\n\n"
            "📝 *COCOK UNTUK*\n"
            "• Kerja Praktik (KP)\n"
            "• Tugas Akhir / Skripsi\n"
            "• Monitoring tim lapangan\n"
            "• Manajemen proyek\n\n"
            f"⏰ Update: {CACHE['last_update'].strftime('%H:%M:%S') if CACHE['last_update'] else 'Belum ada'}"
        )
        
        await q.edit_message_text(
            info_text,
            parse_mode="Markdown",
            reply_markup=back_button("menu")
        )

# =========================
# AUTO REMINDER SYSTEM
# =========================
async def auto_reminder(context: ContextTypes.DEFAULT_TYPE):
    """
    Job Queue: Auto reminder yang jalan tiap 1 jam
    Mengirim notifikasi ke teknisi H-1 dan atasan
    """
    logger.info("=" * 50)
    logger.info("⏰ AUTO REMINDER DIMULAI")
    logger.info("=" * 50)
    
    # Refresh data
    CACHE["last_update"] = None
    load_csv_cached(force_refresh=True)
    
    atasan = get_atasan()
    if not atasan:
        logger.warning("⚠️ Data atasan tidak ditemukan")
        return
    
    logger.info(f"👔 Atasan ditemukan: {atasan.get('nama')} (ID: {atasan.get('telegram_id')})")
    
    # Deteksi teknisi H-1
    data_h1 = teknisi_h1()
    
    if not data_h1:
        logger.info("✅ Tidak ada deadline H-1")
        return
    
    logger.info(f"🚨 Terdeteksi {len(data_h1)} teknisi H-1:")
    for t in data_h1:
        logger.info(f"   - {t.get('nama')} (ID: {t.get('telegram_id')})")
    
    # === KIRIM KE TEKNISI ===
    logger.info("\n📤 Mengirim notifikasi ke teknisi...")
    success_teknisi = 0
    blocked_teknisi = []
    not_started_teknisi = []
    failed_teknisi = []
    
    for t in data_h1:
        try:
            teknisi_text = (
                f"🚨🚨🚨 *URGENT: DEADLINE H-1* 🚨🚨🚨\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Halo *{t.get('nama')}*,\n\n"
                f"⏰ Pekerjaan Anda akan deadline BESOK:\n\n"
                f"📋 *{t.get('judul_pekerjaan')}*\n"
                f"📅 Deadline: *{t.get('deadline')}*\n"
                f"📍 Wilayah: {t.get('wilayah')}\n\n"
                f"⚠️ *SEGERA SELESAIKAN!*\n"
                f"Jika ada kendala, hubungi atasan SEKARANG!"
            )
            
            # Tombol untuk hubungi atasan langsung
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("💬 Chat Atasan", url=f"https://t.me/{atasan.get('username')}"),
                    InlineKeyboardButton("📞 Call Atasan", url=f"tg://user?id={atasan.get('telegram_id')}")
                ]
            ])
            
            await context.bot.send_message(
                chat_id=int(t["telegram_id"]),
                text=teknisi_text,
                parse_mode="Markdown",
                reply_markup=keyboard
            )
            
            success_teknisi += 1
            logger.info(f"   ✅ Reminder terkirim ke {t.get('nama')}")
            
        except Forbidden as e:
            error_msg = str(e).lower()
            if "blocked" in error_msg or "bot was blocked" in error_msg:
                blocked_teknisi.append(t)
                logger.warning(f"   🚫 Teknisi {t.get('nama')} MEMBLOKIR bot")
            else:
                not_started_teknisi.append(t)
                logger.warning(f"   ⚠️ Teknisi {t.get('nama')} BELUM START bot")
        except (NetworkError, TimedOut) as e:
            failed_teknisi.append(t)
            logger.error(f"   ❌ Network error ke {t.get('nama')}: {e}")
        except Exception as e:
            failed_teknisi.append(t)
            logger.error(f"   ❌ Error kirim ke {t.get('nama')}: {e}")
    
    # === KIRIM KE ATASAN ===
    logger.info(f"\n📤 Mengirim summary ke atasan (ID: {atasan.get('telegram_id')})...")
    
    atasan_success = False
    
    try:
        # Build pesan dengan HTML parse mode (lebih stabil dari Markdown)
        atasan_text = (
            f"🚨 <b>AUTO ALERT DEADLINE H-1</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━\n\n"
            f"📊 Terdeteksi <b>{len(data_h1)} teknisi</b> dengan deadline besok:\n\n"
        )
        
        for idx, t in enumerate(data_h1, 1):
            nama = t.get('nama', 'N/A')
            wilayah = t.get('wilayah', 'N/A')
            pekerjaan = t.get('judul_pekerjaan', 'N/A')
            deadline = t.get('deadline', 'N/A')
            username = t.get('username', 'N/A')
            
            # Tandai status teknisi
            if t in blocked_teknisi:
                status_icon = "🚫"
                status_text = " <i>(MEMBLOKIR BOT)</i>"
            elif t in not_started_teknisi:
                status_icon = "⚠️"
                status_text = " <i>(BELUM START BOT)</i>"
            else:
                status_icon = "✅"
                status_text = ""
            
            atasan_text += (
                f"{status_icon} {idx}. <b>{nama}</b> ({wilayah}){status_text}\n"
                f"   📋 {pekerjaan}\n"
                f"   📅 {deadline}\n"
                f"   👤 {username}\n\n"
            )
        
        atasan_text += (
            f"📊 <b>STATUS PENGIRIMAN:</b>\n"
            f"✅ Berhasil: {success_teknisi}/{len(data_h1)}\n"
        )
        
        if blocked_teknisi:
            atasan_text += f"🚫 Memblokir Bot: {len(blocked_teknisi)}\n"
        if not_started_teknisi:
            atasan_text += f"⚠️ Belum Start Bot: {len(not_started_teknisi)}\n"
        if failed_teknisi:
            atasan_text += f"❌ Gagal Kirim: {len(failed_teknisi)}\n"
        
        atasan_text += "\n"
        
        # Daftar teknisi yang memblokir bot
        if blocked_teknisi:
            atasan_text += "\n🚫 <b>TEKNISI MEMBLOKIR BOT:</b>\n"
            for t in blocked_teknisi:
                atasan_text += f"• {t.get('nama')} - @{t.get('username', 'No username')}\n"
            atasan_text += "<i>→ Minta unblock bot lalu /start</i>\n"
        
        # Daftar teknisi yang belum start bot
        if not_started_teknisi:
            atasan_text += "\n⚠️ <b>TEKNISI BELUM START BOT:</b>\n"
            for t in not_started_teknisi:
                atasan_text += f"• {t.get('nama')} - @{t.get('username', 'No username')}\n"
            atasan_text += "<i>→ Kirim link bot dan minta /start</i>\n"
        
        if blocked_teknisi or not_started_teknisi:
            atasan_text += "\n⚠️ <b>Hubungi mereka secara manual SEGERA!</b>\n"
        
        atasan_text += (
            f"\n💡 <b>REKOMENDASI TINDAKAN:</b>\n"
            f"• Hubungi teknisi untuk konfirmasi\n"
            f"• Pastikan progress pekerjaan\n"
            f"• Berikan support jika ada kendala\n"
        )
        
        atasan_text += "\n👇 Klik tombol untuk hubungi teknisi"
        
        logger.info("   🔨 Membuat keyboard buttons...")
        
        # Buat tombol quick call untuk setiap teknisi (2 kolom)
        keyboard = []
        for i in range(0, len(data_h1), 2):
            row = []
            for j in range(2):
                if i + j < len(data_h1):
                    t = data_h1[i + j]
                    # Tambahkan emoji berbeda untuk status
                    if t in blocked_teknisi:
                        btn_text = f"🚫 {t.get('nama')[:8]}"
                    elif t in not_started_teknisi:
                        btn_text = f"⚠️ {t.get('nama')[:8]}"
                    else:
                        btn_text = f"📞 {t.get('nama')[:10]}"
                    row.append(InlineKeyboardButton(
                        btn_text,
                        url=f"tg://user?id={t.get('telegram_id')}"
                    ))
            keyboard.append(row)
        
        keyboard.append([
            InlineKeyboardButton("📋 Detail", callback_data="detail_h1"),
            InlineKeyboardButton("📊 Dashboard", callback_data="menu")
        ])
        
        logger.info("   📨 Mengirim pesan ke atasan...")
        
        # Kirim dengan HTML parse mode
        result = await context.bot.send_message(
            chat_id=int(atasan["telegram_id"]),
            text=atasan_text,
            parse_mode="HTML",
            reply_markup=InlineKeyboardMarkup(keyboard)
        )
        
        atasan_success = True
        logger.info(f"   ✅✅✅ AUTO ALERT BERHASIL terkirim ke atasan {atasan.get('nama')}")
        logger.info(f"   📬 Message ID: {result.message_id}")
        
    except Forbidden:
        logger.error(f"   ❌ ATASAN BELUM START BOT! Atasan {atasan.get('nama')} harus /start bot dulu")
        logger.error(f"   💡 Solusi: Minta atasan buka bot dan ketik /start")
    except Exception as e:
        logger.error(f"   ❌ Error kirim ke atasan: {type(e).__name__}: {e}")
        
        # Fallback: kirim pesan super simple tanpa formatting
        logger.info("   🔄 Mencoba fallback (plain text)...")
        try:
            simple_text = (
                f"🚨 AUTO ALERT H-1\n\n"
                f"Terdeteksi {len(data_h1)} teknisi deadline besok:\n\n"
            )
            
            for idx, t in enumerate(data_h1, 1):
                status = ""
                if t in blocked_teknisi:
                    status = " (MEMBLOKIR BOT)"
                elif t in not_started_teknisi:
                    status = " (BELUM START)"
                simple_text += f"{idx}. {t.get('nama')}{status} - {t.get('judul_pekerjaan')}\n"
            
            simple_text += f"\nNotifikasi terkirim: {success_teknisi}/{len(data_h1)}\n"
            if blocked_teknisi:
                simple_text += f"Blokir bot: {len(blocked_teknisi)}\n"
            if not_started_teknisi:
                simple_text += f"Belum start: {len(not_started_teknisi)}\n"
            simple_text += "\nKetik /start untuk detail"
            
            fallback_result = await context.bot.send_message(
                chat_id=int(atasan["telegram_id"]),
                text=simple_text
            )
            atasan_success = True
            logger.info(f"   ✅ Fallback alert (plain text) BERHASIL terkirim ke atasan")
            logger.info(f"   📬 Fallback Message ID: {fallback_result.message_id}")
        except Exception as fallback_error:
            logger.error(f"   ❌ Fallback juga gagal: {fallback_error}")
            logger.error(f"   ⚠️ PASTIKAN ATASAN SUDAH /start BOT!")
    
    if atasan_success:
        logger.info(f"\n✅✅✅ AUTO REMINDER SUKSES SEMPURNA!")
    else:
        logger.warning(f"\n⚠️ AUTO REMINDER SELESAI TAPI ATASAN TIDAK DAPAT PESAN")
        logger.warning(f"⚠️ ATASAN HARUS /start BOT TERLEBIH DAHULU!")
    
    logger.info(f"📊 Summary: {success_teknisi}/{len(data_h1)} teknisi | Blokir: {len(blocked_teknisi)} | Belum Start: {len(not_started_teknisi)} | Atasan: {'✅' if atasan_success else '❌'}")
    logger.info("=" * 50)

async def auto_reminder_h0(context: ContextTypes.DEFAULT_TYPE):
    """
    Job Queue: Auto reminder H-0 (deadline hari ini)
    Mengirim notifikasi dengan tombol konfirmasi
    """
    logger.info("=" * 50)
    logger.info("⏰ AUTO REMINDER H-0 (DEADLINE HARI INI)")
    logger.info("=" * 50)
    
    # Refresh data
    CACHE["last_update"] = None
    load_csv_cached(force_refresh=True)
    
    atasan = get_atasan()
    data_h0 = teknisi_h0()
    
    if not data_h0:
        logger.info("✅ Tidak ada deadline H-0")
        return
    
    logger.info(f"⚠️ Terdeteksi {len(data_h0)} teknisi H-0 (deadline hari ini):")
    for t in data_h0:
        logger.info(f"   - {t.get('nama')} (ID: {t.get('telegram_id')})")
    
    # === KIRIM KE TEKNISI DENGAN TOMBOL KONFIRMASI ===
    logger.info("\n📤 Mengirim konfirmasi ke teknisi...")
    success_teknisi = 0
    blocked_teknisi = []
    
    for t in data_h0:
        try:
            teknisi_text = (
                f"⚠️⚠️⚠️ *DEADLINE HARI INI!* ⚠️⚠️⚠️\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Halo *{t.get('nama')}*,\n\n"
                f"📋 Pekerjaan: *{t.get('judul_pekerjaan')}*\n"
                f"📅 Deadline: *{t.get('deadline')}* (HARI INI)\n"
                f"📍 Wilayah: {t.get('wilayah')}\n\n"
                f"❓ *Apakah pekerjaan sudah selesai?*\n\n"
                f"⚠️ *PENTING:*\n"
                f"Klik tombol di bawah untuk konfirmasi.\n"
                f"Jika tidak konfirmasi hari ini, status akan berubah menjadi TERLAMBAT."
            )
            
            # Tombol konfirmasi
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ Sudah Selesai", callback_data=f"confirm_selesai_{t.get('telegram_id')}"),
                    InlineKeyboardButton("❌ Belum Selesai", callback_data=f"confirm_belum_{t.get('telegram_id')}")
                ]
            ])
            
            await context.bot.send_message(
                chat_id=int(t["telegram_id"]),
                text=teknisi_text,
                parse_mode="Markdown",
                reply_markup=keyboard
            )
            
            success_teknisi += 1
            logger.info(f"   ✅ Konfirmasi terkirim ke {t.get('nama')}")
            
        except Forbidden:
            blocked_teknisi.append(t)
            logger.warning(f"   ⚠️ Teknisi {t.get('nama')} memblokir bot atau belum /start")
        except Exception as e:
            logger.error(f"   ❌ Error kirim ke {t.get('nama')}: {e}")
    
    # === KIRIM SUMMARY KE ATASAN ===
    if atasan:
        try:
            atasan_text = (
                f"⚠️ <b>REMINDER H-0 (DEADLINE HARI INI)</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"📊 Terdeteksi <b>{len(data_h0)} teknisi</b> dengan deadline hari ini:\n\n"
            )
            
            for idx, t in enumerate(data_h0, 1):
                status_icon = "⚠️" if t in blocked_teknisi else "✅"
                status_text = " <i>(BELUM START BOT)</i>" if t in blocked_teknisi else ""
                
                atasan_text += (
                    f"{status_icon} {idx}. <b>{t.get('nama')}</b> ({t.get('wilayah')}){status_text}\n"
                    f"   📋 {t.get('judul_pekerjaan')}\n"
                    f"   📅 {t.get('deadline')}\n\n"
                )
            
            atasan_text += (
                f"📊 <b>STATUS PENGIRIMAN:</b>\n"
                f"✅ Berhasil: {success_teknisi}/{len(data_h0)}\n"
            )
            
            if blocked_teknisi:
                atasan_text += f"⚠️ Blokir/Belum Start Bot: {len(blocked_teknisi)}\n\n"
                atasan_text += "🚫 <b>TEKNISI BELUM START BOT:</b>\n"
                for t in blocked_teknisi:
                    atasan_text += f"• {t.get('nama')} - {t.get('username', 'No username')}\n"
                atasan_text += "\n⚠️ <b>Hubungi mereka secara manual!</b>\n"
            
            atasan_text += (
                f"\n💡 Teknisi diminta konfirmasi apakah sudah selesai.\n"
                f"Jika tidak konfirmasi hari ini, akan otomatis terlambat."
            )
            
            await context.bot.send_message(
                chat_id=int(atasan["telegram_id"]),
                text=atasan_text,
                parse_mode="HTML"
            )
            
            logger.info("✅ Summary H-0 terkirim ke atasan")
            
        except Exception as e:
            logger.error(f"❌ Error kirim summary ke atasan: {e}")
    
    logger.info(f"\n✅ AUTO REMINDER H-0 SELESAI: {success_teknisi}/{len(data_h0)} berhasil | Blokir: {len(blocked_teknisi)}")
    logger.info("=" * 50)

async def check_deadline_passed(context: ContextTypes.DEFAULT_TYPE):
    """
    Job Queue: Cek teknisi yang melewati deadline H+0 (23:59)
    Kirim notifikasi final untuk konfirmasi
    Jika tidak konfirmasi sampai tengah malam, otomatis terlambat
    """
    logger.info("=" * 50)
    logger.info("🔍 CEK DEADLINE PASSED (H+0 LEWAT)")
    logger.info("=" * 50)
    
    # Refresh data
    CACHE["last_update"] = None
    load_csv_cached(force_refresh=True)
    
    atasan = get_atasan()
    
    # Cari teknisi yang deadline-nya HARI INI dan belum konfirmasi
    today = datetime.date.today()
    teknisi_deadline_today = []
    
    for t in get_teknisi():
        # Hanya ongoing
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        try:
            deadline = datetime.datetime.strptime(t.get("deadline", ""), "%Y-%m-%d").date()
            
            # Cek apakah deadline hari ini
            if deadline == today:
                teknisi_deadline_today.append(t)
                logger.info(f"⚠️ Deadline hari ini: {t.get('nama')} - {t.get('judul_pekerjaan')}")
        except:
            continue
    
    if not teknisi_deadline_today:
        logger.info("✅ Tidak ada deadline hari ini yang perlu dicek")
        return
    
    logger.info(f"📤 Mengirim konfirmasi final ke {len(teknisi_deadline_today)} teknisi...")
    
    # Kirim notifikasi final ke teknisi
    success_count = 0
    blocked_count = 0
    
    for t in teknisi_deadline_today:
        try:
            final_text = (
                f"⏰⏰⏰ *DEADLINE HARI INI HAMPIR BERAKHIR!* ⏰⏰⏰\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"Halo *{t.get('nama')}*,\n\n"
                f"📋 Pekerjaan: *{t.get('judul_pekerjaan')}*\n"
                f"📅 Deadline: *{t.get('deadline')}* (HARI INI)\n\n"
                f"⚠️ *KONFIRMASI TERAKHIR!*\n\n"
                f"Apakah pekerjaan sudah selesai?\n"
                f"Klik tombol di bawah untuk konfirmasi.\n\n"
                f"🔴 *PERINGATAN:*\n"
                f"Jika tidak konfirmasi sampai tengah malam,\n"
                f"status akan OTOMATIS berubah menjadi TERLAMBAT!"
            )
            
            keyboard = InlineKeyboardMarkup([
                [
                    InlineKeyboardButton("✅ SUDAH SELESAI", callback_data=f"final_done_{t.get('telegram_id')}"),
                    InlineKeyboardButton("❌ BELUM SELESAI", callback_data=f"final_notdone_{t.get('telegram_id')}")
                ]
            ])
            
            await context.bot.send_message(
                chat_id=int(t["telegram_id"]),
                text=final_text,
                parse_mode="Markdown",
                reply_markup=keyboard
            )
            
            success_count += 1
            logger.info(f"   ✅ Konfirmasi final terkirim ke {t.get('nama')}")
            
        except Forbidden:
            blocked_count += 1
            logger.warning(f"   ⚠️ {t.get('nama')} blokir/belum start bot")
        except Exception as e:
            logger.error(f"   ❌ Error kirim ke {t.get('nama')}: {e}")
    
    # Notifikasi ke atasan
    if atasan:
        try:
            atasan_text = (
                f"⏰ <b>KONFIRMASI FINAL DEADLINE HARI INI</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"<b>{len(teknisi_deadline_today)} teknisi</b> dengan deadline hari ini\n"
                f"telah menerima notifikasi konfirmasi final.\n\n"
                f"📊 Status:\n"
                f"✅ Terkirim: {success_count}\n"
                f"⚠️ Tidak terkirim: {blocked_count}\n\n"
                f"🔴 <b>PENTING:</b>\n"
                f"Jika teknisi tidak konfirmasi sampai tengah malam,\n"
                f"status akan OTOMATIS berubah menjadi TERLAMBAT.\n\n"
                f"<b>Teknisi yang perlu dikonfirmasi:</b>\n"
            )
            
            for t in teknisi_deadline_today:
                atasan_text += f"• {t.get('nama')} - {t.get('judul_pekerjaan')}\n"
            
            await context.bot.send_message(
                chat_id=int(atasan["telegram_id"]),
                text=atasan_text,
                parse_mode="HTML"
            )
            
            logger.info("✅ Notifikasi ke atasan terkirim")
        except Exception as e:
            logger.error(f"❌ Error notif atasan: {e}")
    
    logger.info(f"📊 Summary: {success_count}/{len(teknisi_deadline_today)} berhasil")
    logger.info("=" * 50)

async def auto_mark_terlambat(context: ContextTypes.DEFAULT_TYPE):
    """
    Job Queue: Otomatis tandai teknisi sebagai terlambat
    Jalan setiap tengah malam (00:01) untuk cek deadline kemarin
    Yang tidak konfirmasi = otomatis terlambat
    """
    logger.info("=" * 50)
    logger.info("🔴 AUTO MARK TERLAMBAT - TENGAH MALAM CHECK")
    logger.info("=" * 50)
    
    # Refresh data
    CACHE["last_update"] = None
    load_csv_cached(force_refresh=True)
    
    atasan = get_atasan()
    yesterday = datetime.date.today() - datetime.timedelta(days=1)
    
    # Cari teknisi yang deadline kemarin dan masih ongoing (belum konfirmasi)
    teknisi_auto_terlambat = []
    
    for t in get_teknisi():
        # Hanya ongoing yang belum konfirmasi
        if t.get("status_pekerjaan", "").lower() != "ongoing":
            continue
        
        try:
            deadline = datetime.datetime.strptime(t.get("deadline", ""), "%Y-%m-%d").date()
            
            # Cek apakah deadline KEMARIN (berarti sudah lewat)
            if deadline == yesterday:
                teknisi_auto_terlambat.append(t)
                logger.info(f"🔴 Auto terlambat: {t.get('nama')} - Deadline: {deadline}")
        except:
            continue
    
    if not teknisi_auto_terlambat:
        logger.info("✅ Tidak ada teknisi yang perlu ditandai terlambat")
        return
    
    logger.info(f"🔴 Menandai {len(teknisi_auto_terlambat)} teknisi sebagai TERLAMBAT...")
    
    # Tandai sebagai terlambat di spreadsheet
    for t in teknisi_auto_terlambat:
        telegram_id = t.get('telegram_id')
        timestamp = datetime.datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        
        # Update spreadsheet
        success = update_spreadsheet(
            telegram_id=telegram_id,
            status='terlambat',
            timestamp=timestamp
        )
        
        if success:
            logger.info(f"   ✅ {t.get('nama')} ditandai TERLAMBAT di spreadsheet")
            
            # Kirim notifikasi ke teknisi
            try:
                notif_text = (
                    f"🔴🔴🔴 *STATUS: TERLAMBAT* 🔴🔴🔴\n"
                    f"━━━━━━━━━━━━━━━━━━━━\n\n"
                    f"Halo *{t.get('nama')}*,\n\n"
                    f"Status pekerjaan Anda telah berubah menjadi:\n"
                    f"🔴 *TERLAMBAT*\n\n"
                    f"📋 Pekerjaan: *{t.get('judul_pekerjaan')}*\n"
                    f"📅 Deadline: *{t.get('deadline')}*\n"
                    f"⏰ Ditandai terlambat: {timestamp}\n\n"
                    f"❌ Anda tidak konfirmasi penyelesaian pekerjaan\n"
                    f"sampai batas waktu yang ditentukan.\n\n"
                    f"💡 Segera hubungi atasan untuk penjelasan!"
                )
                
                await context.bot.send_message(
                    chat_id=int(telegram_id),
                    text=notif_text,
                    parse_mode="Markdown",
                    reply_markup=InlineKeyboardMarkup([
                        [InlineKeyboardButton("📞 Hubungi Atasan", url=f"tg://user?id={atasan.get('telegram_id')}")]
                    ])
                )
                
                logger.info(f"   📨 Notifikasi terlambat terkirim ke {t.get('nama')}")
            except:
                logger.warning(f"   ⚠️ Gagal kirim notifikasi ke {t.get('nama')}")
        else:
            logger.error(f"   ❌ Gagal update spreadsheet untuk {t.get('nama')}")
    
    # Kirim laporan ke atasan
    if atasan:
        try:
            laporan_text = (
                f"🔴 <b>LAPORAN AUTO TERLAMBAT</b>\n"
                f"━━━━━━━━━━━━━━━━━━━━\n\n"
                f"<b>{len(teknisi_auto_terlambat)} teknisi</b> telah ditandai TERLAMBAT\n"
                f"karena tidak konfirmasi penyelesaian pekerjaan.\n\n"
                f"<b>Daftar Teknisi:</b>\n"
            )
            
            for idx, t in enumerate(teknisi_auto_terlambat, 1):
                laporan_text += (
                    f"{idx}. <b>{t.get('nama')}</b>\n"
                    f"   📋 {t.get('judul_pekerjaan')}\n"
                    f"   📅 Deadline: {t.get('deadline')}\n\n"
                )
            
            laporan_text += (
                f"⚠️ <b>Tindakan yang diperlukan:</b>\n"
                f"• Hubungi teknisi untuk klarifikasi\n"
                f"• Cek progress pekerjaan\n"
                f"• Berikan teguran atau support\n"
                f"• Update status jika diperlukan"
            )
            
            await context.bot.send_message(
                chat_id=int(atasan["telegram_id"]),
                text=laporan_text,
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup([
                    [InlineKeyboardButton("📊 Lihat Dashboard", callback_data="menu")]
                ])
            )
            
            logger.info("✅ Laporan auto terlambat terkirim ke atasan")
        except Exception as e:
            logger.error(f"❌ Error kirim laporan ke atasan: {e}")
    
    # Force refresh cache
    CACHE["last_update"] = None
    load_csv_cached(force_refresh=True)
    
    logger.info(f"📊 Summary: {len(teknisi_auto_terlambat)} teknisi ditandai TERLAMBAT")
    logger.info("=" * 50)

# =========================
# ERROR HANDLER
# =========================
async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk semua error yang terjadi"""
    logger.error(f"❌ Exception: {context.error}")
    
    # Coba kirim pesan error ke user jika memungkinkan
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "❌ *Terjadi kesalahan*\n\n"
                "Sistem sedang mengalami gangguan.\n"
                "Silakan coba lagi atau hubungi admin.",
                parse_mode="Markdown"
            )
        except:
            pass

# =========================
# ADDITIONAL COMMANDS
# =========================
async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /help command"""
    help_text = (
        "📚 *PANDUAN PENGGUNAAN*\n"
        "━━━━━━━━━━━━━━━━━━━━\n\n"
        "*UNTUK ATASAN:*\n"
        "/start - Buka dashboard\n"
        "/status - Cek status sistem\n"
        "/refresh - Perbarui data\n"
        "/testalert - Test alert manual\n"
        "/forcecheck - Cek koneksi bot\n\n"
        "*UNTUK TEKNISI:*\n"
        "/start - Lihat info pribadi\n"
        "/mydeadline - Cek deadline Anda\n\n"
        "💡 *NOTIFIKASI OTOMATIS*\n"
        "• H-1: Final reminder\n"
        "• H-0: Deadline hari ini\n"
        "• Terlambat: Alert terlambat\n\n"
        "❓ Butuh bantuan? Hubungi admin."
    )
    
    await update.message.reply_text(help_text, parse_mode="Markdown")

async def status_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /status command - cek status sistem"""
    stats = get_statistik()
    
    status_text = (
        f"🔧 *STATUS SISTEM*\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"🤖 Bot: *AKTIF*\n"
        f"📊 Data: *{len(load_csv_cached())} baris*\n"
        f"💾 Cache: *{'AKTIF' if CACHE['last_update'] else 'KOSONG'}*\n"
        f"⏰ Last Update: {CACHE['last_update'].strftime('%H:%M:%S') if CACHE['last_update'] else 'N/A'}\n\n"
        f"👥 Teknisi: {stats['total']}\n"
        f"🔄 Ongoing: {stats['ongoing']}\n"
        f"✅ Selesai: {stats['selesai']}\n\n"
        f"🚨 H-1: {stats['h1']}\n"
        f"🔴 Terlambat: {stats['terlambat']}"
    )
    
    await update.message.reply_text(status_text, parse_mode="Markdown")

async def mydeadline_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /mydeadline - teknisi cek deadline sendiri"""
    uid = update.effective_user.id
    teknisi = get_teknisi_by_id(str(uid))
    
    if not teknisi:
        await update.message.reply_text(
            "⚠️ Data Anda tidak ditemukan dalam sistem.\n"
            "Hubungi atasan untuk registrasi."
        )
        return
    
    if teknisi.get('status_pekerjaan', '').lower() != 'ongoing':
        await update.message.reply_text(
            f"✅ *Status: {teknisi.get('status_pekerjaan', 'N/A').upper()}*\n\n"
            f"Anda tidak memiliki pekerjaan ongoing saat ini.",
            parse_mode="Markdown"
        )
        return
    
    try:
        deadline = datetime.datetime.strptime(teknisi.get('deadline', ''), "%Y-%m-%d").date()
        days_left = (deadline - datetime.date.today()).days
        
        if days_left < 0:
            status_emoji = "🔴"
            status_text = f"TERLAMBAT {abs(days_left)} HARI"
        elif days_left == 0:
            status_emoji = "⚠️"
            status_text = "DEADLINE HARI INI"
        elif days_left == 1:
            status_emoji = "🚨"
            status_text = "H-1 (BESOK)"
        elif days_left <= 3:
            status_emoji = "⚠️"
            status_text = f"H-{days_left}"
        else:
            status_emoji = "✅"
            status_text = f"{days_left} hari lagi"
    except:
        status_emoji = "❓"
        status_text = "Error parsing deadline"
    
    deadline_text = (
        f"{status_emoji} *DEADLINE INFO*\n"
        f"━━━━━━━━━━━━━━━━━━━━\n\n"
        f"👤 Nama: *{teknisi.get('nama')}*\n"
        f"📋 Pekerjaan: *{teknisi.get('judul_pekerjaan')}*\n"
        f"📅 Deadline: *{teknisi.get('deadline')}*\n"
        f"⏰ Status: *{status_text}*\n\n"
        f"📍 Wilayah: {teknisi.get('wilayah')}\n"
        f"⭐ Rating: {teknisi.get('rating', 'N/A')}"
    )
    
    await update.message.reply_text(deadline_text, parse_mode="Markdown")

async def refresh_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /refresh - force refresh data"""
    uid = update.effective_user.id
    atasan = get_atasan()
    
    # Hanya atasan yang bisa refresh manual
    if not atasan or str(uid) != str(atasan.get("telegram_id")):
        await update.message.reply_text("⛔ Fitur ini hanya untuk atasan.")
        return
    
    # FORCE CLEAR CACHE TOTAL
    CACHE["last_update"] = None
    CACHE["data"] = []
    load_csv_cached(force_refresh=True)
    
    stats = get_statistik()
    
    await update.message.reply_text(
        f"✅ *Data Berhasil Diperbarui*\n\n"
        f"📊 Total: {stats['total']} teknisi\n"
        f"🔄 Ongoing: {stats['ongoing']}\n"
        f"✅ Selesai: {stats['selesai']}\n\n"
        f"🚨 H-1: {stats['h1']}\n"
        f"🔴 Terlambat: {stats['terlambat']}\n\n"
        f"🕐 {datetime.datetime.now().strftime('%d/%m/%Y %H:%M:%S')}",
        parse_mode="Markdown"
    )

async def debug_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /debug - cek data teknisi (ADMIN ONLY)"""
    uid = update.effective_user.id
    atasan = get_atasan()
    
    if not atasan or str(uid) != str(atasan.get("telegram_id")):
        await update.message.reply_text("⛔ Fitur ini hanya untuk atasan.")
        return
    
    teknisi = get_teknisi()
    
    debug_text = "🔍 *DEBUG DATA TEKNISI*\n━━━━━━━━━━━━━━━━━━━━\n\n"
    
    for idx, t in enumerate(teknisi, 1):
        debug_text += (
            f"{idx}. *{t.get('nama', 'N/A')}*\n"
            f"   TelegramID: `{t.get('telegram_id', 'KOSONG')}`\n"
            f"   Username: @{t.get('username', 'N/A')}\n"
            f"   Status: {t.get('status_pekerjaan', 'N/A')}\n"
            f"   Callback: `teknisi_{t.get('telegram_id')}_list_all`\n\n"
        )
    
    # Split jika terlalu panjang
    if len(debug_text) > 4000:
        parts = [debug_text[i:i+4000] for i in range(0, len(debug_text), 4000)]
        for part in parts:
            await update.message.reply_text(part, parse_mode="Markdown")
    else:
        await update.message.reply_text(debug_text, parse_mode="Markdown")

async def test_teknisi_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /test_teknisi [telegram_id] - test akses teknisi tertentu"""
    uid = update.effective_user.id
    atasan = get_atasan()
    
    if not atasan or str(uid) != str(atasan.get("telegram_id")):
        await update.message.reply_text("⛔ Fitur ini hanya untuk atasan.")
        return
    
    # Ambil telegram_id dari command
    if len(context.args) < 1:
        await update.message.reply_text(
            "⚠️ *Cara Pakai:*\n"
            "`/test_teknisi [telegram_id]`\n\n"
            "Contoh:\n"
            "`/test_teknisi 123456789`\n\n"
            "Gunakan /debug untuk lihat semua telegram_id",
            parse_mode="Markdown"
        )
        return
    
    telegram_id = context.args[0]
    teknisi = get_teknisi_by_id(telegram_id)
    
    if not teknisi:
        await update.message.reply_text(
            f"❌ *Teknisi Tidak Ditemukan*\n\n"
            f"Telegram ID: `{telegram_id}`\n\n"
            f"Kemungkinan:\n"
            f"• ID salah\n"
            f"• Data belum di spreadsheet\n"
            f"• Format ID tidak valid\n\n"
            f"Gunakan /debug untuk cek semua ID",
            parse_mode="Markdown"
        )
        return
    
    await update.message.reply_text(
        f"✅ *Data Ditemukan!*\n\n"
        f"Nama: *{teknisi.get('nama')}*\n"
        f"Telegram ID: `{teknisi.get('telegram_id')}`\n"
        f"Username: @{teknisi.get('username', 'N/A')}\n"
        f"Wilayah: {teknisi.get('wilayah', 'N/A')}\n"
        f"Status: {teknisi.get('status_pekerjaan', 'N/A')}\n"
        f"Pekerjaan: {teknisi.get('judul_pekerjaan', 'N/A')}\n"
        f"Deadline: {teknisi.get('deadline', 'N/A')}\n\n"
        f"🔧 *Callback Data:*\n"
        f"`teknisi_{teknisi.get('telegram_id')}_list_all`\n\n"
        f"✅ Tombol seharusnya berfungsi!",
        parse_mode="Markdown"
    )

async def force_start_check(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """Handler untuk /forcecheck - cek apakah bot bisa kirim ke atasan"""
    uid = update.effective_user.id
    atasan = get_atasan()
    
    if not atasan or str(uid) != str(atasan.get("telegram_id")):
        await update.message.reply_text("⛔ Fitur ini hanya untuk atasan.")
        return
    
    try:
        test_msg = await context.bot.send_message(
            chat_id=int(atasan["telegram_id"]),
            text="✅ <b>TEST BERHASIL!</b>\n\nBot dapat mengirim pesan ke Anda.\nAuto alert akan berfungsi normal.",
            parse_mode="HTML"
        )
        
        await update.message.reply_text(
            f"✅ *Koneksi OK!*\n\n"
            f"Bot dapat mengirim pesan ke Anda.\n"
            f"Auto alert akan berfungsi dengan baik.\n\n"
            f"Message ID: {test_msg.message_id}",
            parse_mode="Markdown"
        )
    except Exception as e:
        await update.message.reply_text(
            f"❌ *Error!*\n\n"
            f"Bot tidak dapat mengirim pesan ke Anda.\n"
            f"Error: {e}\n\n"
            f"Solusi: Pastikan Anda sudah /start bot ini.",
            parse_mode="Markdown"
        )

# =========================
# MAIN FUNCTION
# =========================
def main():
    """
    Fungsi utama untuk menjalankan bot
    """
    # Validasi token
    if not TOKEN or TOKEN == "8484279072:AAHtYAQawBFRIrXidjB7X7FDZl4ayKIEQI0":
        logger.error("❌ TOKEN tidak valid! Silakan isi TOKEN yang benar.")
        return
    
    # Build application
    app = ApplicationBuilder().token(TOKEN).build()
    
    # Register handlers
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("status", status_command))
    app.add_handler(CommandHandler("mydeadline", mydeadline_command))
    app.add_handler(CommandHandler("refresh", refresh_command))
    app.add_handler(CommandHandler("testalert", auto_reminder))
    app.add_handler(CommandHandler("forcecheck", force_start_check))
    app.add_handler(CommandHandler("debug", debug_command))
    app.add_handler(CommandHandler("test_teknisi", test_teknisi_command))
    app.add_handler(CallbackQueryHandler(handler))
    
    # Register error handler
    app.add_error_handler(error_handler)
    
    # Register job queue (auto reminder)
    job_queue = app.job_queue
    
    # Auto reminder H-1: JAM 08:00 PAGI dan JAM 17:00 SORE (2x sehari)
    job_queue.run_daily(
        auto_reminder,
        time=datetime.time(hour=8, minute=0, second=0),
        name="auto_reminder_h1_pagi"
    )
    job_queue.run_daily(
        auto_reminder,
        time=datetime.time(hour=17, minute=0, second=0),
        name="auto_reminder_h1_sore"
    )
    
    # Auto reminder H-0: JAM 08:00 PAGI dan JAM 17:00 SORE (2x sehari)
    job_queue.run_daily(
        auto_reminder_h0,
        time=datetime.time(hour=8, minute=0, second=0),
        name="auto_reminder_h0_pagi"
    )
    job_queue.run_daily(
        auto_reminder_h0,
        time=datetime.time(hour=17, minute=0, second=0),
        name="auto_reminder_h0_sore"
    )
    
    # Check deadline passed: setiap hari jam 20:00 (8 PM)
    # Kirim notifikasi final untuk konfirmasi
    job_queue.run_daily(
        check_deadline_passed,
        time=datetime.time(hour=20, minute=0, second=0),
        name="check_deadline_passed"
    )
    
    # Auto mark terlambat: setiap hari jam 00:01 (tengah malam)
    # Otomatis tandai teknisi yang tidak konfirmasi sebagai terlambat
    job_queue.run_daily(
        auto_mark_terlambat,
        time=datetime.time(hour=0, minute=1, second=0),
        name="auto_mark_terlambat"
    )
    
    # Startup message
    logger.info("=" * 50)
    logger.info("🤖 PINGOBOT V2.0 - SISTEM MONITORING DEADLINE")
    logger.info("=" * 50)
    logger.info(f"📡 Bot Token: {TOKEN[:10]}...")
    logger.info(f"📊 CSV URL: {CSV_URL[:50]}...")
    logger.info("⚙️  Job Queue Schedule:")
    logger.info("   • Auto Reminder H-1: Daily at 08:00 & 17:00")
    logger.info("   • Auto Reminder H-0: Daily at 08:00 & 17:00")
    logger.info("   • Check Deadline Passed: Daily at 20:00")
    logger.info("   • Auto Mark Terlambat: Daily at 00:01")
    logger.info("=" * 50)
    logger.info("⚠️  PENTING: Bot harus terus running 24/7!")
    logger.info("   Gunakan VPS, Railway, Heroku, atau PythonAnywhere")
    logger.info("   untuk deployment production.")
    logger.info("=" * 50)
    logger.info("✅ BOT AKTIF - Menunggu perintah...")
    logger.info("=" * 50)
    
    # Load initial data
    try:
        initial_data = load_csv_cached()
        logger.info(f"📦 Initial data loaded: {len(initial_data)} baris")
        
        atasan = get_atasan()
        if atasan:
            logger.info(f"👔 Atasan: {atasan.get('nama')} (ID: {atasan.get('telegram_id')})")
        
        teknisi_list = get_teknisi()
        logger.info(f"👷 Teknisi: {len(teknisi_list)} orang")
        
        stats = get_statistik()
        logger.info(f"📊 Stats: Ongoing={stats['ongoing']}, H-1={stats['h1']}, Terlambat={stats['terlambat']}")
        
    except Exception as e:
        logger.error(f"❌ Error loading initial data: {e}")
    
    # Run bot
    try:
        app.run_polling(
            allowed_updates=Update.ALL_TYPES,
            drop_pending_updates=True
        )
    except KeyboardInterrupt:
        logger.info("🛑 Bot dihentikan oleh user")
    except Exception as e:
        logger.error(f"❌ Fatal error: {e}")
    finally:
        logger.info("👋 Bot shut down")

# =========================
# ENTRY POINT
# =========================
if __name__ == "__main__":
    main()