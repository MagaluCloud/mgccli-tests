"""VM: casos MANUAIS (decisao). Cada teste diz o que precisa e pula explicando.
- imagem custom: MGCTESTS_VM_CUSTOM_IMAGE_URL (URL publica de uma imagem qcow2/raw x86_64)
- senha do Windows: MGCTESTS_VM_WINDOWS_ID (ID de uma VM Windows ja existente)"""

from __future__ import annotations

import os

import pytest

from mgctests import settings
from mgctests.checks import ok
from mgctests.wait import wait_gone, wait_ready

pytestmark = [pytest.mark.manual]
T = settings.timeout("virtual_machine")


def vm(mgc, *a):
    return mgc.run("virtual-machine", *a, region=True)


@pytest.mark.lifecycle
@pytest.mark.slow
def test_custom_image_lifecycle(mgc, resources, names):
    """images custom create -> get -> update -> get -> delete -> get 404."""
    url = os.environ.get("MGCTESTS_VM_CUSTOM_IMAGE_URL")
    if not url:
        pytest.skip("defina MGCTESTS_VM_CUSTOM_IMAGE_URL com a URL publica de uma imagem x86_64")
    name = names.name("img")
    created = ok(vm(mgc, "images", "custom", "create", f"--name={name}", f"--url={url}",
                    "--architecture=x86/64", "--license=unlicensed", "--platform=linux"))
    image_id = created["id"]
    img = resources.add("vm_custom_image", image_id, name=name)
    try:
        got = wait_ready(lambda: vm(mgc, "images", "custom", "get", image_id), timeout=T, what="imagem custom pronta").json
        assert got["name"] == name
        ok(vm(mgc, "images", "custom", "update", image_id, "--description=mgccli-tests"))
        assert ok(vm(mgc, "images", "custom", "get", image_id)).get("description") == "mgccli-tests"
    finally:
        ok(vm(mgc, "images", "custom", "delete", image_id, "--no-confirm"))
    wait_gone(lambda: vm(mgc, "images", "custom", "get", image_id), timeout=T, what="imagem custom apagada")
    resources.mark_deleted(img)


def test_windows_password(mgc):
    instance_id = os.environ.get("MGCTESTS_VM_WINDOWS_ID")
    if not instance_id:
        pytest.skip("defina MGCTESTS_VM_WINDOWS_ID com o ID de uma VM Windows (a suite nao cria Windows)")
    r = vm(mgc, "instances", "password", instance_id)
    assert r.ok, r.stderr[:300]  # nao imprime a senha
    assert r.stdout.strip(), "password vazio"
