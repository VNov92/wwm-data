"""Data models for crawler tier results and raw patch notes."""

from dataclasses import dataclass


@dataclass
class TierResult:
    """Outcome of a single fetch tier attempt."""

    name: str
    tier: str
    result: str
    message: str
    data: object | None = None


@dataclass
class RawPatch:
    """Raw patch or news article fetched from an official source."""

    url: str
    title: str
    text: str
    published_at: str | None = None
    effective_at: str | None = None
    images: tuple[str, ...] = ()
    cover_image: str | None = None
    gallery_images: tuple[str, ...] = ()
    category: str = "announcement"
    content_hash: str = ""
