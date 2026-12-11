#!/bin/sh
# Ajusta FreeSWITCH al CPD a partir de variables de entorno y lanza el entrypoint original.
set -eu
: "${PUBLIC_IP:?Falta PUBLIC_IP}"
: "${FS_EVENT_SOCKET_PASSWORD:?Falta FS_EVENT_SOCKET_PASSWORD}"
API_URL="${CENTRALITA_API_URL:-http://127.0.0.1:8000}"
# IP que se anuncia a los agentes (consola y softphones). Por defecto la pública.
AGENTS_IP="${AGENTS_IP:-$PUBLIC_IP}"
cd /etc/freeswitch
# Se añaden al final de vars.xml: el último 'set' es el que vale.
sed -i '/<!-- centralita:inicio -->/,/<!-- centralita:fin -->/d' vars.xml
sed -i "s#</include>#  <!-- centralita:inicio -->\n  <X-PRE-PROCESS cmd=\"set\" data=\"external_rtp_ip=${PUBLIC_IP}\"/>\n  <X-PRE-PROCESS cmd=\"set\" data=\"external_sip_ip=${PUBLIC_IP}\"/>\n  <X-PRE-PROCESS cmd=\"set\" data=\"centralita_api_url=${API_URL}\"/>\n  <X-PRE-PROCESS cmd=\"set\" data=\"agents_ext_ip=${AGENTS_IP}\"/>\n  <!-- centralita:fin -->\n</include>#" vars.xml
sed -i "s#<param name=\"password\" value=\"[^\"]*\"/>#<param name=\"password\" value=\"${FS_EVENT_SOCKET_PASSWORD}\"/>#" autoload_configs/event_socket.conf.xml
# Sincronización de las cuentas de Netelip en segundo plano
FS_EVENT_SOCKET_PASSWORD="$FS_EVENT_SOCKET_PASSWORD" CENTRALITA_API_URL="$API_URL" /gateways-sync.sh &
exec /entrypoint.sh "$@"
