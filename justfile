root_dir := justfile_directory()
skill := "skills/agent-fleet-migrate"
export PATH := root_dir / ".venv/bin:" + env("PATH")

# List the recipes
default:
    @just --list

# Install the lint and test tools
setup: venv install-markdownlint

# Install the Python tools into .venv
venv:
    python3 -m venv .venv
    .venv/bin/python -m pip install --quiet --upgrade pip
    .venv/bin/python -m pip install --quiet -r requirements-dev.txt

# Install the custom Markdown rules
install-markdownlint:
    #!/usr/bin/env bash
    set -euo pipefail
    cd "{{ root_dir }}"
    if [ -d .markdownlint-repo ]; then
        git -C .markdownlint-repo pull --quiet --ff-only
    else
        git clone --quiet --depth 1 https://github.com/cypher0n3/docs-as-code-tools.git .markdownlint-repo
    fi
    ln -sfn .markdownlint-repo/markdownlint-rules .markdownlint-rules

# Run every check
ci: lint test

# Run every linter
lint: lint-python lint-yaml lint-md

# Lint the Python code
lint-python:
    #!/usr/bin/env bash
    set -euo pipefail
    cd "{{ root_dir }}"
    flake8 {{ skill }}
    PYTHONPATH={{ skill }}/scripts:{{ skill }}/tests pylint --rcfile=.pylintrc {{ skill }}/scripts/migrate.py \
        {{ skill }}/scripts/agent_fleet_migrate {{ skill }}/tests/*.py
    xenon --max-absolute C {{ skill }}
    low=$(radon mi --min C {{ skill }})
    [ -z "$low" ] || { echo "$low"; exit 1; }
    vulture --min-confidence 80 {{ skill }}
    bandit --quiet --recursive {{ skill }}

# Lint the YAML files
lint-yaml:
    yamllint --strict .github .markdownlint.yml .yamllint.yml

# Lint the Markdown files
lint-md:
    markdownlint-cli2 '**/*.md'

# Run the tests; less than full line and branch coverage fails
test:
    PYTHONPATH={{ skill }}/scripts coverage run -m unittest discover --start-directory {{ skill }}/tests
    coverage report
