# AGENTS.md — mgccli-tests

Regras para agentes automatizados (e pessoas) que mexem nesta suíte. Leia o README antes.

## Nunca

- **Rodar contra a MGC real sem pedido explícito.** O alvo padrão é o servidor
  fake local (`--target=fake`); `--target=mgc-real` (ou `TARGET=mgc-real`,
  `make real- REGION=br-se1*`) só quando o dono da conta pedir. Lifecycle na MGC real e
  `sweep --yes` precisam de ok explícito, toda vez.
- **Rodar `mgc auth login`.** O login é do dono da conta.
- **Ler, copiar ou escrever o `~/.config/mgc/**/auth.yaml` fora do `TokenStore`.**
  O refresh token é de uso único: qualquer `mgc` rodado numa cópia do arquivo
  (até `auth access-token --validate`) renova o token e invalida o do usuário.
  Quem grava de volta é só o `TokenStore`, que confere o hash do arquivo e o
  tenant antes. Não grave à mão "para consertar".
- Copiar o `cli.yaml` do usuário para o config isolado (ele pode ter um
  `project` que dá 403).
- Apagar `~/.config/mgc` ou `~/.config/magalu`.
- Imprimir token, API key ou segredo: tudo que vai para relatório passa por
  `mgctests/redact.py`. `mgc --debug` imprime headers.
- Ler ou publicar `.env`, `.secrets`, `bin/` ou `report.html` antigos da raiz.
- Adicionar dependência que não esteja declarada no `pyproject.toml`
  (hoje: pytest, pytest-html). Config é JSON porque não há PyYAML.
- Pôr no repositório (ele é público) endereço interno, caminho de máquina,
  ID de tenant/projeto/recurso, token ou nome de ferramenta interna.

## Sempre

- Rodar com `uv run --frozen pytest ...` e opções na forma `--opcao=valor`
  (com espaço, o pytest toma o valor por pasta de testes).
- Região: sempre `--mgc-region=<região>` (no `make`, `REGION=`); não há padrão
  no código nem no config. Nada de região fixa em teste: use `mgc.region`, e
  para "outra região" a fixture `other_region` (vem de
  `mgctests/regions.py`, que lê as regiões da própria CLI). Zona é
  `f"{mgc.region}-<sufixo do config>"`.
- Novo teste vai em `tests/<produto>/`; o marcador de produto vem da pasta.
  Marque `smoke`, `auth`, `iam`, `lifecycle`, `slow`, `manual`,
  `requires_login` ou `local` quando couber.
- Use as fixtures: `mgc` (config isolado com token), `mgc_fresh` (sem
  auth.yaml), `resources` (registro de limpeza), `names`, `cfg`,
  `other_region`.
- Ciclo de recurso: criar, ler, atualizar (se a CLI tiver), ler, apagar, ler
  (404). Registre com `resources.add_from(kind, result, name=...)` **antes** de
  qualquer assert e `resources.mark_deleted(...)` depois do 404. Tipo novo →
  entrada em `KINDS` (`mgctests/resources.py`) com get, delete, list, console e
  `sweep_order`.
- Recurso mais barato fixado em `config/resources.json`; nada de ID fixo.
- Asserts por `mgctests/checks.py` (`ok`, `ok_json`, `items`, `fails`,
  `has_keys`). Sem depender de ordem entre testes nem de estado global; nada de
  comparar mensagem de erro inteira.
- `mgc.run(...)` já põe `--no-confirm`, `-o json --raw` e `--region` quando
  pedido; sem TTY um prompt sempre falha.
- Caso que depende de segunda pessoa, de recurso externo (domínio, IdP,
  registro externo, imagem pública), de terminal interativo ou que trava a
  limpeza (object lock) leva o marcador `manual`, com uma nota do que precisa;
  sem o que pede, pula dizendo o porquê. `manual` nunca entra na execução padrão.
- Teste que chama ferramenta fora da CLI que não respeita o proxy local (ex.:
  `docker push`) só roda com `--target=mgc-real`; no fake, pare antes da chamada.
- Mudou algo no harness? Rode a suíte inteira contra o fake com `--lifecycle`
  e confira `sobraram: 0`.

## Servidor fake

- Configurado por `MGCTESTS_FAKE_CMD` (modelo com `{addr} {port} {state} {log}`)
  e, opcionalmente, `MGCTESTS_FAKE_STATE`. Sem eles, o alvo fake aborta.
- Travas: uma sonda por binário antes do primeiro teste e, a cada chamada,
  `assert_local_env` (proxy em 127.0.0.1, CA temporária, nenhuma `MGC_*`).
- Falha que é lacuna do fake → `config/fake_gaps.json` (com o motivo), nunca
  `skip` no teste. Falha que é da suíte → conserte a suíte.
- O proxy só encaminha `api.magalu.cloud`; IdP (`auth.magalu.cloud`,
  `id.magalu.com`), Object Storage (S3) e telemetria ficam de fora. Testes de
  `auth tenant/clients/api-key`, `access-token --validate` e buckets só têm
  valor na MGC real.

## Mapa

| Arquivo | Papel |
|---|---|
| `mgctests/plugin.py` | opções, sessão, parametrização por binário, marcadores, relatório |
| `mgctests/cli.py` | `MgcBinary`, `Mgc.run`, `Result`, ambiente do subprocesso |
| `mgctests/fakeproxy.py` | servidor fake + proxy + travas do alvo fake |
| `mgctests/auth.py` | `TokenStore` (semente, writeback seguro) |
| `mgctests/resources.py` | catálogo `KINDS`, ledger, teardown, relatório de sobras |
| `mgctests/sweep.py`, `cleanup.py`, `standalone.py` | `make sweep REGION=br-se1` / `make cleanup REGION=br-se1` |
| `mgctests/wait.py` | polling de estado |
| `config/resources.json` | tipos mais baratos fixados, timeouts (sem região) |
| `mgctests/regions.py` | regiões válidas da CLI, validação de `--mgc-region`, outra região |
| `config/fake_gaps.json` | testes que viram xfail no alvo fake, com o motivo |
| `action.yml` | action usada pelo monorepo da CLI: não quebre o contrato (env `MGC_API_KEY`/`MGC_PATH`, artefato `pytest-results`) |
