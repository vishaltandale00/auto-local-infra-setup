.PHONY: help install build-device list validate test fmt clean

PY ?= python3

help:
	@echo "Local Infrastructure Benchmark"
	@echo
	@echo "  make install        install the harness (editable) + dev deps"
	@echo "  make build-device   build the device simulator Docker image"
	@echo "  make list           list scenarios"
	@echo "  make validate       validate every scenario"
	@echo "  make test           run the unit tests"
	@echo
	@echo "Run a scenario end-to-end (needs Docker + the device image):"
	@echo "  lib run 04-family-home --agent baselines.scripted_monitor_agent:ScriptedMonitorAgent"

install:
	$(PY) -m pip install -e ".[dev]"

build-device:
	docker build -t localinfra/device:latest devices/base

list:
	$(PY) -m localinfrabench list

validate:
	@set -e; for d in scenarios/*/; do \
	  $(PY) -m localinfrabench validate "$$d"; \
	done

test:
	$(PY) -m pytest -q

clean:
	rm -rf .runs *.egg-info build dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
