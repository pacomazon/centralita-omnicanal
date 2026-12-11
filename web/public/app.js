// Consola de SERVORA CALL CENTER: bandeja (WhatsApp, correo, llamadas) + softphone WebRTC.
"use strict";

const $ = (id) => document.getElementById(id);
const API = "/api";
const POLL_MS = 5000;

const state = {
  token: localStorage.getItem("centralita.token"),
  session: null,        // respuesta de /auth/me
  channel: "",
  status: "open",
  convs: [],
  current: null,        // conversación abierta
  ua: null,             // JsSIP.UA
  call: null,           // { rtc, direction, number, answeredAt, timer, ended }
};

// ------------------------------------------------------------------ utilidades

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) =>
  ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

const CHANNEL_LABEL = { whatsapp: "WhatsApp", email: "Correo", voice: "Llamada" };

function fmtTime(iso) {
  if (!iso) return "";
  const d = new Date(iso.endsWith("Z") || iso.includes("+") ? iso : iso + "Z");
  const today = new Date().toDateString() === d.toDateString();
  return today ? d.toLocaleTimeString("es-ES", { hour: "2-digit", minute: "2-digit" })
               : d.toLocaleString("es-ES", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function fmtDuration(sec) {
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, "0")}`;
}

async function api(path, { method = "GET", body } = {}) {
  const headers = { Authorization: `Bearer ${state.token}` };
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const res = await fetch(API + path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
  if (res.status === 401 && path !== "/auth/login") { logout(); throw new Error("Sesión caducada"); }
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : res.statusText);
  return data;
}

const AV_COLORS = ["#4f46e5", "#0891b2", "#7c3aed", "#0d9488", "#db2777", "#ea580c", "#2563eb", "#16a34a"];
function initials(name) {
  const w = String(name || "?").replace(/[^\p{L}\p{N} ]/gu, " ").trim().split(/\s+/).filter(Boolean);
  if (!w.length) return "#";
  return (w.length > 1 ? w[0][0] + w[1][0] : w[0].slice(0, 2)).toUpperCase();
}
function avatarColor(key) {
  let h = 0; for (const ch of String(key)) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return AV_COLORS[h % AV_COLORS.length];
}
const PERSON = '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M4 21a8 8 0 0 1 16 0"/></svg>';
function avatarInner(name) { return /\p{L}/u.test(String(name || "")) ? esc(initials(name)) : PERSON; }
function setAvatar(el, name, key) {
  el.innerHTML = avatarInner(name);
  el.style.background = avatarColor(key ?? name);
}
const CH_ICON = {
  whatsapp: '<svg viewBox="0 0 24 24"><path d="M21 12a8.5 8.5 0 0 1-12.6 7.4L3 21l1.6-5.2A8.5 8.5 0 1 1 21 12z"/></svg>',
  email: '<svg viewBox="0 0 24 24"><rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/></svg>',
  voice: '<svg viewBox="0 0 24 24"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1.9.4 1.8.7 2.7a2 2 0 0 1-.5 2.1L8 9.8a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.7.7a2 2 0 0 1 1.7 2z"/></svg>',
};

function contactLabel(c) {
  return c.name || c.phone || c.email || "Sin nombre";
}

// ------------------------------------------------------------------ sesión

$("loginForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  $("loginError").textContent = "";
  try {
    const res = await fetch(`${API}/auth/login`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tenant: f.get("tenant"), extension: f.get("extension"), password: f.get("password") }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "No se pudo entrar");
    state.token = data.token;
    localStorage.setItem("centralita.token", data.token);
    ev.target.reset();
    start();
  } catch (e) {
    $("loginError").textContent = e.message;
  }
});

$("logout").addEventListener("click", logout);

function logout() {
  localStorage.removeItem("centralita.token");
  state.token = null;
  state.session = null;
  if (state.ua) { try { state.ua.stop(); } catch (_) { /* ya parado */ } state.ua = null; }
  $("app").hidden = true;
  $("login").hidden = false;
}

async function start() {
  if (!state.token) { $("login").hidden = false; return; }
  try {
    state.session = await api("/auth/me");
  } catch (_) {
    return;
  }
  const s = state.session;
  $("who").textContent = `${s.agent.name} · ext. ${s.agent.extension} · ${s.tenant.name}`;
  setAvatar($("meAvatar"), s.agent.name, "me");
  $("meAvatar").title = $("who").textContent;
  $("openSettings").hidden = s.agent.role !== "admin";
  $("navTel").hidden = s.agent.role !== "admin";
  $("login").hidden = true;
  $("app").hidden = false;
  loadConversations();
  startPhone();
  if (typeof loadDirectory === "function") loadDirectory();
}

// ------------------------------------------------------------------ bandeja

document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
  state.channel = b.dataset.channel;
  loadConversations();
}));
$("search").addEventListener("input", () => renderList());
$("statusFilter").addEventListener("change", (e) => { state.status = e.target.value; loadConversations(); });

async function loadConversations() {
  if (!state.session) return;
  const q = new URLSearchParams({ status: state.status });
  if (state.channel) q.set("channel", state.channel);
  try {
    state.convs = await api(`/conversations?${q}`);
  } catch (_) { return; }
  renderList();
}

function renderList() {
  const ul = $("convList");
  const q = $("search").value.trim().toLowerCase();
  const rows = state.convs.map((c) => {
    const last = c.last;
    const prev = last ? (last.subject && c.channel === "email" ? `${last.subject} — ${last.body}` : last.body) : "";
    return { c, prev, name: contactLabel(c.contact) };
  }).filter((r) => !q || `${r.name} ${r.prev} ${r.c.contact?.phone || ""} ${r.c.contact?.email || ""}`.toLowerCase().includes(q));
  $("convCount").textContent = rows.length ? `${rows.length} conversaci${rows.length === 1 ? "ón" : "ones"}` : "";
  if (!rows.length) {
    ul.innerHTML = `<li class="empty-list">${q ? "Nada coincide con la búsqueda." : `No hay conversaciones${state.channel ? " en este canal" : ""}.`}</li>`;
    return;
  }
  ul.innerHTML = rows.map(({ c, prev, name }) => {
    const last = c.last;
    const key = c.contact?.id ?? name;
    return `<li data-id="${c.id}" class="${state.current?.id === c.id ? "sel" : ""}">
      <div class="avatar" style="background:${avatarColor(key)}">${avatarInner(name)}
        <span class="ch ${c.channel}" title="${CHANNEL_LABEL[c.channel] || esc(c.channel)}">${CH_ICON[c.channel] || ""}</span></div>
      <div class="conv-main">
        <div class="conv-top"><span class="conv-name">${esc(name)}</span>
          <span class="conv-time">${fmtTime(c.updated_at)}</span></div>
        <div class="conv-prev">${last?.direction === "out" ? "<b>Tú:</b> " : ""}${esc(prev)}</div>
      </div></li>`;
  }).join("");
  ul.querySelectorAll("li[data-id]").forEach((li) =>
    li.addEventListener("click", () => openConversation(Number(li.dataset.id))));
}

async function openConversation(id) {
  const conv = state.convs.find((c) => c.id === id);
  if (!conv) return;
  state.current = conv;
  renderList();
  $("threadEmpty").hidden = true;
  $("threadView").hidden = false;
  const c = conv.contact;
  $("tName").textContent = contactLabel(c);
  setAvatar($("tAvatar"), contactLabel(c), c?.id ?? contactLabel(c));
  $("tMeta").textContent = [CHANNEL_LABEL[conv.channel], c.phone, c.email].filter(Boolean).join(" · ");
  $("tCall").hidden = !c.phone;
  $("tClose").hidden = conv.status === "closed";
  const writable = conv.channel === "whatsapp" || conv.channel === "email";
  $("composerBody").placeholder = conv.channel === "whatsapp"
    ? "Escribe un mensaje… (Intro para enviar, Mayús+Intro para otra línea)"
    : "Escribe una respuesta… (Ctrl+Intro para enviar)";
  $("composer").hidden = !writable;
  $("voiceNote").hidden = writable;
  $("composerError").textContent = "";
  await loadMessages(true);
}

async function loadMessages(scroll) {
  const conv = state.current;
  if (!conv) return;
  let msgs;
  try { msgs = await api(`/conversations/${conv.id}/messages`); } catch (_) { return; }
  if (state.current?.id !== conv.id) return;
  const box = $("messages");
  const atBottom = box.scrollHeight - box.scrollTop - box.clientHeight < 40;
  box.innerHTML = msgs.map((m) => {
    const call = conv.channel === "voice";
    const subj = m.subject && conv.channel === "email" ? `<div class="subj">${esc(m.subject)}</div>` : "";
    if (call) return `<div class="msg call${m.voicemail ? " vm" : ""}">${CH_ICON.voice}<span class="body">${esc(m.body)}</span>` +
      (m.voicemail ? `<button class="vm-play" data-vm="${m.id}" title="Escuchar">▶ Escuchar</button>` : "") +
      `<span class="time">${fmtTime(m.created_at)}</span></div>`;
    return `<div class="msg ${m.direction}">${subj}<div class="body">${esc(m.body)}</div>` +
      `<div class="time">${fmtTime(m.created_at)}</div></div>`;
  }).join("");
  const lastSubject = [...msgs].reverse().find((m) => m.subject)?.subject;
  $("composerSubject").textContent = conv.channel === "email" && lastSubject
    ? `Asunto: ${/^re:/i.test(lastSubject) ? lastSubject : "Re: " + lastSubject}` : "";
  box.querySelectorAll(".vm-play").forEach((b) => b.addEventListener("click", () =>
    playAuthed(`/voicemail/${b.dataset.vm}`, b)));
  if (scroll || atBottom) box.scrollTop = box.scrollHeight;
}

$("composer").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = $("composerBody").value.trim();
  if (!body || !state.current) return;
  const btn = ev.target.querySelector("button");
  btn.disabled = true;
  $("composerError").textContent = "";
  try {
    await api(`/conversations/${state.current.id}/messages`, { method: "POST", body: { body } });
    $("composerBody").value = "";
    await loadMessages(true);
    loadConversations();
  } catch (e) {
    $("composerError").textContent = e.message;
  } finally {
    btn.disabled = false;
  }
});
$("composerBody").addEventListener("input", (e) => {
  e.target.style.height = "auto";
  e.target.style.height = Math.min(e.target.scrollHeight, 160) + "px";
});
$("composerBody").addEventListener("keydown", (e) => {
  if (e.key !== "Enter" || e.isComposing) return;
  // WhatsApp: Intro envía y Mayús+Intro hace salto de línea. Correo: Ctrl+Intro envía.
  const wa = state.current?.channel === "whatsapp";
  if ((wa && !e.shiftKey) || e.ctrlKey || e.metaKey) {
    e.preventDefault();
    $("composer").requestSubmit();
  }
});

$("tClose").addEventListener("click", async () => {
  if (!state.current) return;
  await api(`/conversations/${state.current.id}/close`, { method: "POST" });
  state.current = null;
  $("threadView").hidden = true;
  $("threadEmpty").hidden = false;
  loadConversations();
});

$("tCall").addEventListener("click", () => {
  const phone = state.current?.contact.phone;
  if (phone) { $("dialNumber").value = phone; dial(phone); }
});

$("checkMail").addEventListener("click", async () => {
  const btn = $("checkMail");
  btn.disabled = true;
  try {
    const res = await api("/email/poll", { method: "POST" });
    const errors = res.filter((r) => r.error);
    if (!res.length) alertNote("No hay ningún buzón de correo conectado.");
    else if (errors.length) alertNote(`Error con ${errors[0].address}: ${errors[0].error}`);
    loadConversations();
  } catch (e) {
    alertNote(e.message);
  } finally {
    btn.disabled = false;
  }
});

function alertNote(text) {
  $("composerError").textContent = "";
  const ul = $("convList");
  const li = document.createElement("li");
  li.className = "empty-list error";
  li.textContent = text;
  ul.prepend(li);
  setTimeout(() => li.remove(), 6000);
}

// Correo nuevo
$("newMail").addEventListener("click", () => {
  $("mailError").textContent = "";
  $("mailDialog").showModal();
});
$("mailForm").addEventListener("submit", async (ev) => {
  if (ev.submitter?.value !== "send") return;
  ev.preventDefault();
  const f = new FormData(ev.target);
  $("mailSend").disabled = true;
  try {
    const res = await api("/conversations/email", {
      method: "POST", body: { to: f.get("to"), subject: f.get("subject"), body: f.get("body") },
    });
    ev.target.reset();
    $("mailDialog").close();
    await loadConversations();
    openConversation(res.conversation_id);
  } catch (e) {
    $("mailError").textContent = e.message;
  } finally {
    $("mailSend").disabled = false;
  }
});

setInterval(() => {
  if (!state.session || document.hidden) return;
  loadConversations();
  loadMessages(false);
}, POLL_MS);

// ------------------------------------------------------------------ teléfono (JsSIP + FreeSWITCH)

function setSipState(text, kind) {
  const el = $("sipState");
  el.textContent = text;
  el.className = `pill ${kind || ""}`;
}

function startPhone() {
  if (!window.isSecureContext) $("secureWarn").hidden = false;
  if (typeof JsSIP === "undefined") { setSipState("no disponible", "bad"); return; }
  const sip = state.session.sip;
  const wsUrl = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}${sip.ws_path}`;
  const socket = new JsSIP.WebSocketInterface(wsUrl);
  const ua = new JsSIP.UA({
    sockets: [socket],
    uri: `sip:${sip.user}@${sip.domain}`,
    password: sip.password,
    display_name: state.session.agent.name,
    register: true,
    session_timers: false,
    user_agent: "SERVORA CALL CENTER consola",
  });
  ua.on("connecting", () => setSipState("conectando…"));
  ua.on("disconnected", () => setSipState("sin conexión", "bad"));
  ua.on("registered", () => setSipState("listo", "ok"));
  ua.on("unregistered", () => setSipState("no registrado", "bad"));
  ua.on("registrationFailed", (e) => setSipState(`error (${e.cause})`, "bad"));
  ua.on("newRTCSession", ({ session, originator }) => {
    if (originator === "remote") onIncoming(session);
  });
  ua.start();
  state.ua = ua;
}

const callOptions = () => ({
  mediaConstraints: { audio: true, video: false },
  pcConfig: { iceServers: [] },
  rtcOfferConstraints: { offerToReceiveAudio: true, offerToReceiveVideo: false },
});

function dial(number) {
  number = (number || "").replace(/[^\d*#+]/g, "");
  if (!number) return;
  if (state.call) return;
  if (!state.ua?.isRegistered()) { setSipState("no registrado: no se puede llamar", "bad"); return; }
  const domain = state.session.sip.domain;
  const rtc = state.ua.call(`sip:${number}@${domain}`, callOptions());
  beginCall(rtc, "out", number);
  showCall(`Llamando a ${labelFor(number)}`, "Marcando…", false);
}

function onIncoming(rtc) {
  if (state.call) { rtc.terminate({ status_code: 486, reason_phrase: "Busy Here" }); return; }
  const from = rtc.remote_identity;
  const number = from.uri.user;
  beginCall(rtc, "in", number);
  showCall(from.display_name ? `${from.display_name} (${number})` : number, "Llamada entrante", true);
  ring(true);
  if (Notification?.permission === "granted" && document.hidden) {
    new Notification("Llamada entrante", { body: number });
  }
}

function beginCall(rtc, direction, number) {
  const call = { rtc, direction, number, answeredAt: null, timer: null, ended: false, cause: null };
  state.call = call;
  rtc.on("peerconnection", ({ peerconnection }) => attachAudio(peerconnection));
  if (rtc.connection) attachAudio(rtc.connection);
  rtc.on("progress", () => { if (direction === "out") $("callState").textContent = "Sonando…"; });
  rtc.on("accepted", () => {
    call.answeredAt = Date.now();
    ring(false);
    $("callState").textContent = "En llamada";
    $("answerBtn").hidden = true;
    $("muteBtn").hidden = false;
    call.timer = setInterval(() => {
      $("callTimer").textContent = fmtDuration(Math.round((Date.now() - call.answeredAt) / 1000));
    }, 500);
  });
  rtc.on("ended", () => endCall("answered"));
  rtc.on("failed", (e) => {
    call.cause = e.cause;
    const rejected = e.cause === JsSIP.C.causes.REJECTED || e.cause === JsSIP.C.causes.BUSY;
    const missed = direction === "in" && (e.cause === JsSIP.C.causes.CANCELED || e.cause === JsSIP.C.causes.NO_ANSWER);
    endCall(missed ? "missed" : rejected ? "rejected" : "failed", e.cause);
  });
}

function attachAudio(pc) {
  pc.addEventListener("track", (ev) => {
    $("remoteAudio").srcObject = ev.streams[0] || new MediaStream([ev.track]);
  });
}

function showCall(who, st, incoming) {
  $("callPanel").hidden = false;
  $("callPanel").classList.toggle("ringing", incoming);
  $("callWho").textContent = who;
  $("callState").textContent = st;
  $("callTimer").textContent = "0:00";
  $("answerBtn").hidden = !incoming;
  $("muteBtn").hidden = true;
  $("muteBtn").textContent = "Silenciar";
  $("callBtn").disabled = true;
}

async function endCall(status, cause) {
  const call = state.call;
  if (!call || call.ended) return;
  call.ended = true;
  ring(false);
  clearInterval(call.timer);
  const duration = call.answeredAt ? Math.round((Date.now() - call.answeredAt) / 1000) : 0;
  const finalStatus = call.answeredAt ? "answered" : status;
  $("callState").textContent = call.answeredAt ? "Llamada terminada" : `No conectada${cause ? ` (${cause})` : ""}`;
  $("callPanel").classList.remove("ringing");
  $("answerBtn").hidden = true;
  $("muteBtn").hidden = true;
  state.call = null;
  $("callBtn").disabled = false;
  setTimeout(() => { if (!state.call) $("callPanel").hidden = true; }, 2500);
  if (isExtension(call.number)) return;  // las llamadas internas no van a la bandeja
  try {
    await api("/calls", {
      method: "POST",
      body: { direction: call.direction, number: call.number, status: finalStatus, duration_s: duration,
              agent_extension: state.session.agent.extension },
    });
    loadConversations();
  } catch (_) { /* el registro de la llamada no debe romper la consola */ }
}

$("answerBtn").addEventListener("click", () => {
  if (state.call?.direction === "in") state.call.rtc.answer(callOptions());
});
$("hangupBtn").addEventListener("click", () => {
  const call = state.call;
  if (!call) { $("callPanel").hidden = true; return; }
  try { call.rtc.terminate(); } catch (_) { endCall("failed"); }
});
$("muteBtn").addEventListener("click", () => {
  const rtc = state.call?.rtc;
  if (!rtc) return;
  if (rtc.isMuted().audio) { rtc.unmute({ audio: true }); $("muteBtn").textContent = "Silenciar"; }
  else { rtc.mute({ audio: true }); $("muteBtn").textContent = "Activar micro"; }
});
$("callBtn").addEventListener("click", () => dial($("dialNumber").value));
$("dialNumber").addEventListener("keydown", (e) => { if (e.key === "Enter") dial($("dialNumber").value); });
document.querySelectorAll(".keypad button").forEach((b) => b.addEventListener("click", () => {
  const digit = b.textContent;
  if (state.call?.answeredAt) { state.call.rtc.sendDTMF(digit); return; }
  $("dialNumber").value += digit;
}));

// Tono de llamada entrante con WebAudio (sin ficheros de audio)
let ringCtx = null, ringTimer = null;
function ring(on) {
  if (!on) {
    clearInterval(ringTimer); ringTimer = null;
    if (ringCtx) { ringCtx.close(); ringCtx = null; }
    return;
  }
  if (ringTimer) return;
  try { ringCtx = new AudioContext(); } catch (_) { return; }
  const beep = () => {
    const o = ringCtx.createOscillator(), g = ringCtx.createGain();
    o.frequency.value = 440; g.gain.value = 0.08;
    o.connect(g).connect(ringCtx.destination);
    o.start(); o.stop(ringCtx.currentTime + 0.8);
  };
  beep();
  ringTimer = setInterval(beep, 2500);
}

// ------------------------------------------------------------------ ajustes (administradores)

const NETELIP_STATES = {
  REGED: ["registrada", "ok"], PENDIENTE: ["aplicando cambios…", ""], TRYING: ["conectando…", ""],
  REGISTER: ["conectando…", ""], FAIL_WAIT: ["error de registro: revisa usuario y contraseña", "bad"],
  FAILED: ["error de registro", "bad"], NOREG: ["sin registro", "bad"], SIN_REGISTRO: ["no cargada todavía", ""],
};

function setPill(el, text, kind) { el.textContent = text || ""; el.className = `pill ${kind || ""}`; }

function showNetelipStatus(n) {
  if (!n) return setPill($("netelipStatus"), "Sin configurar");
  const [txt, kind] = NETELIP_STATES[n.status] || [n.status || "", ""];
  setPill($("netelipStatus"), n.active ? `Estado: ${txt}` : "Desactivada", n.active ? kind : "");
}

// Refresco periódico solo de los estados (no toca lo que se esté escribiendo en los formularios).
async function refreshSettingsStatus() {
  showNetelipStatus(await api("/settings/netelip"));
  await loadWhatsAppQr();
}

async function loadSettings() {
  const [n, e] = await Promise.all([api("/settings/netelip"), api("/settings/email")]);
  const nf = $("netelipForm");
  if (n) {
    nf.username.value = n.username; nf.host.value = n.host; nf.caller_id.value = n.caller_id || "";
    nf.active.checked = n.active;
  }
  showNetelipStatus(n);
  nf.password.required = !n?.has_password;
  const ef = $("emailForm");
  if (e) {
    for (const k of ["address", "display_name", "username", "imap_host", "imap_port", "imap_security",
                     "smtp_host", "smtp_port", "smtp_security"]) ef[k].value = e[k] ?? "";
    setPill($("emailStatus"), e.last_error ? `Error: ${e.last_error}` : "Conectado", e.last_error ? "bad" : "ok");
  } else {
    setPill($("emailStatus"), "Sin configurar");
  }
  ef.password.required = !e?.has_password;
  await loadWhatsAppQr();
}

const WA_STATES = {
  connected: ["Conectado", "ok"], qr: ["Esperando a que escanees el QR", ""], starting: ["Arrancando…", ""],
  reconnecting: ["Reconectando…", ""], logged_out: ["Desvinculado desde el móvil", "bad"],
  closed: ["Desconectado", "bad"], none: ["Sin vincular", ""],
};

function showWhatsAppQr(w) {
  const [txt, kind] = WA_STATES[w.status] || [w.status, ""];
  setPill($("waStatus"), w.status === "connected" && w.phone ? `${txt}: +${w.phone}` : txt, kind);
  $("waQr").hidden = !w.qr;
  if (w.qr) $("waQr").src = w.qr;
  $("waStart").hidden = ["connected", "qr", "starting", "reconnecting"].includes(w.status);
  $("waLogout").hidden = w.status === "none";
}

async function loadWhatsAppQr() {
  const w = await api("/settings/whatsapp-qr");
  if (!w.enabled) {
    setPill($("waStatus"), "El conector de WhatsApp por QR no está instalado en el servidor");
    $("waStart").hidden = true; $("waLogout").hidden = true; $("waQr").hidden = true;
    return;
  }
  showWhatsAppQr(w);
}

$("waStart").addEventListener("click", async () => {
  $("waMsg").textContent = "";
  $("waStart").disabled = true;
  try { showWhatsAppQr(await api("/settings/whatsapp-qr", { method: "POST" })); }
  catch (err) { $("waMsg").textContent = err.message; }
  finally { $("waStart").disabled = false; }
});

$("waLogout").addEventListener("click", async () => {
  $("waMsg").textContent = "";
  try { showWhatsAppQr(await api("/settings/whatsapp-qr", { method: "DELETE" })); }
  catch (err) { $("waMsg").textContent = err.message; }
});

let settingsTimer = null;
$("openSettings").addEventListener("click", async () => {
  $("netelipMsg").textContent = ""; $("emailMsg").textContent = ""; $("waMsg").textContent = "";
  $("settingsDialog").showModal();
  try { await loadSettings(); } catch (err) { $("netelipMsg").textContent = err.message; }
  clearInterval(settingsTimer);
  settingsTimer = setInterval(() => { if ($("settingsDialog").open) refreshSettingsStatus().catch(() => {}); }, 4000);
});
$("closeSettings").addEventListener("click", () => { $("settingsDialog").close(); clearInterval(settingsTimer); });

$("netelipForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  $("netelipMsg").textContent = "";
  try {
    await api("/settings/netelip", { method: "PUT", body: {
      username: f.username.value, password: f.password.value || null, host: f.host.value,
      caller_id: f.caller_id.value || null, active: f.active.checked } });
    f.password.value = "";
    await loadSettings();
  } catch (err) { $("netelipMsg").textContent = err.message; }
});

$("emailForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = ev.target;
  const btn = f.querySelector("button.primary");
  btn.disabled = true;
  $("emailMsg").textContent = "";
  try {
    const body = {};
    for (const k of ["address", "display_name", "username", "imap_host", "imap_security", "smtp_host", "smtp_security"]) body[k] = f[k].value;
    body.imap_port = Number(f.imap_port.value); body.smtp_port = Number(f.smtp_port.value);
    body.password = f.password.value || null;
    await api("/settings/email", { method: "PUT", body });
    f.password.value = "";
    await loadSettings();
    loadConversations();
  } catch (err) { $("emailMsg").textContent = err.message; }
  finally { btn.disabled = false; }
});

if ("Notification" in window && Notification.permission === "default") {
  document.addEventListener("click", () => Notification.requestPermission(), { once: true });
}

start();
