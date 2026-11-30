from app.money import compute_totals, format_money, to_minor


def test_exclusive_tax_with_service_charge_indonesia_style():
    # 100.000 net, 5% service, 10% PB1 on (net + service)
    assert compute_totals(100_000, 0, 0.10, False, 0.05) == (100_000, 5_000, 10_500, 115_500)


def test_inclusive_tax_carves_out_of_gross():
    # EUR 11.00 incl. 10% VAT -> 10.00 net + 1.00 tax
    assert compute_totals(1100, 0, 0.10, True) == (1000, 0, 100, 1100)


def test_discount_never_goes_negative():
    assert compute_totals(500, 900, 0.10, False) == (0, 0, 0, 0)


def test_parse_and_format_idr():
    assert to_minor("Rp 1.250.000") == 1_250_000
    assert format_money(1_250_000) == "Rp 1.250.000"
