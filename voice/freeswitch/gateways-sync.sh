#!/bin/sh
# Mantiene las cuentas de Netelip (gateways del perfil 'external') al día con la API de la centralita:
# - si cambia la huella de la configuración, da de baja los gateways y vuelve a leerlos (rescan);
# - cada ciclo informa a la API del estado de registro de cada gateway.
API_URL="${CENTRALITA_API_URL:-http://127.0.0.1:8000}"
INTERVAL="${GATEWAYS_SYNC_SECONDS:-20}"
fs() { fs_cli -p "$FS_EVENT_SOCKET_PASSWORD" -x "$1" 2>/dev/null; }

# Espera a que FreeSWITCH esté listo
until fs status | grep -q "is ready"; do sleep 3; done
prev=""
while true; do
  version=$(curl -fsS --max-time 5 "$API_URL/freeswitch/gateways/version" 2>/dev/null) || version=""
  if [ -n "$version" ] && [ "$version" != "$prev" ]; then
    gws=$( (fs "sofia profile external gwlist up"; fs "sofia profile external gwlist down") | grep -v '^-ERR')
    for gw in $gws; do
      fs "sofia profile external killgw $gw" >/dev/null
    done
    # La baja es asíncrona: se espera a que desaparezcan antes de volver a leerlos
    n=0
    while [ -n "$gws" ] && [ $n -lt 15 ] && fs "sofia status" | grep -q "external::.*gateway"; do
      sleep 1; n=$((n + 1))
    done
    fs "sofia profile external rescan" >/dev/null
    echo "gateways-sync: configuración $version cargada"
    prev="$version"
  fi
  fs "sofia status" | awk -F'\t' '$2 ~ /gateway/ {gsub(/ /, "", $1); split($4, s, " "); print $1, s[1]}' \
    | curl -fsS --max-time 5 -X POST --data-binary @- "$API_URL/freeswitch/gateways/status" >/dev/null 2>&1
  sleep "$INTERVAL"
done
