"""반품 중량은 반품 수량 몫의 중량을 넘을 수 없다 (매입반품 · 매출반품 공통, services/inventory/return_stock.py)."""
from decimal import Decimal as D

import pytest

from services.inventory import return_stock as rs


def test_weight_share_is_proportional_and_full_when_all_qty():
    assert rs.weight_share(25, 50, 175) == D("87.500")
    assert rs.weight_share(1, 3, 100) == D("33.333")
    assert rs.weight_share(50, 50, 175) == D("175")      # 수량 전부 → 남은 중량 전부


def test_weight_over_share_is_rejected_and_under_is_allowed():
    rs.ensure_weight_within_share("1행", 25, D("87.5"), 50, 175)   # 몫 그대로
    rs.ensure_weight_within_share("1행", 25, D("80"), 50, 175)     # 적게는 된다
    with pytest.raises(ValueError, match="87.500kg 까지"):
        rs.ensure_weight_within_share("1행", 25, D("90"), 50, 175)  # 화면 예: 25개 · 90kg → 막는다
