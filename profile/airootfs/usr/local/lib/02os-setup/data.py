# SPDX-License-Identifier: GPL-3.0-only
"""Locale, keyboard, timezone, and feature highlight datasets for 02 Setup."""

from __future__ import annotations

import os
from pathlib import Path

# (locale_code, native_label, english_label)
LOCALES: tuple[tuple[str, str, str], ...] = (
    ("en_US.UTF-8", "English (United States)", "English — United States"),
    ("en_GB.UTF-8", "English (United Kingdom)", "English — United Kingdom"),
    ("en_CA.UTF-8", "English (Canada)", "English — Canada"),
    ("en_AU.UTF-8", "English (Australia)", "English — Australia"),
    ("en_IN.UTF-8", "English (India)", "English — India"),
    ("de_DE.UTF-8", "Deutsch (Deutschland)", "German — Germany"),
    ("de_CH.UTF-8", "Deutsch (Schweiz)", "German — Switzerland"),
    ("fr_FR.UTF-8", "Français (France)", "French — France"),
    ("fr_CA.UTF-8", "Français (Canada)", "French — Canada"),
    ("es_ES.UTF-8", "Español (España)", "Spanish — Spain"),
    ("es_MX.UTF-8", "Español (México)", "Spanish — Mexico"),
    ("pt_BR.UTF-8", "Português (Brasil)", "Portuguese — Brazil"),
    ("pt_PT.UTF-8", "Português (Portugal)", "Portuguese — Portugal"),
    ("it_IT.UTF-8", "Italiano (Italia)", "Italian — Italy"),
    ("nl_NL.UTF-8", "Nederlands (Nederland)", "Dutch — Netherlands"),
    ("sv_SE.UTF-8", "Svenska (Sverige)", "Swedish — Sweden"),
    ("nb_NO.UTF-8", "Norsk bokmål (Norge)", "Norwegian Bokmål — Norway"),
    ("da_DK.UTF-8", "Dansk (Danmark)", "Danish — Denmark"),
    ("fi_FI.UTF-8", "Suomi (Suomi)", "Finnish — Finland"),
    ("pl_PL.UTF-8", "Polski (Polska)", "Polish — Poland"),
    ("cs_CZ.UTF-8", "Čeština (Česko)", "Czech — Czechia"),
    ("uk_UA.UTF-8", "Українська (Україна)", "Ukrainian — Ukraine"),
    ("ru_RU.UTF-8", "Русский (Россия)", "Russian — Russia"),
    ("tr_TR.UTF-8", "Türkçe (Türkiye)", "Turkish — Turkey"),
    ("el_GR.UTF-8", "Ελληνικά (Ελλάδα)", "Greek — Greece"),
    ("ar_SA.UTF-8", "العربية (السعودية)", "Arabic — Saudi Arabia"),
    ("he_IL.UTF-8", "עברית (ישראל)", "Hebrew — Israel"),
    ("hi_IN.UTF-8", "हिन्दी (भारत)", "Hindi — India"),
    ("zh_CN.UTF-8", "简体中文 (中国)", "Chinese (Simplified) — China"),
    ("zh_TW.UTF-8", "繁體中文 (台灣)", "Chinese (Traditional) — Taiwan"),
    ("ja_JP.UTF-8", "日本語 (日本)", "Japanese — Japan"),
    ("ko_KR.UTF-8", "한국어 (대한민국)", "Korean — South Korea"),
    ("vi_VN.UTF-8", "Tiếng Việt (Việt Nam)", "Vietnamese — Vietnam"),
    ("id_ID.UTF-8", "Bahasa Indonesia", "Indonesian — Indonesia"),
    ("th_TH.UTF-8", "ไทย (ประเทศไทย)", "Thai — Thailand"),
)

# (layout_code, display_name, [(variant_code, variant_label), ...])
KEYBOARD_LAYOUTS: tuple[tuple[str, str, tuple[tuple[str, str], ...]], ...] = (
    ("us", "English (US)", (
        ("", "Default (QWERTY)"),
        ("intl", "US International (dead keys)"),
        ("altgr-intl", "US International (AltGr dead keys)"),
        ("dvorak", "Dvorak"),
        ("colemak", "Colemak"),
        ("workman", "Workman"),
    )),
    ("gb", "English (UK)", (
        ("", "Default (UK QWERTY)"),
        ("extd", "UK Extended"),
        ("dvorak", "UK Dvorak"),
        ("colemak", "UK Colemak"),
    )),
    ("de", "German (Germany)", (
        ("", "Default (QWERTZ)"),
        ("nodeadkeys", "No dead keys"),
        ("neo", "Neo 2"),
    )),
    ("fr", "French (France)", (
        ("", "Default (AZERTY)"),
        ("oss", "French Alternative"),
        ("bepo", "BÉPO"),
        ("latin9", "Legacy Latin-9"),
    )),
    ("es", "Spanish (Spain)", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
        ("cat", "Catalan"),
    )),
    ("latam", "Spanish (Latin America)", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("br", "Portuguese (Brazil)", (
        ("", "Default (ABNT2)"),
        ("nodeadkeys", "No dead keys"),
        ("thinkpad", "ThinkPad"),
    )),
    ("pt", "Portuguese (Portugal)", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("it", "Italian", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("nl", "Dutch", (
        ("", "Default"),
        ("std", "Standard"),
    )),
    ("se", "Swedish", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("no", "Norwegian", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("dk", "Danish", (
        ("", "Default"),
        ("nodeadkeys", "No dead keys"),
    )),
    ("fi", "Finnish", (
        ("", "Default"),
        ("classic", "Classic"),
    )),
    ("pl", "Polish", (
        ("", "Default (Programmers)"),
        ("qwertz", "QWERTZ"),
    )),
    ("cz", "Czech", (
        ("", "Default (QWERTZ)"),
        ("qwerty", "QWERTY"),
    )),
    ("ch", "Swiss", (
        ("", "Swiss German"),
        ("fr", "Swiss French"),
        ("de_nodeadkeys", "Swiss German (no dead keys)"),
    )),
    ("ca", "Canadian", (
        ("", "Canadian French"),
        ("multix", "Canadian Multilingual"),
        ("eng", "Canadian English"),
    )),
    ("in", "Indian", (
        ("", "Default (English/Devanagari)"),
        ("eng", "English (India, with Rupee)"),
        ("bolnagri", "Hindi (Bolnagri)"),
    )),
    ("jp", "Japanese", (
        ("", "Default (OADG 109A)"),
        ("kana", "Kana"),
    )),
    ("kr", "Korean", (
        ("", "Default (101/104-key)"),
    )),
    ("ru", "Russian", (
        ("", "Default (JCUKEN)"),
        ("phonetic", "Phonetic"),
    )),
    ("ua", "Ukrainian", (
        ("", "Default"),
        ("phonetic", "Phonetic"),
    )),
    ("tr", "Turkish", (
        ("", "Default (Q)"),
        ("f", "Turkish (F)"),
    )),
    ("ara", "Arabic", (
        ("", "Default"),
        ("digits", "Eastern Arabic digits"),
    )),
    ("il", "Hebrew", (
        ("", "Default"),
        ("phonetic", "Phonetic"),
    )),
)

FALLBACK_TIMEZONES: tuple[str, ...] = (
    "UTC",
    "America/New_York",
    "America/Chicago",
    "America/Denver",
    "America/Los_Angeles",
    "America/Toronto",
    "America/Vancouver",
    "America/Mexico_City",
    "America/Sao_Paulo",
    "America/Argentina/Buenos_Aires",
    "Europe/London",
    "Europe/Dublin",
    "Europe/Lisbon",
    "Europe/Paris",
    "Europe/Berlin",
    "Europe/Amsterdam",
    "Europe/Zurich",
    "Europe/Madrid",
    "Europe/Rome",
    "Europe/Stockholm",
    "Europe/Oslo",
    "Europe/Copenhagen",
    "Europe/Helsinki",
    "Europe/Warsaw",
    "Europe/Prague",
    "Europe/Kyiv",
    "Europe/Athens",
    "Europe/Istanbul",
    "Africa/Cairo",
    "Africa/Johannesburg",
    "Africa/Lagos",
    "Asia/Dubai",
    "Asia/Riyadh",
    "Asia/Jerusalem",
    "Asia/Kolkata",
    "Asia/Dhaka",
    "Asia/Bangkok",
    "Asia/Jakarta",
    "Asia/Singapore",
    "Asia/Hong_Kong",
    "Asia/Shanghai",
    "Asia/Taipei",
    "Asia/Seoul",
    "Asia/Tokyo",
    "Australia/Perth",
    "Australia/Sydney",
    "Australia/Melbourne",
    "Pacific/Auckland",
    "Pacific/Honolulu",
)

# Rotating highlight cards displayed during installation (zero third-party OS brand names).
INSTALL_SLIDES: tuple[dict[str, str], ...] = (
    {
        "icon": "weather-clear-night-symbolic",
        "eyebrow": "DESIGN",
        "title": "Calm dark-slate canvas with cyan clarity",
        "body": (
            "02_OS pairs high-contrast Inter typography, subtle portal accents, and "
            "silent zero-countdown startup so your desktop feels focused from the first frame."
        ),
    },
    {
        "icon": "preferences-desktop-theme-symbolic",
        "eyebrow": "APPEARANCE",
        "title": "Switch between 01, 02, and 03 layouts anytime",
        "body": (
            "Choose a fixed bottom dock (01), a floating auto-hide dock (02), or a full-height "
            "left dock (03) inside 02 Appearance — with corner radius and button side updates live."
        ),
    },
    {
        "icon": "view-grid-symbolic",
        "eyebrow": "WINDOW FLOW",
        "title": "Snap Layouts and Auto-Tiling built in",
        "body": (
            "Drag any window to the top-center bar for instant Snap Layouts, press Super+Z for "
            "the overlay, or toggle keyboard-driven Auto-Tiling anytime with Super+Y."
        ),
    },
    {
        "icon": "system-run-symbolic",
        "eyebrow": "LOCAL AGENT",
        "title": "Private, local-first 02 runtime",
        "body": (
            "The compact 02 top-bar pill keeps your local agent daemon one click away, "
            "starting cleanly per user session without cloud lock-in."
        ),
    },
)


def load_timezones() -> list[str]:
    """Load IANA timezone names from `/usr/share/zoneinfo/zone1970.tab`, falling back cleanly."""
    zones: set[str] = {"UTC"}
    zone_tab = Path("/usr/share/zoneinfo/zone1970.tab")
    if zone_tab.is_file():
        try:
            for raw in zone_tab.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                cols = line.split("\t")
                if len(cols) >= 3 and "/" in cols[2]:
                    zones.add(cols[2].strip())
        except OSError:
            pass
    if len(zones) <= 1:
        zones.update(FALLBACK_TIMEZONES)
    return sorted(zones)


def detect_local_timezone() -> str:
    """Return the running system's IANA timezone name, defaulting to UTC."""
    localtime = Path("/etc/localtime")
    try:
        resolved = os.path.realpath(str(localtime))
        marker = "/zoneinfo/"
        if marker in resolved:
            tz = resolved.split(marker, 1)[1]
            if tz and tz != "posixrules":
                return tz
    except OSError:
        pass
    env_tz = os.environ.get("TZ", "").strip().lstrip(":")
    return env_tz or "UTC"
