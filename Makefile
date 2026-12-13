# mgccli-tests — atalhos. Veja README.md.
#
# ALVO PADRAO: servidor fake local (TARGET=fake, configurado por
# MGCTESTS_FAKE_CMD; veja README). Nada sai para a MGC real e o token do
# `mgc auth login` nem e lido. A MGC real so com TARGET=mgc-real explicito
# (ou os alvos real-*, que ja o passam).
#
#   make test                       # tudo que nao e manual, contra o servidor fake
#   make smoke MGC_BIN="/usr/bin/mgc /opt/mgc-outra/mgc"
#   make test-network               # um produto
#   make test TARGET=mgc-real       # leitura na MGC real (lifecycle continua desligado)
#   make real-read MGC_BIN="..."    # MGC real, so leitura: smoke+auth em todos os binarios

MGC_BIN  ?= mgc
TARGET   ?= fake
AUTH     ?= login
MARKERS  ?= not manual
ARGS     ?=
SWEEP_ARGS ?=
RUN      ?= reports/latest

comma := ,
empty :=
space := $(empty) $(empty)
BINS   := $(subst $(space),$(comma),$(strip $(MGC_BIN)))
PYTEST := uv run --frozen pytest --target=$(TARGET) --mgc-auth=$(AUTH) --mgc-bin=$(BINS)
TOOL   := --target=$(TARGET) --mgc-auth=$(AUTH) --mgc-bin=$(firstword $(MGC_BIN))

PRODUCTS := cli config workspace auth iam profile network block_storage virtual_machine \
            dbaas kubernetes load_balancer object_storage container_registry audit tag preview completion regression

.PHONY: install test smoke auth iam read lifecycle manual collect cleanup sweep real-read real-lifecycle $(addprefix test-,$(PRODUCTS))

install:
	uv sync --frozen

test:
	$(PYTEST) -m "$(MARKERS)" $(ARGS)

smoke:
	$(PYTEST) -m smoke $(ARGS)

auth:
	$(PYTEST) -m auth $(ARGS)

iam:
	$(PYTEST) -m iam $(ARGS)

# so leitura: sem lifecycle, sem manual
read:
	$(PYTEST) -m "not lifecycle and not manual" $(ARGS)

# cria/apaga recursos; no fake e livre, na MGC real peca ok antes
lifecycle:
	$(PYTEST) -m lifecycle --lifecycle $(ARGS)

manual:
	$(PYTEST) -m manual $(ARGS)

collect:
	$(PYTEST) --collect-only -q $(ARGS)

$(addprefix test-,$(PRODUCTS)): test-%:
	$(PYTEST) -m "$* and not manual" $(ARGS)

# apaga o que sobrou de uma execucao, pelo ledger (padrao: reports/latest)
cleanup:
	uv run --frozen python -m mgctests.cleanup $(TOOL) --run $(RUN)

# lista recursos com o prefixo mgccli-test-; so apaga com SWEEP_ARGS=--yes
sweep:
	uv run --frozen python -m mgctests.sweep $(TOOL) $(SWEEP_ARGS)

# MGC real, so leitura: smoke + auth em todos os binarios.
real-read:
	uv run --frozen pytest --target=mgc-real --mgc-auth=login --mgc-bin=$(BINS) -m "(smoke or auth) and not lifecycle and not manual" $(ARGS)

# MGC real, cria recursos: lifecycle so no binario principal (o primeiro de MGC_BIN).
real-lifecycle:
	uv run --frozen pytest --target=mgc-real --mgc-auth=login --mgc-bin=$(BINS) -m "lifecycle and not manual" --lifecycle $(ARGS)
