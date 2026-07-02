from app.services.scoring_formula import compute_opportunity_score


def _score(**overrides):
    defaults = dict(
        estimated_search_volume=1000,
        competitive_difficulty=50,
        domain_visible=False,
        visibility_position=None,
        intent_type="informational",
    )
    defaults.update(overrides)
    return compute_opportunity_score(**defaults)


def test_score_is_bounded():
    assert 0.0 <= _score() <= 1.0
    assert 0.0 <= _score(estimated_search_volume=10_000_000, competitive_difficulty=0) <= 1.0


def test_higher_volume_increases_score():
    low = _score(estimated_search_volume=100)
    high = _score(estimated_search_volume=8000)
    assert high > low


def test_lower_difficulty_increases_score():
    hard = _score(competitive_difficulty=90)
    easy = _score(competitive_difficulty=10)
    assert easy > hard


def test_not_visible_scores_higher_than_visible_at_top_position():
    not_visible = _score(domain_visible=False)
    visible_top = _score(domain_visible=True, visibility_position=1)
    assert not_visible > visible_top


def test_visible_lower_rank_scores_higher_than_visible_top_rank():
    visible_top = _score(domain_visible=True, visibility_position=1)
    visible_low = _score(domain_visible=True, visibility_position=5)
    assert visible_low > visible_top


def test_comparison_intent_outscores_navigational_intent_all_else_equal():
    comparison = _score(intent_type="comparison")
    navigational = _score(intent_type="navigational")
    assert comparison > navigational
