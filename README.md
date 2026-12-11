# Centralita omnicanal

Plataforma multi-cliente de centralita virtual que une voz IP (troncal de Netelip), WhatsApp Business y, próximamente, email y chat web en una sola bandeja. Se despliega con Docker en el CPD propio y se vende como servicio.

Planteamiento de producto: ver el documento "Centralita virtual omnicanal con Netelip".

## Arquitectura

```
                Netelip (troncal SIP por IP)            Meta (WhatsApp Cloud API)
                          │                                        │ webhooks
                          ▼                                        ▼
   ┌──────────── red del host ────────────┐      ┌──────────── red interna ───────────┐
   │ Kamailio :5060   SBC, reparte llamadas │      │ web (nginx) :8080  consola + /api   │
   │ rtpengine        ancla el audio        │      │ api (FastAPI) :8000 multi-cliente   │
   │ FreeSWITCH :5070 agentes / :5090 troncal│◀────▶│ postgres                            │
   │            :5066 WebSocket (softphone) │ xml  └─────────────────────────────────────┘
   │ coturn :3478     TURN para WebRTC      │ curl
   └────────────────────────────────────────┘
```

- **Kamailio** solo acepta llamadas de las IPs de Netelip (`NETELIP_NETWORKS`) y de nuestros FreeSWITCH. Reparte entre varios FreeSWITCH y salta al siguiente si uno cae.
- **FreeSWITCH** no tiene configuración de clientes: la pide a la API por `mod_xml_curl`. Cada cliente es un dominio SIP (su `slug`); sus agentes son extensiones de ese dominio.
- **API**: clientes, partners, números, agentes, cuentas de WhatsApp, bandeja (contactos, conversaciones, mensajes) y el endpoint `/freeswitch/xml`.

| Servicio | Red | Puertos |
| --- | --- | --- |
| kamailio | host | 5060 UDP/TCP (público, solo IPs de Netelip) |
| rtpengine | host | 40000-49999 UDP (público), 22222 control (solo local) |
| freeswitch | host | 5070 (agentes), 5090 (solo desde Kamailio), 5066 WebSocket (vía nginx), 20000-29999 UDP RTP |
| coturn | host | 3478 UDP/TCP, 50000-50999 UDP |
| web | interna | `HTTP_PORT` (8080 por defecto) |
| api | interna | 127.0.0.1:8000 (solo local) |

**Cortafuegos del CPD:** abrir hacia Internet 5060 (solo desde Netelip), 3478, y los rangos UDP 20000-29999, 40000-49999 y 50000-50999. No abrir 5090, 5070 ni 8000.

## Desplegar en Portainer

1. Las imágenes se publican solas en GHCR (también se pueden construir en el propio servidor y usar `IMAGE_REGISTRY=` vacío con `IMAGE_TAG=local`) (`ghcr.io/pacomazon/centralita-*`) al hacer push a `main` (workflow *Tests e imágenes*).
2. En Portainer, *Registries*: añadir `ghcr.io` con un usuario de GitHub y un token con permiso `read:packages`.
3. *Stacks > Add stack > Repository*: URL de este repositorio, referencia `refs/heads/main`, fichero `docker-compose.yml`, con autenticación (token con acceso al repositorio).
4. Pegar las variables de `.env.example` con los valores reales y desplegar.
5. Para actualizar: *Pull and redeploy* en el stack (o activar *GitOps updates*).

El entorno debe ser **Docker standalone**: Swarm no admite `network_mode: host` como necesita la voz.

## Desarrollo local

```bash
cd api
pip install -r requirements-dev.txt
python -m pytest -q
```

Stack completo construyendo las imágenes en local:

```bash
cp .env.example .env   # y rellenar
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

## Primeros pasos tras desplegar

```bash
KEY=<ADMIN_API_KEY>
H=(-H "X-Admin-Key: $KEY" -H "Content-Type: application/json")
# Alta de cliente (devuelve su api_key)
curl -s "${H[@]}" -d '{"slug":"clinica-sol","name":"Clínica Sol"}' http://SERVIDOR:8080/api/admin/tenants
# Número de Netelip que suena en todos sus agentes
curl -s "${H[@]}" -d '{"e164":"34910000001"}' http://SERVIDOR:8080/api/admin/tenants/1/numbers
# Agente: devuelve usuario y contraseña SIP (101@clinica-sol)
curl -s "${H[@]}" -d '{"name":"Ana","extension":"101"}' http://SERVIDOR:8080/api/admin/tenants/1/agents
# WhatsApp: phone_number_id y token de la cuenta de Meta del cliente
curl -s "${H[@]}" -d '{"phone_number_id":"...","display_number":"34600000001","access_token":"..."}' \
  http://SERVIDOR:8080/api/admin/tenants/1/whatsapp
```

El webhook de WhatsApp en Meta apunta a `https://DOMINIO/api/webhooks/whatsapp` con `WHATSAPP_VERIFY_TOKEN`.

La consola está en `https://DOMINIO/`: se entra con la `api_key` del cliente.

## Estado

Hecho en este esqueleto:
- Modelo multi-cliente (partners, clientes, agentes, números, WhatsApp) y bandeja unificada.
- WhatsApp entrante y respuestas salientes, con deduplicación y validación de firma.
- Llamadas entrantes de Netelip a todos los agentes o a una extensión, llamadas internas y salientes con el número del cliente.
- Consola web mínima de la bandeja.

Siguiente:
- Softphone WebRTC en la consola (SIP.js contra `/ws`, con TURN).
- Email (buzones IMAP/Microsoft 365) como canal de la bandeja.
- Colas, horarios, IVR y buzón de voz; registro de llamadas (CDR) en la bandeja.
- Migraciones con Alembic, usuarios y roles en la consola, alta de WhatsApp por Embedded Signup.
