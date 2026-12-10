# Package Nivuus home-manager — cible de test.
#
# Les suites sont des scripts Python autonomes, pas du pytest : c'est le style
# du depot installer, et il ne demande rien d'autre que python3 + PyYAML.
#
# NIVUUS_INSTALLER_DIR fait valider le manifeste par le VRAI parseur du moteur
# (installer/packages/manifest.py) au lieu de la reverification locale.
#   make test NIVUUS_INSTALLER_DIR=$$HOME/Projects/Nivuus/packages/installer

PACKAGE_DIR := $(CURDIR)
PYTHON ?= python3

.PHONY: test test-ha test-broker test-stellantis-worker help

help:
	@grep -E '^[a-zA-Z_-]+:.*' $(MAKEFILE_LIST) | sed 's/:.*//' | sort

test:
	@for t in test_manifest_contract test_compose_portable \
	          test_install_hook test_install_rendering test_activate_hook \
	          test_frontend_module \
	          test_wizard_answers test_personas_payloads test_vpn_payloads \
	          test_wizard_actions \
	          test_mqtt_accounts test_mqtt_clients \
	          test_mqtt_migration_safety test_automation_conventions \
	          test_registry_plan test_activity_reliability; do \
	    echo "--- $$t"; \
	    $(PYTHON) $(PACKAGE_DIR)/tests/$$t.py || exit 1; \
	done

# The custom integrations inside Home Assistant: nivuus_wizard (admin check,
# schemas, transport, config flow) against a stand-in agent, and personas_home's
# config and options flows against a stand-in webhook. Needs Home Assistant and
# its test helpers (pytest-homeassistant), which the host does not have: run
# it in a container holding both, as a non-root user, without network. The
# image has no make, so call pytest directly; --group-add 0 lets that user read
# files a root session created:
#   docker run --rm --user 1000:1000 --group-add 0 --network none \
#     -e PYTHONDONTWRITEBYTECODE=1 -v "$$PWD:/w:ro" -w /w/tests/ha \
#     --entrypoint python <image> -m pytest -q -p no:cacheprovider -p no:respx .
# -p no:respx: respx imports httpx before Home Assistant aliases it, and
# Home Assistant then refuses to start.
test-ha:
	cd $(PACKAGE_DIR)/tests/ha && $(PYTHON) -m pytest -q -p no:cacheprovider -p no:respx .

# Real-broker proof of the MQTT accounts migration (docker + root). Throwaway
# containers with --network none; see tests/broker_dynsec_container.py.
# DYNSEC_TEST_DIR must be a directory the docker daemon sees (not a sandboxed
# /tmp).
test-broker:
	$(PYTHON) $(PACKAGE_DIR)/tests/broker_dynsec_container.py

# Build the Stellantis OAuth worker image and run it against a stand-in login
# (docker; throwaway container with --network none, nothing published on the
# host). CI runs it on every pull request: this is the one image the package
# builds instead of pulling. IMAGE=<tag> tests an image built elsewhere.
test-stellantis-worker:
	$(PYTHON) $(PACKAGE_DIR)/tests/stellantis_worker_container.py
