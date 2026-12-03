"""Confidence -> status rules (pure functions, unit tested)."""
from typing import Optional

from ..models import ChangeStatus


def classify(confidence: float, review_threshold: float, min_confidence: float) -> Optional[str]:
    """Return the initial status of a detection, or None if it must be discarded.

    * confidence <  min_confidence    -> discarded
    * confidence <  review_threshold  -> needs_review (human in the loop)
    * confidence >= review_threshold  -> auto_accepted (creates a notification)
    """
    if confidence < min_confidence:
        return None
    if confidence < review_threshold:
        return ChangeStatus.NEEDS_REVIEW
    return ChangeStatus.AUTO_ACCEPTED
