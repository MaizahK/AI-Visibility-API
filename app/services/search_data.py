"""Real-world search volume / competitive difficulty data provider.

When ``DATAFORSEO_LOGIN``/``DATAFORSEO_PASSWORD`` are configured, this calls
the DataForSEO Google Ads "search_volume" live endpoint to get real monthly
search volume and a competition index, which we map to a 0-100 difficulty
score. Without credentials (the common case for local evaluation without a
paid trial), it falls back to a deterministic, seeded estimator so every
downstream feature (scoring, opportunity formula, UI) still has realistic,
stable numbers to work with. The fallback is clearly labeled wherever it
surfaces (see ``source`` field) so it is never mistaken for real data.
"""
from __future__ import annotations

import hashlib
import logging

import requests

logger = logging.getLogger("app.services.search_data")

DATAFORSEO_URL = "https://api.dataforseo.com/v3/keywords_data/google_ads/search_volume/live"


class SearchDataProvider:
    def __init__(self, login: str | None, password: str | None):
        self.login = login
        self.password = password
        self.enabled = bool(login and password)

    def get_metrics(self, query_text: str) -> dict:
        if self.enabled:
            try:
                return self._fetch_real(query_text)
            except Exception as exc:  # network/auth/quota failure -> degrade, don't crash
                logger.warning("DataForSEO lookup failed for %r, using fallback: %s", query_text, exc)
        return self._fallback(query_text)

    def _fetch_real(self, query_text: str) -> dict:
        keyword = self._to_keyword(query_text)
        response = requests.post(
            DATAFORSEO_URL,
            auth=(self.login, self.password),
            json=[{"keywords": [keyword], "location_code": 2840, "language_code": "en"}],
            timeout=15,
        )
        response.raise_for_status()
        data = response.json()
        task = (data.get("tasks") or [{}])[0]
        result = (task.get("result") or [{}])[0]

        volume = int(result.get("search_volume") or 0)
        competition = result.get("competition_index")  # 0-100 already, per DataForSEO docs
        difficulty = int(competition) if competition is not None else 50
        difficulty = max(0, min(100, difficulty))
        return {
            "estimated_search_volume": volume,
            "competitive_difficulty": difficulty,
            "source": "dataforseo",
        }

    @staticmethod
    def _to_keyword(query_text: str) -> str:
        # DataForSEO keyword volume works on short phrases, not full questions;
        # strip to a keyword-ish phrase capped at DataForSEO's word limit.
        words = [w.strip("?.,!") for w in query_text.split()]
        return " ".join(words[:10])

    @staticmethod
    def _fallback(query_text: str) -> dict:
        digest = hashlib.sha256(query_text.encode()).hexdigest()
        volume_seed = int(digest[:8], 16) / 0xFFFFFFFF
        difficulty_seed = int(digest[8:16], 16) / 0xFFFFFFFF

        # Commercial "best/vs/top" queries tend to have higher volume & difficulty.
        commercial_bump = 1.4 if any(
            kw in query_text.lower() for kw in ("best", " vs ", "top ", "alternative", "compare")
        ) else 1.0

        volume = int(50 + (volume_seed ** 1.5) * 4000 * commercial_bump)
        difficulty = int(15 + difficulty_seed * 70 * commercial_bump)
        difficulty = max(0, min(100, difficulty))

        return {
            "estimated_search_volume": volume,
            "competitive_difficulty": difficulty,
            "source": "fallback_estimate",
        }
