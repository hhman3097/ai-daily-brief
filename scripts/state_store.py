#!/usr/bin/env python3
"""
Cross-day dedup state store for AI Daily Brief.

Tracks recent events across pipeline runs to prevent the same news
story appearing on consecutive days. Stores normalized event data
in reports/state/recent_events.json with configurable retention.

Usage:
  from state_store import StateStore
  store = StateStore(state_days=7)
  store.load()
  results = store.check_items(ranked_items)
  store.save(top_items, all_items)

Degraded mode: if state file can't be read/written, operates as pass-through.
"""
import os
import re
import json
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Optional

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_DIR = os.path.join(SKILL_DIR, "reports", "state")
STATE_FILE = os.path.join(STATE_DIR, "recent_events.json")
_DEFAULT_RETENTION_DAYS = 7


def _normalize_title(title: str) -> str:
    """Normalize a title for dedup comparison."""
    t = title.lower().strip()
    # Remove common prefixes
    for prefix in ["breaking:", "exclusive:", "update:", "just in:"]:
        if t.startswith(prefix):
            t = t[len(prefix):].strip()
    # Normalize whitespace and punctuation
    t = re.sub(r'[^\w\s]', ' ', t)
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def _make_event_key(title: str, url: str = "") -> str:
    """Generate a stable event key from title + domain."""
    normalized = _normalize_title(title)
    # Extract domain from URL
    domain = ""
    if url:
        from urllib.parse import urlparse
        try:
            domain = urlparse(url).netloc.lower()
            if domain.startswith("www."):
                domain = domain[4:]
        except Exception:
            pass

    # Use first 4 significant words + domain as key
    words = [w for w in normalized.split() if len(w) > 2][:4]
    key_text = " ".join(words)
    key_input = f"{key_text}|{domain}"
    return hashlib.sha256(key_input.encode()).hexdigest()[:16]


class StateStore:
    """Persistent cross-day event state."""

    def __init__(self, state_days: int = _DEFAULT_RETENTION_DAYS):
        self.state_days = state_days
        self.events: list[dict] = []
        self._loaded = False

    def load(self) -> None:
        """Load state from disk. Non-blocking — degrades gracefully."""
        try:
            if os.path.exists(STATE_FILE):
                with open(STATE_FILE) as f:
                    data = json.load(f)
                self.events = data.get("events", [])
                self._loaded = True
        except (json.JSONDecodeError, OSError, PermissionError) as e:
            print(f"[state_store] Warning: could not load state: {e}", file=__import__('sys').stderr)
            self.events = []
            self._loaded = True  # Mark as loaded to avoid repeated errors

    def save(self, top_items: list[dict] = None, all_items: list[dict] = None) -> None:
        """Save current events to disk. Creates state dir if needed."""
        try:
            os.makedirs(STATE_DIR, exist_ok=True)

            today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
            cutoff = (datetime.now(timezone.utc) - timedelta(days=self.state_days)).strftime("%Y-%m-%d")

            # Add new events from today's items
            items = (top_items or []) + (all_items or [])
            seen_keys = set()
            for item in items:
                title = item.get("title", "")
                url = item.get("url", "")
                event_key = _make_event_key(title, url)

                if event_key in seen_keys:
                    continue
                seen_keys.add(event_key)

                # Check if event already exists
                existing = None
                for e in self.events:
                    if e.get("event_key") == event_key:
                        existing = e
                        break

                if existing:
                    existing["last_seen"] = today
                    if item.get("source") not in (existing.get("sources") or []):
                        existing.setdefault("sources", []).append(item.get("source", ""))
                else:
                    self.events.append({
                        "event_key": event_key,
                        "normalized_title": _normalize_title(title),
                        "primary_url": url,
                        "title": title[:200],
                        "first_seen": today,
                        "last_seen": today,
                        "sources": [item.get("source", "")],
                    })

            # Prune old events
            self.events = [e for e in self.events if e.get("last_seen", "") >= cutoff]

            # Limit to reasonable size
            if len(self.events) > 500:
                self.events = self.events[-500:]

            with open(STATE_FILE, "w") as f:
                json.dump({
                    "updated": today,
                    "retention_days": self.state_days,
                    "event_count": len(self.events),
                    "events": self.events,
                }, f, ensure_ascii=False, indent=2)

        except (OSError, PermissionError, TypeError) as e:
            print(f"[state_store] Warning: could not save state: {e}", file=__import__('sys').stderr)

    def check_item(self, item: dict) -> dict:
        """Check if an item is a repeat of a previously seen event.
        Returns dict with:
          - is_repeat: bool
          - is_update: bool (significant follow-up to previous event)
          - matched_event: matched event dict or None
        """
        title = item.get("title", "")
        url = item.get("url", "")
        event_key = _make_event_key(title, url)
        normalized = _normalize_title(title)

        for event in self.events:
            # Exact event key match
            if event.get("event_key") == event_key:
                return {"is_repeat": True, "is_update": True,
                        "matched_event": event, "match_type": "exact_key"}

            # Normalized title similarity
            ev_title = event.get("normalized_title", "")
            if len(normalized) > 30 and len(ev_title) > 30:
                from difflib import SequenceMatcher
                ratio = SequenceMatcher(None, normalized, ev_title).ratio()
                if ratio > 0.80:
                    return {"is_repeat": True, "is_update": False,
                            "matched_event": event, "match_type": f"similar_title_{ratio:.2f}"}

        return {"is_repeat": False, "is_update": False, "matched_event": None, "match_type": "none"}

    def check_items(self, items: list[dict]) -> dict:
        """Batch check items against state. Returns aggregate stats."""
        repeats = []
        updates = []
        for item in items:
            result = self.check_item(item)
            if result["is_update"]:
                updates.append({"item": item, "matched": result["matched_event"]})
            elif result["is_repeat"]:
                repeats.append({"item": item, "matched": result["matched_event"]})

        return {
            "total_checked": len(items),
            "repeats": repeats,
            "repeats_count": len(repeats),
            "updates": updates,
            "updates_count": len(updates),
            "events_in_store": len(self.events),
        }


# Top-level convenience
def load_state(state_days: int = _DEFAULT_RETENTION_DAYS) -> StateStore:
    store = StateStore(state_days=state_days)
    store.load()
    return store


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Cross-day event state store")
    p.add_argument("--check", help="Check a JSON file of items against state")
    p.add_argument("--save", help="Save items from a JSON file to state")
    p.add_argument("--state-days", type=int, default=_DEFAULT_RETENTION_DAYS)
    p.add_argument("--list", action="store_true", help="List current state")
    p.add_argument("--clear", action="store_true", help="Clear all state")
    args = p.parse_args()

    if args.clear:
        try:
            os.remove(STATE_FILE)
            print("State cleared.")
        except FileNotFoundError:
            print("No state file to clear.")
    elif args.list:
        store = load_state(args.state_days)
        print(json.dumps({
            "events_count": len(store.events),
            "events": store.events,
        }, ensure_ascii=False, indent=2))
    elif args.check:
        store = load_state(args.state_days)
        with open(args.check) as f:
            items = json.load(f)
        results = store.check_items(items)
        print(json.dumps({
            "total": results["total_checked"],
            "repeats": results["repeats_count"],
            "updates": results["updates_count"],
        }, ensure_ascii=False, indent=2))
    elif args.save:
        store = load_state(args.state_days)
        with open(args.save) as f:
            items = json.load(f)
        store.save(items, items)
        print(f"Saved {len(items)} items to state.")
    else:
        p.print_help()
