from tests.conftest import login


def test_every_page_renders_for_owner(client, session):
    login(client, session, "Owner", "1234")
    client.post("/shifts/open", data={"opening_float": "100.000"})
    r = client.post("/pos/orders", data={"order_type": "takeaway"}, follow_redirects=False)
    oid = r.headers["location"].rsplit("/", 1)[1]
    for path in ["/pos", f"/pos/orders/{oid}", f"/pos/orders/{oid}/pay", f"/pos/orders/{oid}/receipt",
                 "/shifts", "/kitchen", "/admin/menu", "/admin/tables", "/admin/staff", "/health"]:
        assert client.get(path).status_code == 200, path
