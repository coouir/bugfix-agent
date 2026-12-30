from packing import Shipment, parcel_weight, sticker_count


def test_box_for_loose_pieces_is_weighed():
    assert parcel_weight(Shipment("mandarin", 30)) == 3750


def test_less_than_one_box():
    assert parcel_weight(Shipment("pear", 4)) == 2150


def test_weight_of_full_boxes():
    assert parcel_weight(Shipment("chestnut", 80)) == 1900


def test_sticker_for_each_full_box():
    assert sticker_count(Shipment("mandarin", 24)) == 2
