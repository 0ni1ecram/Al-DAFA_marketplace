import pytest


def _user(db, role, name_part=""):
    return next(u for u in db.list_users() if u["role"] == role and name_part in u["display_name"])


def _product(db, name_part):
    return next(p for p in db.list_products(status="active") if name_part in p["name"])


def test_seed_uses_real_photos_and_matches(db):
    approved = db.list_approved_visitor_photos()
    assert {p["product_name"] for p in approved} == {
        "Khalas Premium Liwa Dates (1 kg)",
        "Handwoven Al-Sadu Table Runner",
    }
    assert all(p["match_confidence"] > 0.9 for p in approved)


def test_visitor_shot_matches_its_own_product_first(db, matcher):
    import seed_data

    photo = seed_data._load_product_photo("sidr_honey.jpg")
    shot = seed_data._make_visitor_shot(photo, (0.1, 0.1, 0.9, 0.9), 3.0, 1.1)
    candidates, _ = matcher.match_against_catalog(matcher.embed_image(shot), db.list_products(status="active"))
    assert candidates[0].product_name == "Sidr Mountain Raw Honey (500 g)"


def test_checkout_reprices_from_catalog(db):
    visitor = _user(db, "visitor")
    dates = _product(db, "Khalas")
    tampered = [{**dates, "product_id": dates["id"], "price": 1.0, "qty": 2}]
    result = db.process_split_payment(visitor["id"], tampered)
    assert result["total_amount"] == pytest.approx(dates["price"] * 2)


def test_checkout_reconciles_exactly(db):
    visitor = _user(db, "visitor")
    cart = [
        {"product_id": _product(db, "Khalas")["id"], "qty": 3},
        {"product_id": _product(db, "Sidr")["id"], "qty": 1},
        {"product_id": _product(db, "Sadu")["id"], "qty": 1},
    ]
    db.process_split_payment(visitor["id"], cart)
    assert db.get_reconciliation_summary()["balanced"]


def test_checkout_rejects_suspended_vendor_products(db):
    admin = _user(db, "admin")
    visitor = _user(db, "visitor")
    honey = _product(db, "Sidr")
    db.update_vendor_status(admin["id"], honey["vendor_id"], "suspended")
    with pytest.raises(ValueError):
        db.process_split_payment(visitor["id"], [{"product_id": honey["id"], "qty": 1}])
    assert honey["id"] not in {p["id"] for p in db.list_products(active_vendors_only=True)}


def test_vendor_cannot_review_other_vendors_photo(db):
    honey_vendor = db.get_vendor_by_user(_user(db, "vendor", "Fatima")["id"])
    pending = db.list_vendor_photos(honey_vendor["id"], status="pending")[0]
    dates_vendor_user = _user(db, "vendor", "Rashid")
    with pytest.raises(PermissionError):
        db.vendor_review_photo(dates_vendor_user["id"], pending["id"], "approved")


def test_withdrawal_removes_photo_from_market(db):
    visitor = _user(db, "visitor")
    photo = db.list_approved_visitor_photos()[0]
    db.withdraw_photo_authorization(visitor["id"], photo["id"])
    assert photo["id"] not in {p["id"] for p in db.list_approved_visitor_photos()}
