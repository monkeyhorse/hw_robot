from __future__ import annotations

from abc import ABC, abstractmethod

from .models import ImageFrame, NavigationResult, Pose2D


class RobotBackend(ABC):
    """Stable hardware boundary used by mission and perception code."""

    @abstractmethod
    def navigate_to(self, point_id: str) -> NavigationResult:
        """Navigate to a named inspection point."""

    def navigate_to_review(self, point_id: str) -> NavigationResult:
        """Move to the configured secondary observation pose."""
        raise NotImplementedError(f"Review navigation is not supported for {point_id}")

    @abstractmethod
    def get_pose(self) -> Pose2D:
        """Return the latest robot pose."""

    @abstractmethod
    def capture_image(self) -> ImageFrame:
        """Capture an image from the primary observation pose."""

    def capture_review_image(self) -> ImageFrame:
        """Capture an image after moving to the review pose."""
        raise NotImplementedError("Review camera capture is not supported")

    @abstractmethod
    def stop(self) -> None:
        """Stop robot motion and disable further actions."""

    def navigation_records(self) -> list[dict]:
        """Return navigation evidence for reports; hardware adapters may override."""
        return []
