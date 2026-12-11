#!/bin/sh
# Ajusta FreeSWITCH al CPD a partir de variables de entorno y lanza el entrypoint original.
set -eu
: "${PUBLIC_IP:?Falta PUBLIC_IP}"
: "${FS_EVENT_SOCKET_PASSWORD:?Falta FS_EVENT_SOCKET_PASSWORD}"
API_URL="${CENTRALITA_API_URL:-http://127.0.0.1:8000}"
cd /etc/freeswitch
# Se añaden al final de vars.xml: el último 'set' es el que vale.
sed -i '/<!-- centralita:inicio -->/,/<!-- centralita:fin -->/d' vars.xml
sed -i "s#</include>#  <!-- centralita:inicio -->\n  <X-PRE-PROCESS cmd=\"set\" data=\"external_rtp_ip=${PUBLIC_IP}\"/>\n  <X-PRE-PROCESS cmd=\"set\" data=\"external_sip_ip=${PUBLIC_IP}\"/>\n  <X-PRE-PROCESS cmd=\"set\" data=\"centralita_api_url=${API_URL}\"/>\n  <!-- centralita:fin -->\n</include>#" vars.xml
sed -i "s#<param name=\"password\" value=\"[^\"]*\"/>#<param name=\"password\" value=\"${FS_EVENT_SOCKET_PASSWORD}\"/>#" autoload_configs/event_socket.conf.xml
exec /entrypoint.sh "$@"
