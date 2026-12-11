// Conector de WhatsApp por QR (protocolo de WhatsApp Web, librería Baileys).
// Una sesión por cliente de la centralita (id = slug del cliente). Solo se usa dentro de la red de Docker:
// la API le pide sesiones, QR y envíos; él le reenvía los mensajes a /webhooks/waweb.
//
// Aviso: no es la API oficial de WhatsApp. WhatsApp puede bloquear números que usen clientes no oficiales.
import { createServer } from "node:http";
import { mkdir, readdir, rm } from "node:fs/promises";
import path from "node:path";
import makeWASocket, {
  Browsers, DisconnectReason, fetchLatestBaileysVersion, isPnUser, useMultiFileAuthState,
} from "baileys";
import pino from "pino";
import QRCode from "qrcode";

const PORT = Number(process.env.PORT || 3000);
const DATA_DIR = process.env.DATA_DIR || "/data";
const API_URL = (process.env.API_URL || "http://api:8000").replace(/\/$/, "");
const SECRET = process.env.WAWEB_SECRET || "";
const log = pino({ level: process.env.LOG_LEVEL || "info" });
const quiet = pino({ level: "silent" });

if (!SECRET) { log.fatal("Falta WAWEB_SECRET"); process.exit(1); }

/** @type {Map<string, {sock: any, status: string, qr: string|null, me: string|null, stopping: boolean, retries: number}>} */
const sessions = new Map();
let waVersion = null;

const ID_RE = /^[a-z0-9][a-z0-9-]{1,62}$/;
const sessionDir = (id) => path.join(DATA_DIR, id);

function textOf(m) {
  const msg = m.message || {};
  const inner = msg.ephemeralMessage?.message || msg.viewOnceMessage?.message || msg;
  if (inner.conversation) return inner.conversation;
  if (inner.extendedTextMessage?.text) return inner.extendedTextMessage.text;
  for (const [k, label] of [["imageMessage", "imagen"], ["videoMessage", "vídeo"], ["documentMessage", "documento"]]) {
    if (inner[k]) return `[${label}]${inner[k].caption ? " " + inner[k].caption : ""}`;
  }
  if (inner.audioMessage) return "[audio]";
  if (inner.stickerMessage) return "[sticker]";
  if (inner.locationMessage) return "[ubicación]";
  if (inner.contactMessage) return `[contacto] ${inner.contactMessage.displayName || ""}`.trim();
  if (inner.buttonsResponseMessage) return inner.buttonsResponseMessage.selectedDisplayText || "";
  if (inner.listResponseMessage) return inner.listResponseMessage.title || "";
  return null; // protocolos, reacciones, etc.: no van a la bandeja
}

const phoneOf = (jid) => (jid || "").split("@")[0].split(":")[0];

async function postToApi(payload) {
  try {
    const res = await fetch(`${API_URL}/webhooks/waweb`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Waweb-Secret": SECRET },
      body: JSON.stringify(payload),
    });
    if (!res.ok) log.warn({ status: res.status }, "la API rechazó un mensaje");
  } catch (err) {
    log.warn({ err: err.message }, "no se pudo avisar a la API");
  }
}

async function start(id) {
  const existing = sessions.get(id);
  if (existing && !["closed", "logged_out"].includes(existing.status)) return existing;
  await mkdir(sessionDir(id), { recursive: true });
  const { state, saveCreds } = await useMultiFileAuthState(sessionDir(id));
  if (!waVersion) {
    try { waVersion = (await fetchLatestBaileysVersion()).version; } catch { waVersion = undefined; }
  }
  const s = existing || { sock: null, status: "starting", qr: null, me: null, stopping: false, retries: 0 };
  s.status = "starting"; s.qr = null; s.stopping = false;
  sessions.set(id, s);
  const sock = makeWASocket({
    auth: state, version: waVersion, logger: quiet, browser: Browsers.ubuntu("Centralita"),
    markOnlineOnConnect: false, syncFullHistory: false, generateHighQualityLinkPreview: false,
  });
  s.sock = sock;
  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", async (u) => {
    if (u.qr) {
      s.status = "qr";
      s.qr = await QRCode.toDataURL(u.qr, { margin: 1, width: 280 });
    }
    if (u.connection === "open") {
      s.status = "connected"; s.qr = null; s.retries = 0;
      s.me = phoneOf(sock.user?.id);
      log.info({ id, me: s.me }, "WhatsApp conectado");
      postToApi({ session: id, event: "status", status: "connected", phone: s.me });
    }
    if (u.connection === "close") {
      const code = u.lastDisconnect?.error?.output?.statusCode;
      if (code === DisconnectReason.loggedOut) {
        s.status = "logged_out"; s.qr = null; s.me = null;
        await rm(sessionDir(id), { recursive: true, force: true });
        log.info({ id }, "sesión cerrada desde el teléfono");
        postToApi({ session: id, event: "status", status: "logged_out" });
      } else if (!s.stopping) {
        s.status = "reconnecting";
        s.retries += 1;
        const wait = Math.min(60, 2 ** Math.min(s.retries, 6));
        log.info({ id, code, wait }, "reconectando");
        setTimeout(() => { s.status = "closed"; start(id).catch((e) => log.error(e)); }, wait * 1000);
      } else {
        s.status = "closed";
      }
    }
  });
  sock.ev.on("messages.upsert", async ({ messages, type }) => {
    if (type !== "notify" && type !== "append") return;
    for (const m of messages) {
      const key = m.key || {};
      const jid = [key.remoteJid, key.remoteJidAlt].find((j) => isPnUser(j));
      if (!jid) continue; // grupos, estados, canales o contactos sin número visible
      const text = textOf(m);
      if (text == null) continue;
      await postToApi({
        session: id, event: "message", id: key.id, direction: key.fromMe ? "out" : "in",
        phone: phoneOf(jid), name: key.fromMe ? null : (m.pushName || null), text,
        timestamp: Number(m.messageTimestamp || 0),
      });
    }
  });
  return s;
}

async function stop(id, logout) {
  const s = sessions.get(id);
  if (s?.sock) {
    s.stopping = true;
    try { logout ? await s.sock.logout() : s.sock.end(undefined); } catch { /* ya cerrada */ }
  }
  sessions.delete(id);
  if (logout) await rm(sessionDir(id), { recursive: true, force: true });
}

const view = (id) => {
  const s = sessions.get(id);
  return s ? { id, status: s.status, qr: s.qr, phone: s.me } : { id, status: "none", qr: null, phone: null };
};

function send(res, code, body) {
  res.writeHead(code, { "Content-Type": "application/json" });
  res.end(JSON.stringify(body));
}

async function readJson(req) {
  let raw = "";
  for await (const chunk of req) { raw += chunk; if (raw.length > 100_000) throw new Error("demasiado grande"); }
  return raw ? JSON.parse(raw) : {};
}

const server = createServer(async (req, res) => {
  try {
    if (req.url === "/health") return send(res, 200, { status: "ok", sessions: sessions.size });
    if (req.headers["x-waweb-secret"] !== SECRET) return send(res, 401, { detail: "no autorizado" });
    const m = req.url.match(/^\/sessions\/([^/]+)(\/messages)?$/);
    if (!m || !ID_RE.test(m[1])) return send(res, 404, { detail: "no encontrado" });
    const id = m[1];
    if (m[2]) {
      if (req.method !== "POST") return send(res, 405, { detail: "método no permitido" });
      const s = sessions.get(id);
      if (s?.status !== "connected") return send(res, 409, { detail: "WhatsApp no está conectado" });
      const { to, text } = await readJson(req);
      const digits = String(to || "").replace(/\D/g, "");
      if (!digits || !text) return send(res, 422, { detail: "faltan 'to' o 'text'" });
      const sent = await s.sock.sendMessage(`${digits}@s.whatsapp.net`, { text: String(text) });
      return send(res, 201, { id: sent?.key?.id || null });
    }
    if (req.method === "GET") return send(res, 200, view(id));
    if (req.method === "POST") { await start(id); await new Promise((r) => setTimeout(r, 1500)); return send(res, 200, view(id)); }
    if (req.method === "DELETE") { await stop(id, true); return send(res, 200, view(id)); }
    return send(res, 405, { detail: "método no permitido" });
  } catch (err) {
    log.error({ err: err.message }, "error atendiendo petición");
    return send(res, 500, { detail: err.message });
  }
});

await mkdir(DATA_DIR, { recursive: true });
// Al arrancar, se reabren las sesiones ya vinculadas.
for (const entry of await readdir(DATA_DIR, { withFileTypes: true })) {
  if (entry.isDirectory() && ID_RE.test(entry.name)) start(entry.name).catch((e) => log.error(e));
}
server.listen(PORT, () => log.info({ port: PORT }, "conector de WhatsApp por QR escuchando"));
for (const sig of ["SIGTERM", "SIGINT"]) {
  process.on(sig, async () => {
    for (const s of sessions.values()) { s.stopping = true; try { s.sock?.end(undefined); } catch { /* */ } }
    process.exit(0);
  });
}
