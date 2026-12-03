import pytest

from app.models import ChangeStatus
from app.services.change_logic import classify

RT, MIN = 0.5, 0.05


@pytest.mark.parametrize(
    "conf,expected",
    [
        (0.0, None),
        (0.049, None),                       # below MIN_CONFIDENCE -> discarded
        (0.05, ChangeStatus.NEEDS_REVIEW),   # exactly MIN is kept
        (0.2, ChangeStatus.NEEDS_REVIEW),
        (0.499, ChangeStatus.NEEDS_REVIEW),
        (0.5, ChangeStatus.AUTO_ACCEPTED),   # at REVIEW_THRESHOLD -> auto accepted
        (0.97, ChangeStatus.AUTO_ACCEPTED),
        (1.0, ChangeStatus.AUTO_ACCEPTED),
    ],
)
def test_classify_default_thresholds(conf, expected):
    assert classify(conf, RT, MIN) == expected


def test_thresholds_are_configurable():
    assert classify(0.6, 0.7, 0.1) == ChangeStatus.NEEDS_REVIEW
    assert classify(0.08, 0.7, 0.1) is None
