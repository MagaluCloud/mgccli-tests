# mgccli-tests

Testes de ponta a ponta da CLI da Magalu Cloud (`mgc`), em Python + pytest.

- Roda **vários binários** de uma vez (`--mgc-bin` aceita uma lista); a versão de
  cada um aparece no nome do teste e numa coluna do relatório HTML.
- **Alvo padrão: um servidor fake local** (não incluído neste repositório;
  veja [Alvo](#alvo-servidor-fake-padrão--mgc-real)). Nada sai para a MGC real e
  o token do `mgc auth login` nem é lido. A MGC real só com `--target=mgc-real`
  explícito.
- Autenticação padrão: o token do `mgc auth login` local. Modo API key opcional.
- Cada teste roda com **config isolado** (um `XDG_CONFIG_HOME` temporário): o
  `~/.config/mgc` do usuário nunca é alterado, exceto as linhas de token quando a
  CLI renova o login (veja [Token](#token-do-login)).
- Recursos criados são registrados **no instante do create**, apagados em ordem
  inversa com retry, e o que sobrar vira relatório com comando de delete e onde
  achar no console.

## Instalação

```bash
uv sync --frozen
```

Precisa de Python 3.10+, `uv`, `openssl` e, para o alvo fake, de um servidor
fake da API configurado em `MGCTESTS_FAKE_CMD` (veja abaixo).

## Uso rápido

A região é **obrigatória e sem padrão**: quem roda escolhe com `REGION=` no
`make` (vira `--mgc-region=`). Vale qualquer região que a CLI aceite
(`mgc config get-schema region`: hoje `br-se1` e `br-ne1`); outra coisa aborta
antes do primeiro teste. Testes que precisam de "outra região" (cópia de
snapshot de VM, troca de endpoint) usam a primeira região da CLI diferente da
escolhida.

```bash
make test REGION=br-se1                                           # tudo (menos manual), contra o fake
make test REGION=br-se1 MGC_BIN="/usr/bin/mgc /opt/mgc-outra/mgc" # vários binários
make smoke REGION=br-se1                                        # só smoke
make test-network REGION=br-se1                                 # um produto (test-<pasta>)
make lifecycle REGION=br-se1                                    # cria/apaga recursos (no fake: livre)
make read REGION=br-se1 TARGET=mgc-real                         # só leitura na MGC real
```

Direto pelo pytest (use `--opção=valor`: com espaço o pytest toma o caminho do
binário como diretório de testes):

```bash
uv run pytest --mgc-region=br-se1 --mgc-bin=/usr/bin/mgc,/opt/mgc-outra/mgc -m "smoke or auth"
uv run pytest --target=mgc-real --mgc-region=br-ne1 --mgc-bin=/usr/bin/mgc -m smoke
```

## Alvo: servidor fake (padrão) × MGC real

```
mgc --(HTTPS_PROXY)--> proxy local --(HTTP)--> servidor fake local
```

O servidor fake não faz parte deste repositório. Configure o comando que o sobe:

```bash
export MGCTESTS_FAKE_CMD='/caminho/servidor-fake --listen {addr} --state {state} --log {log}'
export MGCTESTS_FAKE_STATE=/caminho/estado-inicial   # opcional: copiado para {state}
```

Placeholders: `{addr}` (`127.0.0.1:<porta>`), `{port}`, `{state}` (diretório
temporário, apagado ao fim) e `{log}`.

`mgctests/fakeproxy.py` sobe o servidor e um proxy HTTPS local que termina o TLS
de `api.magalu.cloud` com uma CA temporária e encaminha o path inteiro
(`/br-se1/compute/v1/...`). Qualquer outro host (IdP, telemetria) é recusado e
contado.

Travas do alvo fake (abortam a execução):

1. Antes do primeiro teste, uma sonda (`mgc profile ssh-keys list`) por binário
   tem de chegar ao servidor fake pelo proxy. Se não chegar: `ABORTADO`.
2. Toda chamada confere o ambiente do processo: `HTTPS_PROXY` em 127.0.0.1,
   `NO_PROXY` vazio, `SSL_CERT_FILE` só com a CA temporária (um host real não
   validaria) e nenhuma `MGC_*`. Se algo falhar, a chamada não é feita.

Testes que falham no fake por **lacuna do fake** (rota que ele não tem, IdP,
regra de negócio que ele não simula) estão em `config/fake_gaps.json` e viram
`xfail` só no alvo fake.

Para rodar outra coisa contra o fake:

```bash
uv run python -m mgctests.fakeproxy --logs /tmp/fake-logs -- <comando>
```

## Marcadores

| Marcador | O que é | Padrão |
|---|---|---|
| `smoke` | verificação rápida de que a CLI e a API respondem | todos os binários |
| `auth` | `mgc auth` e a árvore `iam` | todos os binários |
| `iam` | `mgc iam` | |
| `lifecycle` | cria/altera/apaga recursos | **desligado**; `--lifecycle` liga; só no binário principal (`--lifecycle-all-bins` muda) |
| `slow` | lifecycle demorado (VM, DBaaS, K8s, LB) | |
| `manual` | depende de algo externo (ex.: DNS da federação IAM) | **fora** do run padrão; só com `-m manual` |
| `requires_login` | precisa do token do `mgc auth login` | pulado em `--mgc-auth=api-key` |
| `local` | não fala com nenhuma API | |
| um por produto | `cli`, `config`, `workspace`, `auth`, `iam`, `profile`, `network`, `block_storage`, `virtual_machine`, `dbaas`, `kubernetes`, `load_balancer`, `object_storage`, `container_registry`, `audit`, `tag`, `regression` | posto automaticamente pela pasta |

## Opções

| Opção | Padrão | |
|---|---|---|
| `--mgc-bin` | `$MGC_PATH` ou `mgc` | repetível ou separada por vírgula; o primeiro é o principal |
| `--target` | `fake` (`MGCTESTS_TARGET`) | `fake` ou `mgc-real` |
| `--mgc-auth` | `login` (`MGCTESTS_AUTH`) | `login` ou `api-key` |
| `--mgc-api-key` | `$MGC_API_KEY` | só no modo `api-key`; no fake vira uma chave falsa |
| `--mgc-region` | **nenhum (obrigatória)** | `br-se1`, `br-ne1`...: validada contra `mgc config get-schema region`; no `make`, `REGION=` |
| `--mgc-workspace` | o atual do usuário | de onde vem o token |
| `--lifecycle` / `--lifecycle-all-bins` | desligado | |
| `--no-token-writeback` | | não devolve o token renovado ao auth.yaml |
| `--run-id`, `--reports-dir` | `AAMMDDhhmm-xxxx`, `reports` | |
| `--iam-domain` | | testes `manual` de federação |

## Recursos efêmeros

Nome: `mgccli-test-<run-id>-<sufixo>-<4hex>` (registries: só alfanumérico).
Ciclo: create → read → update → read → delete → read esperando "não encontrado".
Dependências fazem parte do ciclo e são apagadas em ordem inversa.

Os tipos mais baratos de cada produto estão fixados em `config/resources.json`
(levantados só por listagem, com a data). Os testes de leitura avisam se um tipo
fixado sumiu do catálogo.

Cada execução grava em `reports/<run-id>/` (e `reports/latest`):

- `report.html` — relatório com a versão de cada binário;
- `resources.jsonl` — ledger: uma linha por create/delete, gravada na hora;
- `leftovers.md` / `.json` — o que sobrou: tipo, ID, região, tenant, erro,
  comando de delete e onde no console;
- `fake-access.log` — no alvo fake, o log do servidor fake.

Limpeza:

```bash
make cleanup REGION=br-se1                        # apaga o que sobrou do reports/latest (pelo ledger)
make cleanup REGION=br-se1 RUN=reports/<run-id>
make sweep REGION="br-se1 br-ne1"                # LISTA tudo com o prefixo mgccli-test- nas regiões dadas (não apaga)
make sweep REGION=br-se1 SWEEP_ARGS=--yes         # apaga
```

`cleanup` e `sweep` também usam o fake por padrão; na MGC real passe
`TARGET=mgc-real`.

## Token do login

O refresh token do login é **de uso único**: quando a CLI renova o login numa
cópia, o token do arquivo original morre. Por isso a suíte:

1. copia o `auth.yaml` do usuário para uma semente privada temporária;
2. instala a semente no config isolado de cada teste;
3. se um teste renovou o token, a renovação vira a nova semente e **só as
   linhas `access_token` e `refresh_token`** do `auth.yaml` do usuário são
   atualizadas (escrita atômica, 0600). Isso para se o arquivo do usuário mudar
   por fora durante a execução ou se o tenant do token for outro.

`--no-token-writeback` desliga o passo 3 (aí o login local pode ficar inválido).
No alvo fake nada disso acontece: o token é falso e o arquivo do usuário não é lido.

## MGC real

Depois de um `mgc auth login` feito pelo dono da conta (a suíte nunca faz login):

```bash
make real-read REGION=br-se1 MGC_BIN="/usr/bin/mgc /opt/mgc-outra/mgc"   # só leitura
make real-lifecycle REGION=br-se1 MGC_BIN="/usr/bin/mgc"                 # cria e apaga recursos
make cleanup REGION=br-se1 TARGET=mgc-real
```

## GitHub Action (`action.yml`)

Usada pelo monorepo `magalu` (`uses: MagaluCloud/mgccli-tests@main`). Contrato
mantido: `MGC_API_KEY` e `MGC_PATH` obrigatórias, mais o input `region`
(obrigatório, sem padrão); artefato `pytest-results` com
`pytest_output.txt` e `report.html`. Roda com `--target=mgc-real
--mgc-auth=api-key`. Novos inputs: `markers` (padrão `not manual and not slow`) e
`lifecycle` (padrão `'true'`, como antes). `MGC_OBJ_KEY_ID/SECRET` deixaram de ser
obrigatórias. Caminhos antigos em `pytest-args` (`tests/test_vm.py`) não existem
mais: use `-m virtual_machine` ou `tests/virtual_machine`.

## Estrutura

```
config/resources.json   tipos fixados, timeouts (sem região: vem de --mgc-region)
config/fake_gaps.json   lacunas conhecidas do servidor fake (xfail só no fake)
mgctests/               harness: plugin pytest, runner da CLI, auth, ledger,
                        fakeproxy, sweep, cleanup
tests/<produto>/        um diretório por produto
```
