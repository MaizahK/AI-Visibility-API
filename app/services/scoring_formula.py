"""Opportunity score formula.

opportunity_score (0.0-1.0) estimates how valuable it would be for the target
domain to close the visibility gap on a given query. It is a weighted blend
of four signals, each independently normalised to 0-1:

  score = 0.35 * volume_score
        + 0.25 * difficulty_score
        + 0.25 * visibility_gap_score
        + 0.15 * intent_score

- volume_score: log-scaled search volume (raw traffic ceiling on the query).
  Log scaling (not linear) is used because volume is extremely right-skewed
  --  a handful of head terms would otherwise dominate the entire ranking.
- difficulty_score = (100 - competitive_difficulty) / 100. Lower competitive
  difficulty means it is *easier* to capture, i.e. more of an "opportunity"
  rather than a slog.
- visibility_gap_score: the core "gap" signal.
    * not visible at all -> 1.0 (maximum gap)
    * visible but ranked low among cited brands -> partial gap, improves as
      position gets worse (rank 5 has more room to move up than rank 1)
    * visible at rank 1 -> 0.0 (no gap left to close)
- intent_score: commercial intent multiplier. Comparison/"best of" and
  transactional queries convert far better than pure informational queries,
  so they are weighted higher even at equal volume/difficulty.

Weights (0.35 / 0.25 / 0.25 / 0.15) were chosen so that volume and the
visibility gap dominate (they are the two clearest proxies for "is this
worth doing and how big is the win"), difficulty is a meaningful secondary
factor, and intent acts as a lighter tie-breaker rather than a dominant
factor -- a huge low-intent query can still outscore a tiny high-intent one,
which matches how these prioritisation calls are made in practice.
"""
from __future__ import annotations

import math

VOLUME_CAP = 10_000  # log-scale ceiling; volumes above this don't add extra score

_INTENT_SCORES = {
    "comparison": 1.0,
    "transactional": 0.9,
    "informational": 0.55,
    "navigational": 0.35,
}

_WEIGHT_VOLUME = 0.35
_WEIGHT_DIFFICULTY = 0.25
_WEIGHT_VISIBILITY_GAP = 0.25
_WEIGHT_INTENT = 0.15


def _volume_score(volume: int) -> float:
    volume = max(0, volume)
    return min(1.0, math.log10(volume + 1) / math.log10(VOLUME_CAP + 1))


def _difficulty_score(difficulty: int) -> float:
    difficulty = max(0, min(100, difficulty))
    return (100 - difficulty) / 100


def _visibility_gap_score(domain_visible: bool, visibility_position: int | None) -> float:
    if not domain_visible:
        return 1.0
    if visibility_position is None:
        return 0.5
    position = max(1, visibility_position)
    return max(0.0, min(1.0, (position - 1) * 0.15))


def _intent_score(intent_type: str) -> float:
    return _INTENT_SCORES.get(intent_type, 0.5)


def compute_opportunity_score(
    *,
    estimated_search_volume: int,
    competitive_difficulty: int,
    domain_visible: bool,
    visibility_position: int | None,
    intent_type: str,
) -> float:
    score = (
        _WEIGHT_VOLUME * _volume_score(estimated_search_volume)
        + _WEIGHT_DIFFICULTY * _difficulty_score(competitive_difficulty)
        + _WEIGHT_VISIBILITY_GAP * _visibility_gap_score(domain_visible, visibility_position)
        + _WEIGHT_INTENT * _intent_score(intent_type)
    )
    return round(max(0.0, min(1.0, score)), 4)
