Xiaomi MiFlora JSON/Prometheus/Graphite Exporter
================================================

Export Xiaomi Mi Flora Bluetooth LE plant sensor readings to JSON, Graphite, and Prometheus.

# Export targets

  * JSON (stdout)
  * [Grafana Graphite metrics](https://grafana.com/docs/grafana-cloud/send-data/metrics/metrics-graphite/)
  * [Prometheus pushgateway](https://github.com/prometheus/pushgateway)

# Tested Devices

  * Xiaomi Mi Flora plant sensor

# Requirements

  * Python 3.10+
  * BlueZ (Linux Bluetooth stack)
  * PyGObject with Soup 3.0 (for Graphite/Prometheus HTTP export)

# Configuration

| Flag | Description |
|------|-------------|
| `-a` / `--alias MAC=Name` | Assign a friendly name to a device MAC (repeatable) |
| `-i` / `--ignore PATTERN` | Skip devices whose MAC contains `PATTERN` (repeatable) |
| `-o` / `--only-alias` | Only connect to devices listed via `--alias` |
| `-t` / `--timeout SECONDS` | Scan timeout (default: 60) |
| `-g` / `--graphite-url URL` | Graphite metrics endpoint |
| `-p` / `--prometheus-url URL` | Prometheus Pushgateway base URL |
| `-l` / `--log-level LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` |

Authentication for Graphite and Prometheus uses environment variables:

  * `METRICS_USER`
  * `METRICS_PASSWORD`

# Example Usage

Push to Graphite

```bash
export METRICS_USER="user"
export METRICS_PASSWORD="token"
flowercare_exporter -l DEBUG -t 120 \
	-a "C4:7C:8D:6C:10:9B=Alyssum" \
	-a "C4:7C:8D:6C:10:C2=Acacia" \
	-a "C4:7C:8D:6C:10:4D=Alcea" \
	-o \
	-g "https://graphite-prod-13-prod-us-east-0.grafana.net/graphite/metrics" \
	metrics
```

Push to Prometheus pushgateway

```bash
flowercare_exporter -l DEBUG -t 120 \
	-a "C4:7C:8D:6C:10:9B=Alyssum" \
	-a "C4:7C:8D:6C:10:C2=Acacia" \
	-a "C4:7C:8D:6C:10:4D=Alcea" \
	-o \
	-p http://herakles:9091/metrics/job/miflora \
	metrics
```

JSON only (stdout)

```bash
flowercare_exporter -l INFO -t 60 \
	-a "C4:7C:8D:6C:10:9B=Alyssum" \
	-o \
	metrics
```

Blink LED to identify device

```bash
flowercare_exporter -l DEBUG -t 120 \
	-a "C4:7C:8D:6C:10:9B=Alyssum" \
	-a "C4:7C:8D:6C:10:C2=Acacia" \
	-a "C4:7C:8D:6C:10:4D=Alcea" \
	-o \
	blink
```

Ignore a device while scanning

```bash
flowercare_exporter -t 60 \
	-i "C4:7C:8D:6C:10:9B" \
	metrics
```
