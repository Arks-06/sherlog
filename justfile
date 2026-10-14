# Use PowerShell on Windows (Linux/macOS keep sh)
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

default:
    @just --list

sync:
    uv sync --all-packages

up:
    docker compose -f infra/docker-compose.yml up -d

down:
    docker compose -f infra/docker-compose.yml down

# Also deletes volumes (data). Use deliberately.
nuke:
    docker compose -f infra/docker-compose.yml down -v

inject-fault fault_name:
    uv run --package sherlog-env python -m sherlog_env.faults.{{fault_name}}

eval:
    uv run --package sherlog-evals python -m sherlog_evals.runner