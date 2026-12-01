"""UI language: English and Bahasa Indonesia.

The English text is the key, so a template reads naturally ({{ t("Send to kitchen") }})
and anything not yet translated simply shows in English. The choice lives in a cookie,
so it works the same for staff and for guests on the QR menu, and per device: the
kitchen tablet can be in Indonesian while the owner's laptop is in English.
"""
from jinja2 import pass_context

from .config import settings

LANGUAGES = {"en": "English", "id": "Bahasa Indonesia"}
COOKIE = "ts_lang"

ID = {
    # navigation and common
    "Floor": "Denah", "Shift": "Shift", "Kitchen": "Dapur", "Reports": "Laporan", "AI insights": "Wawasan AI",
    "Inventory": "Stok", "Attendance": "Absensi", "Menu": "Menu", "Tables": "Meja", "Staff": "Staf", "Sync": "Sinkron",
    "Campaigns": "Promo", "Reservations": "Reservasi", "Log out": "Keluar", "Log in": "Masuk",
    "Who are you?": "Siapa Anda?", "PIN": "PIN", "Clock in / out →": "Absen masuk / keluar →",
    "Staff log in →": "Login staf →", "Back": "Kembali", "Save": "Simpan", "Cancel": "Batal", "remove": "hapus",
    "Total": "Total", "Subtotal": "Subtotal", "Discount": "Diskon", "Service": "Layanan", "Paid": "Dibayar",
    "Balance": "Sisa", "Receipt": "Struk", "Add": "Tambah", "Note (optional)": "Catatan (opsional)",
    "free": "kosong", "seats": "kursi", "Table": "Meja", "Takeaway": "Bawa pulang", "Delivery": "Antar",
    # floor
    "No cash shift open.": "Belum ada shift kasir yang dibuka.", "Open a shift": "Buka shift",
    "before taking payments.": "sebelum menerima pembayaran.",
    "Guest QR orders to confirm:": "Pesanan QR tamu perlu dikonfirmasi:",
    "Check it, then tap “Send to kitchen”.": "Periksa, lalu tekan “Kirim ke dapur”.",
    "Takeaway & delivery": "Bawa pulang & antar", "No tables yet.": "Belum ada meja.", "Add tables": "Tambah meja",
    "Reserved": "Dipesan", "waiting": "menunggu",
    # order and ticket
    "Tap a dish to add it.": "Ketuk menu untuk menambahkan.", "Send to kitchen": "Kirim ke dapur", "Pay": "Bayar",
    "Order is": "Pesanan", "guest ordered": "pesanan tamu", "Manager": "Manajer",
    "Discount amount": "Jumlah diskon", "Apply": "Pakai", "Void reason": "Alasan batal", "Void": "Batalkan",
    "Promo code": "Kode promo", "Running now": "Sedang berlaku",
    # payment
    "Payment": "Pembayaran", "Order": "Pesanan", "Balance due:": "Sisa tagihan:",
    "No open shift.": "Tidak ada shift yang dibuka.", "Open one": "Buka shift", "first.": "dulu.",
    "Amount to charge (lower it to split the bill)": "Jumlah ditagih (kurangi untuk pisah bayar)",
    "Tip (optional, shared with the team)": "Tip (opsional, dibagi ke tim)",
    "Cash tendered (cash only, optional)": "Uang diterima (tunai, opsional)", "Take payment": "Terima pembayaran",
    "View receipt": "Lihat struk", "← Back to order": "← Kembali ke pesanan", "Payments": "Pembayaran",
    "None yet": "Belum ada",
    # kitchen
    "Ready": "Siap", "No tickets. Kitchen is clear.": "Tidak ada pesanan. Dapur kosong.",
    # clock
    "Clock in": "Absen masuk", "Start break": "Mulai istirahat", "End break": "Selesai istirahat",
    "Clock out": "Absen keluar", "working": "bekerja", "on break": "istirahat", "off": "libur",
    # guest
    "Your table's bill": "Tagihan meja Anda", "waiting for staff": "menunggu staf", "cooking": "dimasak",
    "ready": "siap", "incl.": "termasuk", "Left to pay": "Sisa bayar", "with QRIS": "dengan QRIS",
    "Pay at the cashier when you're ready.": "Silakan bayar di kasir jika sudah siap.",
    "Your order": "Pesanan Anda", "not sent yet": "belum dikirim", "Send order": "Kirim pesanan",
    "Note (e.g. less spicy)": "Catatan (mis. kurang pedas)", "Please order with our staff.": "Silakan pesan ke staf kami.",
    "Paid. Thank you!": "Lunas. Terima kasih!", "Back to the menu": "Kembali ke menu",
    "Waiting for your payment…": "Menunggu pembayaran Anda…", "Try again": "Coba lagi",
    "or pay at the cashier.": "atau bayar di kasir.",
    "Scan with any QRIS app (GoPay, OVO, DANA, ShopeePay, m-banking), or screenshot it and open it in your app.":
        "Pindai dengan aplikasi QRIS apa pun (GoPay, OVO, DANA, ShopeePay, m-banking), "
        "atau screenshot lalu buka di aplikasi Anda.",
    "Test mode: this QR can't take real money.": "Mode uji: QR ini tidak menerima uang sungguhan.",
    "Simulate a successful payment": "Simulasikan pembayaran berhasil",
    # reservations
    "Bookings": "Booking", "Waitlist": "Daftar tunggu", "Name": "Nama", "Phone": "Telepon", "Guests": "Tamu",
    "Time": "Jam", "Date": "Tanggal", "Note": "Catatan", "Add booking": "Tambah booking",
    "Add to waitlist": "Tambah ke daftar tunggu", "Quoted wait (min)": "Perkiraan tunggu (menit)",
    "Seat": "Dudukkan", "No-show": "Tidak datang", "Table ready": "Meja siap", "Confirm on WhatsApp": "Konfirmasi via WhatsApp",
    "Left": "Pergi", "No bookings for this day.": "Tidak ada booking hari ini.", "Nobody waiting.": "Tidak ada yang menunggu.",
    "waited": "menunggu", "min": "mnt", "any table": "meja mana saja", "Upcoming": "Akan datang",
    "Done": "Selesai", "seated": "duduk", "no-show": "tidak datang", "cancelled": "batal", "notified": "dikabari",
    "booked": "dipesan",
    # order and kitchen statuses
    "open": "terbuka", "paid": "lunas", "void": "dibatalkan", "sent": "dimasak",
    # WhatsApp messages
    "wa_confirm": "Halo {name}, reservasi Anda di {place} untuk {party} orang pada {when} sudah kami catat. Sampai jumpa!",
    "wa_ready": "Halo {name}, meja Anda di {place} sudah siap. Silakan menuju ke host kami. Terima kasih sudah menunggu!",
}

EN = {
    "wa_confirm": "Hi {name}, your table at {place} for {party} on {when} is confirmed. See you then!",
    "wa_ready": "Hi {name}, your table at {place} is ready. Please come to the host stand. Thanks for waiting!",
}


def lang_of(request) -> str:
    code = request.cookies.get(COOKIE) if request is not None else None
    return code if code in LANGUAGES else (settings.language if settings.language in LANGUAGES else "en")


def translate(text: str, lang: str, **kw) -> str:
    out = ID.get(text, text) if lang == "id" else EN.get(text, text)
    return out.format(**kw) if kw else out


@pass_context
def t(ctx, text: str, **kw) -> str:
    return translate(text, lang_of(ctx.get("request")), **kw)


@pass_context
def current_lang(ctx) -> str:
    return lang_of(ctx.get("request"))
