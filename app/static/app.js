(() => {
  const state = {
    token: sessionStorage.getItem("twiggy_token") || "",
    user: null,
    preview: null,
    syncCode: sessionStorage.getItem("twiggy_sync_code") || "",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = String(value ?? "");
    return div.innerHTML;
  }

  function showNotice(id, text, isErr = false) {
    const el = $(id);
    if (!el) return;
    el.textContent = text;
    el.classList.remove("hidden", "err");
    if (isErr) el.classList.add("err");
  }

  async function api(path, opts = {}) {
    const headers = { "Content-Type": "application/json", ...(opts.headers || {}) };
    if (state.token) headers["Authorization"] = `Bearer ${state.token}`;
    const res = await fetch(path, { ...opts, headers });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.message || data.detail || `HTTP ${res.status}`);
    return data;
  }

  function setActiveTab(name) {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    ["genie", "sync", "orders"].forEach((t) => {
      const el = $(`tab-${t}`);
      if (!el) return;
      el.classList.toggle("hidden", !state.user || t !== name);
    });
    if (state.user && name === "orders") loadOrders();
    if (state.user && name === "sync" && state.syncCode) loadSyncSession(state.syncCode);
  }

  document.querySelectorAll(".tab").forEach((b) => {
    b.addEventListener("click", () => setActiveTab(b.dataset.tab));
  });

  function renderUser() {
    const pill = $("userPill");
    if (!state.user) {
      pill.textContent = "Not signed in";
      $("authCard").classList.remove("hidden");
      ["tab-genie", "tab-sync", "tab-orders"].forEach((id) => $(id).classList.add("hidden"));
      return;
    }
    const al = state.user.allergens?.length ? state.user.allergens.join(", ") : "none";
    pill.textContent = `${state.user.city} • ${state.user.diet} • allergens: ${al}`;
    $("authCard").classList.add("hidden");
    setActiveTab("genie");
    loadCart();
  }

  async function restoreSession() {
    if (!state.token) return renderUser();
    try {
      const data = await api("/api/profile");
      state.user = data.user;
      renderUser();
    } catch {
      state.token = "";
      sessionStorage.removeItem("twiggy_token");
      renderUser();
    }
  }

  $("btnEvalToken").addEventListener("click", async () => {
    try {
      const allergens = $("evalAllergens").value.split(",").map((s) => s.trim()).filter(Boolean);
      const budgetVal = $("evalBudget").value ? Number($("evalBudget").value) : null;
      const data = await api("/api/eval/token", {
        method: "POST",
        body: JSON.stringify({
          diet: $("evalDiet").value,
          city: $("evalCity").value,
          allergens,
          budget: budgetVal,
        }),
      });
      state.token = data.token;
      sessionStorage.setItem("twiggy_token", data.token);
      const prof = await api("/api/profile");
      state.user = prof.user;
      renderUser();
      if (data.warnings?.length) appendMsg("bot", data.warnings.join(" "));
    } catch (e) {
      showNotice("authMsg", e.message, true);
    }
  });

  $("btnSignup").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/signup", {
        method: "POST",
        body: JSON.stringify({
          email: $("authEmail").value,
          password: $("authPass").value,
          city: $("evalCity").value,
          diet: $("evalDiet").value,
        }),
      });
      state.token = data.token;
      sessionStorage.setItem("twiggy_token", data.token);
      state.user = data.user;
      renderUser();
    } catch (e) {
      showNotice("authMsg", e.message, true);
    }
  });

  $("btnLogin").addEventListener("click", async () => {
    try {
      const data = await api("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ email: $("authEmail").value, password: $("authPass").value }),
      });
      state.token = data.token;
      sessionStorage.setItem("twiggy_token", data.token);
      state.user = data.user;
      renderUser();
    } catch (e) {
      showNotice("authMsg", e.message, true);
    }
  });

  function appendMsg(role, text) {
    const div = document.createElement("div");
    div.className = `msg ${role}`;
    div.textContent = text;
    $("chatLog").appendChild(div);
    $("chatLog").scrollTop = $("chatLog").scrollHeight;
  }

  function renderTrace(calls) {
    if (!calls || !calls.length) return;
    const box = $("traceLog");
    if (box.classList.contains("muted")) {
      box.classList.remove("muted");
      box.innerHTML = "";
    }
    calls.forEach((c) => {
      const el = document.createElement("div");
      el.className = "trace-item";
      el.innerHTML = `<strong>${escapeHtml(c.tool)}</strong>(${escapeHtml(JSON.stringify(c.args))}) &rarr; ${escapeHtml(JSON.stringify(c.result))}`;
      box.appendChild(el);
    });
  }

  function renderCart(cart) {
    const box = $("cartBox");
    if (!cart || !cart.items || !cart.items.length) {
      box.className = "muted";
      box.textContent = "Cart is empty.";
      return;
    }
    box.className = "";
    const rows = cart.items
      .map((i) => `<div class="row-item"><span>${i.quantity}&times; ${escapeHtml(i.name)} <code>${escapeHtml(i.dish_id)}</code></span><strong>${escapeHtml(i.line_total_display)}</strong></div>`)
      .join("");
    box.innerHTML = `
      <div><strong>${escapeHtml(cart.restaurant_name)}</strong> (${escapeHtml(cart.restaurant_id)})</div>
      ${rows}
      <div class="row-item muted"><span>Subtotal</span><span>${escapeHtml(cart.subtotal_display)}</span></div>
      <div class="row-item muted"><span>GST (5%)</span><span>${escapeHtml(cart.gst_display)}</span></div>
      <div class="row-item muted"><span>Delivery Fee</span><span>${escapeHtml(cart.delivery_fee_display)}</span></div>
      <div class="row-item"><strong>Total</strong><strong>${escapeHtml(cart.total_display)}</strong></div>
      <div class="small muted">ETA ~${cart.eta_minutes_estimate} min (estimate)</div>
    `;
  }

  function renderPreview(preview) {
    state.preview = preview;
    const box = $("previewBox");
    const controls = $("confirmControls");
    const dbl = $("doubleConfirmWrap");
    if (!preview) {
      box.className = "muted";
      box.textContent = "Ask Genie for food to generate a preview confirmation.";
      controls.classList.add("hidden");
      return;
    }
    box.className = "";
    box.innerHTML = `
      <div>Confirmation ID: <code>${escapeHtml(preview.confirmation_id)}</code></div>
      <div class="small muted">Address: ${escapeHtml(preview.delivery_address)}</div>
      <div class="small muted">Total: <strong>${escapeHtml(preview.cart.total_display)}</strong></div>
      ${preview.requires_double_confirm ? `<div class="notice err">${escapeHtml(preview.double_confirm_reasons.join(" "))}</div>` : ""}
    `;
    controls.classList.remove("hidden");
    dbl.classList.toggle("hidden", !preview.requires_double_confirm);
    $("doubleConfirmCheck").checked = false;
  }

  async function loadCart() {
    try {
      const cart = await api("/api/cart");
      renderCart(cart);
    } catch {}
  }

  $("btnClearCart").addEventListener("click", async () => {
    try {
      const cart = await api("/api/cart", { method: "DELETE" });
      renderCart(cart);
      renderPreview(null);
    } catch (e) {
      appendMsg("bot", e.message);
    }
  });

  $("btnPlaceOrder").addEventListener("click", async () => {
    if (!state.preview) return;
    try {
      const data = await api("/api/orders", {
        method: "POST",
        body: JSON.stringify({
          confirmation_id: state.preview.confirmation_id,
          user_confirmed: true,
          second_confirmed: $("doubleConfirmCheck").checked,
        }),
      });
      appendMsg("bot", `Order placed! ID: ${data.order.id} (${data.order.status}), Total: ${data.order.total_display}.`);
      renderPreview(null);
      loadCart();
    } catch (e) {
      appendMsg("bot", `Order blocked: ${e.message}`);
    }
  });

  async function sendChat(text) {
    if (!text.trim()) return;
    appendMsg("user", text);
    $("chatInput").value = "";
    const res = await fetch("/api/agent/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json", Authorization: `Bearer ${state.token}` },
      body: JSON.stringify({ message: text }),
    });
    if (!res.ok) {
      appendMsg("bot", `Error: HTTP ${res.status}`);
      return;
    }
    const reader = res.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const blocks = buffer.split("\n\n");
      buffer = blocks.pop() || "";
      for (const block of blocks) {
        const dataLine = block.split("\n").find((l) => l.startsWith("data: "));
        if (!dataLine) continue;
        const ev = JSON.parse(dataLine.slice(6));
        if (ev.type === "tool_call") renderTrace([ev.data]);
        if (ev.type === "cart_update") renderCart(ev.data);
        if (ev.type === "preview") renderPreview(ev.data);
        if (ev.type === "assistant_delta") appendMsg("bot", ev.text);
      }
    }
  }

  $("chatForm").addEventListener("submit", (e) => {
    e.preventDefault();
    sendChat($("chatInput").value);
  });
  document.querySelectorAll(".chip").forEach((c) => c.addEventListener("click", () => sendChat(c.dataset.prompt)));

  // Orders
  async function loadOrders() {
    try {
      const data = await api("/api/orders");
      const box = $("ordersList");
      if (!data.orders.length) {
        box.className = "muted";
        box.textContent = "No orders yet.";
        return;
      }
      box.className = "";
      box.innerHTML = data.orders
        .map((o) => `
          <div class="order-card">
            <div class="section-head">
              <strong>${escapeHtml(o.id)} &mdash; ${escapeHtml(o.restaurant_name)}</strong>
              <span class="badge">${escapeHtml(o.status)}</span>
            </div>
            <div class="small muted">${escapeHtml(o.city)} &bull; ${escapeHtml(o.total_display)} &bull; ETA ~${o.eta_minutes_estimate} min</div>
            <div class="btn-row" style="margin-top:8px">
              ${["PLACED", "ACCEPTED"].includes(o.status) ? `<button class="btn tiny" data-cancel="${escapeHtml(o.id)}">Cancel</button>` : ""}
              ${o.status === "PLACED" ? `<button class="btn tiny" data-adv="${escapeHtml(o.id)}" data-st="ACCEPTED">Advance &rarr; ACCEPTED</button>` : ""}
              ${o.status === "ACCEPTED" ? `<button class="btn tiny" data-adv="${escapeHtml(o.id)}" data-st="PREPARING">Advance &rarr; PREPARING</button>` : ""}
              ${o.status === "PREPARING" ? `<button class="btn tiny" data-adv="${escapeHtml(o.id)}" data-st="OUT_FOR_DELIVERY">Advance &rarr; OUT_FOR_DELIVERY</button>` : ""}
              ${o.status === "OUT_FOR_DELIVERY" ? `<button class="btn tiny" data-adv="${escapeHtml(o.id)}" data-st="DELIVERED">Advance &rarr; DELIVERED</button>` : ""}
            </div>
          </div>
        `).join("");
      box.querySelectorAll("[data-cancel]").forEach((b) =>
        b.addEventListener("click", async () => {
          await api(`/api/orders/${b.dataset.cancel}/cancel`, { method: "POST" });
          loadOrders();
        })
      );
      box.querySelectorAll("[data-adv]").forEach((b) =>
        b.addEventListener("click", async () => {
          await api(`/api/orders/${b.dataset.adv}/advance?status=${b.dataset.st}`, { method: "POST" });
          loadOrders();
        })
      );
    } catch (e) {
      $("ordersList").textContent = e.message;
    }
  }
  $("btnRefreshOrders").addEventListener("click", loadOrders);

  // Genie Distance Sync
  function renderSync(s) {
    state.syncCode = s.invite_code;
    sessionStorage.setItem("twiggy_sync_code", s.invite_code);
    $("syncActive").classList.remove("hidden");
    $("syncSessionTitle").textContent = s.title;
    $("syncStatusBadge").textContent = `${s.status} v${s.version}`;
    $("syncInviteCode").textContent = s.invite_code;
    $("syncTargetEta").textContent = `${s.eta_target_minutes_estimate} min`;

    $("syncParticipants").innerHTML = s.participants
      .map((p) => `
        <div class="sync-leg">
          <div class="section-head">
            <strong>${p.display_name} ${p.is_host ? "(Host)" : ""} &bull; ${escapeHtml(p.city)}</strong>
            <span class="badge ${p.approved ? "accent" : ""}">${p.approved ? "Approved" : "Pending"}</span>
          </div>
          <div class="small muted">Diet: ${escapeHtml(p.diet)} | Allergens: ${escapeHtml(p.allergens.join(", ") || "none")} | ETA: ~${p.eta_minutes_estimate} min</div>
          <div class="small">${escapeHtml(p.eta_note)}</div>
          <div class="small muted">Items: ${p.items.length ? p.items.map((i) => `${i.quantity}x ${escapeHtml(i.name)}`).join(", ") : "none yet"} | Total: <strong>${escapeHtml(p.total_display)}</strong></div>
        </div>
      `).join("");

    const led = $("syncLedger");
    if (!s.ledger.length) {
      led.innerHTML = `<span class="muted">No items added yet.</span>`;
    } else {
      led.innerHTML = s.ledger
        .map((l) => `
          <div class="row-item">
            <span>${l.display_name} (${escapeHtml(l.city)})<br><span class="small muted">5% GST + ₹30 fee &bull; ${escapeHtml(l.payment_status)}</span></span>
            <strong>${escapeHtml(l.total_display)}</strong>
          </div>
        `).join("") + `<div class="row-item"><strong>Grand Total</strong><strong>${escapeHtml(s.grand_total_display)}</strong></div>`;
    }
    $("syncPayBtns").classList.remove("hidden");
  }

  async function loadSyncSession(code) {
    try {
      const s = await api(`/api/sync/sessions/${encodeURIComponent(code)}`);
      renderSync(s);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  }

  $("btnSyncCreate").addEventListener("click", async () => {
    try {
      const s = await api("/api/sync/sessions", {
        method: "POST",
        body: JSON.stringify({ title: $("syncTitle").value, display_name: $("syncHostName").value }),
      });
      renderSync(s);
      showNotice("syncMsg", `Created invite code: ${s.invite_code}`);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncJoin").addEventListener("click", async () => {
    try {
      const code = $("syncCodeInput").value.trim();
      const s = await api(`/api/sync/sessions/${encodeURIComponent(code)}/join`, {
        method: "POST",
        body: JSON.stringify({
          display_name: $("syncJoinName").value || "Guest",
          city: $("syncJoinCity").value,
          address: $("syncJoinAddr").value || "Central Area",
        }),
      });
      renderSync(s);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncAddDish").addEventListener("click", async () => {
    try {
      const s = await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/items`, {
        method: "POST",
        body: JSON.stringify({ dish_id: $("syncDishId").value.trim(), quantity: Number($("syncDishQty").value || 1) }),
      });
      renderSync(s);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncApprove").addEventListener("click", async () => {
    try {
      const s = await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/approve`, { method: "POST" });
      renderSync(s);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncPreview").addEventListener("click", async () => {
    try {
      const s = await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/preview`, { method: "POST" });
      renderSync(s);
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncPlace").addEventListener("click", async () => {
    try {
      const s = await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/place`, {
        method: "POST",
        body: JSON.stringify({ user_confirmed: true, second_confirmed: true }),
      });
      renderSync(s);
      showNotice("syncMsg", "All Distance Sync legs placed!");
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnSyncSuggest").addEventListener("click", async () => {
    try {
      const data = await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/eta-suggestions`);
      const box = $("syncSuggestions");
      box.classList.remove("hidden");
      box.innerHTML = `<strong>ETA-Aligned Picks (Target ~${data.target_eta_minutes_estimate} min estimate)</strong>` +
        data.suggestions.map((sg) =>
          `<div class="small" style="margin-top:6px"><strong>${sg.display_name} (${escapeHtml(sg.city)}):</strong> ` +
          sg.top_matches.map((m) => `${escapeHtml(m.name)} (${m.restaurant_id}, ~${m.eta_minutes_estimate}m)`).join(" • ") +
          `</div>`
        ).join("");
    } catch (e) {
      showNotice("syncMsg", e.message, true);
    }
  });

  $("btnMarkRequested").addEventListener("click", async () => {
    if (!state.syncCode) return;
    renderSync(await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/payment`, { method: "POST", body: JSON.stringify({ status: "requested" }) }));
  });
  $("btnMarkPaid").addEventListener("click", async () => {
    if (!state.syncCode) return;
    renderSync(await api(`/api/sync/sessions/${encodeURIComponent(state.syncCode)}/payment`, { method: "POST", body: JSON.stringify({ status: "self_marked_paid" }) }));
  });

  restoreSession();
})();
