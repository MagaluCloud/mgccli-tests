import pytest

from mgctests.checks import has_keys, items


@pytest.mark.smoke
def test_events_list(mgc):
    events = items(mgc.run("audit", "events", "list", "--control.limit=5", region=True), "results")
    assert len(events) <= 5


@pytest.mark.smoke
def test_event_types_list(mgc):
    types = items(mgc.run("audit", "event-types", "list", "--control.limit=5", region=True), "results")
    assert len(types) <= 5
    for t in types:
        has_keys(t, "type")
