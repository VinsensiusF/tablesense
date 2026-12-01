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

# Back office: shifts, menu, staff, campaigns, attendance, inventory, reports, AI and sync.
ID_BACK_OFFICE = {
    # shared words
    "Active": "Aktif", "Add / update": "Tambah / ubah", "Address": "Alamat", "All branches": "Semua cabang",
    "Amount": "Jumlah", "Apply new price": "Pakai harga baru", "Ask": "Tanya", "Branch": "Cabang",
    "Branch name": "Nama cabang", "Branches": "Cabang", "Campaign": "Promo", "Categories": "Kategori",
    "Category": "Kategori", "Change": "Kembalian", "Class": "Kelas", "Closed": "Ditutup", "Count": "Hitung",
    "Counted": "Terhitung", "Created": "Dibuat", "Custom": "Kustom", "Day": "Hari", "Days": "Hari",
    "Delete": "Hapus", "Dish": "Menu", "Dish name": "Nama menu", "Edit": "Ubah", "Email": "Email",
    "Expected": "Seharusnya", "Expenses": "Pengeluaran", "Export CSV": "Ekspor CSV", "Flags": "Tanda",
    "Generated": "Dibuat", "Hours": "Jam", "Ingredient": "Bahan", "Labor": "Tenaga kerja", "Late": "Terlambat",
    "Margin": "Margin", "Mix": "Komposisi", "Modifier": "Tambahan", "None": "Tidak ada", "Orders": "Pesanan",
    "Prev": "Sebelumnya", "Price": "Harga", "Print": "Cetak", "Qty": "Jml", "Quantity": "Jumlah",
    "Reason": "Alasan", "Ref": "Ref", "Remove": "Hapus", "Revenue": "Pendapatan", "Role": "Peran",
    "Roster": "Jadwal", "Rules": "Aturan", "Set": "Atur", "Share": "Bagian", "Show": "Tampilkan",
    "Since": "Sejak", "Sold": "Terjual", "Status": "Status", "Stock": "Stok", "Supplier": "Pemasok",
    "Suppliers": "Pemasok", "Target": "Target", "Tips": "Tip", "Total": "Total", "Transfer": "Transfer",
    "Type": "Jenis", "Value": "Nilai", "Variance": "Selisih", "Waste": "Terbuang", "Weight": "Bobot",
    "What": "Apa", "When": "Kapan", "Worked": "Bekerja", "Disable": "Nonaktifkan", "Enable": "Aktifkan",
    "Pause": "Jeda", "Resume": "Lanjutkan", "Online": "Online", "Offline": "Offline", "Paired": "Terhubung",
    "None (runs from HQ)": "Tidak ada (dikelola dari pusat)", "New token": "Token baru",
    "Pair a server": "Hubungkan server", "person needs": "orang perlu", "people need": "orang perlu",
    "No tables yet": "Belum ada meja", "Void": "Batal", "Removed after send": "Dihapus setelah dikirim",
    "Cash count": "Hitung kas", "Refund": "Refund", "refund": "refund", "REFUNDED": "DIREFUND",
    # refunds
    "Refund this bill": "Refund tagihan ini", "Gives back": "Mengembalikan",
    "Each payment is reversed in today's shift with the same method.":
        "Setiap pembayaran dibalik di shift hari ini dengan metode yang sama.",
    "e.g. cold food, wrong order": "mis. makanan dingin, salah pesanan",
    "The food was made and can't be resold (book it as waste)":
        "Makanan sudah dibuat dan tidak bisa dijual lagi (catat sebagai terbuang)",
    "Refunds": "Refund", "refunded bill(s": "tagihan direfund (", "given back": "dikembalikan",
    "QRIS paid online goes back to the guest automatically; card payments must be voided on the EDC terminal.":
        "QRIS yang dibayar online dikembalikan ke tamu secara otomatis; pembayaran kartu harus dibatalkan di mesin EDC.",
    "Order #{id} refunded. Below: what went back automatically and what to return by hand.":
        "Pesanan #{id} direfund. Di bawah: yang sudah kembali otomatis dan yang harus dikembalikan manual.",
    "Money back to the guest": "Uang kembali ke tamu", "refunded automatically": "direfund otomatis",
    "sent, the provider is processing it": "terkirim, sedang diproses penyedia pembayaran",
    "waiting to be sent (no connection to the provider yet). It retries by itself.":
        "menunggu dikirim (belum terhubung ke penyedia pembayaran). Akan dicoba ulang otomatis.",
    "the provider refused it. Return it from the provider's dashboard or by bank transfer.":
        "ditolak penyedia pembayaran. Kembalikan lewat dashboard penyedia atau transfer bank.",
    "I returned it by hand": "Sudah saya kembalikan manual",
    "cash: give it from the drawer.": "tunai: berikan dari laci kas.",
    "card: void or refund it on the bank's EDC terminal. The terminal isn't connected to TableSense, so this isn't automatic.":
        "kartu: batalkan atau refund di mesin EDC bank. Mesin EDC tidak terhubung ke TableSense, jadi ini tidak otomatis.",
    "QR paid at the counter: return it by bank transfer or e-wallet, or from your QRIS provider's app.":
        "QR dibayar di kasir: kembalikan lewat transfer bank atau e-wallet, atau dari aplikasi penyedia QRIS Anda.",
    "bank transfer: send it back by transfer.": "transfer bank: kembalikan lewat transfer.",
    # shifts
    "Cash shift": "Shift kasir", "Open since": "Dibuka sejak", "Opening float": "Modal awal",
    "Opening float (cash in drawer)": "Modal awal (uang di laci)", "Open shift": "Buka shift",
    "Close shift": "Tutup shift", "Counted cash": "Uang terhitung", "Takings": "Pemasukan",
    "Expected cash in drawer": "Uang tunai seharusnya di laci", "order(s) still open": "pesanan masih terbuka",
    "Tips (all methods, shared via Attendance → Tips": "Tip (semua metode, dibagi lewat Absensi → Tip",
    "Recent shifts": "Shift terakhir", "orders": "pesanan",
    # admin: menu, tables, staff
    "Add category": "Tambah kategori", "New category": "Kategori baru", "Add dish": "Tambah menu",
    "Take off menu": "Hapus dari menu", "On sale": "Dijual", "+price": "+harga", "Recipe & food cost": "Resep & biaya bahan",
    "Add table": "Tambah meja", "Table name, e.g. T9": "Nama meja, mis. T9", "New QR code": "QR baru",
    "Use if a code was copied or misused": "Pakai jika kode disalin atau disalahgunakan",
    "Print table QR codes": "Cetak QR meja", "Table QR codes": "QR meja",
    "Guests scan to see the menu, order": "Tamu memindai untuk melihat menu, memesan",
    "and pay with QRIS": "dan membayar dengan QRIS", "pay with QRIS": "bayar dengan QRIS",
    "Cut along the dashed lines and put one on each table": "Gunting di garis putus-putus dan taruh satu di tiap meja",
    "Scan to see the menu and order": "Pindai untuk melihat menu dan memesan",
    "Hourly rate": "Upah per jam", "PIN (4-8 digits)": "PIN (4-8 angka)", "Add branch": "Tambah cabang",
    # campaigns
    "New campaign": "Promo baru", "Edit “": "Ubah “", "Save campaign": "Simpan promo", "Start from": "Mulai dari",
    "No campaigns yet. Start from a preset below": "Belum ada promo. Mulai dari template di bawah",
    "Promotions run themselves: the POS and the guest QR menu apply every matching campaign while a bill is open, "
    "and the bill keeps what it got once it's paid. Codes are typed in on the order screen. Non-stacking campaigns "
    "don't combine: the guest gets the best one":
        "Promo berjalan otomatis: kasir dan menu QR tamu menerapkan setiap promo yang cocok selama tagihan terbuka, "
        "dan tagihan menyimpan potongannya setelah dibayar. Kode diketik di layar pesanan. Promo yang tidak bisa "
        "digabung tidak bertumpuk: tamu mendapat yang terbaik",
    "empty = automatic": "kosong = otomatis", "e.g. WELCOME10": "mis. WELCOME10", "Reward": "Hadiah",
    "% for “% off” and “Buy X get Y”, otherwise an amount": "% untuk “% off” dan “Beli X gratis Y”, selain itu nominal",
    "Buy X": "Beli X", "Get Y": "Gratis Y", "buy X get Y": "beli X gratis Y",
    "buy X get Y, bundle size": "beli X gratis Y, isi paket",
    "Where and what": "Di mana dan apa", "Only": "Hanya", "Order types": "Jenis pesanan",
    "Specific dishes": "Menu tertentu", "nothing ticked = everything": "tidak dicentang = semua",
    "Ctrl/⌘-click for several": "Ctrl/⌘-klik untuk memilih beberapa", "Start date": "Tanggal mulai",
    "End date": "Tanggal selesai", "From (time": "Dari (jam", "Until (time": "Sampai (jam",
    "Leave times empty for all day. An end time before the start runs past midnight (e.g. 22:00–02:00":
        "Kosongkan jam untuk sepanjang hari. Jam selesai sebelum jam mulai berarti lewat tengah malam (mis. 22:00–02:00",
    "Conditions and limits": "Syarat dan batas", "Minimum spend": "Belanja minimum",
    "Max off per bill": "Potongan maks. per tagihan", "0 = no cap": "0 = tanpa batas",
    "Max bills in total": "Maks. jumlah tagihan", "0 = unlimited": "0 = tanpa batas",
    "Stacks with other campaigns": "Bisa digabung dengan promo lain", "Internal note": "Catatan internal",
    "e.g. Instagram promo, approved by owner": "mis. promo Instagram, disetujui pemilik",
    "“Amount off” takes the amount off each matching item, or once off the bill when the campaign covers the whole "
    "menu. In “Buy X get Y” the cheapest items are the discounted ones; 100% means free":
        "“Potongan nominal” memotong tiap item yang cocok, atau sekali dari tagihan jika promo berlaku untuk semua "
        "menu. Pada “Beli X gratis Y” item termurah yang didiskon; 100% berarti gratis",
    "paused": "dijeda", "with": "dengan",
    # attendance
    "Attendance report": "Laporan absensi", "Clock in / out": "Absen masuk / keluar", "Clock station ↗": "Mesin absen ↗",
    "On duty now": "Sedang bertugas", "Nobody is clocked in": "Tidak ada yang sedang absen masuk",
    "Today's roster": "Jadwal hari ini", "No shifts scheduled today": "Tidak ada jadwal hari ini",
    "🟢 in": "🟢 masuk", "not clocked in": "belum absen", "missing clock-out": "lupa absen keluar",
    "forgot to clock out?": "lupa absen keluar?", "Plan the roster": "Atur jadwal",
    "Roster · week of": "Jadwal · minggu", "Add a shift": "Tambah shift", "Copy last week": "Salin minggu lalu",
    "An end time earlier than the start (e.g. 18:00–02:00) means the shift runs past midnight":
        "Jam selesai lebih awal dari jam mulai (mis. 18:00–02:00) berarti shift lewat tengah malam",
    "Planned": "Direncanakan", "Scheduled": "Terjadwal", "Hours worked": "Jam kerja", "Breaks": "Istirahat",
    "Absences": "Absen", "Absent": "Tidak hadir", "Late arrivals": "Keterlambatan", "Labor cost": "Biaya tenaga kerja",
    "No attendance in this period": "Tidak ada absensi pada periode ini",
    "Late = clocked in more than": "Terlambat = absen masuk lebih dari",
    "min after the rostered start. Labor cost = hours worked × hourly rate (set on the Staff page). Times shown in":
        "menit setelah jadwal mulai. Biaya tenaga kerja = jam kerja × upah per jam (diatur di halaman Staf). Waktu dalam",
    "Add a missed shift (someone forgot to clock in": "Tambah shift yang terlewat (seseorang lupa absen masuk",
    "e.g. forgot to clock out, left at 22:00": "mis. lupa absen keluar, pulang jam 22:00",
    "Edit attendance": "Ubah absensi", "Save correction": "Simpan koreksi", "Last edited by": "Terakhir diubah oleh",
    "Reason (kept for the record": "Alasan (disimpan sebagai catatan", "correct attendance": "koreksi absensi",
    "edited": "diubah", "shifts": "shift", "short of": "kurang dari",
    "Tips & service": "Tip & layanan", "Tips & service charge": "Tip & biaya layanan",
    "Shared by hours worked on the time clock (breaks excluded) × role weight":
        "Dibagi berdasarkan jam kerja dari mesin absen (tanpa istirahat) × bobot peran",
    "kept by the house": "disimpan restoran", "To share with staff": "Dibagikan ke staf", "Total paid out": "Total dibayarkan",
    "No clocked hours in this period": "Tidak ada jam kerja pada periode ini",
    "Owners don't take a share. Fix missing clock-outs on the Attendance report first, because they change "
    "everyone's share": "Pemilik tidak mendapat bagian. Perbaiki absen keluar yang terlewat di laporan Absensi "
                        "dulu, karena itu mengubah bagian semua orang",
    # inventory
    "On hand": "Stok ada", "Reorder at": "Pesan ulang di", "Reorder at / par": "Pesan ulang / stok ideal",
    "Reorder level": "Batas pesan ulang", "Par level": "Stok ideal", "Restock up to (par": "Isi ulang hingga (stok ideal",
    "Avg cost": "Biaya rata-rata", "Avg cost / unit": "Biaya rata-rata / satuan", "Latest cost": "Biaya terakhir",
    "Cost per unit": "Biaya per satuan", "Per unit": "Per satuan", "Paid per unit": "Dibayar per satuan",
    "Add ingredient": "Tambah bahan", "Name, e.g. Chicken thigh": "Nama, mis. Paha ayam", "Unit (kg, l, pcs)": "Satuan (kg, l, pcs)",
    "Opening stock": "Stok awal", "No ingredients yet": "Belum ada bahan",
    "No ingredients yet. Add your first one below": "Belum ada bahan. Tambahkan yang pertama di bawah",
    "Low now": "Menipis", "ingredient(s) at or below reorder level": "bahan di bawah atau pada batas pesan ulang",
    "to create purchase orders": "untuk membuat pesanan pembelian", "Last count": "Hitungan terakhir",
    "Transfer to another branch": "Transfer ke cabang lain", "Stock history": "Riwayat stok",
    "No stock movements yet": "Belum ada pergerakan stok", "Stock variance": "Selisih stok",
    "Sold but not counted": "Terjual tapi tidak dihitung", "Used per recipes": "Terpakai menurut resep",
    "Recorded waste": "Terbuang tercatat", "Unexplained": "Tak terjelaskan", "Unexplained loss": "Kehilangan tak terjelaskan",
    "counted items only": "hanya item yang dihitung", "not counted in this period": "tidak dihitung pada periode ini",
    "is what sales should have consumed": "adalah yang seharusnya terpakai oleh penjualan",
    "is what your stock counts found missing on top of that and on top of recorded waste: over-portioning, "
    "unrecorded waste, theft or a wrong recipe. Above": "adalah kekurangan yang ditemukan saat hitung stok di luar "
        "itu dan di luar bahan terbuang tercatat: porsi berlebih, bahan terbuang tak tercatat, pencurian atau resep salah. Di atas",
    "% of recipe usage is flagged. Count often (weekly for meat, fish, coffee and alcohol) for this to be accurate":
        "% dari pemakaian resep ditandai. Hitung sering (mingguan untuk daging, ikan, kopi dan alkohol) agar akurat",
    "% of usage": "% pemakaian", "ingredient(s), no variance known": "bahan, selisih belum diketahui",
    "Suppliers ": "Pemasok", "Add a supplier": "Tambah pemasok", "No suppliers yet": "Belum ada pemasok",
    "Phone / WhatsApp": "Telepon / WhatsApp", "Note (delivery days…)": "Catatan (hari antar…)", "No supplier": "Tanpa pemasok",
    "Supplier (optional": "Pemasok (opsional",
    "Purchase orders": "Pesanan pembelian", "Purchase order #": "Pesanan pembelian #", "PO #": "PO #",
    "New purchase order": "Pesanan pembelian baru", "Create a purchase order": "Buat pesanan pembelian",
    "No purchase orders yet": "Belum ada pesanan pembelian", "All purchase orders": "Semua pesanan pembelian",
    "Fill with low-stock items": "Isi dengan bahan yang menipis", "Add line": "Tambah baris", "No lines yet": "Belum ada baris",
    "Line cost": "Biaya baris", "Line total (invoice)": "Total baris (faktur)", "Estimated total": "Perkiraan total",
    "Mark as ordered": "Tandai sudah dipesan", "Receive into stock": "Terima ke stok",
    "Receiving adds every line to stock and updates each ingredient's average cost. Check quantities and prices "
    "against the invoice first": "Menerima menambah setiap baris ke stok dan memperbarui biaya rata-rata tiap bahan. "
        "Cocokkan jumlah dan harga dengan faktur dulu",
    "Recipe": "Resep", "Recipes & margins": "Resep & margin", "One portion uses": "Satu porsi memakai",
    "Qty per portion": "Jml per porsi", "add recipe": "tambah resep", "no recipe yet": "belum ada resep",
    "Food cost": "Biaya bahan", "Food cost %": "Biaya bahan %", "Food cost % = ingredient cost ÷ menu price":
        "Biaya bahan % = biaya bahan ÷ harga menu", "Target food cost %": "Target biaya bahan %", "Save target": "Simpan target",
    "Cost/plate": "Biaya/porsi", "Profit/plate": "Laba/porsi", "/plate": "/porsi", "Over target. Price at": "Di atas target. Harga",
    "to restore it": "untuk memulihkannya", "Suggested": "Saran", "latest": "terbaru", "latest-price cost": "biaya harga terbaru",
    "average": "rata-rata", "food cost": "biaya bahan", "ingredient cost": "biaya bahan", "target": "target",
    "Each dish is judged on the higher of its": "Tiap menu dinilai dari yang lebih tinggi antara",
    "cost (stock on the shelf) and its": "biaya (stok di rak) dan", "cost (last delivery price), so a price rise "
    "shows here the day it's received. Default target": "biaya (harga kiriman terakhir), jadi kenaikan harga "
        "terlihat di sini pada hari diterima. Target bawaan",
    "dish(es) over their food-cost target. Suggested prices restore the target margin":
        "menu di atas target biaya bahan. Harga saran mengembalikan margin target",
    "dish(es) over food-cost target after ingredient price changes": "menu di atas target biaya bahan setelah harga bahan berubah",
    "Latest delivery price is above the average": "Harga kiriman terakhir di atas rata-rata",
    "Latest delivery price is below the average": "Harga kiriman terakhir di bawah rata-rata",
    "Recent purchase prices": "Harga beli terakhir", "Average before → after": "Rata-rata sebelum → sesudah",
    "Prices are recorded when you receive a purchase order": "Harga dicatat saat Anda menerima pesanan pembelian",
    "Add ingredients on the": "Tambahkan bahan di halaman", "page first": "dulu", "Complete recipes": "Lengkapi resep",
    "recipes": "resep", "Review margins": "Tinjau margin", "e.g. 38.000": "mis. 38.000",
    # reports
    "Financial summary": "Ringkasan keuangan", "Branch KPIs": "KPI cabang", "Loss prevention": "Pencegahan kerugian",
    "Profit & loss": "Laba rugi", "Net sales": "Penjualan bersih", "Net sales by day": "Penjualan bersih per hari",
    "Net sales by hour": "Penjualan bersih per jam", "Gross profit": "Laba kotor", "Operating profit": "Laba operasional",
    "Cost of goods sold": "Harga pokok penjualan", "Labor cost %": "Biaya tenaga kerja %", "Labor %": "Tenaga kerja %",
    "Food %": "Bahan %", "Prime %": "Prime %", "Prime cost %": "Prime cost %", "Average ticket": "Rata-rata per tagihan",
    "Avg ticket": "Rata-rata tagihan", "Covers": "Tamu", "Sales per labor hour": "Penjualan per jam kerja",
    "Sales / labor hr": "Penjualan / jam kerja", "Payment mix": "Komposisi pembayaran", "Top dishes": "Menu terlaris",
    "Dine-in vs takeaway": "Makan di tempat vs bawa pulang", "No orders": "Tidak ada pesanan",
    "No sales in this period": "Tidak ada penjualan pada periode ini", "No sales yet": "Belum ada penjualan",
    "No payments": "Tidak ada pembayaran", "dine-in guests": "tamu makan di tempat", "per guest": "per tamu",
    "Also collected: tax": "Juga diterima: pajak", "service": "layanan", "discounts given": "diskon diberikan",
    "voided order(s) worth": "pesanan dibatalkan senilai", "vs prev": "vs sebelumnya", "vs previous": "vs sebelumnya",
    "Service charge collected": "Biaya layanan diterima", "Discounts": "Diskon",
    "(Food + labor) ÷ net sales": "(Bahan + tenaga kerja) ÷ penjualan bersih",
    "Food + labor as % of net sales. Healthy restaurants stay under ~60–65%.":
        "Bahan + tenaga kerja sebagai % penjualan bersih. Restoran sehat di bawah ~60–65%.",
    "Labor cost ÷ net sales": "Biaya tenaga kerja ÷ penjualan bersih", "Recipe cost ÷ net sales": "Biaya resep ÷ penjualan bersih",
    "% of sales come from dishes with a recipe, so food cost is understated":
        "% penjualan berasal dari menu yang punya resep, jadi biaya bahan tercatat lebih rendah",
    "to complete the P&L": "untuk melengkapi laporan laba rugi", "this month": "bulan ini", "busiest times": "jam tersibuk",
    "Red marks a figure above the usual restaurant target: food cost or labor cost above 35%, prime cost above 65%. "
    "Click a branch for its full financial summary": "Merah menandai angka di atas target umum restoran: biaya bahan "
        "atau tenaga kerja di atas 35%, prime cost di atas 65%. Klik cabang untuk ringkasan keuangan lengkapnya",
    "Record costs that aren't ingredients or clocked hours: rent, electricity, fixed salaries, packaging, "
    "delivery-app commission. They feed the P&L's operating profit": "Catat biaya yang bukan bahan atau jam kerja: "
        "sewa, listrik, gaji tetap, kemasan, komisi aplikasi antar. Semua masuk ke laba operasional",
    "Add rent, utilities…": "Tambah sewa, listrik…", "Note (e.g. PLN electricity Nov)": "Catatan (mis. listrik PLN Nov)",
    "No expenses in this period": "Tidak ada pengeluaran pada periode ini",
    "Voids, discounts, items removed after the kitchen had them and refunds, per person who rang the bill, plus cash "
    "over/short per drawer. Someone is flagged with at least": "Pembatalan, diskon, item yang dihapus setelah dapur "
        "menerimanya dan refund, per orang yang membuat tagihan, ditambah kelebihan/kekurangan kas per laci. "
        "Seseorang ditandai dengan minimal",
    "of something at": "kejadian pada", "the team's rate or more, or 2+ short shifts beyond":
        "tingkat tim atau lebih, atau 2+ shift kurang lebih dari",
    "A flag is a reason to look at the details below, not proof": "Tanda adalah alasan untuk melihat detail di bawah, bukan bukti",
    "a closer look": "dicek lebih teliti", "Nothing unusual in this period": "Tidak ada yang aneh pada periode ini",
    "Bills": "Tagihan", "Voids": "Pembatalan", "Cash over/short": "Kas lebih/kurang", "% (team": "% (tim",
    "No closed bills in this period": "Tidak ada tagihan selesai pada periode ini",
    "Campaigns and promo codes": "Promo dan kode promo", "Discount given": "Diskon diberikan",
    "Net sales on those bills": "Penjualan bersih tagihan tersebut", "Most used by": "Paling sering dipakai oleh",
    "look": "cek", "guests (QR": "tamu (QR",
    "Promo codes count towards the discount column above for whoever rang the bill; automatic campaigns (happy hour "
    "etc.) don't. A code used mostly by one person is worth a look: typing a code on a full-price cash bill is a "
    "classic way to pocket the difference": "Kode promo dihitung di kolom diskon untuk orang yang membuat tagihan; "
        "promo otomatis (happy hour dll.) tidak. Kode yang kebanyakan dipakai satu orang perlu dicek: mengetik kode "
        "di tagihan tunai harga penuh adalah cara klasik mengantongi selisihnya",
    "Recent events": "Kejadian terakhir", "Bill / drawer of": "Tagihan / laci milik", "Done by": "Dilakukan oleh",
    "No voids, discounts, removals or cash differences recorded in this period":
        "Tidak ada pembatalan, diskon, penghapusan atau selisih kas pada periode ini",
    # AI
    "AI assistant": "Asisten AI", "AI model": "Model AI", "Ask your data": "Tanya data Anda", "Daily briefing": "Ringkasan harian",
    "Briefing for": "Ringkasan untuk", "Forecast": "Perkiraan", "Forecast & reorder": "Perkiraan & pesan ulang",
    "Menu engineering": "Rekayasa menu", "Start a new conversation": "Mulai percakapan baru",
    "Turn on the AI assistant": "Aktifkan asisten AI", "e.g. Why was Tuesday slow?": "mis. Kenapa hari Selasa sepi?",
    "Ask anything about your sales, costs, stock or staff. For example": "Tanyakan apa saja tentang penjualan, biaya, stok atau staf. Misalnya",
    "Answers are generated from your own data, but double-check important numbers on the Reports page":
        "Jawaban dibuat dari data Anda sendiri, tapi periksa ulang angka penting di halaman Laporan",
    "This feature uses Claude through the Anthropic API. Add your API key to":
        "Fitur ini memakai Claude lewat Anthropic API. Tambahkan API key Anda ke",
    "then restart": "lalu mulai ulang", "and restart": "lalu mulai ulang", "and set": "dan atur",
    "With the default Claude Haiku 5.5 model, a question costs a fraction of a cent, and a daily briefing about a "
    "cent a month. Forecast & reorder and Menu engineering work without a key": "Dengan model bawaan Claude Haiku 5.5, "
        "satu pertanyaan biayanya sangat kecil, dan ringkasan harian sekitar satu sen sebulan. Perkiraan & pesan ulang "
        "serta Rekayasa menu tetap jalan tanpa key",
    "about $": "sekitar $", "Expected portions = average sold on the same weekday over the last 4 weeks. Runs locally, no AI cost":
        "Perkiraan porsi = rata-rata terjual di hari yang sama selama 4 minggu terakhir. Dihitung lokal, tanpa biaya AI",
    "Not enough history yet. Forecasts start after a week of sales": "Riwayat belum cukup. Perkiraan mulai setelah seminggu penjualan",
    "Ingredients to order for the next": "Bahan yang perlu dipesan untuk", "Needed": "Dibutuhkan",
    "Suggested order": "Saran pesanan", "Est. cost": "Perkiraan biaya", "Create draft purchase orders": "Buat draf pesanan pembelian",
    "One draft per supplier. Review quantities and prices before ordering": "Satu draf per pemasok. Periksa jumlah dan harga sebelum memesan",
    "Stock covers the forecast. Nothing to order": "Stok cukup untuk perkiraan. Tidak ada yang perlu dipesan",
    "portions": "porsi", "day": "hari", "Do these first": "Kerjakan ini dulu", "Next step": "Langkah berikut",
    "ranked by profit a month": "diurutkan menurut laba per bulan", "Total profit": "Total laba",
    "Each dish is scored on popularity (popular = at least": "Tiap menu dinilai dari popularitas (populer = minimal",
    "sold, 70% of an equal share) and profit per plate (net price − recipe cost, compared with the menu's average":
        "terjual, 70% dari bagian rata) dan laba per porsi (harga bersih − biaya resep, dibanding rata-rata menu",
    "cost, sells for +": "biaya, dijual +", "why": "alasan", "sold": "terjual", "qty": "jml", "value": "nilai",
    "% (suggest": "% (saran", "of": "dari", "total": "total", "new": "baru", "call": "panggilan", "and": "dan",
    "no prior data": "belum ada data sebelumnya", "incl": "termasuk", "counted": "terhitung", "adds": "menambah",
    # sync
    "Branch server sync": "Sinkron server cabang", "Branch servers": "Server cabang", "On-site server": "Server di lokasi",
    "Connection to HQ": "Koneksi ke pusat", "Sync now": "Sinkron sekarang", "Last attempt": "Percobaan terakhir",
    "Waiting to send": "Menunggu dikirim", "Rejected by HQ": "Ditolak pusat", "Rejected changes": "Perubahan ditolak",
    "These were refused by HQ and are kept here; nothing else is blocked by them":
        "Ini ditolak pusat dan disimpan di sini; tidak ada yang lain yang tertahan karenanya",
    "Not connected to HQ yet. Set": "Belum terhubung ke pusat. Atur", "env": "env", "Regenerate": "Buat ulang", "Unpair": "Putuskan",
    "A branch can run its own server on a small PC in the shop, so tills keep working without internet. Generate a "
    "token here, put it in the branch server's": "Cabang bisa menjalankan server sendiri di PC kecil di toko, jadi kasir "
        "tetap jalan tanpa internet. Buat token di sini, lalu masukkan ke",
    "While paired, that branch's sales, stock and attendance are recorded only on its own server":
        "Selama terhubung, penjualan, stok dan absensi cabang itu hanya dicatat di servernya sendiri",
    "Sales, kitchen tickets, payments and clock-ins are saved on this server first, so service continues during an "
    "internet outage. Changes are sent to HQ every": "Penjualan, pesanan dapur, pembayaran dan absensi disimpan di "
        "server ini dulu, jadi layanan tetap jalan saat internet mati. Perubahan dikirim ke pusat setiap",
    "seconds once the connection is back; nothing is sent twice. Card terminals and QRIS need their own connection; "
    "take cash or record them later if those are down": "detik setelah koneksi kembali; tidak ada yang terkirim dua kali. "
        "Mesin kartu dan QRIS butuh koneksi sendiri; terima tunai atau catat belakangan jika sedang mati",
    "No users yet. Run": "Belum ada pengguna. Jalankan", "This QR has": "QR ini sudah",
    "Average actual wait today": "Rata-rata waktu tunggu hari ini",
    "Birthday, high chair, window seat…": "Ulang tahun, kursi bayi, dekat jendela…", "Blank": "Kosong",
    "Next →": "Berikutnya →", "Order #": "Pesanan #",
    "Today": "Hari ini", "Yesterday": "Kemarin", "Last 7 days": "7 hari terakhir", "Last 30 days": "30 hari terakhir",
    "This month": "Bulan ini", "Last month": "Bulan lalu", "days": "hari", "Show as table": "Tampilkan tabel",
    "Rent": "Sewa", "Utilities": "Listrik & air", "Salaries": "Gaji", "Supplies": "Perlengkapan", "Marketing": "Pemasaran",
    "Maintenance": "Perawatan", "Fees": "Biaya", "Other": "Lainnya", "Dine-in": "Makan di tempat",
    "owner": "pemilik", "manager": "manajer", "cashier": "kasir", "kitchen": "dapur",
    "% off": "% potongan", "Amount off": "Potongan nominal", "Set price per item": "Harga tetap per item",
    "Buy X get Y": "Beli X gratis Y", "Bundle: any X items for a price": "Paket: X item apa saja dengan satu harga",
    "Mon": "Sen", "Tue": "Sel", "Wed": "Rab", "Thu": "Kam", "Fri": "Jum", "Sat": "Sab", "Sun": "Min",
    "Happy hour": "Happy hour", "Buy 1 get 1": "Beli 1 gratis 1", "Combo deal": "Paket hemat",
    "Lunch special": "Menu makan siang", "Takeaway discount": "Diskon bawa pulang",
    "calls": "panggilan", "draft": "draf", "ordered": "dipesan", "received": "diterima", "refunded": "direfund",
}

for _key, _text in ID_BACK_OFFICE.items():
    ID.setdefault(_key, _text)  # front-of-house wording above wins where both exist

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
