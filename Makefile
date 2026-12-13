# mgccli-tests — atalhos. Veja README.md.
#
# ALVO PADRAO: servidor fake local (TARGET=fake, configurado por
# MGCTESTS_FAKE_CMD; veja README). Nada sai para a MGC real e o token do
# `mgc auth login` nem e lido. A MGC real so com TARGET=mgc-real explicito
# (ou os alvos real-*, que ja o passam).
#
# REGIAO: obrigatoria, sem padrao. Escolha com REGION= (vira --mgc-region);
# vale qualquer regiao que a CLI aceite (`mgc config get-schema region`).
#
#   make test REGION=br-se1                 # tudo que nao e manual, contra o servidor fake
#   make smoke REGION=br-ne1 MGC_BIN="/usr/bin/mgc /opt/mgc-outra/mgc"
#   make test-network REGION=br-se1         # um produto
#   make test TARGET=mgc-real REGION=br-se1 # leitura na MGC real (lifecycle continua desligado)
#   make real-read REGION=br-se1 MGC_BIN="..."  # MGC real, so leitura: smoke+auth em todos os binarios

MGC_BIN  ?= mgc
TARGET   ?= fake
REGION   ?=
AUTH     ?= login
MARKERS  ?= not manual
ARGS     ?=
SWEEP_ARGS ?=
RUN      ?= reports/latest

comma := ,
empty :=
space := $(empty) $(empty)
BINS   := $(subst $(space),$(comma),$(strip $(MGC_BIN)))
# testes: uma regiao; sweep/cleanup: uma ou mais (REGION="br-se1 br-ne1")
need_region = $(if $(strip $(REGION)),,$(error escolha a regiao: REGION=br-se1 ou REGION=br-ne1 (sem padrao)))$(if $(word 2,$(REGION)),$(error os testes rodam numa regiao so: REGION=<uma regiao>))
need_regions = $(if $(strip $(REGION)),,$(error escolha a regiao: REGION=br-se1, REGION=br-ne1 ou REGION="br-se1 br-ne1" (sem padrao)))
PYTEST = $(need_region)uv run --frozen pytest --target=$(TARGET) --mgc-auth=$(AUTH) --mgc-bin=$(BINS) --mgc-region=$(REGION)
TOOL   = $(need_regions)--target=$(TARGET) --mgc-auth=$(AUTH) --mgc-bin=$(firstword $(MGC_BIN)) $(foreach r,$(REGION),--region=$(r))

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
	uv run --frozen pytest --target=$(TARGET) --mgc-bin=$(BINS) --collect-only -q $(ARGS)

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
	$(need_region)uv run --frozen pytest --target=mgc-real --mgc-auth=login --mgc-bin=$(BINS) --mgc-region=$(REGION) -m "(smoke or auth) and not lifecycle and not manual" $(ARGS)

# MGC real, cria recursos: lifecycle so no binario principal (o primeiro de MGC_BIN).
real-lifecycle:
	$(need_region)uv run --frozen pytest --target=mgc-real --mgc-auth=login --mgc-bin=$(BINS) --mgc-region=$(REGION) -m "lifecycle and not manual" --lifecycle $(ARGS)
