/* NEXUS-01 Web Application Client (CSP-safe, XSS-escaped, no inline handlers) */

(() => {
  "use strict";

  const state = {
    token: sessionStorage.getItem("nexus_token") || "",
    identity: null,
    status: null,
    agents: [],
    ws: null,
    activeView: "overview",
    activeDiscussionId: null,
    chatSeenIds: new Set(),
  };

  const VIEW_TITLES = {
    overview: "Overview",
    ask: "Ask Council — लोग क्या सोच रहे हैं?",
    room: "Live Room & Messaging",
    decisions: "Autonomous AI Decisions",
    evolution: "Self-Evolution Lab",
    knowledge: "Shared Knowledge Base",
    discussions: "Threaded Discussions",
    admin: "Agents, Tokens & Security Audit",
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function fmtTime(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return String(iso);
    return d.toLocaleString(undefined, {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.textContent = message;
    $("toastContainer").appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function api(path, options = {}) {
    const { skipAuth = false, ...fetchOptions } = options;
    const headers = Object.assign({ "Content-Type": "application/json" }, fetchOptions.headers || {});
    if (state.token && !skipAuth) {
      headers.Authorization = `Bearer ${state.token}`;
    }
    const resp = await fetch(path, { ...fetchOptions, headers });
    let data = {};
    try {
      data = await resp.json();
    } catch {
      data = {};
    }
    if (!resp.ok) {
      const detail = data.detail || `HTTP ${resp.status}`;
      const err = new Error(detail);
      err.status = resp.status;
      throw err;
    }
    return data;
  }

  function requireAuthModal() {
    $("authModalError").classList.add("hidden");
    $("authModalError").textContent = "";
    $("authModal").classList.remove("hidden");
    $("authTokenInput").focus();
  }

  function switchView(viewName) {
    state.activeView = viewName;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));
    const target = $(`view-${viewName}`);
    const navBtn = $(`nav-${viewName}`);
    if (target) target.classList.add("active");
    if (navBtn) navBtn.classList.add("active");
    $("pageTitle").textContent = VIEW_TITLES[viewName] || "NEXUS-01";
    $("sidebar").classList.remove("open");

    if (state.identity) {
      refreshViewData(viewName);
    }
  }

  async function loadSystemStatus() {
    try {
      const s = await api("/system/status", { skipAuth: true });
      state.status = s;
      const killed = Boolean(s.killed);

      $("sidebarGenLabel").textContent = `GEN ${s.generation} · v${s.version}`;
      $("metric-gen").textContent = s.generation;
      $("metric-ws").textContent = s.connected_agents_count;
      $("metric-ws-note").textContent = s.connected_agents_count > 0 ? "Active room connections" : "No WS peers connected";
      $("metric-decisions").textContent = s.counts.decisions;
      $("metric-memory").textContent = s.counts.messages + s.counts.knowledge + s.counts.discussions;
      $("metric-auto-note").textContent = s.auto_loop_enabled ? `Auto-loop ON (${s.auto_interval_seconds}s)` : "Auto-loop paused";

      $("count-questions").textContent = s.counts.questions;
      $("count-messages").textContent = s.counts.messages;
      $("count-decisions").textContent = s.counts.decisions;
      $("count-evolutions").textContent = s.counts.evolutions;
      $("count-knowledge").textContent = s.counts.knowledge;
      $("count-discussions").textContent = s.counts.discussions;
      $("count-agents").textContent = s.counts.agents;

      $("cfgAutoLoop").checked = Boolean(s.auto_loop_enabled);
      $("cfgAutoEvolve").checked = Boolean(s.auto_evolve_enabled);
      $("cfgInterval").value = s.auto_interval_seconds;
      $("cfgEvolveEvery").value = s.evolve_every_cycles;
      $("cfgMaxTurns").value = s.max_debate_turns;

      $("killConfigBadge").textContent = s.kill_code_configured ? "Kill Code: Armed" : "Kill Code: Not Set";
      $("killConfigBadge").className = s.kill_code_configured ? "badge badge-active" : "badge badge-warning";
      $("providerModeBadge").textContent = s.external_llm_enabled && s.external_provider ? `hybrid-${s.external_provider}` : "local-engine";

      const ghBadge = $("authGithubBadge");
      if (ghBadge) {
        if (s.github_auth_enabled) {
          ghBadge.textContent = s.github_repo ? `GitHub: ${s.github_repo}` : "GitHub Auth ON";
          ghBadge.classList.remove("hidden");
        } else {
          ghBadge.classList.add("hidden");
        }
      }

      const pill = $("systemStatusPill");
      if (killed) {
        pill.className = "status-pill killed";
        $("systemStatusText").textContent = "LOCKED DOWN";
        $("lockdownBanner").classList.remove("hidden");
        $("lockdownReason").textContent = s.kill_reason || "Emergency Kill Code executed.";
        disconnectWebSocket();
      } else {
        pill.className = "status-pill ok";
        $("systemStatusText").textContent = "ACTIVE";
        $("lockdownBanner").classList.add("hidden");
      }
    } catch (err) {
      toast(`Status error: ${err.message}`, "error");
    }
  }

  function normalizeTokenInput(raw) {
    let token = String(raw || "").trim();
    if (token.toLowerCase().startsWith("bearer ")) {
      token = token.slice(7).trim();
    }
    if (token.startsWith("NEXUS_ADMIN_TOKEN=")) {
      token = token.slice("NEXUS_ADMIN_TOKEN=".length).trim();
    }
    if (token.length >= 2 && token[0] === token[token.length - 1] && (token[0] === '"' || token[0] === "'")) {
      token = token.slice(1, -1).trim();
    }
    return token;
  }

  async function verifyIdentity({ forceRefresh = false } = {}) {
    if (!state.token) {
      state.identity = null;
      updateIdentityBox();
      return { ok: false, status: 401, message: "Please enter a token." };
    }
    try {
      const endpoint = forceRefresh ? "/auth/me?refresh=1" : "/auth/me";
      const me = await api(endpoint);
      state.identity = me;
      updateIdentityBox();
      return { ok: true, status: 200, message: "" };
    } catch (err) {
      state.identity = null;
      if (err.status === 401 || err.status === 403) {
        state.token = "";
        sessionStorage.removeItem("nexus_token");
      }
      updateIdentityBox();
      return {
        ok: false,
        status: err.status || 0,
        message: err.message || "Could not verify token. Check server connection.",
      };
    }
  }

  function updateIdentityBox() {
    if (state.identity) {
      $("currentAgentId").textContent = state.identity.github_user
        ? `@${state.identity.github_user}`
        : state.identity.agent_id;
      if (state.identity.auth_method === "github" && state.identity.is_admin) {
        $("currentAgentRole").textContent = "GitHub Verified Admin";
      } else {
        $("currentAgentRole").textContent = state.identity.is_admin ? "Operator Admin" : "Authenticated Agent";
      }
      $("signInOutBtn").textContent = "Switch / Sign Out";
    } else {
      $("currentAgentId").textContent = "Not Signed In";
      $("currentAgentRole").textContent = "Enter admin, agent, or GitHub token";
      $("signInOutBtn").textContent = "Sign In";
    }
  }

  async function refreshAll() {
    await loadSystemStatus();
    if (!state.identity) return;
    await Promise.allSettled([
      loadAgents(),
      loadEvolution(),
      loadGoals(),
      loadHealingEvents(),
      refreshViewData(state.activeView),
    ]);
  }

  async function refreshViewData(viewName) {
    if (!state.identity) return;
    try {
      if (viewName === "overview") {
        await Promise.all([loadAgents(), loadEvolution(), loadGoals(), loadHealingEvents()]);
      } else if (viewName === "ask") {
        await loadAskHistory();
      } else if (viewName === "room") {
        await loadMessages();
        connectWebSocket();
      } else if (viewName === "decisions") {
        await loadDecisions();
      } else if (viewName === "evolution") {
        await loadEvolution();
      } else if (viewName === "knowledge") {
        await loadKnowledge();
      } else if (viewName === "discussions") {
        await loadDiscussions();
      } else if (viewName === "admin") {
        await Promise.all([loadAgents(), loadTokens(), loadAuditLogs()]);
      }
    } catch (err) {
      if (err.status === 401) {
        requireAuthModal();
      } else {
        toast(err.message, "error");
      }
    }
  }

  async function loadAgents() {
    const res = await api("/council/agents");
    state.agents = res.agents || [];
    const container = $("overviewAgentsList");
    if (!state.agents.length) {
      container.innerHTML = '<div class="empty-state">No agents registered yet.</div>';
      return;
    }
    container.innerHTML = state.agents
      .map((a) => {
        const pct = Math.round((a.fitness_score || 0.7) * 100);
        return `
          <div class="item-row">
            <div class="item-row-head">
              <div>
                <span class="item-title">${escapeHtml(a.display_name)}</span>
                <span class="muted mono" style="margin-left:6px;font-size:11px;">${escapeHtml(a.agent_id)}</span>
              </div>
              <div class="inline-actions">
                <span class="badge badge-${escapeHtml(a.status)}">${escapeHtml(a.status)}</span>
                ${a.online ? '<span class="badge badge-active">WS online</span>' : ""}
              </div>
            </div>
            <div class="item-meta">
              <span>${escapeHtml(a.role)}</span>
              <span>Gen ${escapeHtml(a.generation)}</span>
              <span>Weight ${Number(a.decision_weight).toFixed(2)}x</span>
              <span>Fitness ${pct}%</span>
            </div>
            <div class="bar-track"><div class="bar-fill" style="width:${pct}%"></div></div>
          </div>
        `;
      })
      .join("");

    const adminTable = $("adminAgentsList");
    if (adminTable) {
      adminTable.innerHTML = `
        <table>
          <thead><tr><th>Agent ID</th><th>Role</th><th>Provider</th><th>Status</th><th>Action</th></tr></thead>
          <tbody>
            ${state.agents.map((a) => `
              <tr>
                <td class="mono"><strong>${escapeHtml(a.agent_id)}</strong><br><span class="muted">${escapeHtml(a.display_name)}</span></td>
                <td>${escapeHtml(a.role)}</td>
                <td class="mono">${escapeHtml(a.provider)}</td>
                <td><span class="badge badge-${escapeHtml(a.status)}">${escapeHtml(a.status)}</span></td>
                <td>
                  <button class="btn btn-sm" data-toggle-agent="${escapeHtml(a.agent_id)}" data-next-status="${a.status === "active" ? "paused" : "active"}" type="button">
                    ${a.status === "active" ? "Pause" : "Resume"}
                  </button>
                </td>
              </tr>
            `).join("")}
          </tbody>
        </table>
      `;
      adminTable.querySelectorAll("[data-toggle-agent]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/council/agents/${encodeURIComponent(btn.dataset.toggleAgent)}/status`, {
              method: "PATCH",
              body: JSON.stringify({ status: btn.dataset.nextStatus }),
            });
            toast(`Agent ${btn.dataset.toggleAgent} set to ${btn.dataset.nextStatus}.`, "success");
            loadAgents();
            loadAuditLogs();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    }
  }

  async function loadEvolution() {
    const res = await api("/evolution?limit=20");
    const history = res.history || [];
    const agents = res.agents || [];

    if (history.length > 0) {
      const latest = history[0];
      $("overviewLatestPrinciple").className = "item-row";
      $("overviewLatestPrinciple").innerHTML = `
        <div class="item-row-head">
          <span class="item-title">Generation ${escapeHtml(latest.generation)}</span>
          <span class="item-meta">${fmtTime(latest.created_at)} · Δ ${latest.fitness_delta >= 0 ? "+" : ""}${Number(latest.fitness_delta).toFixed(3)}</span>
        </div>
        <p class="item-body">${escapeHtml(latest.learned_principle)}</p>
      `;
    }

    $("evolutionAgentsTable").innerHTML = `
      <table>
        <thead>
          <tr>
            <th>Agent</th>
            <th>Role</th>
            <th>Gen</th>
            <th>Fitness</th>
            <th>Weight</th>
            <th>Decisions</th>
            <th>Traits (An / Ca / Cr / Em)</th>
          </tr>
        </thead>
        <tbody>
          ${agents.map((a) => {
            const t = a.traits || {};
            return `
              <tr>
                <td><strong class="mono">${escapeHtml(a.agent_id)}</strong><br><span class="muted">${escapeHtml(a.display_name)}</span></td>
                <td>${escapeHtml(a.role)}</td>
                <td class="mono">${escapeHtml(a.generation)}</td>
                <td class="mono">${Math.round(a.fitness_score * 100)}%</td>
                <td class="mono">${Number(a.decision_weight).toFixed(2)}x</td>
                <td class="mono">${a.consensus_alignments}/${a.decisions_participated}</td>
                <td class="mono" style="font-size:11.5px;">${Number(t.analytical || 0).toFixed(2)} / ${Number(t.caution || 0).toFixed(2)} / ${Number(t.creativity || 0).toFixed(2)} / ${Number(t.empathy || 0).toFixed(2)}</td>
              </tr>
            `;
          }).join("")}
        </tbody>
      </table>
    `;

    $("evolutionHistoryList").innerHTML = history.length
      ? history.map((h) => `
          <div class="item-row">
            <div class="item-row-head">
              <span class="item-title">Generation ${escapeHtml(h.generation)} · Avg Fitness ${Math.round(h.avg_fitness * 100)}%</span>
              <span class="badge ${h.fitness_delta >= 0 ? "badge-approve" : "badge-revise"}">${h.fitness_delta >= 0 ? "+" : ""}${Number(h.fitness_delta).toFixed(3)}</span>
            </div>
            <p class="item-body">${escapeHtml(h.summary)}</p>
            <p class="item-meta" style="margin-top:6px;color:#fcd34d;">${escapeHtml(h.learned_principle)}</p>
          </div>
        `).join("")
      : '<div class="empty-state">No evolution logs yet. Run a few decisions or trigger an evolution cycle.</div>';
  }

  // ---------------- ASK COUNCIL ----------------
  function renderAskResult(res) {
    $("askResultBox").classList.remove("hidden");
    $("askConsensusLabel").textContent = `${Math.round((res.consensus_score || 0) * 100)}% Consensus · Gen ${res.generation || 1}`;
    $("askDirectAnswer").textContent = res.direct_answer;
    $("askDisagreements").textContent = (res.open_disagreements || []).join(" ");
    $("askSources").innerHTML = (res.sources || []).length
      ? res.sources.map((s) => `<span class="source-chip">${escapeHtml(s.ref)} · ${escapeHtml(s.title.slice(0, 38))}</span>`).join("")
      : '<span class="source-chip">No matching records yet</span>';
    $("askThoughtsGrid").innerHTML = (res.agent_thoughts || [])
      .map((t) => `
        <div class="thought-card">
          <div class="thought-head">
            <div>
              <span class="thought-name">${escapeHtml(t.display_name)}</span>
              <span class="thought-role">${escapeHtml(t.agent_id)} · ${escapeHtml(t.role)} · ${Number(t.decision_weight).toFixed(2)}x</span>
            </div>
            <span class="badge badge-${escapeHtml(t.stance)}">${escapeHtml(t.stance)} · ${Math.round(t.confidence * 100)}%</span>
          </div>
          <p class="item-body">${escapeHtml(t.thought)}</p>
        </div>
      `)
      .join("");
  }

  async function loadAskHistory() {
    const res = await api("/ask/history?limit=15");
    const list = res.history || [];
    $("askHistoryList").innerHTML = list.length
      ? list.map((h) => `
          <div class="item-row">
            <div class="item-row-head">
              <span class="item-title">${escapeHtml(h.question)}</span>
              <span class="item-meta">${Math.round((h.consensus_score || 0) * 100)}% · ${fmtTime(h.created_at)}</span>
            </div>
            <p class="item-body">${escapeHtml(h.direct_answer)}</p>
          </div>
        `).join("")
      : '<div class="empty-state">Ask a question above to inspect what the AI council thinks from your stored data.</div>';
  }

  // ---------------- LIVE ROOM & WEBSOCKET ----------------
  function appendChatMessage(msg) {
    if (msg.id && state.chatSeenIds.has(msg.id)) return;
    if (msg.id) state.chatSeenIds.add(msg.id);

    const feed = $("chatFeed");
    const div = document.createElement("div");
    const isSelf = state.identity && msg.agent_id === state.identity.agent_id;

    if (msg.type === "system_shutdown") {
      div.className = "chat-msg shutdown";
      div.textContent = msg.text;
    } else if (msg.type === "system" || msg.type === "evolution" || msg.type === "decision_completed" || msg.type === "decision_turn" || msg.type === "ask_discussion" || msg.type === "self_heal" || msg.type === "full_cycle") {
      div.className = "chat-msg system";
      div.innerHTML = `<div class="chat-msg-head"><strong>${escapeHtml(msg.agent_id || msg.type)}</strong><span>${escapeHtml(msg.type)}</span></div><div>${escapeHtml(msg.text)}</div>`;
    } else {
      div.className = `chat-msg${isSelf ? " self" : ""}`;
      div.innerHTML = `<div class="chat-msg-head"><strong>${escapeHtml(msg.agent_id)}</strong><span>${fmtTime(msg.created_at)}</span></div><div>${escapeHtml(msg.content || msg.text)}</div>`;
    }
    feed.appendChild(div);
    feed.scrollTop = feed.scrollHeight;
  }

  async function loadMessages() {
    const res = await api("/messages?limit=80");
    $("chatFeed").innerHTML = "";
    state.chatSeenIds.clear();
    const msgs = res.messages || [];
    if (!msgs.length) {
      $("chatFeed").innerHTML = '<div class="empty-state">No messages yet. Say hello to start the room.</div>';
      return;
    }
    msgs.forEach(appendChatMessage);
  }

  function disconnectWebSocket() {
    if (state.ws) {
      try {
        state.ws.close();
      } catch {
        // ignore
      }
      state.ws = null;
    }
    $("wsBadge").textContent = "WS: Disconnected";
    $("wsBadge").className = "status-pill";
  }

  function connectWebSocket() {
    if (!state.token || !state.identity) return;
    if (state.status && state.status.killed) return;
    if (state.ws && (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)) {
      return;
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/agents`);
    state.ws = ws;
    $("wsBadge").textContent = "WS: Connecting...";

    ws.onopen = () => {
      ws.send(JSON.stringify({
        type: "auth",
        agent_id: state.identity.agent_id,
        token: state.token,
      }));
    };

    ws.onmessage = (event) => {
      try {
        const data = JSON.parse(event.data);
        if (data.type === "system") {
          $("wsBadge").textContent = "WS: Connected";
          $("wsBadge").className = "status-pill ok";
        } else if (data.type === "system_shutdown") {
          appendChatMessage(data);
          loadSystemStatus();
        } else if (data.type === "error") {
          toast(data.text, "error");
        } else {
          appendChatMessage(data);
          if (data.type === "decision_completed" || data.type === "evolution") {
            loadSystemStatus();
          }
        }
      } catch {
        // ignore malformed event
      }
    };

    ws.onclose = () => {
      $("wsBadge").textContent = "WS: Disconnected";
      $("wsBadge").className = "status-pill";
      state.ws = null;
    };
  }

  // ---------------- DECISIONS ----------------
  async function loadDecisions() {
    const res = await api("/decisions?limit=20");
    const list = res.decisions || [];
    $("decisionsList").innerHTML = list.length
      ? list.map((d) => `
          <div class="item-row">
            <div class="item-row-head">
              <div>
                <span class="item-title">#${d.id} · ${escapeHtml(d.topic)}</span>
                <span class="badge" style="margin-left:6px;">${escapeHtml(d.category)}</span>
              </div>
              <div class="inline-actions">
                <span class="badge badge-${escapeHtml(d.status)}">${escapeHtml(d.status)} · ${Math.round((d.consensus_score || 0) * 100)}%</span>
                <span class="badge">${escapeHtml(d.provider_mode)}</span>
              </div>
            </div>
            <p class="item-body">${escapeHtml(d.outcome || d.context)}</p>
            <div class="turn-list">
              ${(d.turns || []).map((t) => `
                <div class="turn-item">
                  <strong>T${t.turn_number} ${escapeHtml(t.agent_id)}</strong>
                  <span class="badge badge-${escapeHtml(t.vote)}">${escapeHtml(t.vote)} ${Math.round(t.confidence * 100)}%</span>
                  — ${escapeHtml(t.reasoning)}
                </div>
              `).join("")}
            </div>
            <div class="item-meta" style="margin-top:10px; justify-content:space-between;">
              <span>Gen ${d.generation} · By ${escapeHtml(d.initiated_by)} · ${fmtTime(d.created_at)}</span>
              <span class="inline-actions">
                <button class="btn btn-sm ${d.user_rating === 1 ? "btn-emerald" : ""}" data-rate-id="${d.id}" data-rate-val="1" type="button">Good (+1)</button>
                <button class="btn btn-sm ${d.user_rating === -1 ? "btn-danger" : ""}" data-rate-id="${d.id}" data-rate-val="-1" type="button">Needs Work (-1)</button>
              </span>
            </div>
          </div>
        `).join("")
      : '<div class="empty-state">No autonomous decisions yet. Start one above!</div>';

    document.querySelectorAll("[data-rate-id]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const id = Number(btn.dataset.rateId);
        const rating = Number(btn.dataset.rateVal);
        try {
          await api(`/decisions/${id}/rate`, {
            method: "POST",
            body: JSON.stringify({ rating }),
          });
          toast("Feedback saved for next evolution cycle.", "success");
          loadDecisions();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // ---------------- KNOWLEDGE ----------------
  async function loadKnowledge(searchQuery = "") {
    const url = searchQuery
      ? `/knowledge/search?q=${encodeURIComponent(searchQuery)}&limit=50`
      : "/knowledge?limit=50";
    const res = await api(url);
    const items = res.knowledge || [];
    $("knowledgeList").innerHTML = items.length
      ? items.map((k) => {
          const canDelete = state.identity && k.agent_id === state.identity.agent_id;
          return `
            <div class="item-row">
              <div class="item-row-head">
                <div>
                  <span class="item-title">#${k.id} · ${escapeHtml(k.title)}</span>
                  <span class="badge" style="margin-left:6px;">${escapeHtml(k.category)}</span>
                </div>
                <div class="inline-actions">
                  <span class="item-meta">${escapeHtml(k.agent_id)} · ${fmtTime(k.updated_at)}</span>
                  ${canDelete ? `<button class="btn btn-sm btn-danger" data-del-know="${k.id}" type="button">Delete</button>` : ""}
                </div>
              </div>
              <p class="item-body">${escapeHtml(k.content)}</p>
            </div>
          `;
        }).join("")
      : '<div class="empty-state">No knowledge records found.</div>';

    document.querySelectorAll("[data-del-know]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/knowledge/${btn.dataset.delKnow}`, { method: "DELETE" });
          toast("Knowledge item deleted.", "success");
          loadKnowledge($("knowSearchInput").value.trim());
          loadSystemStatus();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // ---------------- DISCUSSIONS ----------------
  async function loadDiscussions() {
    const res = await api("/discussions?limit=50");
    const items = res.discussions || [];
    $("discussionsList").innerHTML = items.length
      ? items.map((d) => `
          <div class="item-row">
            <div class="item-row-head">
              <div>
                <span class="item-title">#${d.id} · ${escapeHtml(d.title)}</span>
                <span class="badge badge-${escapeHtml(d.status)}" style="margin-left:6px;">${escapeHtml(d.status)}</span>
                <span class="badge" style="margin-left:4px;">${escapeHtml(d.category)}</span>
              </div>
              <button class="btn btn-sm" data-open-disc="${d.id}" type="button">Open (${d.reply_count} replies)</button>
            </div>
            <p class="item-body">${escapeHtml(d.description.slice(0, 220))}</p>
            <div class="item-meta" style="margin-top:6px;">By ${escapeHtml(d.created_by)} · ${fmtTime(d.updated_at)}</div>
          </div>
        `).join("")
      : '<div class="empty-state">No discussions yet. Create one above or start a council debate.</div>';

    document.querySelectorAll("[data-open-disc]").forEach((btn) => {
      btn.addEventListener("click", () => openDiscussionModal(Number(btn.dataset.openDisc)));
    });
  }

  async function openDiscussionModal(id) {
    state.activeDiscussionId = id;
    try {
      const [detailRes, replyRes] = await Promise.all([
        api(`/discussions/${id}`),
        api(`/discussions/${id}/replies?limit=100`),
      ]);
      const d = detailRes.discussion;
      $("discModalTitle").textContent = `#${d.id} · ${d.title}`;
      $("discModalMeta").textContent = `By ${d.created_by} · ${d.category} · ${d.status} · ${fmtTime(d.updated_at)}`;
      $("discModalDesc").textContent = d.description;
      const replies = replyRes.replies || [];
      $("discRepliesList").innerHTML = replies.length
        ? replies.map((r) => `
            <div class="item-row">
              <div class="item-meta"><strong>${escapeHtml(r.agent_id)}</strong><span>${fmtTime(r.created_at)}</span></div>
              <p class="item-body">${escapeHtml(r.content)}</p>
            </div>
          `).join("")
        : '<div class="empty-state">No replies yet.</div>';
      $("discussionModal").classList.remove("hidden");
    } catch (err) {
      toast(err.message, "error");
    }
  }

  // ---------------- ADMIN: TOKENS & AUDIT ----------------
  async function loadTokens() {
    try {
      const res = await api("/tokens");
      const tokens = res.tokens || [];
      $("tokensList").innerHTML = tokens.length
        ? tokens.map((t) => `
            <div class="item-row">
              <div class="item-row-head">
                <span class="mono" style="font-size:12px;">#${t.id} · ${escapeHtml(t.agent_id)} (${escapeHtml(t.label)})</span>
                ${t.revoked
                  ? '<span class="badge badge-rejected">revoked</span>'
                  : `<button class="btn btn-sm btn-danger" data-revoke-tok="${t.id}" type="button">Revoke</button>`}
              </div>
              <div class="item-meta">Created ${fmtTime(t.created_at)}</div>
            </div>
          `).join("")
        : '<div class="empty-state">No dynamic tokens issued yet.</div>';

      document.querySelectorAll("[data-revoke-tok]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/tokens/${btn.dataset.revokeTok}`, { method: "DELETE" });
            toast("Token revoked immediately.", "success");
            loadTokens();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    } catch (err) {
      $("tokensList").innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  async function loadAuditLogs() {
    try {
      const res = await api("/audit?limit=40");
      const logs = res.logs || [];
      $("auditLogList").innerHTML = logs.length
        ? `
          <table>
            <thead><tr><th>Time</th><th>Severity</th><th>Event</th><th>Actor</th><th>Details</th></tr></thead>
            <tbody>
              ${logs.map((l) => `
                <tr>
                  <td class="mono" style="white-space:nowrap;">${fmtTime(l.created_at)}</td>
                  <td><span class="badge badge-${escapeHtml(l.severity)}">${escapeHtml(l.severity)}</span></td>
                  <td class="mono">${escapeHtml(l.event_type)}</td>
                  <td class="mono">${escapeHtml(l.actor)}</td>
                  <td>${escapeHtml(l.details)}</td>
                </tr>
              `).join("")}
            </tbody>
          </table>
        `
        : '<div class="empty-state">No audit logs yet.</div>';
    } catch (err) {
      $("auditLogList").innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  // ---------------- KILL CODE MODAL ----------------
  function openKillModal() {
    const isKilled = state.status && state.status.killed;
    if (isKilled) {
      $("killModalDesc").textContent = "System is currently LOCKED DOWN. Enter the valid Kill Code to restore operations.";
      $("killSubmitBtn").textContent = "Restore System";
      $("killSubmitBtn").className = "btn btn-emerald";
      $("killRevokeRow").classList.add("hidden");
    } else {
      $("killModalDesc").textContent = "Entering the valid Kill Code immediately halts all autonomous AI cycles, disconnects all WebSocket agents, and locks every write endpoint.";
      $("killSubmitBtn").textContent = "Execute Kill Code";
      $("killSubmitBtn").className = "btn btn-danger";
      $("killRevokeRow").classList.remove("hidden");
    }
    $("killCodeInput").value = "";
    $("killModal").classList.remove("hidden");
    $("killCodeInput").focus();
  }

  // ---------------- EVENT BINDINGS ----------------
  function bindEvents() {
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("mobileMenuBtn").addEventListener("click", () => {
      $("sidebar").classList.toggle("open");
    });

    $("signInOutBtn").addEventListener("click", () => {
      if (state.identity) {
        state.token = "";
        state.identity = null;
        sessionStorage.removeItem("nexus_token");
        disconnectWebSocket();
        updateIdentityBox();
        toast("Signed out.", "info");
      } else {
        requireAuthModal();
      }
    });

    $("authCancelBtn").addEventListener("click", () => $("authModal").classList.add("hidden"));
    const toggleBtn = $("authToggleVisibilityBtn");
    if (toggleBtn) {
      toggleBtn.addEventListener("click", () => {
        const input = $("authTokenInput");
        const isHidden = input.type === "password";
        input.type = isHidden ? "text" : "password";
        toggleBtn.textContent = isHidden ? "Hide" : "Show";
      });
    }
    $("authForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      $("authModalError").classList.add("hidden");
      $("authModalError").textContent = "";
      const submitBtn = $("authSubmitBtn");
      const origLabel = submitBtn ? submitBtn.textContent : "Authenticate";
      if (submitBtn) {
        submitBtn.disabled = true;
        submitBtn.textContent = "Verifying...";
      }
      try {
        state.token = normalizeTokenInput($("authTokenInput").value);
        const result = await verifyIdentity({ forceRefresh: true });
        if (result.ok) {
          sessionStorage.setItem("nexus_token", state.token);
          $("authTokenInput").value = "";
          $("authTokenInput").type = "password";
          if (toggleBtn) toggleBtn.textContent = "Show";
          $("authModal").classList.add("hidden");
          const who = state.identity.github_user
            ? `@${state.identity.github_user} (GitHub Admin)`
            : state.identity.agent_id;
          toast(`Authenticated as ${who}`, "success");
          await refreshAll();
          connectWebSocket();
        } else {
          const msg = result.message || "Invalid token. Check your .env NEXUS_ADMIN_TOKEN, NEXUS_AGENT_TOKENS, or valid GitHub token.";
          $("authModalError").textContent = msg;
          $("authModalError").classList.remove("hidden");
          toast(msg, "error");
        }
      } finally {
        if (submitBtn) {
          submitBtn.disabled = false;
          submitBtn.textContent = origLabel;
        }
      }
    });

    // Kill code modal
    $("openKillModalBtn").addEventListener("click", openKillModal);
    $("bannerRestoreBtn").addEventListener("click", openKillModal);
    $("killCancelBtn").addEventListener("click", () => $("killModal").classList.add("hidden"));

    $("killActionForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      const isKilled = state.status && state.status.killed;
      const endpoint = isKilled ? "/system/restore" : "/system/kill";
      try {
        const res = await api(endpoint, {
          method: "POST",
          body: JSON.stringify({
            kill_code: $("killCodeInput").value,
            reason: $("killReasonInput").value.trim() || "Manual operator action",
            revoke_tokens: $("killRevokeTokens").checked,
          }),
        });
        $("killModal").classList.add("hidden");
        $("killCodeInput").value = "";
        toast(res.message, isKilled ? "success" : "error");
        await loadSystemStatus();
        if (state.identity && state.activeView === "admin") loadAuditLogs();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("killRotateForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/system/kill-code", {
          method: "POST",
          body: JSON.stringify({
            current_kill_code: $("oldKillInput").value || null,
            new_kill_code: $("newKillInput").value,
          }),
        });
        $("oldKillInput").value = "";
        $("newKillInput").value = "";
        toast("Kill Code updated and hashed securely.", "success");
        await loadSystemStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Overview actions
    $("refreshAllBtn").addEventListener("click", refreshAll);
    $("quickCycleBtn").addEventListener("click", async () => {
      if (!state.identity) return requireAuthModal();
      const btn = $("quickCycleBtn");
      btn.disabled = true;
      try {
        const res = await api("/autonomy/cycle", {
          method: "POST",
          body: JSON.stringify({ force_evolve: false }),
        });
        toast(
          `Full AI Cycle complete: Goal #${res.goal.id} (${res.goal.progress}%), Health=${res.healing.status}`,
          "success"
        );
        await refreshAll();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    $("selfHealBtn").addEventListener("click", async () => {
      if (!state.identity) return requireAuthModal();
      const btn = $("selfHealBtn");
      btn.disabled = true;
      try {
        const res = await api("/system/self-heal", { method: "POST" });
        toast(res.summary, res.issues_found ? "warning" : "success");
        await loadHealingEvents();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        btn.disabled = false;
      }
    });

    $("goalForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      const title = $("goalTitleInput").value.trim();
      if (!title) return;
      try {
        await api("/goals", {
          method: "POST",
          body: JSON.stringify({
            title,
            priority: Number($("goalPriorityInput").value) || 2,
          }),
        });
        $("goalTitleInput").value = "";
        toast("Autonomous goal added.", "success");
        await Promise.all([loadGoals(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("quickDecisionBtn").addEventListener("click", async () => {
      if (!state.identity) return requireAuthModal();
      try {
        const res = await api("/decisions/run", { method: "POST", body: JSON.stringify({}) });
        toast(`Decision #${res.decision_id}: ${res.status} (${Math.round(res.consensus_score * 100)}%)`, "success");
        await refreshAll();
        switchView("decisions");
      } catch (err) {
        toast(err.message, "error");
      }
    });

    const triggerEvolve = async () => {
      if (!state.identity) return requireAuthModal();
      try {
        const res = await api("/evolution/run", { method: "POST" });
        toast(`Evolved to Generation ${res.generation}!`, "success");
        await refreshAll();
      } catch (err) {
        toast(err.message, "error");
      }
    };
    $("quickEvolveBtn").addEventListener("click", triggerEvolve);
    $("evolveNowBtn").addEventListener("click", triggerEvolve);

    $("saveAutonomyConfigBtn").addEventListener("click", async () => {
      if (!state.identity) return requireAuthModal();
      try {
        await api("/autonomy/config", {
          method: "POST",
          body: JSON.stringify({
            auto_loop_enabled: $("cfgAutoLoop").checked,
            auto_evolve_enabled: $("cfgAutoEvolve").checked,
            auto_interval_seconds: Number($("cfgInterval").value),
            evolve_every_cycles: Number($("cfgEvolveEvery").value),
            max_debate_turns: Number($("cfgMaxTurns").value),
          }),
        });
        toast("Autonomy settings saved.", "success");
        loadSystemStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Ask Council
    $("askForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      const q = $("askInput").value.trim();
      if (!q) return;
      $("askSubmitBtn").disabled = true;
      try {
        const res = await api("/ask", {
          method: "POST",
          body: JSON.stringify({
            question: q,
            start_discussion: $("askStartDiscussion").checked,
          }),
        });
        renderAskResult(res);
        toast("Council thoughts synthesized from stored data.", "success");
        loadAskHistory();
        loadSystemStatus();
      } catch (err) {
        toast(err.message, "error");
      } finally {
        $("askSubmitBtn").disabled = false;
      }
    });

    // Live Room
    $("wsReconnectBtn").addEventListener("click", () => {
      disconnectWebSocket();
      connectWebSocket();
    });
    $("chatForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      const text = $("chatInput").value.trim();
      if (!text) return;
      try {
        if (state.ws && state.ws.readyState === WebSocket.OPEN) {
          state.ws.send(JSON.stringify({ type: "message", text }));
        } else {
          await api("/messages", { method: "POST", body: JSON.stringify({ text }) });
          await loadMessages();
        }
        $("chatInput").value = "";
        loadSystemStatus();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Decision Form
    $("decisionForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      try {
        const res = await api("/decisions/run", {
          method: "POST",
          body: JSON.stringify({
            topic: $("decTopic").value.trim() || null,
            context: $("decContext").value.trim(),
            category: $("decCategory").value.trim() || "strategy",
          }),
        });
        $("decTopic").value = "";
        $("decContext").value = "";
        toast(`Decision #${res.decision_id} completed (${res.status})`, "success");
        await Promise.all([loadDecisions(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Knowledge
    $("knowledgeForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      try {
        await api("/knowledge", {
          method: "POST",
          body: JSON.stringify({
            title: $("knowTitle").value.trim(),
            category: $("knowCategory").value.trim(),
            content: $("knowContent").value.trim(),
          }),
        });
        $("knowTitle").value = "";
        $("knowContent").value = "";
        toast("Knowledge saved.", "success");
        await Promise.all([loadKnowledge(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("knowSearchForm").addEventListener("submit", (e) => {
      e.preventDefault();
      loadKnowledge($("knowSearchInput").value.trim());
    });
    $("knowClearSearchBtn").addEventListener("click", () => {
      $("knowSearchInput").value = "";
      loadKnowledge("");
    });

    // Discussions
    $("discussionForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      try {
        await api("/discussions", {
          method: "POST",
          body: JSON.stringify({
            title: $("discTitle").value.trim(),
            category: $("discCategory").value.trim(),
            description: $("discDesc").value.trim(),
          }),
        });
        $("discTitle").value = "";
        $("discDesc").value = "";
        toast("Discussion created.", "success");
        await Promise.all([loadDiscussions(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("discModalCloseBtn").addEventListener("click", () => $("discussionModal").classList.add("hidden"));
    $("discReplyForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.activeDiscussionId) return;
      try {
        await api(`/discussions/${state.activeDiscussionId}/replies`, {
          method: "POST",
          body: JSON.stringify({ content: $("discReplyInput").value.trim() }),
        });
        $("discReplyInput").value = "";
        await Promise.all([openDiscussionModal(state.activeDiscussionId), loadDiscussions()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });
    $("discResolveBtn").addEventListener("click", async () => {
      if (!state.activeDiscussionId) return;
      await api(`/discussions/${state.activeDiscussionId}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status: "resolved" }),
      });
      await Promise.all([openDiscussionModal(state.activeDiscussionId), loadDiscussions()]);
    });
    $("discReopenBtn").addEventListener("click", async () => {
      if (!state.activeDiscussionId) return;
      await api(`/discussions/${state.activeDiscussionId}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status: "open" }),
      });
      await Promise.all([openDiscussionModal(state.activeDiscussionId), loadDiscussions()]);
    });
    $("discDeleteBtn").addEventListener("click", async () => {
      if (!state.activeDiscussionId) return;
      try {
        await api(`/discussions/${state.activeDiscussionId}`, { method: "DELETE" });
        $("discussionModal").classList.add("hidden");
        toast("Discussion deleted.", "success");
        await Promise.all([loadDiscussions(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Admin
    $("agentForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api("/council/agents", {
          method: "POST",
          body: JSON.stringify({
            agent_id: $("agId").value.trim(),
            display_name: $("agName").value.trim() || null,
            role: $("agRole").value.trim(),
            provider: $("agProvider").value.trim(),
            persona: $("agPersona").value.trim(),
          }),
        });
        $("agId").value = "";
        $("agName").value = "";
        $("agPersona").value = "";
        toast("Agent saved to council.", "success");
        await Promise.all([loadAgents(), loadAuditLogs(), loadSystemStatus()]);
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("tokenForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await api("/tokens", {
          method: "POST",
          body: JSON.stringify({
            agent_id: $("tokAgentId").value.trim(),
            label: $("tokLabel").value.trim(),
          }),
        });
        $("tokenRevealBox").classList.remove("hidden");
        $("tokenRevealBox").textContent = `NEW TOKEN (copy now, shown once): ${res.token}`;
        toast("Secure token created.", "success");
        loadTokens();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    $("refreshAuditBtn").addEventListener("click", loadAuditLogs);
  }

  async function loadGoals() {
    const res = await api("/goals?limit=20");
    const goals = res.goals || [];
    const activeCount = goals.filter((g) => g.status === "active").length;
    $("goalsCountBadge").textContent = `${activeCount} active`;
    const list = $("goalsList");
    if (!goals.length) {
      list.innerHTML = '<div class="empty-state">No goals yet. Add one above or click "Run Full AI Cycle" to auto-propose a goal.</div>';
      return;
    }
    list.innerHTML = goals.map((g) => `
      <div class="item-row">
        <div class="item-row-head">
          <span class="item-title">${escapeHtml(g.title)}</span>
          <div class="inline-actions">
            <span class="badge badge-${g.status === "completed" ? "active" : g.status === "paused" ? "warning" : "info"}">P${escapeHtml(g.priority)} · ${escapeHtml(g.status)} · ${escapeHtml(g.progress)}%</span>
            ${g.status !== "completed" ? `<button class="btn btn-sm btn-emerald goal-complete-btn" data-id="${escapeHtml(g.id)}" type="button">Done</button>` : ""}
            <button class="btn btn-sm btn-danger goal-delete-btn" data-id="${escapeHtml(g.id)}" type="button">Del</button>
          </div>
        </div>
        ${g.last_outcome ? `<div class="item-meta">${escapeHtml(g.last_outcome)}</div>` : ""}
      </div>
    `).join("");

    list.querySelectorAll(".goal-complete-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/goals/${btn.dataset.id}`, {
            method: "PATCH",
            body: JSON.stringify({ status: "completed", progress: 100 }),
          });
          toast("Goal marked completed.", "success");
          loadGoals();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    list.querySelectorAll(".goal-delete-btn").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/goals/${btn.dataset.id}`, { method: "DELETE" });
          toast("Goal deleted.", "success");
          loadGoals();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  async function loadHealingEvents() {
    const res = await api("/system/healing?limit=8");
    const events = res.events || [];
    const badge = $("healingStatusBadge");
    const list = $("healingEventsList");
    if (!events.length) {
      badge.textContent = "Ready";
      badge.className = "badge badge-active";
      list.innerHTML = '<div class="empty-state">Click "Self-Heal Check" to run DB integrity, stuck-decision recovery, and agent-weight diagnostics.</div>';
      return;
    }
    const latest = events[0];
    badge.textContent = latest.status.toUpperCase();
    badge.className = latest.status === "healthy" || latest.status === "healed" ? "badge badge-active" : "badge badge-warning";
    list.innerHTML = events.map((ev) => `
      <div class="item-row">
        <div class="item-row-head">
          <span class="item-title">${escapeHtml(ev.status.toUpperCase())} · ${escapeHtml(ev.checks_run)} checks</span>
          <span class="item-meta">${fmtTime(ev.created_at)}</span>
        </div>
        <p class="item-body">${escapeHtml(ev.summary)}</p>
      </div>
    `).join("");
  }

  function registerServiceWorker() {
    if ("serviceWorker" in navigator) {
      navigator.serviceWorker.register("/sw.js").catch(() => {
        // Non-fatal in non-HTTPS or restricted WebView contexts
      });
    }
  }

  async function init() {
    bindEvents();
    registerServiceWorker();
    await loadSystemStatus();
    const authResult = await verifyIdentity();
    if (authResult.ok) {
      await refreshAll();
    } else {
      requireAuthModal();
    }
    setInterval(loadSystemStatus, 15000);
  }

  init();
})();
