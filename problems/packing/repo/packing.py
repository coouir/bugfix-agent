"""과일 출고 한 건의 포장 계산.

- 출고 무게: 과일 무게 + 상자 무게 × 상자 수. 남는 낱개도 상자 하나에 담아 보낸다.
- 봉인 스티커: 가득 찬 상자에만 한 장씩 붙인다. 낱개를 담은 상자에는 붙이지 않는다.
- 낱개 보관: 가득 찬 상자에 담고 남은 낱개의 수.
무게는 그램 단위 정수다.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass

from boxes import box_code, count_boxes

BOX_SIZE = {"mandarin": 12, "pear": 6, "chestnut": 40}          # 상자 하나에 담는 개수
PIECE_GRAMS = {"mandarin": 90, "pear": 450, "chestnut": 15}     # 하나의 무게
BOX_GRAMS = 350                                                 # 빈 상자의 무게


@dataclass
class Shipment:
    product: str
    quantity: int


def check_shipment(shipment: Shipment) -> None:
    """계산할 수 있는 출고인지 검사한다. 문제가 있으면 ValueError."""
    if shipment.product not in BOX_SIZE:
        raise ValueError(f"없는 과일입니다: {shipment.product}")
    if shipment.quantity <= 0:
        raise ValueError("개수는 1개 이상이어야 합니다.")


def parcel_weight(shipment: Shipment) -> int:
    """출고 무게. 상자 수에는 남는 낱개를 담은 상자도 넣는다."""
    check_shipment(shipment)
    boxes = count_boxes(shipment.quantity, BOX_SIZE[shipment.product])
    return PIECE_GRAMS[shipment.product] * shipment.quantity + BOX_GRAMS * boxes


def sticker_count(shipment: Shipment) -> int:
    """봉인 스티커 수. 가득 찬 상자에만 한 장씩 붙인다."""
    check_shipment(shipment)
    return count_boxes(shipment.quantity, BOX_SIZE[shipment.product])


def loose_count(shipment: Shipment) -> int:
    """가득 찬 상자에 담고 남은 낱개의 수."""
    check_shipment(shipment)
    size = BOX_SIZE[shipment.product]
    return shipment.quantity - count_boxes(shipment.quantity, size) * size


def sealed_codes(shipment: Shipment) -> list[str]:
    """봉인한 상자의 번호 목록."""
    return [box_code(shipment.product, number + 1) for number in range(sticker_count(shipment))]


def loose_by_product(shipments: list[Shipment]) -> dict[str, int]:
    """과일마다 낱개로 보관할 개수의 합."""
    total: Counter[str] = Counter()
    for shipment in shipments:
        total[shipment.product] += loose_count(shipment)
    return dict(total)
