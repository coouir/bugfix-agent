"""상자 계산 도우미. 출고 무게, 봉인 스티커, 낱개 보관(packing.py)이 함께 쓴다."""
from __future__ import annotations


def count_boxes(quantity: int, size: int) -> int:
    """quantity개를 size개들이 상자에 담을 때 가득 찬 상자의 수. 남는 낱개는 세지 않는다."""
    return quantity // size


def box_code(product: str, number: int) -> str:
    """'pear-003' 모양의 상자 번호."""
    return f"{product}-{number:03d}"
