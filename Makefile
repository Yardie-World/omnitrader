.PHONY: help build up down logs test test-backend demo migrate seed ssl health \
        install-backend install-frontend backend frontend local

help:
	@echo "OmniTrader AI — available commands"
	@echo ""
	@echo "  Local (no Docker):"
	@echo "    make install-backend   Create venv + install backend deps"
	@echo "    make install-frontend  npm install"
	@echo "    make backend           Run the API (SQLite, http://localhost:8000)"
	@echo "    make frontend          Run the Vite dev server (http://localhost:5173)"
	@echo "    make demo              Run the engine demonstration"
	@echo "    make test-backend      Run the pytest suite"
	@echo ""
	@echo "  Docker:"
	@echo "    make build             Build images"
	@echo "    make up                Start the full stack (http://localhost)"
	@echo "    make down              Stop the stack"
	@echo "    make logs              Tail logs"
	@echo "    make migrate           Run Alembic migrations"
	@echo "    make seed              Seed admin user + starter agents"
	@echo "    make health            Check API health"
	@echo "    make clean             Stop stack and remove volumes"

# --------------------------------------------------------------------------- #
# Local development
# --------------------------------------------------------------------------- #
install-backend:
	cd backend && python -m venv .venv && \
		.venv/Scripts/python -m pip install -U pip || true
	cd backend && python -m pip install -r requirements.txt -r requirements-dev.txt

install-frontend:
	cd frontend && npm install

backend:
	cd backend && python -m uvicorn app.main:app --reload --port 8000

frontend:
	cd frontend && npm run dev

demo:
	cd backend && python -m scripts.demo

test-backend:
	cd backend && python -m pytest

test: test-backend

# --------------------------------------------------------------------------- #
# Docker
# --------------------------------------------------------------------------- #
build:
	docker compose build --parallel

up:
	docker compose up -d
	@echo "OmniTrader AI is starting..."
	@echo "  Frontend:  http://localhost"
	@echo "  API docs:  http://localhost/api/docs"
	@echo "  Grafana:   http://localhost:3000 (admin/admin)"

down:
	docker compose down

logs:
	docker compose logs -f

migrate:
	docker compose exec backend alembic upgrade head

seed:
	docker compose exec backend python -m scripts.seed_db

ssl:
	@mkdir -p infra/nginx/ssl
	openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
		-keyout infra/nginx/ssl/key.pem -out infra/nginx/ssl/cert.pem \
		-subj "/CN=localhost"
	@echo "Self-signed certificates created in infra/nginx/ssl/"

health:
	python scripts/health_check.py

clean:
	docker compose down -v
	docker system prune -f
