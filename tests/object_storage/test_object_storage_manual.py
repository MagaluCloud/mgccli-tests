"""Object Storage: casos MANUAIS (decisao).
- api-key select: interativo, rode com `-s` num terminal.
- object lock (bucket e objeto): trava exclusao; o teste usa o menor prazo e
  espera ele vencer antes de apagar. O bucket pode ficar preso se o teste cair no
  meio: confira o relatorio de sobras."""

from __future__ import annotations

import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from mgctests.checks import ok

pytestmark = [pytest.mark.manual]

LOCK_SECONDS = 90


def os_(mgc, *a, region=True):
    return mgc.run("object-storage", *a, region=region)


def test_api_key_select(mgc):
    if not sys.stdin.isatty():
        pytest.skip("interativo: rode com -s num terminal")
    assert mgc.interactive("object-storage", "api-key", "select") == 0
    ok(os_(mgc, "api-key", "current", region=False))


@pytest.mark.lifecycle
@pytest.mark.slow
def test_object_lock_bucket_and_object(os_mgc, resources, names, tmp_path):
    """bucket com versionamento -> object-lock set (1 dia) -> get -> unset -> get;
    objeto -> object-lock set (+90 s) -> get -> espera vencer -> apaga tudo."""
    mgc = os_mgc
    name = names.name("lock")
    r = os_(mgc, "buckets", "create", name, "--enable-versioning")
    assert r.ok, r.why()
    bucket = resources.add("bucket", name, name=name)

    ok(os_(mgc, "buckets", "object-lock", "set", name, "--days=1"))
    assert "1" in str(ok(os_(mgc, "buckets", "object-lock", "get", name)))
    ok(os_(mgc, "buckets", "object-lock", "unset", name))

    src = tmp_path / "lock.txt"
    src.write_text("mgccli-tests\n")
    dst = f"{name}/lock.txt"
    ok(os_(mgc, "objects", "upload", str(src), dst))
    until = datetime.now(timezone.utc) + timedelta(seconds=LOCK_SECONDS)
    ok(os_(mgc, "objects", "object-lock", "set", dst, f"--retain-until-date={until.strftime('%Y-%m-%dT%H:%M:%SZ')}"))
    assert ok(os_(mgc, "objects", "object-lock", "get", dst))

    time.sleep(LOCK_SECONDS + 15)
    ok(os_(mgc, "buckets", "delete", name, "--recursive", "--no-confirm"))
    resources.mark_deleted(bucket)
