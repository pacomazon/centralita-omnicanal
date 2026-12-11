FROM debian:bookworm-slim
RUN apt-get update \
 && apt-get install -y --no-install-recommends kamailio kamailio-extra-modules kamailio-utils-modules netbase \
 && rm -rf /var/lib/apt/lists/*
COPY kamailio.cfg.tpl entrypoint.sh /etc/kamailio/
# Comprueba la sintaxis de la configuración en tiempo de build con valores de ejemplo.
RUN PUBLIC_IP=203.0.113.10 NETELIP_HOST=sip.example.net NETELIP_NETWORKS=198.51.100.0/24 RTPENGINE_HOST=127.0.0.1 \
    sh -c 'sed -e "s|{{PUBLIC_IP}}|$PUBLIC_IP|g" -e "s|{{NETELIP_HOST}}|$NETELIP_HOST|g" \
              -e "s|{{NETELIP_NETWORKS}}|$NETELIP_NETWORKS|g" -e "s|{{RTPENGINE_HOST}}|$RTPENGINE_HOST|g" \
              /etc/kamailio/kamailio.cfg.tpl > /tmp/check.cfg \
           && sed -i "s|/etc/kamailio/dispatcher.list|/tmp/ds.list|" /tmp/check.cfg \
           && echo "1 sip:127.0.0.1:5090 0 0" > /tmp/ds.list \
           && kamailio -c -f /tmp/check.cfg'
EXPOSE 5060/udp 5060/tcp
ENTRYPOINT ["/etc/kamailio/entrypoint.sh"]
