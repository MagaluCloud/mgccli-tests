"""Repositorios, imagens e scans do Container Registry: so existem depois de um
`docker push`, que esta fora da CLI. O teste usa o docker local com uma imagem
minima (FROM scratch + um arquivo, construida aqui, sem baixar nada) e limpa
imagem, repositorio, registry e a imagem local no fim.

So roda com --target=mgc-real: o daemon do docker nao usa o proxy local da
suite, entao no alvo fake o push iria para o registro real. No fake o teste
para ANTES de chamar o docker.

Precisa: docker com daemon acessivel ao usuario. O login do docker fica num
DOCKER_CONFIG temporario (o ~/.docker do usuario nao muda)."""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest

from mgctests import settings
from mgctests.checks import gone, has_keys, items, ok
from mgctests.fakeproxy import TARGET_REAL
from mgctests.wait import wait_for, wait_gone

pytestmark = [pytest.mark.lifecycle, pytest.mark.slow]

C = settings.product("container_registry")
T = settings.timeout("container_registry")
TERMINAL_SCAN = {"completed", "failed", "stopped", "canceled", "cancelled", "error"}


def cr(mgc, *a):
    return mgc.run("container-registry", *a, region=True)


class Docker:
    def __init__(self, config_dir: Path):
        self.env = {"DOCKER_CONFIG": str(config_dir), "HOME": os.environ.get("HOME", "/tmp"),
                    "PATH": "/usr/local/bin:/usr/bin:/bin"}

    def __call__(self, *args: str, stdin: str | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
        return subprocess.run(["docker", *args], input=stdin, capture_output=True, text=True,
                              env=self.env, timeout=timeout)


def _require_real_and_docker(mgc_session) -> None:
    if mgc_session.target != TARGET_REAL:
        pytest.xfail("lacuna do servidor fake: nao serve a API de registro do docker; o push iria para "
                     "o registro real (o daemon do docker ignora o proxy local)")
    if not shutil.which("docker"):
        pytest.skip("docker nao instalado")
    if subprocess.run(["docker", "info"], capture_output=True, timeout=60).returncode != 0:
        pytest.skip("daemon do docker inacessivel para este usuario")


def test_image_push_scan_and_delete(mgc, mgc_session, resources, names, tmp_path):
    _require_real_and_docker(mgc_session)
    docker = Docker(tmp_path / "docker-config")
    host = C["docker_host"].format(region=mgc.region)

    # registry efemero
    reg_name = names.alnum("cr")
    reg = resources.add_from("registry", cr(mgc, "registries", "create", f"--name={reg_name}"), name=reg_name)

    # login do docker com as credenciais do registry (senha so via stdin, nunca no relatorio)
    creds = cr(mgc, "credentials", "get")
    assert creds.ok, f"credentials get falhou (rc={creds.rc}): {creds.stderr[:300]}"
    user, password = creds.json["username"], creds.json["password"]
    login = docker("login", host, "-u", user, "--password-stdin", stdin=password)
    assert login.returncode == 0, f"docker login falhou: {login.stderr[:300]}"

    # imagem minima construida localmente
    repo_name = names.alnum("repo")
    ref = f"{host}/{reg_name}/{repo_name}:t1"
    ctx = tmp_path / "img"
    ctx.mkdir()
    (ctx / "hello.txt").write_text("mgccli-tests\n")
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY hello.txt /hello.txt\n")
    try:
        built = docker("build", "-t", ref, str(ctx))
        assert built.returncode == 0, built.stderr[-800:]
        pushed = docker("push", ref)
        assert pushed.returncode == 0, pushed.stderr[-800:]

        # repositorio criado pelo push (registra para a limpeza)
        repos = wait_for(lambda: cr(mgc, "repositories", "list", reg.id, f"--name={repo_name}"),
                         until=lambda r: r.ok and any(x.get("name") == repo_name for x in items(r, "results")),
                         timeout=T, what="repositorio apos push")
        repo_row = next(x for x in items(repos, "results") if x.get("name") == repo_name)
        repo = resources.add("cr_repository", repo_row["id"], name=repo_name, parent=reg.id)
        got = ok(cr(mgc, "repositories", "get", reg.id, repo.id))
        has_keys(got, "id", "name")
        assert got["name"] == repo_name

        # imagens: listar, ler por tag
        imgs = items(cr(mgc, "images", "list", reg.id, repo.id), "results")
        assert imgs, "images list vazio apos push"
        img = ok(cr(mgc, "images", "get", reg.id, repo.id, "t1"))
        has_keys(img, "digest", "tags")
        assert "t1" in img["tags"]
        digest = img["digest"]

        # scans: agendar, listar, ler, vulnerabilidades, parar
        sched = ok(cr(mgc, "images", "scans", "schedule", reg.id, repo.id, digest))
        scans = wait_for(lambda: cr(mgc, "images", "scans", "list", reg.id, repo.id, digest),
                         until=lambda r: r.ok and bool(items(r, "results")), timeout=T, what="scan listado")
        scan_id = (sched.get("id") if isinstance(sched, dict) else None) or items(scans, "results")[0]["id"]
        scan = ok(cr(mgc, "scans", "get", scan_id))
        has_keys(scan, "id", "status")
        ok(cr(mgc, "scans", "vulnerabilities", scan_id))
        stop = cr(mgc, "scans", "stop", scan_id)
        if not stop.ok:  # o scan de uma imagem tao pequena pode terminar antes do stop
            status = str(ok(cr(mgc, "scans", "get", scan_id)).get("status", "")).lower()
            assert status in TERMINAL_SCAN, f"scans stop falhou com scan em {status!r}\n{stop.why()}"

        # apagar imagem, repositorio e registry, conferindo cada um
        ok(cr(mgc, "images", "delete", reg.id, repo.id, digest, "--no-confirm"))
        wait_for(lambda: cr(mgc, "images", "list", reg.id, repo.id),
                 until=lambda r: (r.ok and not any(i.get("digest") == digest for i in items(r, "results"))) or r.not_found,
                 timeout=T, what="imagem apagada")
        ok(cr(mgc, "repositories", "delete", reg.id, repo.id, "--no-confirm"))
        wait_gone(lambda: cr(mgc, "repositories", "get", reg.id, repo.id), timeout=T, what="repositorio apagado")
        resources.mark_deleted(repo)
    finally:
        docker("rmi", "-f", ref)
        docker("logout", host)

    ok(cr(mgc, "registries", "delete", reg.id, "--no-confirm"))
    wait_gone(lambda: cr(mgc, "registries", "get", reg.id), timeout=T, what="registry apagado")
    gone(cr(mgc, "registries", "get", reg.id))
    resources.mark_deleted(reg)
