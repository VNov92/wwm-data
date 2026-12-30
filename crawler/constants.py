"""Centralized constants for the self-healing crawler."""

YAR_API_URL = "https://codes.yar.gg/api/codes"
YAR_API_ATTEMPTS = 2
YAR_RETRY_SECONDS = 1
YAR_CARD_SELECTOR = "article.code-card[data-code]"
YAR_HOME_URL = "https://codes.yar.gg/"

OFFICIAL_NEWS_URL = "https://www.wherewindsmeetgame.com/news/"
STEAM_NEWS_API = "https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/"
STEAM_APP_ID = 3564740
OFFICIAL_DOMAINS = ("wherewindsmeetgame.com", "store.steampowered.com")

STALE_HOURS = 24
SHRINK_RATIO = 0.5
MAX_PATCH_TITLE_LEN = 180
MAX_PATCH_SUMMARY_LEN = 1200
DEFAULT_PATCH_SOURCE_TITLE = "Ghi chú bản vá chính thức"
GEMINI_MODELS = ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite")

SCHEMA_VERSION = 1
SOURCE_TAG = "crawler:codes.yar.gg"
ADAPTIVE_DB_PATH = "data/adaptive.db"

CHALLENGE_MARKERS = (
    "cf-challenge",
    "challenge-platform",
    "Just a moment",
    "Attention Required",
    "verify you are human",
)
