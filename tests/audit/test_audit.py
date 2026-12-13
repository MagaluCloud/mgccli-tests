from mgctests.checks import items


def test_events_list(mgc):
    events = items(mgc.run("audit", "events", "list", "--control.limit=5", region=True), "results")
    assert len(events) <= 5
