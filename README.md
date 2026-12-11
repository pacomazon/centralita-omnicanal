# SERVORA CALL CENTER

Plataforma multi-cliente de centralita virtual omnicanal que une voz IP (troncal de Netelip), WhatsApp (por QR o Cloud API) y correo en una sola bandeja. Se despliega con Docker en el CPD propio y se vende como servicio.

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
# Correo: buzón IMAP/SMTP del cliente (seguridad: ssl | starttls | none)
curl -s "${H[@]}" -d '{"address":"info@clinica-sol.es","display_name":"Clínica Sol",
  "imap_host":"imap.ejemplo.es","imap_port":993,"imap_security":"ssl",
  "smtp_host":"smtp.ejemplo.es","smtp_port":587,"smtp_security":"starttls",
  "username":"info@clinica-sol.es","password":"..."}' http://SERVIDOR:8080/api/admin/tenants/1/email
```

El webhook de WhatsApp en Meta apunta a `https://DOMINIO/api/webhooks/whatsapp` con `WHATSAPP_VERIFY_TOKEN`.

## Consola unificada

`https://SERVIDOR:8443/` (certificado autofirmado mientras no haya dominio; el navegador solo deja usar
el micrófono con https). Cada agente entra con **empresa** (slug del cliente), **extensión** y su
**contraseña SIP**. En una sola pantalla:

- Bandeja con WhatsApp, correo y llamadas, filtrable por canal; responder por WhatsApp o por correo
  (en el mismo hilo) y escribir correos nuevos.
- Teléfono en el navegador (JsSIP sobre `/ws` → FreeSWITCH): llamar a extensiones o números, contestar
  llamadas entrantes, silenciar, DTMF. Cada llamada queda registrada en la ficha del contacto.

Los buzones se revisan cada `EMAIL_POLL_SECONDS` (60 s) y con el botón «↻ Correo». Las integraciones
pueden seguir usando la `api_key` del cliente en la cabecera `X-Api-Key`.

## WhatsApp por QR

El servicio `whatsapp-web` vincula el WhatsApp de cada cliente como un dispositivo más (igual que WhatsApp Web),
sin alta en Meta. El administrador del cliente entra en la consola › Ajustes › WhatsApp › **Mostrar QR** y lo escanea
desde WhatsApp › Dispositivos vinculados. Los mensajes (también los que se escriben desde el móvil) llegan a la bandeja
y las respuestas de la consola salen por ese mismo número. Las sesiones se guardan en el volumen `sesiones-whatsapp`.

Requiere `WAWEB_SECRET` en el entorno (cualquier cadena larga aleatoria). **No es la vía oficial**: WhatsApp puede
bloquear números que usan clientes no oficiales. Sirve para pruebas y clientes pequeños; para vender a escala, la
vía buena es la Cloud API de Meta (`/admin/tenants/{id}/whatsapp`). Si un cliente tiene las dos, se usa el QR
mientras esté conectado.

## Contactos y telefonía

- **Contactos** (menú lateral): agenda compartida de la empresa. Importa `.vcf` (Android, iPhone/iCloud, Google
  Contactos) o `.csv` (Google, Outlook, Excel); une por teléfono o correo sin duplicar. Desde cada ficha: llamar,
  WhatsApp o correo.
- **Telefonía** (solo administradores): desvío de todas las llamadas, qué hacer si nadie contesta (contestador,
  desvío o colgar), horario de atención por días con dos tramos, locuciones (bienvenida, fuera de horario, saludo
  del contestador; se suben en cualquier formato o se graban con el micrófono y el navegador las pasa a WAV 8 kHz),
  extensiones con desvío propio y números de Netelip con su destino.
- **Contestador**: FreeSWITCH graba en el volumen `voz` (`/data/voz/<cliente>/buzon`) y la API pasa cada mensaje a la
  bandeja del contacto, con botón para escucharlo.
- **Llamadas internas**: se marca la extensión (o se pulsa en la lista «Extensiones» del teléfono).
- **Teléfonos IP de sobremesa** (Yealink, Grandstream, Fanvil…): en Telefonía › Extensiones › «Teléfono IP» salen los
  datos. Registrar/dominio = identificador del cliente (p. ej. `demo`), proxy de salida = `SIP_HOST:5070` (por defecto
  `AGENTS_IP`), usuario = extensión, contraseña = la de la consola.

## Estado

Hecho en este esqueleto:
- Modelo multi-cliente (partners, clientes, agentes, números, WhatsApp) y bandeja unificada.
- WhatsApp entrante y respuestas salientes, con deduplicación y validación de firma.
- Llamadas entrantes de Netelip a todos los agentes o a una extensión, llamadas internas y salientes con el número del cliente.
- Correo como canal (IMAP entrante, SMTP saliente en hilo).
- Consola unificada con inicio de sesión de agentes y softphone WebRTC.

Siguiente:
- TURN en el softphone para agentes fuera de la red interna; registro de llamadas en servidor (CDR).
- Microsoft 365 / Gmail con OAuth para el correo; adjuntos.
- Colas, horarios, IVR y buzón de voz.
- Migraciones con Alembic, usuarios y roles en la consola, alta de WhatsApp por Embedded Signup.

## Planes y facturación

Cada cliente tiene un plan con tres cupos independientes (vacío = sin límite): **extensiones**, **números** y **llamadas a la vez** (canales externos simultáneos; FreeSWITCH rechaza con «ocupado» la que se pase).
El cliente ve su uso en la consola (Telefonía) y no puede pasar de su plan.

El dueño de la plataforma lo gestiona en **/plataforma** con la clave `ADMIN_API_KEY`: alta de clientes con su primer administrador, cupos, activar/desactivar y el **consumo del mes** (extensiones, números y minutos salientes/entrantes/internos) descargable en CSV para facturar.
Los minutos salen del registro de llamadas que FreeSWITCH envía al terminar cada una (`mod_xml_cdr` → `/freeswitch/cdr`).
