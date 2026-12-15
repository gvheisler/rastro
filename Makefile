.PHONY: env up down psql setup ingest init-app check model app lint fmt test \
	dump image prod-up prod-down restore prod-backup

RAW_FILE := data/raw/EmendasParlamentares.csv

# Production (compose.prod.yml, docs/deploy.md).
RASTRO_TAG ?= latest
PROD_ENV ?= .env
PROD_PROJECT ?= rastro-prod
PROD = RASTRO_TAG=$(RASTRO_TAG) RASTRO_ENV_FILE=$(PROD_ENV) \
	docker compose -p $(PROD_PROJECT) --env-file $(PROD_ENV) -f compose.prod.yml
DUMP ?= rastro.dump

env:
	@test -f .env || cp .env.example .env

up: env
	docker compose up -d --wait

down:
	docker compose down

setup: up
	uv sync

$(RAW_FILE):
	uv run python scripts/download_federal.py

ingest: up $(RAW_FILE)
	uv run rastro ingest

init-app: up
	uv run rastro init-app

check:
	uv run rastro check

model:
	ollama create rastro-sql -f Modelfile

# Only this machine can reach it, so the login is off by default. To try the login, set the
# password hashes in .env and run: make app NO_LOGIN=false
NO_LOGIN ?= $(or $(RASTRO_AUTH_DISABLED),true)
app: init-app
	RASTRO_AUTH_DISABLED=$(NO_LOGIN) uv run streamlit run src/rastro/app/streamlit_app.py \
		--server.address localhost

psql: env
	docker compose exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'

lint:
	uv run ruff check
	uv run ruff format --check

fmt:
	uv run ruff check --fix
	uv run ruff format

test:
	uv run pytest

image:
	docker build -t rastro:$(RASTRO_TAG) .

prod-up:
	$(PROD) up -d --build --wait

# Keeps the volumes: database and certificates survive.
prod-down:
	$(PROD) down

# Only the mart, from the development database. The app schema stays out on purpose: it
# has personal data (addresses, questions). The file goes through `cp` because some Docker
# installs (snap) lose redirected output.
dump: up
	docker compose exec -T db sh -c 'pg_dump -Fc -n mart --no-owner --no-acl \
		-U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -f /tmp/rastro.dump'
	docker compose cp db:/tmp/rastro.dump $(DUMP)
	docker compose exec -T db rm /tmp/rastro.dump
	@ls -lh $(DUMP)

# Replaces the production mart in one transaction, then creates the roles and the app
# schema (existing app data is kept). Safe to run again.
restore:
	@test -f $(DUMP) || { echo "$(DUMP) not found: run 'make dump' and copy it here"; exit 1; }
	$(PROD) up -d --wait db
	$(PROD) cp $(DUMP) db:/tmp/rastro.dump
	$(PROD) cp scripts/restore_mart.sql db:/tmp/restore_mart.sql
	$(PROD) exec -T db sh -ec 'trap "rm -f /tmp/rastro.dump /tmp/rastro.sql /tmp/restore_mart.sql" EXIT; \
		pg_restore --no-owner --no-acl -f /tmp/rastro.sql /tmp/rastro.dump; \
		psql -q -o /dev/null -v readonly="$$READONLY_USER" -U "$$POSTGRES_USER" \
			-d "$$POSTGRES_DB" -f /tmp/restore_mart.sql'
	$(PROD) run --rm admin init-app
	$(PROD) run --rm admin grants

# The only production data that cannot be rebuilt: accounts' sessions, logs and metrics.
prod-backup:
	@mkdir -p backups && chmod 700 backups
	$(PROD) exec -T db sh -c 'pg_dump -Fc -n app --no-owner --no-acl \
		-U "$$POSTGRES_USER" -d "$$POSTGRES_DB" -f /tmp/app.dump'
	$(PROD) cp db:/tmp/app.dump backups/app-$$(date +%Y%m%d-%H%M%S).dump
	$(PROD) exec -T db rm /tmp/app.dump
	@chmod 600 backups/*.dump && ls -lh backups
