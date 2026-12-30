from packing import Shipment, loose_by_product, loose_count, parcel_weight, sealed_codes, sticker_count


def test_parcel_weight():
    assert parcel_weight(Shipment("chestnut", 50)) == 1450
    assert parcel_weight(Shipment("pear", 12)) == 6100


def test_no_sticker_on_loose_box():
    assert sticker_count(Shipment("mandarin", 31)) == 2
    assert sticker_count(Shipment("pear", 5)) == 0


def test_loose_pieces():
    assert loose_count(Shipment("mandarin", 31)) == 7
    assert loose_by_product([Shipment("pear", 8), Shipment("pear", 9), Shipment("chestnut", 40)]) == {"pear": 5, "chestnut": 0}


def test_sealed_codes():
    assert sealed_codes(Shipment("pear", 14)) == ["pear-001", "pear-002"]
