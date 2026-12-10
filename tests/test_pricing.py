import json
from types import SimpleNamespace

import pytest

from src.core.pricing import cost_usd, load_pricing, price_for, usage_from_metadata
from src.core.schemas import Usage


@pytest.fixture
def pricing(tmp_path):
    p = tmp_path / "pricing.json"
    p.write_text(json.dumps({
        "_source": "test",
        "m": {"input_per_1m": 1.0, "cached_input_per_1m": 0.1, "output_per_1m": 10.0},
    }))
    return load_pricing(p)


def test_load_skips_metadata_keys(pricing):
    assert list(pricing) == ["m"]


def test_price_for_accepts_models_prefix(pricing):
    assert price_for("models/m", pricing).output_per_1m == 10.0
    with pytest.raises(KeyError):
        price_for("otro", pricing)


def test_cost_separates_cached_and_counts_thoughts(pricing):
    u = Usage(prompt_tokens=1_000_000, cached_tokens=400_000, output_tokens=50_000, thoughts_tokens=50_000)
    # 600k*1 + 400k*0.1 + 100k*10 = 0.6 + 0.04 + 1.0
    assert cost_usd(u, pricing["m"]) == pytest.approx(1.64)


def test_usage_from_metadata_handles_none_fields():
    meta = SimpleNamespace(prompt_token_count=10, cached_content_token_count=None,
                           candidates_token_count=5, thoughts_token_count=None)
    assert usage_from_metadata(meta) == Usage(prompt_tokens=10, output_tokens=5)
    assert usage_from_metadata(None) == Usage()


def test_repo_pricing_file_is_valid():
    assert load_pricing()  # config/pricing.json real


def test_model_key_must_match_exactly(pricing):
    # Un nombre parecido no puede caer en otra tarifa ni devolver costo 0.
    for wrong in ("M", "m-lite", "m ", "gemini-3.5-flash"):
        with pytest.raises(KeyError):
            price_for(wrong, pricing)


def test_repo_pricing_has_default_model_with_official_rates():
    import review

    p = price_for(review.DEFAULT_MODEL, load_pricing())
    assert review.DEFAULT_MODEL == "gemini-3.5-flash-lite"
    assert (p.input_per_1m, p.cached_input_per_1m, p.output_per_1m) == (0.30, 0.03, 2.50)
    assert "gemini-3.5-flash" not in load_pricing()  # sin tarifas de terceros


def test_thoughts_billed_as_output_with_real_rates():
    p = price_for("gemini-3.5-flash-lite", load_pricing())
    u = Usage(prompt_tokens=1_000_000, cached_tokens=0, output_tokens=0, thoughts_tokens=1_000_000)
    assert cost_usd(u, p) == pytest.approx(0.30 + 2.50)


def test_unknown_model_fails_before_any_call(monkeypatch, tmp_path):
    import asyncio

    import review

    called = []
    monkeypatch.setattr(review, "make_client", lambda: called.append(1))
    args = review.parse_args([str(tmp_path), "--out", str(tmp_path), "--model", "gemini-inexistente"])
    with pytest.raises(KeyError):
        asyncio.run(review.main_async(args))
    assert not called
