"""Tests for api.presets CRUD round-trip in a tmp dir."""

import pytest

from api.presets import (
    delete_preset,
    get_preset,
    list_presets,
    save_preset,
)


def _sample(name="my_preset"):
    return {
        "name": name,
        "strategy": "vwap_reclaim",
        "timeframe": "1h",
        "date_range": {"days": 365},
        "params": {"band_mult": 2.0, "direction": "both"},
    }


def test_save_and_get_round_trip(tmp_path):
    base = str(tmp_path)
    saved = save_preset(_sample(), base)
    assert saved["name"] == "my_preset"
    got = get_preset("my_preset", base)
    assert got == _sample()


def test_list_presets(tmp_path):
    base = str(tmp_path)
    save_preset(_sample("a"), base)
    save_preset(_sample("b"), base)
    names = sorted(p["name"] for p in list_presets(base))
    assert names == ["a", "b"]


def test_delete_preset(tmp_path):
    base = str(tmp_path)
    save_preset(_sample("gone"), base)
    assert delete_preset("gone", base) is True
    assert get_preset("gone", base) is None
    # deleting again is a no-op False
    assert delete_preset("gone", base) is False


def test_get_missing_returns_none(tmp_path):
    assert get_preset("nope", str(tmp_path)) is None


def test_list_empty_dir(tmp_path):
    assert list_presets(str(tmp_path)) == []
