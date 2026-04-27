#!/usr/bin/env python3
"""Tests for noise_filter module."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

from noise_filter import filter_items


def _make_item(**overrides) -> dict:
    base = {
        "title": "GPT-5 brings major improvements to reasoning and coding",
        "description": "OpenAI released GPT-5 with significant improvements in reasoning, coding, and multimodal understanding, setting new benchmarks across multiple evaluations.",
        "url": "https://example.com/gpt5-announcement",
        "source": "OpenAI Blog",
        "source_level": "S",
        "source_type": "official",
        "body_quality": "full",
        "hit_high_priority": False,
        "supporting_sources": [],
    }
    base.update(overrides)
    return base


def test_hard_negative_keywords_filtered():
    items = [_make_item(title="iPad Pro gets new M4 chip for faster performance")]
    kept, dropped = filter_items(items)
    assert len(kept) == 0
    assert len(dropped) == 1
    assert dropped[0]["reason"].startswith("hard_negative")


def test_non_ai_content_filtered():
    items = [_make_item(
        title="Regular software update improves battery life on laptops",
        description="A routine software update for laptops improves battery management and thermal efficiency across multiple device families.",
    )]
    kept, dropped = filter_items(items)
    assert len(kept) == 0
    assert dropped[0]["reason"] == "no_ai_relevance"


def test_ai_articles_pass_through():
    items = [
        _make_item(title="New GPT-5 model released with improved reasoning"),
        _make_item(title="DeepSeek V3 achieves new coding benchmarks"),
        _make_item(title="Anthropic Claude gets agentic capabilities for multi-step tasks"),
    ]
    kept, dropped = filter_items(items)
    assert len(kept) == 3
    assert len(dropped) == 0


def test_body_quality_none_filtered():
    items = [_make_item(body_quality="none")]
    kept, dropped = filter_items(items)
    assert len(kept) == 0
    assert dropped[0]["reason"] == "body_quality_none"


def test_thin_title_only_filtered():
    desc = "AI update with short description text here now"
    assert 40 <= len(desc) < 50
    items = [_make_item(
        body_quality="title_only",
        description=desc,
    )]
    kept, dropped = filter_items(items)
    assert len(kept) == 0
    assert dropped[0]["reason"] == "body_quality_title_only_thin"


def test_title_only_with_high_priority_passes():
    items = [_make_item(
        body_quality="title_only",
        description="Short",
        hit_high_priority=True,
    )]
    kept, dropped = filter_items(items)
    assert len(kept) == 1


def test_weak_titles_filtered():
    items = [_make_item(
        title="This week in AI: a slow news roundup",
        description="Not much happened this week in the AI world. A brief recap of minor updates and slow news days in machine learning.",
    )]
    kept, dropped = filter_items(items)
    assert len(kept) == 0
    assert dropped[0]["reason"] == "weak_title_meta_commentary"


def test_filter_items_returns_both_lists():
    items = [
        _make_item(title="GPT-5 released with major improvements"),
        _make_item(title="iPad Pro launch event"),
    ]
    kept, dropped = filter_items(items)
    assert isinstance(kept, list)
    assert isinstance(dropped, list)
    assert len(kept) + len(dropped) == 2
    for d in dropped:
        assert "title" in d
        assert "reason" in d


if __name__ == "__main__":
    import pytest
    sys.exit(pytest.main([__file__, "-v"]))