from mgctests.checks import ok


def test_tag_list(mgc):
    ok(mgc.run("tag", "list", "--control.limit=5"))


def test_resource_types_list(mgc):
    ok(mgc.run("tag", "resource-types", "list"))
