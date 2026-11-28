.PHONY: check migrate test lint format
check: format lint test
format:
	python -m black --check .
lint:
	python -m ruff check .
migrate:
	python manage.py migrate
test:
	python -m pytest -q
