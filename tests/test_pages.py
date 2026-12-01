from tests.conftest import login


def test_every_page_renders_for_owner(client, session):
    login(client, session, "Owner", "1234")
    client.post("/shifts/open", data={"opening_float": "100.000"})
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = r.headers["location"].rsplit("/", 1)[1]
    for path in ["/pos", f"/pos/orders/{oid}", f"/pos/orders/{oid}/pay", f"/pos/orders/{oid}/receipt",
                 "/shifts", "/kitchen", "/admin/menu", "/admin/tables", "/admin/staff", "/health"]:
        assert client.get(path).status_code == 200, path


BACK_OFFICE = ["/pos", "/pos/reservations", "/shifts", "/kitchen", "/admin/menu", "/admin/tables", "/admin/tables/qr",
               "/admin/staff", "/admin/campaigns", "/admin/campaigns?preset=happy_hour", "/inventory",
               "/inventory/movements", "/inventory/variance", "/inventory/recipes", "/inventory/suppliers",
               "/inventory/purchases", "/attendance", "/attendance/roster", "/attendance/report", "/attendance/tips",
               "/reports", "/reports/branches", "/reports/expenses", "/reports/loss", "/ai", "/ai/forecast",
               "/ai/menu", "/sync", "/clock"]


def test_back_office_renders_in_indonesian(client, session):
    login(client, session, "Owner", "1234")
    client.cookies.set("ts_lang", "id")
    client.post("/shifts/open", data={"opening_float": "100.000"})
    expected = {"/shifts": "Tutup shift", "/inventory": "Tambah bahan", "/attendance/report": "Laporan absensi",
                "/reports": "Penjualan bersih", "/reports/loss": "Pencegahan kerugian", "/admin/staff": "Upah per jam",
                "/admin/campaigns": "Promo baru", "/inventory/purchases": "Pesanan pembelian"}
    for path in BACK_OFFICE:
        r = client.get(path)
        assert r.status_code == 200, path
        if path in expected:
            assert expected[path] in r.text, path


def test_every_template_phrase_has_an_indonesian_translation():
    """A new t("...") in a template without an entry in app/i18n.py shows English on Indonesian screens."""
    import re
    from pathlib import Path

    from app.i18n import ID

    untranslated = {"CSV", "TableSense"}  # same in both languages, or code to type
    missing = set()
    for path in Path("app/templates").rglob("*.html"):
        for m in re.finditer(r"""\bt\(\s*(["'])((?:\\.|(?!\1).)+)\1\s*[,)]""", path.read_text()):
            key = m.group(2).replace("\\'", "'").replace('\\"', '"')
            if key not in ID and key not in untranslated and not key.startswith(("TS_", "python ")):
                missing.add(f"{path.name}: {key}")
    assert not missing, sorted(missing)
