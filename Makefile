.DEFAULT_GOAL := help

PYTHON ?= python3
VENV ?= .venv
VENV_PYTHON := $(VENV)/bin/python

INPUT ?= examples/synthetic_feedback.csv
CONFIG ?= config/example.json
OUTPUT ?= outputs/demo
COMMENTS ?= rules
# Additional CLI options, e.g. ARGS='--sheet Responses --min-responses 8'.
ARGS ?=

.PHONY: help env install run validate test demo-data verify-scoring verify-scoring-cached clean

help:
	@echo "make env        Create the virtual environment"
	@echo "make install    Create the environment and install requirements"
	@echo "make run        Install if needed and analyze the synthetic demo"
	@echo "make test       Install if needed and run all tests"
	@echo "make clean      Remove generated reports, bytecode and build artifacts"
	@echo "make verify-scoring         Verify 35 scenarios at every response count from 5 to 50"
	@echo "make verify-scoring-cached  Verify cached comment classifications without API calls"
	@echo "make validate   Validate import and MCQ mapping without model calls"
	@echo "make demo-data  Regenerate the synthetic data and empty CSV template"
	@echo ""
	@echo "Override INPUT, CONFIG, OUTPUT, COMMENTS, ARGS, PYTHON or VENV as needed."
	@echo "Example: make run INPUT=data/feedback.csv CONFIG=config/my_mapping.json OUTPUT=outputs/real"
	@echo "Use CONFIG= when the input already uses canonical field names and no outcome labels are configured."

env: $(VENV)/pyvenv.cfg

$(VENV)/pyvenv.cfg:
	"$(PYTHON)" -m venv "$(VENV)"

install: $(VENV)/.requirements-installed

$(VENV)/.requirements-installed: requirements.txt $(VENV)/pyvenv.cfg
	"$(VENV_PYTHON)" -m pip install -r requirements.txt
	@touch "$@"

run: install
	"$(VENV_PYTHON)" -m feedback_pipeline "$(INPUT)" $(if $(strip $(CONFIG)),--config "$(CONFIG)") --output "$(OUTPUT)" --comments "$(COMMENTS)" $(ARGS)

validate: install
	"$(VENV_PYTHON)" -m feedback_pipeline "$(INPUT)" $(if $(strip $(CONFIG)),--config "$(CONFIG)") --validate-only $(ARGS)

test: install
	"$(VENV_PYTHON)" -m unittest discover -s tests -q

demo-data: env
	"$(VENV_PYTHON)" examples/make_demo.py

verify-scoring: install
	"$(VENV_PYTHON)" scripts/verify_scoring_range.py

verify-scoring-cached: install
	"$(VENV_PYTHON)" scripts/verify_scoring_range.py --cached-model

clean:
	rm -rf outputs build dist .pytest_cache htmlcov .coverage *.egg-info
	find feedback_pipeline tests scripts examples -type d -name __pycache__ -prune -exec rm -rf {} +
	find feedback_pipeline tests scripts examples -type f \( -name '*.pyc' -o -name '*.pyo' \) -delete
