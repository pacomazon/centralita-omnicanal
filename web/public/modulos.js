// Consola de SERVORA CALL CENTER: vistas de Contactos y Telefonía, extensiones internas y audio.
// Usa las utilidades de app.js ($, state, api, esc, setAvatar, dial…).
"use strict";

// ------------------------------------------------------------------ navegación entre vistas

const VIEWS = { inbox: [".sidebar", ".thread"], contacts: ["#contactsView"], tel: ["#telView"] };

function showView(view) {
  document.querySelectorAll(".rail-btn[data-view]").forEach((b) => b.classList.toggle("on", b.dataset.view === view));
  for (const [name, sels] of Object.entries(VIEWS)) {
    sels.forEach((sel) => { document.querySelector(sel).hidden = name !== view; });
  }
  $("app").dataset.view = view;
  if (view === "contacts") loadContacts();
  if (view === "tel") loadTelephony();
}
document.querySelectorAll(".rail-btn[data-view]").forEach((b) =>
  b.addEventListener("click", () => showView(b.dataset.view)));

// ------------------------------------------------------------------ audio con sesión

async function fetchBlob(path) {
  const res = await fetch(API + path, { headers: { Authorization: `Bearer ${state.token}` } });
  if (!res.ok) throw new Error(res.status === 404 ? "No disponible" : res.statusText);
  return res.blob();
}

let currentAudio = null;
async function playAuthed(path, btn) {
  if (currentAudio) { currentAudio.pause(); currentAudio.btn.textContent = currentAudio.label; }
  if (currentAudio?.path === path) { currentAudio = null; return; }
  const label = btn.textContent;
  try {
    btn.textContent = "…";
    const url = URL.createObjectURL(await fetchBlob(path));
    const audio = new Audio(url);
    currentAudio = Object.assign(audio, { path, btn, label });
    audio.addEventListener("ended", () => { btn.textContent = label; currentAudio = null; URL.revokeObjectURL(url); });
    btn.textContent = "■ Parar";
    await audio.play();
  } catch (e) {
    btn.textContent = label;
    alert(`No se pudo reproducir: ${e.message}`);
  }
}

// Cualquier audio (archivo o grabación) a WAV PCM 16 bits mono 8 kHz, el formato de la línea telefónica.
async function toPhoneWav(arrayBuffer) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx();
  let decoded;
  try { decoded = await ctx.decodeAudioData(arrayBuffer); } finally { ctx.close(); }
  const rate = 8000;
  const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(decoded.duration * rate)), rate);
  const src = off.createBufferSource();
  src.buffer = decoded;
  src.connect(off.destination);
  src.start();
  const pcm = (await off.startRendering()).getChannelData(0);
  const buf = new ArrayBuffer(44 + pcm.length * 2);
  const v = new DataView(buf);
  const str = (o, t) => [...t].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, "RIFF"); v.setUint32(4, 36 + pcm.length * 2, true); str(8, "WAVE");
  str(12, "fmt "); v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true);
  v.setUint32(24, rate, true); v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true);
  str(36, "data"); v.setUint32(40, pcm.length * 2, true);
  let peak = 0;
  for (const x of pcm) peak = Math.max(peak, Math.abs(x));
  const gain = peak > 0 && peak < 0.5 ? 0.9 / peak : 1;  // sube el volumen de grabaciones flojas
  for (let i = 0; i < pcm.length; i++) {
    const x = Math.max(-1, Math.min(1, pcm[i] * gain));
    v.setInt16(44 + i * 2, x < 0 ? x * 0x8000 : x * 0x7fff, true);
  }
  return new Blob([buf], { type: "audio/wav" });
}

async function apiRaw(path, method, blob, type) {
  const res = await fetch(API + path, {
    method, body: blob, headers: { Authorization: `Bearer ${state.token}`, "Content-Type": type },
  });
  const data = res.headers.get("content-type")?.includes("json") ? await res.json() : null;
  if (!res.ok) throw new Error(data?.detail ? (typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail)) : res.statusText);
  return data;
}

// ------------------------------------------------------------------ extensiones (llamadas internas)

let directory = [];
const isExtension = (n) => /^\d{2,6}$/.test(String(n || ""));
const labelFor = (n) => {
  const a = directory.find((d) => d.extension === String(n));
  return a ? `${a.name} (ext. ${a.extension})` : n;
};

async function loadDirectory() {
  try { directory = await api("/agents/directory"); } catch (_) { return; }
  const me = state.session?.agent.extension;
  const others = directory.filter((d) => d.extension !== me);
  $("extList").innerHTML = others.length ? others.map((d) => `
    <li><div class="avatar sm" style="background:${avatarColor("ext" + d.extension)}">${avatarInner(d.name)}</div>
      <div class="ext-main"><b>${esc(d.name)}</b><span>ext. ${esc(d.extension)}</span></div>
      <button class="ext-call" data-ext="${esc(d.extension)}" title="Llamar a ${esc(d.name)}" aria-label="Llamar">${CH_ICON.voice}</button></li>`).join("")
    : `<li class="muted small">No hay más extensiones.</li>`;
  $("extList").querySelectorAll(".ext-call").forEach((b) => b.addEventListener("click", () => {
    $("dialNumber").value = b.dataset.ext;
    dial(b.dataset.ext);
  }));
}

// ------------------------------------------------------------------ contactos

let contacts = [];
let contactTimer = null;

async function loadContacts() {
  const q = $("contactSearch").value.trim();
  try { contacts = await api(`/contacts?q=${encodeURIComponent(q)}`); } catch (e) { return; }
  $("contactsCount").textContent = `${contacts.length} contacto${contacts.length === 1 ? "" : "s"}${q ? " encontrados" : ""}`;
  const ul = $("contactList");
  if (!contacts.length) {
    ul.innerHTML = `<li class="empty-list">${q ? "Nada coincide con la búsqueda." : "Aún no hay contactos. Impórtalos desde el móvil o Google, o crea uno nuevo."}</li>`;
    return;
  }
  ul.innerHTML = contacts.map((c) => {
    const name = c.name || (c.phone ? `+${c.phone}` : c.email);
    return `<li data-id="${c.id}">
      <div class="avatar" style="background:${avatarColor(c.id)}">${avatarInner(c.name || "")}</div>
      <div class="c-main"><b>${esc(name)}</b><span>${esc(c.company || "")}</span></div>
      <div class="c-col">${c.phone ? esc("+" + c.phone) : "<span class='muted'>—</span>"}</div>
      <div class="c-col c-mail">${c.email ? esc(c.email) : "<span class='muted'>—</span>"}</div>
      <div class="c-actions">
        ${c.phone ? `<button class="icon-btn" data-act="call" title="Llamar">${CH_ICON.voice}</button>
        <button class="icon-btn wa" data-act="wa" title="WhatsApp">${CH_ICON.whatsapp}</button>` : ""}
        ${c.email ? `<button class="icon-btn" data-act="mail" title="Correo">${CH_ICON.email}</button>` : ""}
        <button class="icon-btn" data-act="edit" title="Editar"><svg viewBox="0 0 24 24"><path d="M12 20h9M16.5 3.5a2.1 2.1 0 0 1 3 3L7 19l-4 1 1-4z"/></svg></button>
      </div></li>`;
  }).join("");
  ul.querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", (ev) => {
    ev.stopPropagation();
    const c = contacts.find((x) => x.id === Number(b.closest("li").dataset.id));
    contactAction(b.dataset.act, c);
  }));
  ul.querySelectorAll("li[data-id]").forEach((li) => li.addEventListener("dblclick", () =>
    contactAction("edit", contacts.find((x) => x.id === Number(li.dataset.id)))));
}

function contactAction(act, c) {
  if (act === "call") { $("dialNumber").value = c.phone; dial(c.phone); }
  if (act === "edit") openContact(c);
  if (act === "mail") {
    $("mailForm").reset();
    $("mailForm").elements.to.value = c.email;
    $("mailError").textContent = "";
    $("mailDialog").showModal();
  }
  if (act === "wa") {
    waContact = c;
    $("waTo").textContent = c.name || `+${c.phone}`;
    $("waForm").reset();
    $("waError").textContent = "";
    $("waDialog").showModal();
  }
}

$("contactSearch").addEventListener("input", () => {
  clearTimeout(contactTimer);
  contactTimer = setTimeout(loadContacts, 250);
});

let editing = null;
function openContact(c) {
  editing = c || null;
  const f = $("contactForm");
  f.reset();
  for (const k of ["name", "phone", "email", "company", "notes"]) f.elements[k].value = c?.[k] || "";
  if (c?.phone) f.elements.phone.value = "+" + c.phone;
  $("contactTitle").textContent = c ? "Editar contacto" : "Nuevo contacto";
  $("contactDelete").hidden = !c;
  $("contactError").textContent = "";
  $("contactDialog").showModal();
}
$("newContactBtn").addEventListener("click", () => openContact(null));

$("contactForm").addEventListener("submit", async (ev) => {
  const act = ev.submitter?.value;
  if (act === "cancel") return;
  ev.preventDefault();
  try {
    if (act === "delete") {
      if (!confirm("¿Borrar este contacto y todo su historial de conversaciones? No se puede deshacer.")) return;
      await api(`/contacts/${editing.id}`, { method: "DELETE" });
    } else {
      const f = new FormData(ev.target);
      const body = Object.fromEntries(["name", "phone", "email", "company", "notes"].map((k) => [k, f.get(k)]));
      if (editing) await api(`/contacts/${editing.id}`, { method: "PATCH", body });
      else await api("/contacts", { method: "POST", body });
    }
    $("contactDialog").close();
    loadContacts();
    loadConversations();
  } catch (e) {
    $("contactError").textContent = e.message;
  }
});

let waContact = null;
$("waForm").addEventListener("submit", async (ev) => {
  if (ev.submitter?.value !== "send") return;
  ev.preventDefault();
  const body = new FormData(ev.target).get("body");
  try {
    const res = await api(`/contacts/${waContact.id}/whatsapp`, { method: "POST", body: { body } });
    $("waDialog").close();
    showView("inbox");
    await loadConversations();
    openConversation(res.conversation_id);
  } catch (e) {
    $("waError").textContent = e.message;
  }
});

// Importación
$("importBtn").addEventListener("click", () => { $("importHelp").hidden = false; $("importMsg").textContent = ""; });
$("importCancel").addEventListener("click", () => { $("importHelp").hidden = true; });
$("importPick").addEventListener("click", () => $("importFile").click());
$("importFile").addEventListener("change", async (ev) => {
  const file = ev.target.files[0];
  ev.target.value = "";
  if (!file) return;
  $("importMsg").textContent = `Importando ${file.name}…`;
  try {
    const r = await apiRaw("/contacts/import", "POST", file, "text/plain");
    $("importMsg").textContent = `Listo: ${r.created} nuevos, ${r.updated} completados, ${r.skipped} sin cambios o sin teléfono ni correo.`;
    loadContacts();
  } catch (e) {
    $("importMsg").textContent = `No se pudo importar: ${e.message}`;
  }
});

// ------------------------------------------------------------------ telefonía

const DAYS = ["Lunes", "Martes", "Miércoles", "Jueves", "Viernes", "Sábado", "Domingo"];
const PROMPTS = [
  ["bienvenida", "Bienvenida", "Suena al descolgar, antes de pasar la llamada a las extensiones."],
  ["fuera_horario", "Fuera de horario", "Se escucha cuando llaman fuera del horario de atención."],
  ["contestador", "Saludo del contestador", "Antes del pitido para dejar un mensaje de voz."],
];
let tel = null;

function hoursRow(i, ranges) {
  const [m = ["", ""], t = ["", ""]] = ranges || [];
  const on = (ranges || []).length > 0;
  return `<div class="hours-row" data-day="${i}">
    <label class="check"><input type="checkbox" class="h-on" ${on ? "checked" : ""}> ${DAYS[i]}</label>
    <span class="h-range"><input type="time" class="h" value="${m[0]}"> – <input type="time" class="h" value="${m[1]}"></span>
    <span class="h-range"><input type="time" class="h" value="${t[0]}"> – <input type="time" class="h" value="${t[1]}"></span>
  </div>`;
}

function syncDeps() {
  document.querySelectorAll("#telView .dep").forEach((el) => {
    el.hidden = $(el.dataset.dep).value !== "forward";
  });
  document.querySelectorAll(".hours-row").forEach((r) => {
    r.classList.toggle("off", !r.querySelector(".h-on").checked);
  });
  $("fwdAllNum").closest("label").hidden = !$("fwdAll").checked;
}

function fmtNum(n) { return n ? "+" + n : ""; }

async function loadTelephony() {
  $("telMsg").textContent = "";
  try { tel = await api("/telephony"); } catch (e) { $("telMsg").textContent = e.message; return; }
  const s = tel.settings;
  $("fwdAll").checked = s.forward_all;
  $("fwdAllNum").value = fmtNum(s.forward_all_number);
  $("ringSecs").value = s.ring_seconds;
  $("noansAction").value = s.noanswer_action;
  $("noansNum").value = fmtNum(s.noanswer_number);
  $("hoursOn").checked = s.hours_enabled;
  $("tz").value = s.timezone;
  $("closedAction").value = s.closed_action;
  $("closedNum").value = fmtNum(s.closed_number);
  const def = [["09:00", "14:00"], ["16:00", "19:00"]];
  const empty = !Object.keys(s.hours).length;
  $("hoursGrid").innerHTML = DAYS.map((_, i) => hoursRow(i, empty ? (i < 5 ? def : []) : s.hours[String(i)])).join("");
  setPill($("openNow"), s.forward_all ? "Desvío activo" : s.open_now ? "Abierto ahora" : "Cerrado ahora",
          s.forward_all ? "" : s.open_now ? "ok" : "bad");
  const pl = tel.plan;
  const q = (u, label) => `<span title="${label} del plan">${label}: <b>${u.used}${u.max == null ? "" : ` de ${u.max}`}</b></span>`;
  $("planUsage").innerHTML = q(pl.extensions, "Extensiones") + q(pl.numbers, "Números") +
    (pl.channels.max == null ? "" : `<span>Llamadas a la vez: <b>${pl.channels.max}</b></span>`);
  $("newExtBtn").disabled = pl.extensions.max != null && pl.extensions.used >= pl.extensions.max;
  $("newExtBtn").title = $("newExtBtn").disabled ? "Has llegado al máximo de extensiones de tu plan" : "";
  renderPrompts(s.prompts);
  renderExtensions();
  renderNumbers();
  syncDeps();
}

["fwdAll", "noansAction", "closedAction"].forEach((id) => $(id).addEventListener("change", syncDeps));
$("hoursGrid").addEventListener("change", syncDeps);

function collectHours() {
  const out = {};
  for (const r of document.querySelectorAll(".hours-row")) {
    if (!r.querySelector(".h-on").checked) continue;
    const v = [...r.querySelectorAll("input.h")].map((x) => x.value);
    const ranges = [[v[0], v[1]], [v[2], v[3]]].filter(([a, b]) => a && b);
    if (ranges.length) out[r.dataset.day] = ranges;
  }
  return out;
}

$("telSave").addEventListener("click", async () => {
  $("telMsg").textContent = "";
  const body = {
    forward_all: $("fwdAll").checked, forward_all_number: $("fwdAllNum").value || null,
    ring_seconds: Number($("ringSecs").value) || 25,
    noanswer_action: $("noansAction").value, noanswer_number: $("noansNum").value || null,
    hours_enabled: $("hoursOn").checked, hours: collectHours(), timezone: $("tz").value,
    closed_action: $("closedAction").value, closed_number: $("closedNum").value || null,
  };
  const btn = $("telSave");
  btn.disabled = true;
  try {
    await api("/telephony", { method: "PUT", body });
    await loadTelephony();
    btn.textContent = "Guardado ✓";
    setTimeout(() => { btn.textContent = "Guardar cambios"; }, 1800);
  } catch (e) {
    $("telMsg").textContent = e.message;
  } finally {
    btn.disabled = false;
  }
});

// Locuciones
function renderPrompts(prompts) {
  $("promptList").innerHTML = PROMPTS.map(([kind, title, help]) => {
    const secs = prompts[kind];
    return `<div class="prompt" data-kind="${kind}">
      <div class="p-main"><b>${title}</b><span class="muted small">${help}</span></div>
      <span class="pill ${secs ? "ok" : ""}">${secs ? `${Math.round(secs)} s` : "Sin locución"}</span>
      <div class="p-actions">
        ${secs ? `<button class="soft-btn" data-act="play">▶ Escuchar</button>` : ""}
        <button class="soft-btn" data-act="upload">Subir audio</button>
        <button class="soft-btn rec" data-act="rec">● Grabar</button>
        ${secs ? `<button class="ghost danger-text" data-act="del">Borrar</button>` : ""}
        <input type="file" accept="audio/*" hidden>
      </div></div>`;
  }).join("");
  document.querySelectorAll(".prompt").forEach((row) => {
    const kind = row.dataset.kind;
    const file = row.querySelector("input[type=file]");
    row.querySelectorAll("button[data-act]").forEach((b) => b.addEventListener("click", () => {
      const act = b.dataset.act;
      if (act === "play") playAuthed(`/telephony/prompts/${kind}`, b);
      if (act === "upload") file.click();
      if (act === "rec") toggleRecording(kind, b);
      if (act === "del") deletePrompt(kind);
    }));
    file.addEventListener("change", async () => {
      const f = file.files[0];
      file.value = "";
      if (f) await uploadPrompt(kind, await f.arrayBuffer());
    });
  });
}

async function uploadPrompt(kind, arrayBuffer) {
  $("telMsg").textContent = "";
  try {
    const wav = await toPhoneWav(arrayBuffer);
    await apiRaw(`/telephony/prompts/${kind}`, "PUT", wav, "audio/wav");
    await loadTelephony();
  } catch (e) {
    $("telMsg").textContent = `No se pudo guardar la locución: ${e.message || "formato de audio no compatible"}`;
  }
}

async function deletePrompt(kind) {
  if (!confirm("¿Borrar esta locución?")) return;
  await api(`/telephony/prompts/${kind}`, { method: "DELETE" });
  loadTelephony();
}

let recorder = null;
async function toggleRecording(kind, btn) {
  if (recorder) { recorder.stop(); return; }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const chunks = [];
    recorder = new MediaRecorder(stream);
    recorder.ondataavailable = (e) => chunks.push(e.data);
    recorder.onstop = async () => {
      stream.getTracks().forEach((t) => t.stop());
      recorder = null;
      btn.textContent = "Guardando…";
      await uploadPrompt(kind, await new Blob(chunks).arrayBuffer());
    };
    recorder.start();
    btn.textContent = "■ Parar y guardar";
    btn.classList.add("recording");
  } catch (e) {
    $("telMsg").textContent = `No se pudo usar el micrófono: ${e.message}`;
  }
}

// Extensiones
const FWD = { none: "Sin desvío", always: "Siempre", noanswer: "Si no contesta" };
function renderExtensions() {
  $("extTable").innerHTML = tel.extensions.map((e) => `
    <tr data-id="${e.id}" class="${e.active ? "" : "inactive"}">
      <td><b>${esc(e.extension)}</b></td>
      <td>${esc(e.name)} ${e.role === "admin" ? `<span class="tag">admin</span>` : ""}${e.active ? "" : ` <span class="tag">desactivada</span>`}</td>
      <td><div class="fwd">
        <select class="fwd-mode">${Object.entries(FWD).map(([k, v]) => `<option value="${k}" ${e.forward_mode === k ? "selected" : ""}>${v}</option>`).join("")}</select>
        <input class="fwd-num" inputmode="tel" placeholder="Número" value="${esc(fmtNum(e.forward_number))}" ${e.forward_mode === "none" ? "hidden" : ""}>
        <button class="soft-btn fwd-save" hidden>Guardar</button></div></td>
      <td class="right"><button class="soft-btn" data-act="sip">Teléfono IP</button>
        <button class="ghost" data-act="pwd" title="Genera una contraseña nueva">Nueva contraseña</button></td>
    </tr>`).join("");
  $("extTable").querySelectorAll("tr").forEach((tr) => {
    const id = Number(tr.dataset.id);
    const mode = tr.querySelector(".fwd-mode");
    const num = tr.querySelector(".fwd-num");
    const save = tr.querySelector(".fwd-save");
    const dirty = () => { num.hidden = mode.value === "none"; save.hidden = false; };
    mode.addEventListener("change", dirty);
    num.addEventListener("input", dirty);
    save.addEventListener("click", async () => {
      try {
        await api(`/telephony/extensions/${id}`, { method: "PATCH",
          body: { forward_mode: mode.value, forward_number: mode.value === "none" ? null : num.value } });
        loadTelephony();
      } catch (e) { $("telMsg").textContent = e.message; }
    });
    tr.querySelector("[data-act=sip]").addEventListener("click", async () =>
      showSip(await api(`/telephony/extensions/${id}/sip`)));
    tr.querySelector("[data-act=pwd]").addEventListener("click", async () => {
      if (!confirm("Se generará una contraseña nueva. Habrá que ponerla en el teléfono y usarla para entrar en la consola. ¿Seguir?")) return;
      showSip(await api(`/telephony/extensions/${id}/password`, { method: "POST" }));
    });
  });
  const opts = `<option value="all_agents">Todas las extensiones</option>` +
    tel.extensions.filter((e) => e.active).map((e) => `<option value="ext:${esc(e.extension)}">Ext. ${esc(e.extension)} · ${esc(e.name)}</option>`).join("");
  document.querySelectorAll(".destSelect").forEach((s) => { s.innerHTML = opts; });
}

function showSip(e) {
  const s = e.sip;
  $("sipExt").textContent = e.extension;
  const rows = [
    ["Servidor SIP / Dominio (registrar)", s.domain],
    ["Proxy de salida (outbound proxy)", s.proxy ? `${s.proxy}:${s.port}` : `(IP del servidor):${s.port}`],
    ["Usuario / Número de registro", s.user],
    ["Usuario de autenticación", s.user],
    ["Contraseña", s.password],
    ["Transporte", s.transport],
  ];
  $("sipData").innerHTML = rows.map(([k, v]) => `<dt>${k}</dt><dd><code>${esc(v)}</code>
    <button class="copy" data-v="${esc(v)}" title="Copiar">Copiar</button></dd>`).join("");
  $("sipData").querySelectorAll(".copy").forEach((b) => b.addEventListener("click", () => {
    navigator.clipboard?.writeText(b.dataset.v);
    b.textContent = "Copiado";
    setTimeout(() => { b.textContent = "Copiar"; }, 1200);
  }));
  $("sipDialog").showModal();
}
$("sipClose").addEventListener("click", () => $("sipDialog").close());

$("newExtBtn").addEventListener("click", () => { $("newExtForm").hidden = !$("newExtForm").hidden; });
$("newExtForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    const e = await api("/telephony/extensions", { method: "POST", body: {
      name: f.get("name"), extension: f.get("extension"), role: f.get("admin") ? "admin" : "agent" } });
    ev.target.reset();
    ev.target.hidden = true;
    await loadTelephony();
    loadDirectory();
    showSip(e);
  } catch (e) { $("telMsg").textContent = e.message; }
});

// Números
function renderNumbers() {
  const opts = document.querySelector(".destSelect").innerHTML;
  $("numTable").innerHTML = tel.numbers.length ? tel.numbers.map((n) => `
    <tr data-id="${n.id}"><td><b>+${esc(n.number)}</b></td>
      <td><select class="num-dest">${opts}</select></td>
      <td class="right"><button class="ghost danger-text" data-act="del">Quitar</button></td></tr>`).join("")
    : `<tr><td colspan="3" class="muted">Todavía no hay números. Añade el número fijo de Netelip de la empresa.</td></tr>`;
  $("numTable").querySelectorAll("tr[data-id]").forEach((tr) => {
    const id = Number(tr.dataset.id);
    const sel = tr.querySelector(".num-dest");
    sel.value = tel.numbers.find((n) => n.id === id).destination;
    sel.addEventListener("change", async () => {
      try { await api(`/telephony/numbers/${id}`, { method: "PATCH", body: { destination: sel.value } }); }
      catch (e) { $("telMsg").textContent = e.message; loadTelephony(); }
    });
    tr.querySelector("[data-act=del]").addEventListener("click", async () => {
      if (!confirm("¿Quitar este número de la centralita? Las llamadas a él dejarán de entrar.")) return;
      await api(`/telephony/numbers/${id}`, { method: "DELETE" });
      loadTelephony();
    });
  });
}

$("newNumForm").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = new FormData(ev.target);
  try {
    await api("/telephony/numbers", { method: "POST", body: { number: f.get("number"), destination: f.get("destination") } });
    ev.target.reset();
    loadTelephony();
  } catch (e) { $("telMsg").textContent = e.message; }
});
