# eXamc: development helpers
#
# Dev stack: compose.yml at the root (includes compose/compose.dev.yml and loads .env.dev)
# Tests:     compose/compose.test.yml
# Staging and prod are deployed with eXamc.ops, not with this Makefile.

SHELL := /bin/bash
.SHELLFLAGS := -eu -o pipefail -c
.DEFAULT_GOAL := help

# =========[ Config ]=========
ENV_FILE := .env.dev

# Value of KEY in .env.dev (quotes removed), or the default
env_get = $(or $(shell sed -n 's/^$(1)=//p' $(ENV_FILE) 2>/dev/null | tail -n1 | tr -d "\"'"),$(2))

CADDY_PORT := $(call env_get,CADDY_PORT,8443)
DB_NAME    := $(call env_get,MYSQL_DATABASE,examc)
# Relative paths in .env.dev are relative to compose/, like in compose.dev.yml
_secrets    := $(call env_get,SECRETS_DIR,./secrets)
SECRETS_DIR := $(if $(filter /%,$(_secrets)),$(_secrets),compose/$(_secrets))

DUMP_DIR ?= compose/deploy/db

DC      := docker compose
DC_TEST := docker compose -f compose/compose.test.yml
# exec into the mysql service as root; the hardened MySQL image has no shell, so the password is read on the host
MYSQL_EXEC = -e MYSQL_PWD="$$(cat $(SECRETS_DIR)/mysql_root_password)" mysql

# =========[ Help ]=========
.PHONY: help
help:
	@echo "Life cycle:"
	@echo "  make up              build & start everything"
	@echo "  make build           (re)build & start services"
	@echo "  make tests           run the tests (compose/compose.test.yml)"
	@echo "  make down            stop everything"
	@echo "  make reset           stop + remove volumes (DB data!)"
	@echo "  make ps              status"
	@echo "  make logs            tail logs for all services"
	@echo ""
	@echo "Django:"
	@echo "  make django-shell    shell inside the django container"
	@echo "  make makemigrations  django makemigrations"
	@echo "  make migrate         django migrate"
	@echo "  make collectstatic   django collectstatic"
	@echo "  make createsuperuser django createsuperuser"
	@echo ""
	@echo "  make health          HEAD /healthz through Caddy"
	@echo "  make open            open https://localhost:$(CADDY_PORT)"
	@echo ""
	@echo "Database ($(DB_NAME)):"
	@echo "  make dbshell         mysql client (root)"
	@echo "  make dbdump          export -> $(DUMP_DIR)/dump-YYYYmmdd_HHMMSS.sql.gz"
	@echo "  make dbimport FILE=$(DUMP_DIR)/foo.sql.gz   import .sql(.gz)"
	@echo ""
	@echo "  make rebuild-django  rebuild the django service only"
	@echo "  make prune           prune dangling images"
	@echo "  make django-logs | celery-logs | beat-logs"

# Check that .env.dev exists (written by eXamc.ops)
.PHONY: ensure-env
ensure-env:
	@if [ ! -f "$(ENV_FILE)" ]; then \
	  echo "❌ $(ENV_FILE) not found. Run the eXamc.ops playbook first (see README, Run in DEV)."; \
	  exit 1; \
	fi

# =========[ Life cycle ]=========
.PHONY: up build tests down reset ps logs
up: ensure-env
	$(DC) up -d --build

build: ensure-env
	$(DC) up -d --build

tests:
	$(DC_TEST) up --force-recreate

down:
	$(DC) down

reset:
	$(DC) down -v --remove-orphans

ps:
	$(DC) ps

logs:
	$(DC) logs -f --tail=200

# =========[ Django ]=========
.PHONY: django-shell migrate makemigrations collectstatic createsuperuser
django-shell:
	$(DC) exec django bash

migrate:
	$(DC) exec -T django python manage.py migrate --noinput

makemigrations:
	$(DC) exec django python manage.py makemigrations

collectstatic:
	$(DC) exec -T django python manage.py collectstatic --noinput

createsuperuser:
	$(DC) exec django python manage.py createsuperuser

# =========[ Checks ]=========
.PHONY: health open
health:
	@code=$$(curl -sk -o /dev/null -w '%{http_code}' -I https://localhost:$(CADDY_PORT)/healthz); \
	echo "HEAD https://localhost:$(CADDY_PORT)/healthz -> $$code"; \
	[ "$$code" = 200 ]

open:
	@python3 -m webbrowser "https://localhost:$(CADDY_PORT)" >/dev/null

# =========[ Database ]=========
.PHONY: dbshell dbdump dbimport
dbshell:
	$(DC) exec $(MYSQL_EXEC) mysql -uroot --default-character-set=utf8mb4 $(DB_NAME)

dbdump:
	@mkdir -p $(DUMP_DIR)
	@out=$(DUMP_DIR)/dump-$$(date +%Y%m%d_%H%M%S).sql.gz; \
	$(DC) exec -T $(MYSQL_EXEC) mysqldump -uroot --default-character-set=utf8mb4 \
	  --single-transaction --routines --triggers $(DB_NAME) | gzip -9 > "$$out"; \
	echo "OK: $$out"

# Usage: make dbimport FILE=compose/deploy/db/foo.sql.gz
FILE ?=
dbimport:
	@if [ -z "$(FILE)" ]; then echo "Usage: make dbimport FILE=$(DUMP_DIR)/foo.sql.gz"; exit 1; fi
	@if ! [[ "$(FILE)" =~ \.sql(\.gz)?$$ ]]; then echo "FILE must be .sql or .sql.gz"; exit 1; fi
	@if [ ! -f "$(FILE)" ]; then echo "File not found: $(FILE)"; exit 1; fi
	@echo "Import $(FILE) -> $(DB_NAME)"
	@if [[ "$(FILE)" == *.gz ]]; then gunzip -c "$(FILE)"; else cat "$(FILE)"; fi \
	  | $(DC) exec -T $(MYSQL_EXEC) mysql -uroot --default-character-set=utf8mb4 $(DB_NAME)
	@echo "Import done."

# =========[ Maintenance ]=========
.PHONY: prune rebuild-django
prune:
	docker image prune -f

rebuild-django:
	$(DC) up -d --build django

# =========[ Logs ]=========
.PHONY: django-logs celery-logs beat-logs
django-logs:
	$(DC) logs -f --tail=200 django

celery-logs:
	$(DC) logs -f --tail=200 celery

beat-logs:
	$(DC) logs -f --tail=200 celery_beat