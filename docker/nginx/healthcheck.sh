#!/bin/sh
# work-web's health check (/usr/local/bin/work-web-healthcheck): /healthz on the own port, over
# https while nginx listens with WORK_TLS_CERT_FILE. The check calls the loopback address, which
# the certificate does not name, so it leaves the certificate unchecked.
set -eu
if [ -n "${WORK_TLS_CERT_FILE:-}" ]; then
    exec wget -q -O /dev/null --no-check-certificate https://127.0.0.1:8080/healthz
fi
exec wget -q -O /dev/null http://127.0.0.1:8080/healthz
