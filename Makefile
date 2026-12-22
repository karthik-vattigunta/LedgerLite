# LedgerLite shortcuts: make up | make seed | make test | make down
COMPOSE = docker compose -f deploy/compose/docker-compose.yml

.PHONY: up seed test down

# Create your local .env from the example the first time only
deploy/compose/.env:
	cp deploy/compose/.env.example deploy/compose/.env

# Build the image, start db + redis, run migrations + seed, start the API
up: deploy/compose/.env
	$(COMPOSE) up -d --build
	$(COMPOSE) ps

# Run the seed job again (it loads data only if the database is empty)
seed: deploy/compose/.env
	$(COMPOSE) run --rm seed

# The full test suite: unit + integration (Testcontainers)
test:
	uv run pytest --cov=ledgerlite --cov-fail-under=80

# Stop and remove the containers (the data volume is kept)
down:
	$(COMPOSE) down
