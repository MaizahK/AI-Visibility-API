"""End-to-end API tests. TestingConfig forces AI_MOCK_MODE=true, so the full
pipeline runs deterministically without any network/API key dependency.
"""


def _create_profile(client):
    resp = client.post(
        "/api/v1/profiles",
        json={
            "name": "Frase",
            "domain": "frase.io",
            "industry": "SEO Content Tools",
            "description": "AI-powered content briefs",
            "competitors": ["surferseo.com", "clearscope.io"],
        },
    )
    assert resp.status_code == 201
    return resp.get_json()


def test_list_profiles(client):
    _create_profile(client)
    _create_profile(client)
    resp = client.get("/api/v1/profiles")
    assert resp.status_code == 200
    body = resp.get_json()
    assert len(body["profiles"]) == 2
    assert "stats" in body["profiles"][0]


def test_create_profile(client):
    body = _create_profile(client)
    assert body["name"] == "Frase"
    assert body["status"] == "created"
    assert "profile_uuid" in body


def test_create_profile_validation_error(client):
    resp = client.post("/api/v1/profiles", json={"name": "Missing fields"})
    assert resp.status_code == 400
    assert resp.get_json()["error"]["code"] == "validation_error"


def test_get_profile_not_found(client):
    resp = client.get("/api/v1/profiles/does-not-exist")
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "profile_not_found"


def test_full_pipeline_flow(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]

    run_resp = client.post(f"/api/v1/profiles/{profile_uuid}/run")
    assert run_resp.status_code == 200
    run_body = run_resp.get_json()
    assert run_body["status"] == "completed"
    assert run_body["queries_discovered"] >= 10
    assert run_body["queries_scored"] == run_body["queries_discovered"]
    assert len(run_body["top_opportunity_queries"]) <= 3
    assert len(run_body["recommendations"]) >= 1

    profile_resp = client.get(f"/api/v1/profiles/{profile_uuid}")
    stats = profile_resp.get_json()["stats"]
    assert stats["total_queries_discovered"] == run_body["queries_discovered"]
    assert stats["last_run_status"] == "completed"

    queries_resp = client.get(f"/api/v1/profiles/{profile_uuid}/queries?min_score=0&page=1&per_page=5")
    queries_body = queries_resp.get_json()
    assert queries_body["pagination"]["per_page"] == 5
    scores = [q["opportunity_score"] for q in queries_body["queries"]]
    assert scores == sorted(scores, reverse=True)

    recs_resp = client.get(f"/api/v1/profiles/{profile_uuid}/recommendations")
    assert recs_resp.status_code == 200
    assert len(recs_resp.get_json()["recommendations"]) >= 1

    runs_resp = client.get(f"/api/v1/profiles/{profile_uuid}/runs")
    assert runs_resp.status_code == 200
    assert len(runs_resp.get_json()["runs"]) == 1

    query_uuid = queries_body["queries"][0]["query_uuid"]
    assert queries_body["queries"][0]["score_history"] == [queries_body["queries"][0]["opportunity_score"]]

    recheck_resp = client.post(f"/api/v1/queries/{query_uuid}/recheck")
    assert recheck_resp.status_code == 200
    recheck_body = recheck_resp.get_json()
    assert recheck_body["query_uuid"] == query_uuid
    assert len(recheck_body["score_history"]) == 2
    assert recheck_body["score_history"][-1] == recheck_body["opportunity_score"]


def test_recheck_unknown_query_returns_404(client):
    resp = client.post("/api/v1/queries/does-not-exist/recheck")
    assert resp.status_code == 404
    assert resp.get_json()["error"]["code"] == "query_not_found"


def test_queries_status_filter(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]
    client.post(f"/api/v1/profiles/{profile_uuid}/run")

    resp = client.get(f"/api/v1/profiles/{profile_uuid}/queries?status=not_visible")
    body = resp.get_json()
    assert all(q["visibility_status"] == "not_visible" for q in body["queries"])


def test_query_cited_domains_and_share_of_voice_are_consistent(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]
    client.post(f"/api/v1/profiles/{profile_uuid}/run")

    body = client.get(f"/api/v1/profiles/{profile_uuid}/queries?per_page=50").get_json()
    for q in body["queries"]:
        assert isinstance(q["cited_domains"], list)
        if q["domain_visible"]:
            assert profile["domain"] in q["cited_domains"]
            assert q["share_of_voice"] == round(100 / len(q["cited_domains"]))
        else:
            assert q["share_of_voice"] == 0


def test_insights_endpoint_returns_aggregates_without_fabricating_delta_on_first_run(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]
    client.post(f"/api/v1/profiles/{profile_uuid}/run")

    resp = client.get(f"/api/v1/profiles/{profile_uuid}/insights")
    assert resp.status_code == 200
    body = resp.get_json()

    assert body["total_queries"] > 0
    assert body["total_mentions"] <= body["total_queries"]
    assert body["total_visible_volume"] <= body["total_search_volume"]
    assert isinstance(body["top_source_domains"], list)
    assert isinstance(body["top_brand_entities"], list)
    # Every tracked domain (target + competitors) should be represented in share_of_voice,
    # sorted descending, with exactly one entry flagged as "you".
    domains = {row["domain"] for row in body["share_of_voice"]}
    assert domains == {profile["domain"], "surferseo.com", "clearscope.io"}
    pcts = [row["pct"] for row in body["share_of_voice"]]
    assert pcts == sorted(pcts, reverse=True)
    assert sum(1 for row in body["share_of_voice"] if row["is_you"]) == 1
    # Only one completed run exists yet, so there's nothing to compare against.
    assert body["avg_opportunity_score_delta_pct"] is None


def test_insights_delta_is_populated_after_a_second_run(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]
    client.post(f"/api/v1/profiles/{profile_uuid}/run")
    client.post(f"/api/v1/profiles/{profile_uuid}/run")

    body = client.get(f"/api/v1/profiles/{profile_uuid}/insights").get_json()
    assert body["avg_opportunity_score_delta_pct"] is not None


def test_insights_not_found(client):
    resp = client.get("/api/v1/profiles/does-not-exist/insights")
    assert resp.status_code == 404


def test_queries_search_filter(client):
    profile = _create_profile(client)
    profile_uuid = profile["profile_uuid"]
    client.post(f"/api/v1/profiles/{profile_uuid}/run")

    all_queries = client.get(f"/api/v1/profiles/{profile_uuid}/queries?per_page=50").get_json()["queries"]
    needle = all_queries[0]["query_text"][:8]

    resp = client.get(f"/api/v1/profiles/{profile_uuid}/queries?search={needle}")
    body = resp.get_json()
    assert len(body["queries"]) >= 1
    assert all(needle.lower() in q["query_text"].lower() for q in body["queries"])
