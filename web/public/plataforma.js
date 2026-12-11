// Panel de plataforma (dueño de SERVORA CALL CENTER): clientes, planes y consumo para facturar.
// La clave de administración la escribe el dueño; se guarda solo en esta pestaña (sessionStorage).
(() => {
  const $ = (id) => document.getElementById(id);
  const KEY = "servora.adminKey";
  let key = sessionStorage.getItem(KEY) || "";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const lim = (v) => (v === null || v === undefined ? "sin límite" : v);
  const numOrNull = (v) => (v === "" || v === null || v === undefined ? null : Number(v));

  async function api(path, opts = {}) {
    const r = await fetch("/api/admin" + path, {
      ...opts,
      headers: { "X-Admin-Key": key, ...(opts.body ? { "Content-Type": "application/json" } : {}), ...(opts.headers || {}) },
    });
    if (r.status === 401 || r.status === 403) throw Object.assign(new Error("Clave incorrecta"), { auth: true });
    if (!r.ok) {
      let msg = `Error ${r.status}`;
      try { const j = await r.json(); msg = typeof j.detail === "string" ? j.detail : msg; } catch (_) {}
      throw new Error(msg);
    }
    return opts.raw ? r : r.json();
  }

  function showLock(err) {
    $("pfMain").hidden = true; $("pfLogout").hidden = true; $("pfLock").hidden = false;
    $("pfKeyErr").textContent = err || "";
  }
  async function enter() {
    try {
      await loadTenants();
      $("pfLock").hidden = true; $("pfMain").hidden = false; $("pfLogout").hidden = false;
      await loadBilling();
    } catch (e) {
      sessionStorage.removeItem(KEY); key = "";
      showLock(e.auth ? "La clave no es correcta." : e.message);
    }
  }

  $("pfKeyForm").addEventListener("submit", (ev) => {
    ev.preventDefault();
    key = $("pfKey").value.trim();
    $("pfKey").value = "";
    sessionStorage.setItem(KEY, key);
    enter();
  });
  $("pfLogout").addEventListener("click", () => { sessionStorage.removeItem(KEY); key = ""; showLock(); });

  // ---- Clientes y planes ----
  async function loadTenants() {
    const list = await api("/tenants");
    let ext = 0, num = 0, act = 0;
    $("pfTenants").innerHTML = list.map((t) => {
      const p = t.plan;
      if (t.active) { act++; ext += p.extensions.used; num += p.numbers.used; }
      const over = (u) => (u.max !== null && u.used > u.max ? " over" : "");
      return `<tr data-id="${t.id}">
        <td><b>${esc(t.name)}</b><br><small>${esc(t.slug)}</small></td>
        <td><span class="${over(p.extensions)}">${p.extensions.used}</span> de
          <input class="num" data-f="max_extensions" type="number" min="0" value="${p.extensions.max ?? ""}" placeholder="∞"></td>
        <td><span class="${over(p.numbers)}">${p.numbers.used}</span> de
          <input class="num" data-f="max_numbers" type="number" min="0" value="${p.numbers.max ?? ""}" placeholder="∞"></td>
        <td><input class="num" data-f="max_channels" type="number" min="0" value="${p.channels.max ?? ""}" placeholder="∞"></td>
        <td><label class="row"><input type="checkbox" data-f="active" ${t.active ? "checked" : ""}> ${t.active ? "Activo" : "Desactivado"}</label></td>
        <td><button class="soft-btn" data-save>Guardar plan</button></td>
      </tr>`;
    }).join("") || `<tr><td colspan="6" class="muted">Aún no hay clientes.</td></tr>`;
    $("kClients").textContent = act; $("kExt").textContent = ext; $("kNum").textContent = num;
  }

  $("pfTenants").addEventListener("click", async (ev) => {
    const btn = ev.target.closest("[data-save]");
    if (!btn) return;
    const tr = btn.closest("tr"), id = tr.dataset.id;
    const v = (f) => numOrNull(tr.querySelector(`[data-f="${f}"]`).value);
    btn.disabled = true; $("pfMsg").textContent = "";
    try {
      await api(`/tenants/${id}/plan`, { method: "PUT", body: JSON.stringify({ max_extensions: v("max_extensions"), max_numbers: v("max_numbers"), max_channels: v("max_channels") }) });
      btn.textContent = "Guardado ✓";
      setTimeout(() => { loadTenants(); loadBilling(); }, 900);
    } catch (e) { $("pfMsg").textContent = e.message; btn.disabled = false; }
  });

  $("pfTenants").addEventListener("change", async (ev) => {
    const cb = ev.target.closest('[data-f="active"]');
    if (!cb) return;
    const id = cb.closest("tr").dataset.id;
    $("pfMsg").textContent = "";
    try { await api(`/tenants/${id}`, { method: "PATCH", body: JSON.stringify({ active: cb.checked }) }); await loadTenants(); }
    catch (e) { $("pfMsg").textContent = e.message; cb.checked = !cb.checked; }
  });

  // ---- Nuevo cliente ----
  $("pfNewBtn").addEventListener("click", () => { $("pfNew").hidden = !$("pfNew").hidden; $("pfCreds").hidden = true; });
  $("pfNew").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    $("pfMsg").textContent = "";
    try {
      const t = await api("/tenants", { method: "POST", body: JSON.stringify({ slug: f.get("slug"), name: f.get("name") }) });
      await api(`/tenants/${t.id}/plan`, { method: "PUT", body: JSON.stringify({
        max_extensions: numOrNull(f.get("max_extensions")), max_numbers: numOrNull(f.get("max_numbers")), max_channels: numOrNull(f.get("max_channels")) }) });
      const a = await api(`/tenants/${t.id}/agents`, { method: "POST", body: JSON.stringify({ name: f.get("admin_name"), extension: f.get("admin_ext"), role: "admin" }) });
      $("pfCreds").innerHTML = `<b>Cliente «${esc(t.name)}» creado.</b> Datos de su administrador (cópialos ahora, la contraseña no se vuelve a mostrar):<br>
        Empresa: <code>${esc(t.slug)}</code> · Extensión: <code>${esc(a.extension)}</code> · Contraseña: <code>${esc(a.sip_password)}</code><br>
        <span class="muted small">Entra en /consola con estos datos y desde Telefonía da de alta el resto de extensiones y números.</span>`;
      $("pfCreds").hidden = false; ev.target.reset(); ev.target.hidden = true;
      await loadTenants(); await loadBilling();
    } catch (e) { $("pfMsg").textContent = e.message.includes("409") || /exist|duplic|unique/i.test(e.message) ? "Ese identificador ya existe." : e.message; }
  });

  // ---- Consumo para facturar ----
  const now = new Date();
  $("pfMonth").value = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}`;
  async function loadBilling() {
    const m = $("pfMonth").value;
    if (!m) return;
    const d = await api(`/billing?month=${encodeURIComponent(m)}`);
    let out = 0;
    $("pfBilling").innerHTML = d.clientes.map((c) => {
      out += c.min_saliente;
      return `<tr><td><b>${esc(c.cliente)}</b>${c.activo ? "" : ' <small>(desactivado)</small>'}</td>
        <td>${c.extensiones} <small>/ ${lim(c.max_extensiones)}</small></td>
        <td>${c.numeros} <small>/ ${lim(c.max_numeros)}</small></td>
        <td>${c.min_saliente} <small>(${c.llamadas_saliente} llamadas)</small></td>
        <td>${c.min_entrante} <small>(${c.llamadas_entrante})</small></td>
        <td>${c.min_interna} <small>(${c.llamadas_interna})</small></td></tr>`;
    }).join("") || `<tr><td colspan="6" class="muted">Sin datos.</td></tr>`;
    $("kMin").textContent = Math.round(out * 10) / 10;
  }
  $("pfMonth").addEventListener("change", () => loadBilling().catch((e) => ($("pfMsg").textContent = e.message)));
  $("pfCsv").addEventListener("click", async () => {
    try {
      const m = $("pfMonth").value;
      const r = await api(`/billing?month=${encodeURIComponent(m)}&format=csv`, { raw: true });
      const url = URL.createObjectURL(await r.blob());
      const a = Object.assign(document.createElement("a"), { href: url, download: `consumo-${m}.csv` });
      document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
    } catch (e) { $("pfMsg").textContent = e.message; }
  });

  if (key) enter(); else showLock();
})();
