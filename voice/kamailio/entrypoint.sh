#!/bin/sh
# Genera kamailio.cfg a partir de la plantilla y las variables de entorno, lo valida y arranca.
set -eu
: "${PUBLIC_IP:?Falta PUBLIC_IP (IP pública del CPD para SIP)}"
: "${NETELIP_HOST:?Falta NETELIP_HOST (host SIP del troncal de Netelip)}"
: "${NETELIP_NETWORKS:?Falta NETELIP_NETWORKS (IPs o redes de Netelip, separadas por comas)}"
RTPENGINE_HOST="${RTPENGINE_HOST:-rtpengine}"
FREESWITCH_TARGETS="${FREESWITCH_TARGETS:-sip:freeswitch:5090}"

sed -e "s|{{PUBLIC_IP}}|${PUBLIC_IP}|g" \
    -e "s|{{NETELIP_HOST}}|${NETELIP_HOST}|g" \
    -e "s|{{NETELIP_NETWORKS}}|${NETELIP_NETWORKS}|g" \
    -e "s|{{RTPENGINE_HOST}}|${RTPENGINE_HOST}|g" \
    /etc/kamailio/kamailio.cfg.tpl > /etc/kamailio/kamailio.cfg

# Grupo 1 del dispatcher: uno o varios FreeSWITCH separados por comas.
: > /etc/kamailio/dispatcher.list
for t in $(echo "$FREESWITCH_TARGETS" | tr ',' ' '); do
  echo "1 $t 0 0" >> /etc/kamailio/dispatcher.list
done

kamailio -c -f /etc/kamailio/kamailio.cfg
exec kamailio -DD -E -f /etc/kamailio/kamailio.cfg
