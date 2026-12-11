# FreeSWITCH de la centralita: configuración "vanilla" endurecida y conectada a la API por mod_xml_curl.
FROM safarov/freeswitch:latest
RUN set -eux; \
    mkdir -p /etc/freeswitch; \
    cp -a /usr/share/freeswitch/conf/vanilla/* /etc/freeswitch/; \
    cd /etc/freeswitch; \
    # mod_xml_curl activado
    sed -i 's#<!-- <load module="mod_xml_curl"/> -->#<load module="mod_xml_curl"/>#' autoload_configs/modules.conf.xml; \
    # Registro de llamadas hacia la API (consumo por cliente para facturar)
    sed -i 's#<!-- <load module="mod_xml_cdr"/> -->#<load module="mod_xml_cdr"/>#' autoload_configs/modules.conf.xml; \
    grep -q '<load module="mod_xml_cdr"/>' autoload_configs/modules.conf.xml || \
      sed -i 's#<load module="mod_xml_curl"/>#<load module="mod_xml_curl"/>\n    <load module="mod_xml_cdr"/>#' autoload_configs/modules.conf.xml; \
    mkdir -p /var/log/freeswitch/xml_cdr; \
    # Kamailio ocupa el 5060: el perfil interno (agentes) pasa al 5070
    sed -i 's#internal_sip_port=5060#internal_sip_port=5070#' vars.xml; \
    # 5080 suele estar ocupado en servidores compartidos: el perfil del troncal (desde Kamailio) va al 5090
    sed -i "s#external_sip_port=5080#external_sip_port=5090#" vars.xml; \
    # Multi-cliente: cada cliente es su propio dominio SIP, no se fuerza un dominio único
    sed -i -E '/force-register-domain|force-subscription-domain|force-register-db-domain/d' sip_profiles/internal.xml; \
    # Rango RTP propio, sin solaparse con rtpengine (40000-49999) ni coturn (50000-50999)
    sed -i 's#<!-- <param name="rtp-start-port" value="16384"/> -->#<param name="rtp-start-port" value="20000"/>#; s#<!-- <param name="rtp-end-port" value="32768"/> -->#<param name="rtp-end-port" value="29999"/>#' autoload_configs/switch.conf.xml; \
    # Sin IPv6, Verto ni SignalWire (no se usan y generan errores o conexiones salientes)
    sed -i -E 's#<load module="mod_(signalwire|verto)"/>#<!-- & -->#' autoload_configs/modules.conf.xml; \
    rm -f sip_profiles/internal-ipv6.xml sip_profiles/external-ipv6.xml; \
    # Event socket solo en local
    sed -i 's#<param name="listen-ip" value="::"/>#<param name="listen-ip" value="127.0.0.1"/>#' autoload_configs/event_socket.conf.xml; \
    # Cuentas de Netelip de los clientes: gateways que se piden a la API (directorio 'centralita-troncales')
    sed -i 's#<domain name="all" alias="false" parse="true"/>#<domain name="centralita-troncales" alias="false" parse="true"/>#' sip_profiles/external.xml; \
    # Los agentes (perfil interno) pueden estar en otra red que el troncal: IP propia anunciada
    sed -i 's#\$\${external_rtp_ip}#$${agents_ext_ip}#; s#\$\${external_sip_ip}#$${agents_ext_ip}#' sip_profiles/internal.xml; \
    # Sin usuarios de demostración (1000-1019 con contraseña por defecto) ni planes de marcación de demo
    find directory/default dialplan/default dialplan/public sip_profiles/external -maxdepth 1 -name '*.xml' -exec rm -f {} +
COPY overlay/ /etc/freeswitch/
COPY entrypoint-centralita.sh gateways-sync.sh /
RUN chmod 755 /entrypoint-centralita.sh /gateways-sync.sh
# El healthcheck de la imagen base usa la contraseña por defecto del event socket, que aquí se cambia.
HEALTHCHECK --interval=15s --timeout=5s CMD fs_cli -p "$FS_EVENT_SOCKET_PASSWORD" -x status | grep -q "is ready" || exit 1
ENTRYPOINT ["/entrypoint-centralita.sh"]
