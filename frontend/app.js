const state = {
  board: null,
  analytics: null,
  selectedStaffCounter: "CLINIC",
  autoRefresh: true,
  refreshInterval: 5,
  countdown: 5,
  lastBookedToken: null,
  lastLookupToken: null,
};

const PRIORITY_BADGE = {
  EMERGENCY: "badge-emergency",
  PWD: "badge-pwd",
  SENIOR: "badge-senior",
  NORMAL: "badge-normal",
};

const COUNTER_BADGE = {
  OPEN: "badge-open",
  PAUSED: "badge-paused",
  CLOSED: "badge-closed",
};

function escapeHtml(value) {
  return String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function formatTime(isoString) {
  if (!isoString) return "--";
  const d = new Date(isoString.endsWith("Z") ? isoString : `${isoString}Z`);
  if (Number.isNaN(d.getTime())) return isoString;
  return d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
}

function showToast(message, isError = false) {
  const container = document.getElementById("toast-container");
  const el = document.createElement("div");
  el.className = `toast ${isError ? "error" : ""}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => {
    el.remove();
  }, 4200);
}

async function apiRequest(url, options = {}) {
  const config = {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  };
  const response = await fetch(url, config);
  const contentType = response.headers.get("content-type") || "";
  const data = contentType.includes("application/json")
    ? await response.json()
    : await response.text();
  if (!response.ok) {
    const detail = typeof data === "object" && data?.detail ? data.detail : `Request failed (${response.status})`;
    throw new Error(detail);
  }
  return data;
}

function priorityBadge(tier) {
  const cls = PRIORITY_BADGE[tier] || "badge-normal";
  return `<span class="badge ${cls}">${escapeHtml(tier)}</span>`;
}

function counterStatusBadge(status) {
  const cls = COUNTER_BADGE[status] || "";
  return `<span class="badge ${cls}">${escapeHtml(status)}</span>`;
}

function renderKpis(board, analytics) {
  document.getElementById("kpi-waiting").textContent = board ? board.total_waiting : 0;
  document.getElementById("kpi-serving").textContent = board ? board.total_in_service : 0;
  document.getElementById("kpi-completed").textContent = board ? board.total_completed : 0;
  if (analytics) {
    document.getElementById("kpi-avg-wait").textContent = `${analytics.overall_avg_wait_minutes.toFixed(1)}m`;
    document.getElementById("kpi-throughput").textContent = `${analytics.overall_throughput_per_hour.toFixed(1)}/hr`;
  }
}

function renderBoard(board) {
  const grid = document.getElementById("board-grid");
  document.getElementById("board-updated-at").textContent = `Updated: ${formatTime(board.generated_at)}`;

  if (!board.counters.length) {
    grid.innerHTML = `<p class="muted-empty">No service counters configured yet.</p>`;
    return;
  }

  grid.innerHTML = board.counters
    .map((entry) => {
      const c = entry.counter;
      const serving = c.currently_serving;
      const servingHtml = serving
        ? `
          <div class="serving-spotlight">
            <span class="serving-label">Now Serving</span>
            <div class="serving-token-row">
              <span class="serving-token-number">${escapeHtml(serving.token_number)}</span>
              ${priorityBadge(serving.priority_tier)}
            </div>
            <div class="counter-meta">${escapeHtml(serving.citizen_name)} ${serving.reason ? `• ${escapeHtml(serving.reason)}` : ""}</div>
          </div>
        `
        : `
          <div class="serving-spotlight idle">
            <span class="serving-label">Now Serving</span>
            <div class="counter-meta">Counter idle — ready for next token</div>
          </div>
        `;

      const queueHtml = entry.waiting_queue.length
        ? entry.waiting_queue
            .slice(0, 8)
            .map(
              (tok) => `
              <div class="queue-item">
                <div class="queue-item-left">
                  <span class="pos-chip">#${tok.queue_position}</span>
                  <span class="token-code">${escapeHtml(tok.token_number)}</span>
                  ${priorityBadge(tok.priority_tier)}
                  <span class="citizen-label">${escapeHtml(tok.citizen_name)}</span>
                </div>
                <span class="eta-chip">~${(tok.estimated_wait_minutes ?? 0).toFixed(1)}m</span>
              </div>
            `
            )
            .join("")
        : `<p class="muted-empty">Queue is empty.</p>`;

      const etaSourceLabel =
        c.eta.estimation_source === "moving_average"
          ? `Moving avg (${c.eta.sample_count} samples)`
          : "Default baseline";

      return `
        <article class="counter-card">
          <div class="counter-card-header">
            <div>
              <div class="counter-title">${escapeHtml(c.name)}</div>
              <div class="counter-meta">${escapeHtml(c.code)} • ${escapeHtml(c.location || "Campus Counter")} ${c.active_staff_name ? `• ${escapeHtml(c.active_staff_name)}` : ""}</div>
            </div>
            ${counterStatusBadge(c.status)}
          </div>
          ${servingHtml}
          <div class="eta-strip">
            <span>Avg Service: <strong>${c.eta.avg_service_minutes.toFixed(1)}m</strong></span>
            <span>${etaSourceLabel} • <strong>${c.waiting_count}</strong> waiting</span>
          </div>
          <div class="queue-list">${queueHtml}</div>
        </article>
      `;
    })
    .join("");
}

function syncCounterSelectors(board) {
  const bookSelect = document.getElementById("book-counter");
  const staffSelect = document.getElementById("staff-counter-select");
  const prevBook = bookSelect.value;

  const counters = board.counters.map((entry) => entry.counter);
  bookSelect.innerHTML = counters
    .map(
      (c) =>
        `<option value="${escapeHtml(c.code)}">${escapeHtml(c.name)} (${escapeHtml(c.status)} • ${c.waiting_count} waiting)</option>`
    )
    .join("");

  if (prevBook && counters.some((c) => c.code === prevBook)) {
    bookSelect.value = prevBook;
  }

  staffSelect.innerHTML = counters
    .map((c) => `<option value="${escapeHtml(c.code)}">${escapeHtml(c.name)} (${escapeHtml(c.code)})</option>`)
    .join("");

  if (!counters.some((c) => c.code === state.selectedStaffCounter) && counters.length) {
    state.selectedStaffCounter = counters[0].code;
  }
  staffSelect.value = state.selectedStaffCounter;
}

function renderTokenCard(tok) {
  const eventsHtml = (tok.events || [])
    .map(
      (evt) => `
      <div class="timeline-item">
        <span><strong>${escapeHtml(evt.event_type)}</strong> (${escapeHtml(evt.actor)}) — ${escapeHtml(evt.detail || "")}</span>
        <span>${formatTime(evt.created_at)}</span>
      </div>
    `
    )
    .join("");

  const canCancel = tok.status === "WAITING" || tok.status === "CALLED";

  return `
    <div class="receipt-header">
      <div>
        <div class="receipt-token">${escapeHtml(tok.token_number)}</div>
        <div class="counter-meta">${escapeHtml(tok.counter_name)} • ${escapeHtml(tok.citizen_name)}</div>
      </div>
      <div class="row-between">
        ${priorityBadge(tok.priority_tier)}
        <span class="badge">${escapeHtml(tok.status)}</span>
      </div>
    </div>
    <div class="meta-grid">
      <div class="meta-item">
        <span>Queue Position</span>
        <strong>${tok.queue_position !== null ? `#${tok.queue_position}` : "--"}</strong>
      </div>
      <div class="meta-item">
        <span>Tokens Ahead</span>
        <strong>${tok.tokens_ahead !== null ? tok.tokens_ahead : "--"}</strong>
      </div>
      <div class="meta-item">
        <span>Estimated Wait</span>
        <strong>${tok.estimated_wait_minutes !== null ? `${tok.estimated_wait_minutes.toFixed(1)} min` : "--"}</strong>
      </div>
      <div class="meta-item">
        <span>Counter Avg Service</span>
        <strong>${tok.avg_service_minutes.toFixed(1)} min</strong>
      </div>
    </div>
    ${
      canCancel
        ? `<button class="btn btn-danger btn-sm" data-cancel-token="${escapeHtml(tok.token_number)}" type="button">Cancel Token</button>`
        : ""
    }
    ${eventsHtml ? `<div class="timeline-list">${eventsHtml}</div>` : ""}
  `;
}

function renderStaffConsole(board) {
  const entry = board.counters.find(
    (item) => item.counter.code === state.selectedStaffCounter
  );
  if (!entry) return;

  const c = entry.counter;
  const statusBar = document.getElementById("staff-counter-status-bar");
  statusBar.innerHTML = `
    ${counterStatusBadge(c.status)}
    <span>Staff: <strong>${escapeHtml(c.active_staff_name || "Unassigned")}</strong></span>
    <span>Moving Avg: <strong>${c.eta.avg_service_minutes.toFixed(1)}m</strong> (${c.eta.estimation_source})</span>
    <span>Completed: <strong>${c.completed_count}</strong> • No-Show: <strong>${c.no_show_count}</strong></span>
  `;

  const callBtn = document.getElementById("staff-call-next-btn");
  callBtn.disabled = c.status !== "OPEN" || c.waiting_count === 0 || Boolean(c.currently_serving);

  const servingBox = document.getElementById("staff-serving-box");
  if (c.currently_serving) {
    const s = c.currently_serving;
    servingBox.innerHTML = `
      <div class="row-between">
        <div>
          <span class="serving-label">Currently Serving at ${escapeHtml(c.code)}</span>
          <div class="serving-token-number">${escapeHtml(s.token_number)}</div>
          <div class="counter-meta">${escapeHtml(s.citizen_name)} ${s.reason ? `• ${escapeHtml(s.reason)}` : ""}</div>
        </div>
        ${priorityBadge(s.priority_tier)}
      </div>
      <div class="staff-action-row">
        <button class="btn btn-success btn-sm" data-staff-complete="${escapeHtml(s.token_number)}" type="button">
          Complete Service
        </button>
        <button class="btn btn-warning btn-sm" data-staff-noshow="${escapeHtml(s.token_number)}" type="button">
          Mark No-Show
        </button>
        <button class="btn btn-danger btn-sm" data-cancel-token="${escapeHtml(s.token_number)}" type="button">
          Cancel Token
        </button>
      </div>
    `;
  } else {
    servingBox.innerHTML = `<p class="muted-empty">No token is currently CALLED at ${escapeHtml(c.name)}. Click <strong>Call Next Token</strong> when ready.</p>`;
  }

  document.getElementById("staff-waiting-badge").textContent = `${entry.waiting_queue.length} waiting`;
  const waitingList = document.getElementById("staff-waiting-list");
  if (!entry.waiting_queue.length) {
    waitingList.innerHTML = `<p class="muted-empty">No citizens waiting in this queue.</p>`;
    return;
  }

  waitingList.innerHTML = entry.waiting_queue
    .map(
      (tok) => `
      <div class="staff-waiting-row">
        <div class="queue-item-left">
          <span class="pos-chip">#${tok.queue_position}</span>
          <span class="token-code">${escapeHtml(tok.token_number)}</span>
          ${priorityBadge(tok.priority_tier)}
          <span>${escapeHtml(tok.citizen_name)}</span>
          <span class="eta-chip">~${(tok.estimated_wait_minutes ?? 0).toFixed(1)}m</span>
        </div>
        <button class="btn btn-danger btn-sm" data-cancel-token="${escapeHtml(tok.token_number)}" type="button">
          Cancel
        </button>
      </div>
    `
    )
    .join("");
}

function renderAnalytics(analytics) {
  document.getElementById("analytics-updated-at").textContent = `Updated: ${formatTime(analytics.generated_at)}`;

  const maxService = Math.max(
    1,
    ...analytics.counters.map((c) => Math.max(c.avg_wait_minutes, c.moving_avg_service_minutes))
  );
  document.getElementById("analytics-counters-bars").innerHTML = analytics.counters
    .map((c) => {
      const pct = Math.min(100, (c.moving_avg_service_minutes / maxService) * 100);
      return `
        <div class="bar-row">
          <div class="bar-label-row">
            <strong>${escapeHtml(c.counter_name)}</strong>
            <span>Service: ${c.moving_avg_service_minutes.toFixed(1)}m • Wait: ${c.avg_wait_minutes.toFixed(1)}m • ${c.throughput_per_hour.toFixed(1)}/hr</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
        </div>
      `;
    })
    .join("");

  const totalPriority = Math.max(
    1,
    Object.values(analytics.priority_breakdown).reduce((acc, n) => acc + n, 0)
  );
  document.getElementById("analytics-priority-bars").innerHTML = Object.entries(
    analytics.priority_breakdown
  )
    .map(([tier, count]) => {
      const pct = Math.round((count / totalPriority) * 100);
      return `
        <div class="bar-row">
          <div class="bar-label-row">
            <span>${priorityBadge(tier)}</span>
            <span>${count} tokens (${pct}%)</span>
          </div>
          <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
        </div>
      `;
    })
    .join("");

  document.getElementById("analytics-status-summary").innerHTML = `
    <span class="badge">Total: ${analytics.total_tokens}</span>
    <span class="badge badge-normal">Waiting: ${analytics.waiting_tokens}</span>
    <span class="badge badge-open">Completed: ${analytics.completed_tokens}</span>
    <span class="badge badge-paused">No-Show: ${analytics.no_show_tokens}</span>
    <span class="badge badge-closed">Cancelled: ${analytics.cancelled_tokens}</span>
  `;

  const tbody = document.querySelector("#analytics-table tbody");
  tbody.innerHTML = analytics.counters
    .map(
      (c) => `
      <tr>
        <td><strong>${escapeHtml(c.counter_name)}</strong> (${escapeHtml(c.counter_code)})</td>
        <td>${counterStatusBadge(c.status)}</td>
        <td>${c.waiting_count}</td>
        <td>${c.completed_count}</td>
        <td>${c.no_show_count}</td>
        <td>${c.cancelled_count}</td>
        <td>${c.avg_wait_minutes.toFixed(2)}</td>
        <td>${c.moving_avg_service_minutes.toFixed(2)}m (${c.sample_count})</td>
        <td>${c.throughput_per_hour.toFixed(2)}</td>
        <td>${c.completion_rate_pct.toFixed(1)}%</td>
      </tr>
    `
    )
    .join("");

  const recentWrap = document.getElementById("recent-durations-list");
  if (!analytics.recent_durations.length) {
    recentWrap.innerHTML = `<p class="muted-empty">No completed services recorded yet.</p>`;
  } else {
    recentWrap.innerHTML = analytics.recent_durations
      .map(
        (d) => `
        <div class="duration-chip">
          <strong>${escapeHtml(d.token_number)}</strong> (${escapeHtml(d.counter_code)}) • ${Number(d.duration_minutes).toFixed(2)}m
        </div>
      `
      )
      .join("");
  }
}

async function refreshAll() {
  const pill = document.getElementById("health-pill");
  const healthText = document.getElementById("health-text");
  try {
    const [health, board, analytics] = await Promise.all([
      apiRequest("/health"),
      apiRequest("/api/board"),
      apiRequest("/api/analytics"),
    ]);
    state.board = board;
    state.analytics = analytics;
    state.refreshInterval = board.refresh_interval_seconds || 5;

    pill.classList.remove("offline");
    pill.classList.add("online");
    healthText.textContent = `API Online • ${health.counters} counters`;

    renderKpis(board, analytics);
    syncCounterSelectors(board);
    renderBoard(board);
    renderStaffConsole(board);
    renderAnalytics(analytics);

    if (state.lastLookupToken) {
      try {
        const refreshed = await apiRequest(`/api/tokens/${encodeURIComponent(state.lastLookupToken)}`);
        document.getElementById("lookup-result").innerHTML = `<div class="lookup-card">${renderTokenCard(refreshed)}</div>`;
      } catch {
        // Ignore silent refresh error on lookup
      }
    }
  } catch (err) {
    pill.classList.remove("online");
    pill.classList.add("offline");
    healthText.textContent = "API Offline";
    showToast(err.message, true);
  }
}

function setupTabs() {
  const buttons = document.querySelectorAll(".tab-btn");
  const panels = document.querySelectorAll(".tab-panel");
  buttons.forEach((btn) => {
    btn.addEventListener("click", () => {
      const target = btn.dataset.tab;
      buttons.forEach((b) => b.classList.toggle("active", b === btn));
      panels.forEach((p) => p.classList.toggle("active", p.id === `tab-${target}`));
    });
  });
}

function setupHandlers() {
  document.getElementById("manual-refresh-btn").addEventListener("click", () => {
    state.countdown = state.refreshInterval;
    refreshAll();
  });

  document.getElementById("auto-refresh-toggle").addEventListener("change", (evt) => {
    state.autoRefresh = evt.target.checked;
  });

  document.getElementById("staff-counter-select").addEventListener("change", (evt) => {
    state.selectedStaffCounter = evt.target.value;
    if (state.board) renderStaffConsole(state.board);
  });

  document.getElementById("book-token-form").addEventListener("submit", async (evt) => {
    evt.preventDefault();
    const payload = {
      counter_code: document.getElementById("book-counter").value,
      citizen_name: document.getElementById("book-name").value,
      citizen_contact: document.getElementById("book-contact").value || null,
      priority_tier: document.getElementById("book-priority").value,
      reason: document.getElementById("book-reason").value || null,
    };
    try {
      const tok = await apiRequest("/api/tokens", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.lastBookedToken = tok.token_number;
      state.lastLookupToken = tok.token_number;
      document.getElementById("lookup-token-input").value = tok.token_number;
      const receipt = document.getElementById("booking-receipt");
      receipt.classList.remove("hidden");
      receipt.innerHTML = renderTokenCard(tok);
      evt.target.reset();
      showToast(`Token ${tok.token_number} booked at position #${tok.queue_position}`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.getElementById("lookup-token-form").addEventListener("submit", async (evt) => {
    evt.preventDefault();
    const ref = document.getElementById("lookup-token-input").value.trim();
    if (!ref) return;
    try {
      const tok = await apiRequest(`/api/tokens/${encodeURIComponent(ref)}`);
      state.lastLookupToken = tok.token_number;
      document.getElementById("lookup-result").innerHTML = `<div class="lookup-card">${renderTokenCard(tok)}</div>`;
    } catch (err) {
      document.getElementById("lookup-result").innerHTML = `<p class="muted-empty">${escapeHtml(err.message)}</p>`;
      showToast(err.message, true);
    }
  });

  document.getElementById("staff-call-next-btn").addEventListener("click", async () => {
    try {
      const tok = await apiRequest(
        `/api/counters/${encodeURIComponent(state.selectedStaffCounter)}/call-next`,
        { method: "POST", body: JSON.stringify({ actor: "staff" }) }
      );
      showToast(`Called ${tok.token_number} (${tok.citizen_name})`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  document.querySelectorAll("[data-set-status]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const nextStatus = btn.dataset.setStatus;
      try {
        await apiRequest(`/api/counters/${encodeURIComponent(state.selectedStaffCounter)}`, {
          method: "PATCH",
          body: JSON.stringify({ status: nextStatus }),
        });
        showToast(`Counter ${state.selectedStaffCounter} set to ${nextStatus}`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
  });

  document.getElementById("create-counter-form").addEventListener("submit", async (evt) => {
    evt.preventDefault();
    const payload = {
      code: document.getElementById("new-counter-code").value,
      token_prefix: document.getElementById("new-counter-prefix").value,
      name: document.getElementById("new-counter-name").value,
      location: document.getElementById("new-counter-location").value,
      default_service_minutes: Number(document.getElementById("new-counter-minutes").value),
      active_staff_name: document.getElementById("new-counter-staff").value || null,
      description: document.getElementById("new-counter-desc").value,
    };
    try {
      const created = await apiRequest("/api/counters", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      state.selectedStaffCounter = created.code;
      evt.target.reset();
      showToast(`Created counter ${created.name} (${created.code})`);
      await refreshAll();
    } catch (err) {
      showToast(err.message, true);
    }
  });

  // Delegated actions for dynamic Complete / No-Show / Cancel buttons
  document.body.addEventListener("click", async (evt) => {
    const completeBtn = evt.target.closest("[data-staff-complete]");
    if (completeBtn) {
      const ref = completeBtn.dataset.staffComplete;
      try {
        const res = await apiRequest(`/api/tokens/${encodeURIComponent(ref)}/complete`, {
          method: "POST",
          body: JSON.stringify({ actor: "staff" }),
        });
        showToast(`Completed ${res.token_number}`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
      return;
    }

    const noShowBtn = evt.target.closest("[data-staff-noshow]");
    if (noShowBtn) {
      const ref = noShowBtn.dataset.staffNoshow;
      try {
        const res = await apiRequest(`/api/tokens/${encodeURIComponent(ref)}/no-show`, {
          method: "POST",
          body: JSON.stringify({ actor: "staff" }),
        });
        showToast(`Marked ${res.token_number} as NO_SHOW`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
      return;
    }

    const cancelBtn = evt.target.closest("[data-cancel-token]");
    if (cancelBtn) {
      const ref = cancelBtn.dataset.cancelToken;
      try {
        const res = await apiRequest(`/api/tokens/${encodeURIComponent(ref)}/cancel`, {
          method: "POST",
          body: JSON.stringify({ actor: "console" }),
        });
        showToast(`Cancelled ${res.token_number}`);
        if (state.lastBookedToken === res.token_number) {
          document.getElementById("booking-receipt").innerHTML = renderTokenCard(res);
        }
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    }
  });
}

function startAutoRefreshLoop() {
  setInterval(() => {
    if (!state.autoRefresh) return;
    state.countdown -= 1;
    if (state.countdown <= 0) {
      state.countdown = state.refreshInterval;
      refreshAll();
    }
    document.getElementById("refresh-countdown").textContent = String(state.countdown);
  }, 1000);
}

document.addEventListener("DOMContentLoaded", async () => {
  setupTabs();
  setupHandlers();
  await refreshAll();
  startAutoRefreshLoop();
});
