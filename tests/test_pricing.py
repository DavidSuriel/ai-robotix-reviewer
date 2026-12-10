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
