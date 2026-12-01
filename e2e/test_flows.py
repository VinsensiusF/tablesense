"""Main restaurant flows, as staff and guests would click through them."""
import re
from datetime import date, timedelta

from playwright.sync_api import Browser, Page, expect

from e2e.conftest import add_dish, ensure_shift, login, open_table


def test_wrong_pin_is_refused_then_right_pin_logs_in(page: Page, app_url):
    page.goto(f"{app_url}/pos")
    expect(page).to_have_url(re.compile(r"/login$"))
    page.select_option("select[name=user_id]", label=page.locator("option", has_text="Budi").inner_text())
    page.fill("input[name=pin]", "0000")
    page.get_by_role("button", name="Log in").click()
    expect(page.locator(".flash.error")).to_contain_text("Wrong PIN")
    login(page, app_url, "Budi")
    expect(page.get_by_role("heading", name="Tables")).to_be_visible()


def test_dine_in_kitchen_split_payment_and_shift_close(page: Page, browser: Browser, app_url):
    login(page, app_url, "Budi")
    ensure_shift(page, app_url)
    order_id = open_table(page, app_url, "T1")

    add_dish(page, "Es Teh Manis")
    add_dish(page, "Es Teh Manis")  # same dish again bumps the quantity
    page.locator("details.dropdown-tile summary", has_text="Nasi Goreng Spesial").click()
    form = page.locator("details.dropdown-tile[open] form")
    form.get_by_label("Extra telur").check()
    form.locator("input[name=note]").fill("no onion")
    form.get_by_role("button", name="Add").click()
    ticket = page.locator("#ticket")
    expect(ticket).to_contain_text("Extra telur")
    # (2 x 10.000 + 50.000) + 10% PB1
    expect(ticket.locator("tr.total")).to_contain_text("Rp 77.000")

    ticket.get_by_role("button", name="Send to kitchen").click()
    expect(ticket.locator("mark.sent").first).to_be_visible()

    # The kitchen tablet sees the ticket, with the modifier and the note, and bumps it.
    kitchen = browser.new_context().new_page()
    login(kitchen, app_url, "Kitchen")
    kitchen.goto(f"{app_url}/kitchen")
    card = kitchen.locator("article.kds-ticket", has_text=f"#{order_id}")
    expect(card).to_contain_text("Extra telur")
    expect(card).to_contain_text("no onion")
    for _ in range(card.get_by_role("button", name="Ready").count()):
        kitchen.locator("article.kds-ticket", has_text=f"#{order_id}").get_by_role("button", name="Ready").first.click()
    expect(kitchen.locator("article.kds-ticket", has_text=f"#{order_id}")).to_have_count(0)
    kitchen.context.close()

    # Split: 27.000 by card, the rest cash from a 100.000 note.
    page.goto(f"{app_url}/pos/orders/{order_id}/pay")
    page.get_by_label("CARD", exact=True).check()
    page.fill("input[name=amount]", "27.000")
    page.get_by_role("button", name="Take payment").click()
    expect(page.locator(".due")).to_contain_text("Rp 50.000")
    page.get_by_label("CASH", exact=True).check()
    page.fill("input[name=tendered]", "100.000")
    page.get_by_role("button", name="Take payment").click()
    expect(page).to_have_url(re.compile(rf"/pos/orders/{order_id}/receipt$"))
    expect(page.get_by_text("Give change: Rp 50.000")).to_be_visible()
    expect(page.locator("body")).to_contain_text("77.000")

    # The table is free again and the drawer expects float + cash sale.
    page.goto(f"{app_url}/pos")
    expect(page.locator("button.tile", has_text="T1")).to_contain_text("free")
    page.goto(f"{app_url}/shifts")
    expect(page.locator("body")).to_contain_text("CARD")


def test_cashier_cannot_discount_or_void_but_manager_can(page: Page, browser: Browser, app_url):
    login(page, app_url, "Budi")
    order_id = open_table(page, app_url, "T2")
    add_dish(page, "Es Jeruk")
    expect(page.get_by_text("Manager", exact=True)).to_have_count(0)
    assert page.request.post(f"{app_url}/pos/orders/{order_id}/discount", data={"amount": "5000"}).status == 403

    mgr = browser.new_context().new_page()
    login(mgr, app_url, "Rina")
    mgr.goto(f"{app_url}/pos/orders/{order_id}")
    mgr.get_by_text("Manager", exact=True).click()
    mgr.fill("input[name=amount]", "5.000")
    mgr.locator("form[hx-post$='/discount'] button").click()
    expect(mgr.locator("#ticket")).to_contain_text("Discount")
    expect(mgr.locator("#ticket tr.total")).to_contain_text("Rp 11.000")  # (15.000 - 5.000) + 10%
    mgr.fill("input[name=reason]", "Customer left")
    mgr.get_by_role("button", name="Void").click()
    expect(mgr.locator(".flash.success")).to_contain_text(f"Order #{order_id} voided")
    mgr.context.close()


def test_comped_bill_closes_and_frees_the_table(page: Page, app_url):
    login(page, app_url, "Rina")
    ensure_shift(page, app_url)
    order_id = open_table(page, app_url, "T3")
    add_dish(page, "Air Mineral")
    page.get_by_text("Manager", exact=True).click()
    page.fill("input[name=amount]", "8.000")
    page.locator("form[hx-post$='/discount'] button").click()
    expect(page.locator("#ticket tr.total")).to_contain_text("Rp 0")
    page.goto(f"{app_url}/pos/orders/{order_id}/pay")
    page.get_by_role("button", name="Take payment").click()
    expect(page).to_have_url(re.compile(r"/receipt$"))
    page.goto(f"{app_url}/pos")
    expect(page.locator("button.tile", has_text="T3")).to_contain_text("free")


def test_extra_portion_of_a_sent_dish_reaches_the_kitchen(page: Page, browser: Browser, app_url):
    login(page, app_url, "Budi")
    order_id = open_table(page, app_url, "T4")
    add_dish(page, "Lumpia Sayur")
    page.get_by_role("button", name="Send to kitchen").click()
    expect(page.locator("#ticket mark.sent")).to_be_visible()
    page.locator("#ticket tr", has_text="Lumpia Sayur").get_by_role("button", name="+").click()
    expect(page.locator("#ticket tbody tr")).to_have_count(2)
    page.get_by_role("button", name="Send to kitchen").click()

    kitchen = browser.new_context().new_page()
    login(kitchen, app_url, "Kitchen")
    kitchen.goto(f"{app_url}/kitchen")
    expect(kitchen.locator("article.kds-ticket", has_text=f"#{order_id}").locator(".kds-line")).to_have_count(2)
    kitchen.context.close()


def test_manager_creates_a_promo_code_and_cashier_applies_it(page: Page, browser: Browser, app_url):
    mgr = browser.new_context().new_page()
    login(mgr, app_url, "Rina")
    mgr.goto(f"{app_url}/admin/campaigns?preset=promo_code")  # 10% off, min spend 100.000
    form = mgr.locator("form[action='/admin/campaigns']")
    form.locator("input[name=name]").fill("E2E launch")
    form.locator("input[name=code]").fill("e2e-10")
    form.get_by_role("button", name="Save campaign").click()
    expect(mgr.locator(".flash.success")).to_contain_text("Saved “E2E launch”")
    expect(mgr.locator("body")).to_contain_text("E2E-10")
    mgr.context.close()

    login(page, app_url, "Budi")
    open_table(page, app_url, "T5")
    code = page.locator("input[name=code]")
    code.fill("NOPE")
    code.press("Enter")
    expect(page.locator("#ticket .flash.error")).to_contain_text("doesn't exist")
    add_dish(page, "Ayam Bakar Madu")  # 55.000, below the minimum spend
    code.fill("e2e-10")
    code.press("Enter")
    expect(page.locator("#ticket .flash.error")).to_contain_text("minimum spend")
    add_dish(page, "Ayam Bakar Madu")  # 110.000
    code.fill(" e2e-10 ")
    code.press("Enter")
    promo = page.locator("#ticket tr.promo")
    expect(promo).to_contain_text("E2E-10")
    expect(promo).to_contain_text("11.000")
    expect(page.locator("#ticket tr.total")).to_contain_text("Rp 108.900")  # (110.000 - 11.000) + 10%
    promo.locator("a", has_text="remove").click()
    expect(page.locator("#ticket tr.promo")).to_have_count(0)


def test_guest_orders_from_qr_staff_confirms_and_guest_pays_qris(page: Page, browser: Browser, app_url, db):
    token = db.execute("SELECT qr_token FROM diningtable WHERE name = 'T6'").fetchone()[0]
    staff = browser.new_context().new_page()
    login(staff, app_url, "Budi")
    ensure_shift(staff, app_url)

    guest = page
    guest.goto(f"{app_url}/t/{token}")
    guest.locator("details.dish summary", has_text="Mie Goreng Jawa").click()
    dish = guest.locator("details.dish[open] form")
    dish.locator("input[name=qty]").fill("2")
    dish.locator("input[name=note]").fill("less spicy")
    dish.get_by_role("button", name="Add").click()
    expect(guest.locator("#cart")).to_contain_text("2× Mie Goreng Jawa")
    guest.get_by_role("button", name=re.compile("Send order")).click()
    expect(guest.locator(".flash.success")).to_contain_text("Your order is in")
    expect(guest.locator("#bill")).to_contain_text("waiting for staff")

    # Staff see the guest order waiting and send it on.
    staff.goto(f"{app_url}/pos")
    expect(staff.locator(".flash.info")).to_contain_text("Guest QR orders to confirm")
    staff.locator(".flash.info a", has_text="T6").click()
    staff.get_by_role("button", name="Send to kitchen").click()
    expect(staff.locator("#ticket mark.sent")).to_be_visible()

    guest.reload()
    expect(guest.locator("#bill")).to_contain_text("cooking")
    guest.get_by_role("button", name=re.compile("with QRIS")).click()
    expect(guest.locator("svg").first).to_be_visible()
    guest.get_by_role("button", name="Simulate a successful payment").click()
    expect(guest.locator(".flash.success")).to_contain_text("Paid. Thank you!")

    staff.goto(f"{app_url}/pos")
    expect(staff.locator("button.tile", has_text="T6")).to_contain_text("free")
    staff.context.close()


def test_unknown_qr_code_is_refused(page: Page, app_url):
    r = page.goto(f"{app_url}/t/not-a-real-token")
    assert r.status == 404


def test_reservation_booking_clash_and_seating(page: Page, app_url):
    login(page, app_url, "Budi")
    day = (date.today() + timedelta(days=3)).isoformat()
    page.goto(f"{app_url}/pos/reservations?day={day}")

    def book(name: str, at: str):
        form = page.locator("form[action='/pos/reservations']")
        if not form.is_visible():
            page.get_by_text("+ Add booking").click()
        form.locator("input[name=name]").fill(name)
        form.locator("input[name=phone]").fill("0812 3456 7890")
        form.locator("input[name=party]").fill("4")
        form.locator("input[name=day]").fill(day)
        form.locator("input[name=at]").fill(at)
        form.locator("select[name=table_id]").select_option(label="T8 (6)")
        form.get_by_role("button", name="Add booking").click()

    book("Lestari", "19:00")
    expect(page.locator(".flash.success")).to_contain_text("Booked Lestari")
    book("Bambang", "19:30")  # same table inside the 90-minute hold
    expect(page.locator(".flash.error")).to_contain_text("already booked for Lestari")

    row = page.locator(".res-row", has_text="Lestari")
    expect(row.locator("button.wa").first).to_be_visible()
    row.get_by_role("button", name="Seat").click()
    expect(page).to_have_url(re.compile(r"/pos/orders/\d+$"))
    expect(page.locator("h3").first).to_contain_text("T8")


def test_clock_station_in_break_and_out(page: Page, app_url):
    page.goto(f"{app_url}/clock")

    def act(button: str, pin: str = "3333"):
        page.select_option("select[name=user_id]", label=page.locator("option", has_text="Kitchen").inner_text())
        page.fill("input[name=pin]", pin)
        page.get_by_role("button", name=button).click()

    act("Clock in")
    expect(page.locator(".flash.success")).to_contain_text("Welcome, Kitchen")
    act("Clock in")
    expect(page.locator(".flash.error")).to_contain_text("already clocked in")
    act("Start break")
    expect(page.locator("option", has_text="Kitchen")).to_contain_text("on break")
    act("End break")
    act("Clock out", pin="9999")
    expect(page.locator(".flash.error")).to_contain_text("Wrong PIN")
    act("Clock out")
    expect(page.locator(".flash.success")).to_contain_text("Bye, Kitchen")


def test_language_toggle_switches_to_indonesian(page: Page, app_url):
    login(page, app_url, "Budi")
    page.locator(".lang-toggle a", has_text="ID").click()
    expect(page.locator("nav")).to_contain_text("Denah")
    expect(page.locator("html")).to_have_attribute("lang", "id")
    page.goto(f"{app_url}/shifts")  # back office too
    expect(page.locator("main")).to_contain_text("Shift kasir")
    page.locator(".lang-toggle a", has_text="EN").click()
    expect(page.locator("main")).to_contain_text("Cash shift")
    expect(page.locator("nav")).to_contain_text("Floor")


def test_back_office_is_for_managers_only(page: Page, browser: Browser, app_url):
    login(page, app_url, "Budi")
    for path in ("/reports", "/admin/staff", "/inventory", "/attendance"):
        assert page.goto(f"{app_url}{path}").status == 403, path
    page.goto(f"{app_url}/pos")
    expect(page.locator("nav")).not_to_contain_text("Reports")

    owner = browser.new_context().new_page()
    login(owner, app_url, "Owner")
    for path in ("/reports", "/reports/branches", "/inventory", "/inventory/recipes", "/attendance/report",
                 "/admin/menu", "/admin/campaigns", "/admin/tables/qr", "/ai", "/sync"):
        r = owner.goto(f"{app_url}{path}")
        assert r.status == 200, path
    owner.context.close()


def test_manager_refunds_a_paid_bill(page: Page, browser: Browser, app_url):
    login(page, app_url, "Budi")
    ensure_shift(page, app_url)
    order_id = open_table(page, app_url, "T7")
    add_dish(page, "Tahu Crispy")  # 20.000 + 10% = 22.000
    page.goto(f"{app_url}/pos/orders/{order_id}/pay")
    page.get_by_role("button", name="Take payment").click()
    expect(page).to_have_url(re.compile(r"/receipt$"))
    expect(page.get_by_text("Refund this bill")).to_have_count(0)  # cashiers can't

    mgr = browser.new_context().new_page()
    login(mgr, app_url, "Rina")
    mgr.goto(f"{app_url}/pos/orders/{order_id}/receipt")
    mgr.get_by_text("Refund this bill").click()
    mgr.fill("input[name=reason]", "Too salty")
    mgr.get_by_role("button", name=re.compile("Refund Rp 22.000")).click()
    expect(mgr.get_by_text(re.compile(f"Order #{order_id} refunded"))).to_be_visible()
    expect(mgr.locator(".receipt")).to_contain_text("REFUNDED")
    expect(mgr.locator(".receipt")).to_contain_text("Too salty")
    expect(mgr.locator(".receipt")).to_contain_text("-22.000")
    expect(mgr.get_by_text("Refund this bill")).to_have_count(0)  # only once

    mgr.goto(f"{app_url}/reports/loss?period=today")
    expect(mgr.locator("table").last).to_contain_text("Refund")
    expect(mgr.locator("table").last).to_contain_text("Too salty")
    mgr.context.close()
