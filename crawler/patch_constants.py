"""Source policy and resource limits for patch collection."""

import re

OFFICIAL_HOST = "wherewindsmeetgame.com"
STEAM_HOST = "store.steampowered.com"
STEAM_FEED = "steam_community_announcements"
STEAM_CLAN_IMAGE = "https://clan.fastly.steamstatic.com"
IMAGE_HOSTS = frozenset({
    "r.res.easebar.com",
    "clan.fastly.steamstatic.com",
    "clan.akamai.steamstatic.com",
    "clan.cloudflare.steamstatic.com",
    "shared.fastly.steamstatic.com",
})
ENGLISH_IMAGE_LABEL = re.compile(r"(?:en|eng|english|英(?:文(?:更新)?|语)?)[ _-]*[0-9]*$", re.I)
NON_ENGLISH_IMAGE_LABEL = re.compile(
    r"(?:zh(?:-cn|-tw)?|chinese|中文|简体|繁體|日本語|한국어)[ _-]*[0-9]*$", re.I,
)

MAX_NEWS_PAGES = 3
STEAM_COUNT = 30
SITE_CANDIDATES = 4
HTTP_TIMEOUT = 15
MAX_ARTICLE_CHARS = 80_000
MAX_PATCH_TRANSLATION_CHARS = 80_000
MAX_TRANSLATION_CHUNK_CHARS = 8_000
MAX_IMAGES = 6
MAX_GALLERY_IMAGES = 24
MAX_UNVERSIONED_LEAD_DAYS = 14
MAX_IMAGE_BYTES = 24_000_000
IMAGE_CHUNK_BYTES = 65_536
MAX_IMAGE_DOWNLOAD_SECONDS = 35
OCR_TIMEOUT = 180
MIN_OCR_CONFIDENCE = 0.72
MIN_OCR_LINES = 8
MIN_OCR_WORDS = 55
OCR_BINARY_ENV = "PATCH_OCR_BINARY"

VALID_CATEGORIES = (
    "overview",
    "fixes",
    "gameplay",
    "appearances",
    "dev_letter",
    "announcement",
)

APPEARANCE_TITLE = re.compile(r"appearances?\s+overview|\boutfit\b|draw\s+set|cosmetic", re.I)
OVERVIEW_TITLE = re.compile(r"update\s+overview", re.I)
FIXES_TITLE = re.compile(
    r"optimization[s]?\s+and\s+(?:bug\s+)?fixes|patch\s*(?:[\d.]+\s*)?notes?|"
    r"bug\s+fixes|maintenance\s+notes|hotfix", re.I,
)
GAMEPLAY_TITLE = re.compile(
    r"balance\s+adjustment|gameplay\s+update|martial\s+arts|guild\s+gameplay", re.I,
)
DEV_LETTER_TITLE = re.compile(r"dev\s+letter|dev\s+ama|letter\s+from", re.I)
CAMPAIGN_BRACKET = re.compile(r"\[([^\]]{2,60})\]\s*Version\s+\d+\.\d+", re.I)

PATCH_TITLE = re.compile(
    r"patch\s*(?:[\d.]+\s*)?(?:notes?|update)|update overview|"
    r"maintenance notes|balance adjustment|bug fixes|version\s+\d+(?:\.\d+)+\s+optimization and fixes", re.I,
)
NON_PATCH_TITLE = re.compile(
    r"terms of use|privacy policy|appearances? overview|outfit showcase|anniversary update|"
    r"\b(?:vote|giftcodes?|giveaway|dev letter|meetup)\b", re.I,
)
PATCH_PATH = re.compile(r"patch.*note|(?:\d{3,4}|[/_-])update", re.I)
VERSION = re.compile(r"\b(?:version\s+)?(\d{1,2}\.\d{1,2}(?:\.\d{1,2})?)\b", re.I)
VERSION_LABEL = re.compile(r"\bversion\s+(\d+\.\d+(?:\.\d+)?)", re.I)
MONTH_DAY = re.compile(
    r"\b(Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|Jul(?:y)?|"
    r"Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)\.?\s+(\d{1,2})"
    r"(?:,\s*(\d{4}))?\b", re.I,
)
