PYTHON ?= python3
VENV ?= .venv
PIP := $(VENV)/bin/pip
PY := $(VENV)/bin/python

.PHONY: install run test lint coverage docker systemd-install clean

install:
	$(PYTHON) -m venv $(VENV)
	$(PIP) install --upgrade pip
	$(PIP) install -r requirements-dev.txt

run:
	$(PY) monitor.py

test:
	$(PY) -m pytest -q

coverage:
	$(PY) -m pytest --cov=. --cov-report=term-missing --cov-fail-under=75

lint:
	$(PY) -m compileall -q monitor.py cli.py config.py logger.py collectors.py \
		alerts.py storage.py headless.py gui.py passwords.py authdb.py \
		runtime_settings.py demo.py web
	$(PY) -m mypy --strict collectors.py alerts.py storage.py authdb.py \
		runtime_settings.py || true

docker:
	docker build -t server-monitor:3.0.0 .

systemd-install:
	install -d /opt/server-monitor /etc/server-monitor /var/log/server-monitor /var/lib/server-monitor
	@echo "After installing, create the first account with:"
	@echo "  sudo -u server-monitor /opt/server-monitor/.venv/bin/python /opt/server-monitor/monitor.py --init-admin admin"
	install -m 644 deploy/server-monitor.service /etc/systemd/system/server-monitor.service
	systemctl daemon-reload
	@echo "Create /etc/server-monitor/env from .env.example, then: systemctl enable --now server-monitor"

clean:
	rm -rf .pytest_cache .coverage htmlcov __pycache__ */__pycache__ */*/__pycache__
