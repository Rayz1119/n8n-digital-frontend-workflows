PYTHON ?= python3
RUN_ID ?= local_$(shell date +%Y%m%d_%H%M%S)

.PHONY: run test up down clean

run:
	$(PYTHON) scripts/flow.py all --project sync_fifo --run-id $(RUN_ID)

test:
	$(PYTHON) -m unittest discover -s tests -v

up:
	docker compose up -d --build

down:
	docker compose down

clean:
	rm -rf runs/sync_fifo
