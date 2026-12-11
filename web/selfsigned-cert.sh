#!/bin/sh
# Genera un certificado autofirmado para la consola si no hay uno (se guarda en un volumen para que
# no cambie en cada reinicio). TLS_HOSTS: IPs o nombres separados por comas.
set -eu
dir=/etc/nginx/certs
[ -s "$dir/tls.crt" ] && [ -s "$dir/tls.key" ] && exit 0
mkdir -p "$dir"
hosts="${TLS_HOSTS:-localhost}"
san=""
first=""
for h in $(echo "$hosts" | tr ',' ' '); do
  [ -z "$first" ] && first="$h"
  if echo "$h" | grep -Eq '^[0-9.]+$'; then san="${san:+$san,}IP:$h"; else san="${san:+$san,}DNS:$h"; fi
done
openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
  -keyout "$dir/tls.key" -out "$dir/tls.crt" \
  -subj "/CN=$first/O=Centralita" -addext "subjectAltName=$san" >/dev/null 2>&1
echo "certificado autofirmado creado para $hosts"
