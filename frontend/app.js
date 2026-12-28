/* ==========================================================================
   NEXUS-01 Web Application Client
   - CSP-safe, XSS-escaped, zero inline event handlers
   - ChatGPT-style multi-turn AI Chat with model selector & council thoughts
   - Live WebSocket room with optional autonomous AI auto-reply
   - Full support for Overview, Ask Council, Decisions, Evolution, Knowledge,
     Discussions, Agents & Tokens, Self-Healing, and Emergency Kill Code
   ========================================================================== */

(() => {
  "use strict";

  // Application state stored in memory (only the auth token is persisted per tab)
  const state = {
    token: sessionStorage.getItem("nexus_token") || "",
    identity: null,
    status: null,
    agents: [],
    ws: null,
    activeView: "chat",
    activeDiscussionId: null,
    activeChatSessionId: null,
    chatSessions: [],
    chatMessages: [],
    chatBusy: false,
    chatSeenIds: new Set(),
  };

  // Display titles shown in the topbar when outside the AI Chat view
  const VIEW_TITLES = {
    chat: "AI Chat",
    room: "Live Room & Messaging",
    overview: "System Overview",
    ask: "Ask Council — लोग क्या सोच रहे हैं?",
    decisions: "Autonomous AI Decisions",
    evolution: "Self-Evolution Lab",
    knowledge: "Shared Knowledge Base",
    discussions: "Threaded Discussions",
    admin: "Agents, Tokens & Security Audit",
  };

  const $ = (id) => document.getElementById(id);

  // Strict HTML escaping used everywhere before injecting user or DB content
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

  // Copy text to clipboard safely with toast feedback
  async function copyText(text, label = "Copied to clipboard") {
    try {
      await navigator.clipboard.writeText(String(text ?? ""));
      toast(label, "success");
    } catch {
      const ta = document.createElement("textarea");
      ta.value = String(text ?? "");
      ta.style.position = "fixed";
      ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select();
      try {
        document.execCommand("copy");
        toast(label, "success");
      } catch {
        toast("Could not copy text.", "error");
      }
      ta.remove();
    }
  }

  // Authenticated JSON fetch wrapper with structured error handling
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

  // Safe inline Markdown formatting (runs only on already HTML-escaped text)
  function formatInlineMd(escapedLine) {
    return escapedLine
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
      .replace(/\*([^*\n]+)\*/g, "<em>$1</em>");
  }

  // XSS-safe Markdown renderer supporting fenced code blocks, headings, lists, and paragraphs
  function renderSafeMarkdown(rawText) {
    const source = String(rawText ?? "");
    const parts = source.split(/```([a-zA-Z0-9_-]*)\n([\s\S]*?)```/g);
    let html = "";

    for (let i = 0; i < parts.length; i += 3) {
      const proseChunk = parts[i] || "";
      const lines = proseChunk.split("\n");
      let inUl = false;
      let inOl = false;

      const closeLists = () => {
        if (inUl) {
          html += "</ul>";
          inUl = false;
        }
        if (inOl) {
          html += "</ol>";
          inOl = false;
        }
      };

      for (const rawLine of lines) {
        const line = rawLine.trim();
        if (!line) {
          closeLists();
          continue;
        }
        const escaped = escapeHtml(line);
        if (escaped.startsWith("### ")) {
          closeLists();
          html += `<h3>${formatInlineMd(escaped.slice(4))}</h3>`;
        } else if (escaped.startsWith("## ")) {
          closeLists();
          html += `<h3>${formatInlineMd(escaped.slice(3))}</h3>`;
        } else if (/^[-*]\s+/.test(escaped)) {
          if (inOl) {
            html += "</ol>";
            inOl = false;
          }
          if (!inUl) {
            html += "<ul>";
            inUl = true;
          }
          html += `<li>${formatInlineMd(escaped.replace(/^[-*]\s+/, ""))}</li>`;
        } else if (/^\d+\.\s+/.test(escaped)) {
          if (inUl) {
            html += "</ul>";
            inUl = false;
          }
          if (!inOl) {
            html += "<ol>";
            inOl = true;
          }
          html += `<li>${formatInlineMd(escaped.replace(/^\d+\.\s+/, ""))}</li>`;
        } else {
          closeLists();
          html += `<p>${formatInlineMd(escaped)}</p>`;
        }
      }
      closeLists();

      // Render fenced code block when present
      if (i + 2 < parts.length) {
        const lang = escapeHtml(parts[i + 1] || "text");
        const code = escapeHtml(parts[i + 2] || "");
        html += `
          <div class="code-block">
            <div class="code-block-head">
              <span>${lang}</span>
              <button class="code-copy-btn" type="button" data-copy-code="1">Copy</button>
            </div>
            <pre><code>${code}</code></pre>
          </div>
        `;
      }
    }
    return html;
  }

  // Visual badge helper for each AI model avatar in the chat stream
  function modelAvatarMeta(agentId) {
    const id = String(agentId || "COUNCIL").toUpperCase();
    if (id.includes("CHATGPT")) return { cls: "model-chatgpt-01", glyph: "G" };
    if (id.includes("GEMINI")) return { cls: "model-gemini-01", glyph: "◆" };
    if (id.includes("CLAUDE")) return { cls: "model-claude-01", glyph: "C" };
    if (id.includes("CORE")) return { cls: "model-nexus-core", glyph: "N" };
    return { cls: "model-council", glyph: "NX" };
  }

  // Close mobile sidebar drawer
  function closeMobileSidebar() {
    $("sidebar").classList.remove("open");
    $("sidebarBackdrop").classList.add("hidden");
  }

  function requireAuthModal() {
    $("authModalError").classList.add("hidden");
    $("authModalError").textContent = "";
    $("authModal").classList.remove("hidden");
    $("authTokenInput").focus();
  }

  // Switch active workspace view and toggle topbar model picker vs page title
  function switchView(viewName) {
    state.activeView = viewName;
    document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
    document.querySelectorAll(".nav-item").forEach((b) => b.classList.remove("active"));

    const target = $(`view-${viewName}`);
    const navBtn = $(`nav-${viewName}`);
    if (target) target.classList.add("active");
    if (navBtn) navBtn.classList.add("active");

    const isChat = viewName === "chat";
    $("topbarModelWrap").classList.toggle("hidden", !isChat);
    $("pageTitle").classList.toggle("hidden", isChat);
    $("pageTitle").textContent = VIEW_TITLES[viewName] || "NEXUS-01";
    closeMobileSidebar();

    if (state.identity) {
      refreshViewData(viewName);
    }
  }

  // ---------------- SYSTEM STATUS & AUTH ----------------

  async function loadSystemStatus() {
    try {
      const s = await api("/system/status", { skipAuth: true });
      state.status = s;
      const killed = Boolean(s.killed);

      $("sidebarGenLabel").textContent = `GEN ${s.generation} · v${s.version}`;
      $("metric-gen").textContent = s.generation;
      $("metric-ws").textContent = s.connected_agents_count;
      $("metric-ws-note").textContent =
        s.connected_agents_count > 0 ? "Active room connections" : "No WS peers connected";
      $("metric-decisions").textContent = s.counts.decisions;
      $("metric-memory").textContent =
        s.counts.messages + s.counts.knowledge + s.counts.discussions;
      $("metric-auto-note").textContent = s.auto_loop_enabled
        ? `Auto-loop ON (${s.auto_interval_seconds}s)`
        : "Auto-loop paused";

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

      $("killConfigBadge").textContent = s.kill_code_configured
        ? "Kill Code: Armed"
        : "Kill Code: Not Set";
      $("killConfigBadge").className = s.kill_code_configured
        ? "badge badge-active"
        : "badge badge-warning";

      const isHybrid = Boolean(s.external_llm_enabled && s.external_provider);
      $("providerModeBadge").textContent = isHybrid ? `hybrid-${s.external_provider}` : "local-engine";
      $("gptEngineNote").textContent = isHybrid
        ? `Connected · ${s.external_provider.toUpperCase()} + NEXUS memory`
        : "Local mode · Add a provider API key for open-ended AI answers";
      const engineBadge = $("chatEngineBadge");
      const engineTitle = $("chatProviderTitle");
      const engineDescription = $("chatProviderDescription");
      if (engineBadge && engineTitle && engineDescription) {
        if (isHybrid) {
          engineBadge.textContent = s.external_provider.toUpperCase() + " CONNECTED";
          engineBadge.className = "chat-engine-badge is-connected";
          engineTitle.textContent = "Advanced AI provider connected";
          engineDescription.textContent = "NEXUS will answer with " + s.external_provider.toUpperCase() + " and use relevant memory only when it helps.";
        } else if (!s.external_llm_enabled) {
          engineBadge.textContent = "LOCAL MODE";
          engineBadge.className = "chat-engine-badge is-local";
          engineTitle.textContent = "Hosted AI is switched off";
          engineDescription.textContent = "Open AI settings to enable a provider and configure its server-side API key. Local mode has limited open-ended answers.";
        } else {
          engineBadge.textContent = "KEY REQUIRED";
          engineBadge.className = "chat-engine-badge is-warning";
          engineTitle.textContent = "No AI provider key is configured";
          engineDescription.textContent = "Add an OpenAI, Gemini, or Claude API key to the private server .env file, then restart the server and test the connection.";
        }
      }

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
        $("systemStatusText").textContent = "LOCKED";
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
    if (
      token.length >= 2 &&
      token[0] === token[token.length - 1] &&
      (token[0] === '"' || token[0] === "'")
    ) {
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
      const name = state.identity.github_user
        ? `@${state.identity.github_user}`
        : state.identity.agent_id;
      $("currentAgentId").textContent = name;
      $("identityAvatar").textContent = name.replace(/^@/, "").charAt(0).toUpperCase() || "U";
      if (state.identity.auth_method === "github" && state.identity.is_admin) {
        $("currentAgentRole").textContent = "GitHub Verified Admin";
      } else {
        $("currentAgentRole").textContent = state.identity.is_admin
          ? "Operator Admin"
          : "Authenticated Agent";
      }
      $("signInOutBtn").textContent = "Switch / Sign Out";
    } else {
      $("currentAgentId").textContent = "Not Signed In";
      $("identityAvatar").textContent = "?";
      $("currentAgentRole").textContent = "Sign in to start chatting";
      $("signInOutBtn").textContent = "Sign In";
    }
  }

  async function refreshAll() {
    await loadSystemStatus();
    if (!state.identity) return;
    await Promise.allSettled([
      loadAgents(),
      loadChatSessions(),
      loadEvolution(),
      loadGoals(),
      loadHealingEvents(),
      refreshViewData(state.activeView),
    ]);
  }

  async function refreshViewData(viewName) {
    if (!state.identity) return;
    try {
      if (viewName === "chat") {
        await loadChatSessions();
      } else if (viewName === "overview") {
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
        await Promise.all([loadAgents(), loadTokens(), loadAuditLogs(), loadProviderSettings()]);
      }
    } catch (err) {
      if (err.status === 401) {
        requireAuthModal();
      } else {
        toast(err.message, "error");
      }
    }
  }

  // ---------------- CHATGPT-STYLE AI CHAT ----------------

  function syncModelChip() {
    const val = $("chatModelSelect").value;
    if (val === "COUNCIL") {
      const count = state.agents.filter((a) => a.status === "active").length || 4;
      $("gptActiveModelChip").textContent = `Council · ${count} models`;
    } else {
      const agent = state.agents.find((a) => a.agent_id === val);
      $("gptActiveModelChip").textContent = agent ? `${agent.display_name}` : val;
    }
  }

  function populateModelSelector() {
    const select = $("chatModelSelect");
    const prev = select.value || "COUNCIL";
    const activeAgents = state.agents.filter((a) => a.status === "active");
    const options = [
      '<option value="COUNCIL">NEXUS Council (All Models)</option>',
      ...activeAgents.map(
        (a) =>
          `<option value="${escapeHtml(a.agent_id)}">${escapeHtml(a.agent_id)} · ${escapeHtml(a.display_name)}</option>`
      ),
    ];
    select.innerHTML = options.join("");
    if (Array.from(select.options).some((o) => o.value === prev)) {
      select.value = prev;
    } else {
      select.value = "COUNCIL";
    }
    syncModelChip();
  }

  function autoResizeTextarea(el) {
    el.style.height = "auto";
    el.style.height = `${Math.min(180, el.scrollHeight)}px`;
  }

  function scrollChatBottom() {
    const scroller = $("chatScrollArea");
    scroller.scrollTop = scroller.scrollHeight;
  }

  function startNewChat() {
    state.activeChatSessionId = null;
    state.chatMessages = [];
    renderChatSessions();
    renderChatThread();
    switchView("chat");
    $("gptInput").focus();
  }

  function renderChatSessions() {
    const container = $("chatSessionsList");
    if (!state.chatSessions.length) {
      container.innerHTML = '<div class="sessions-empty">Your conversations appear here</div>';
      return;
    }
    container.innerHTML = state.chatSessions
      .map(
        (s) => `
          <div class="session-item${s.id === state.activeChatSessionId ? " active" : ""}" data-session-id="${s.id}" role="button" tabindex="0">
            <span class="session-title" title="${escapeHtml(s.title)}">${escapeHtml(s.title)}</span>
            <button class="session-del-btn" type="button" data-del-session="${s.id}" aria-label="Delete chat" title="Delete chat">&times;</button>
          </div>
        `
      )
      .join("");

    container.querySelectorAll("[data-session-id]").forEach((row) => {
      row.addEventListener("click", (e) => {
        if (e.target.closest("[data-del-session]")) return;
        const sid = Number(row.dataset.sessionId);
        openChatSession(sid);
      });
      row.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openChatSession(Number(row.dataset.sessionId));
        }
      });
    });

    container.querySelectorAll("[data-del-session]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const sid = Number(btn.dataset.delSession);
        try {
          await api(`/chat/sessions/${sid}`, { method: "DELETE" });
          if (state.activeChatSessionId === sid) {
            state.activeChatSessionId = null;
            state.chatMessages = [];
            renderChatThread();
          }
          toast("Chat deleted.", "success");
          await loadChatSessions();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  async function loadChatSessions() {
    if (!state.identity) return;
    try {
      const res = await api("/chat/sessions?limit=35");
      state.chatSessions = res.sessions || [];
      renderChatSessions();
    } catch {
      // Non-fatal while unauthenticated or offline
    }
  }

  async function openChatSession(sessionId) {
    try {
      const res = await api(`/chat/sessions/${sessionId}?limit=150`);
      state.activeChatSessionId = res.session.id;
      state.chatMessages = res.messages || [];
      if (res.session.model_id) {
        const select = $("chatModelSelect");
        if (Array.from(select.options).some((o) => o.value === res.session.model_id)) {
          select.value = res.session.model_id;
          syncModelChip();
        }
      }
      switchView("chat");
      renderChatSessions();
      renderChatThread();
      scrollChatBottom();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  function renderChatThread() {
    const empty = $("chatEmptyState");
    const thread = $("gptThread");

    if (!state.chatMessages.length && !state.chatBusy) {
      empty.classList.remove("hidden");
      thread.innerHTML = "";
      return;
    }

    empty.classList.add("hidden");
    const rowsHtml = state.chatMessages
      .map((msg, idx) => {
        if (msg.role === "user") {
          return `
            <div class="gpt-row user">
              <div class="gpt-user-bubble">${escapeHtml(msg.content)}</div>
            </div>
          `;
        }

        const meta = msg.meta || {};
        const displayName = meta.display_name || msg.agent_id || "NEXUS Council";
        const av = modelAvatarMeta(msg.agent_id);
        const genTag = meta.generation ? `Gen ${meta.generation}` : "";
        const modeTag = meta.provider_mode === "local-engine" ? "local" : meta.provider_mode || "";
        const thoughts = Array.isArray(meta.agent_thoughts) ? meta.agent_thoughts : [];
        const sources = Array.isArray(meta.sources) ? meta.sources : [];
        const webSources = Array.isArray(meta.web_sources) ? meta.web_sources : [];
        const approach = Array.isArray(meta.approach) ? meta.approach : [];
        const verification = meta.verification && typeof meta.verification === "object" ? meta.verification : {};

        const thoughtsHtml = thoughts.length
          ? `
            <details class="thoughts-disclosure">
              <summary>
                <span>Council thoughts · ${thoughts.length} models</span>
                <span>Inspect</span>
              </summary>
              <div class="thoughts-disclosure-body">
                ${thoughts
                  .map(
                    (t) => `
                      <div class="mini-thought">
                        <div class="mini-thought-head">
                          <strong>${escapeHtml(t.display_name || t.agent_id)}</strong>
                          <span class="badge badge-${escapeHtml(t.stance || "balanced")}">${escapeHtml(t.stance || "note")} ${Math.round((t.confidence || 0.7) * 100)}%</span>
                        </div>
                        <p>${escapeHtml(t.thought)}</p>
                      </div>
                    `
                  )
                  .join("")}
              </div>
            </details>
          `
          : "";

        const sourcesHtml = sources.length
          ? `<div class="source-chips">${sources.slice(0, 5).map((s) =>
              `<span class="source-chip" title="${escapeHtml(s.title)}">${escapeHtml(s.ref)}</span>`
            ).join("")}</div>`
          : "";
        const webSourcesHtml = webSources.length
          ? `<div class="answer-sources"><strong>Web sources</strong>${webSources.slice(0, 5).map((s, i) => {
              const url = String(s.url || "");
              const safeUrl = /^https?:\/\//i.test(url) ? escapeHtml(url) : "";
              return safeUrl ? `<a href="${safeUrl}" target="_blank" rel="noopener noreferrer">${i + 1}. ${escapeHtml(s.title || "Source")}</a>` : "";
            }).join("")}</div>`
          : "";
        const approachHtml = approach.length || verification.checks
          ? `<details class="decision-summary">
              <summary><span>How NEXUS approached this</span><span class="summary-hint">View summary</span></summary>
              <div class="decision-summary-body">
                ${approach.length ? `<ol>${approach.map(step => `<li>${escapeHtml(step)}</li>`).join("")}</ol>` : ""}
                ${verification.checks ? `<p class="verification-note">${verification.passed ? "✓ Basic response checks passed" : "Review recommended: some response checks need attention"}</p>` : ""}
              </div>
            </details>`
          : "";

        const isLast = idx === state.chatMessages.length - 1;
        return `
          <div class="gpt-row assistant">
            <div class="gpt-avatar ${av.cls}" aria-hidden="true">${escapeHtml(av.glyph)}</div>
            <div class="gpt-assistant-body">
              <div class="gpt-msg-header">
                <span class="gpt-author-name">${escapeHtml(displayName)}</span>
                <span class="gpt-meta-tag">${escapeHtml([genTag, modeTag, fmtTime(msg.created_at)].filter(Boolean).join(" · "))}</span>
              </div>
              <div class="gpt-prose">${renderSafeMarkdown(msg.content)}</div>
              ${webSourcesHtml}
              ${sourcesHtml}
              ${approachHtml}
              ${thoughtsHtml}
              <div class="gpt-actions">
                <button class="msg-action-btn" type="button" data-copy-msg="${idx}">Copy</button>
                <button class="msg-action-btn" type="button" data-save-know="${idx}">Save to Knowledge</button>
                ${isLast ? `<button class="msg-action-btn" type="button" data-regen-msg="${idx}">Regenerate</button>` : ""}
              </div>
            </div>
          </div>
        `;
      })
      .join("");

    // Animated thinking row while waiting for autonomous reply
    const thinkingHtml = state.chatBusy
      ? `
        <div class="gpt-row assistant">
          <div class="gpt-avatar ${modelAvatarMeta($("chatModelSelect").value).cls}">…</div>
          <div class="gpt-assistant-body">
            <div class="gpt-msg-header">
              <span class="gpt-author-name">${escapeHtml($("chatModelSelect").selectedOptions[0]?.textContent || "NEXUS-01")}</span>
              <span class="gpt-meta-tag">Thinking…</span>
            </div>
            <div class="typing-dots" aria-label="AI is replying">
              <span></span><span></span><span></span>
            </div>
          </div>
        </div>
      `
      : "";

    thread.innerHTML = rowsHtml + thinkingHtml;

    // Bind code-block copy buttons
    thread.querySelectorAll("[data-copy-code]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const codeEl = btn.closest(".code-block")?.querySelector("code");
        if (codeEl) copyText(codeEl.textContent, "Code copied!");
      });
    });

    // Bind message-level action buttons
    thread.querySelectorAll("[data-copy-msg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const msg = state.chatMessages[Number(btn.dataset.copyMsg)];
        if (msg) copyText(msg.content, "Reply copied!");
      });
    });

    thread.querySelectorAll("[data-save-know]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const msg = state.chatMessages[Number(btn.dataset.saveKnow)];
        if (!msg) return;
        const prev = state.chatMessages[Number(btn.dataset.saveKnow) - 1];
        const title = (prev?.content || msg.content).replace(/\s+/g, " ").slice(0, 90);
        try {
          await api("/knowledge", {
            method: "POST",
            body: JSON.stringify({
              title: title || "Chat Insight",
              category: "chat-insight",
              content: msg.content.slice(0, 4800),
            }),
          });
          toast("Saved reply to Shared Knowledge Base.", "success");
          loadSystemStatus();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    thread.querySelectorAll("[data-regen-msg]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const lastUser = [...state.chatMessages].reverse().find((m) => m.role === "user");
        if (lastUser) sendChatPrompt(lastUser.content);
      });
    });
  }

  async function sendChatPrompt(rawPrompt) {
    if (!state.identity) {
      requireAuthModal();
      return;
    }
    const text = String(rawPrompt || "").trim();
    if (!text || state.chatBusy) return;

    const modelId = $("chatModelSelect").value || "COUNCIL";
    const useMemory = $("gptUseMemory").checked;

    // Optimistic UI render so chat feels instantaneous
    state.chatMessages.push({
      role: "user",
      agent_id: state.identity.agent_id,
      content: text,
      meta: { model_id: modelId },
      created_at: new Date().toISOString(),
    });
    state.chatBusy = true;
    $("gptSendBtn").disabled = true;
    renderChatThread();
    scrollChatBottom();

    try {
      const res = await api("/chat", {
        method: "POST",
        body: JSON.stringify({
          message: text,
          session_id: state.activeChatSessionId,
          model_id: modelId,
          use_memory: useMemory,
        }),
      });
      state.activeChatSessionId = res.session.id;
      // Replace optimistic user message with persisted record + autonomous AI reply
      state.chatMessages.pop();
      state.chatMessages.push(res.user_message, res.assistant_message);
      await Promise.allSettled([loadChatSessions(), loadSystemStatus()]);
    } catch (err) {
      state.chatMessages.push({
        role: "assistant",
        agent_id: "NEXUS-CORE",
        content: `**Could not generate reply:** ${err.message}`,
        meta: { display_name: "System Notice", provider_mode: "error" },
        created_at: new Date().toISOString(),
      });
      toast(err.message, "error");
    } finally {
      state.chatBusy = false;
      $("gptSendBtn").disabled = false;
      renderChatThread();
      scrollChatBottom();
    }
  }

  // ---------------- AGENTS & EVOLUTION ----------------

  async function loadAgents() {
    const res = await api("/council/agents");
    state.agents = res.agents || [];
    populateModelSelector();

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
            ${state.agents
              .map(
                (a) => `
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
            `
              )
              .join("")}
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
          ${agents
            .map((a) => {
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
            })
            .join("")}
        </tbody>
      </table>
    `;

    $("evolutionHistoryList").innerHTML = history.length
      ? history
          .map(
            (h) => `
          <div class="item-row">
            <div class="item-row-head">
              <span class="item-title">Generation ${escapeHtml(h.generation)} · Avg Fitness ${Math.round(h.avg_fitness * 100)}%</span>
              <span class="badge ${h.fitness_delta >= 0 ? "badge-approve" : "badge-revise"}">${h.fitness_delta >= 0 ? "+" : ""}${Number(h.fitness_delta).toFixed(3)}</span>
            </div>
            <p class="item-body">${escapeHtml(h.summary)}</p>
            <p class="item-meta" style="margin-top:6px;color:#fcd34d;">${escapeHtml(h.learned_principle)}</p>
          </div>
        `
          )
          .join("")
      : '<div class="empty-state">No evolution logs yet. Run a few decisions or trigger an evolution cycle.</div>';
  }

  // ---------------- ASK COUNCIL ----------------

  function renderAskResult(res) {
    $("askResultBox").classList.remove("hidden");
    $("askConsensusLabel").textContent = `${Math.round((res.consensus_score || 0) * 100)}% Consensus · Gen ${res.generation || 1}`;
    $("askDirectAnswer").textContent = res.direct_answer;
    $("askDisagreements").textContent = (res.open_disagreements || []).join(" ");
    $("askSources").innerHTML = (res.sources || []).length
      ? res.sources
          .map(
            (s) =>
              `<span class="source-chip">${escapeHtml(s.ref)} · ${escapeHtml(s.title.slice(0, 38))}</span>`
          )
          .join("")
      : '<span class="source-chip">No matching records yet</span>';
    $("askThoughtsGrid").innerHTML = (res.agent_thoughts || [])
      .map(
        (t) => `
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
      `
      )
      .join("");
  }

  async function loadAskHistory() {
    const res = await api("/ask/history?limit=15");
    const list = res.history || [];
    $("askHistoryList").innerHTML = list.length
      ? list
          .map(
            (h) => `
          <div class="item-row">
            <div class="item-row-head">
              <span class="item-title">${escapeHtml(h.question)}</span>
              <span class="item-meta">${Math.round((h.consensus_score || 0) * 100)}% · ${fmtTime(h.created_at)}</span>
            </div>
            <p class="item-body">${escapeHtml(h.direct_answer)}</p>
          </div>
        `
          )
          .join("")
      : '<div class="empty-state">Ask a question above to inspect what the AI council thinks from your stored data.</div>';
  }

  // ---------------- LIVE ROOM & WEBSOCKET ----------------

  function appendChatMessage(msg) {
    if (msg.id && state.chatSeenIds.has(msg.id)) return;
    if (msg.id) state.chatSeenIds.add(msg.id);

    const feed = $("chatFeed");
    // Remove empty-state placeholder as soon as the first message arrives
    const placeholder = feed.querySelector(".empty-state");
    if (placeholder) placeholder.remove();

    const div = document.createElement("div");
    const isSelf = state.identity && msg.agent_id === state.identity.agent_id;
    const isAi =
      msg.auto_reply ||
      ["NEXUS-COUNCIL", "CHATGPT-01", "GEMINI-01", "CLAUDE-01", "NEXUS-CORE"].includes(
        msg.agent_id
      );

    if (msg.type === "system_shutdown") {
      div.className = "chat-msg shutdown";
      div.textContent = msg.text;
    } else if (
      [
        "system",
        "evolution",
        "decision_completed",
        "decision_turn",
        "ask_discussion",
        "self_heal",
        "full_cycle",
      ].includes(msg.type)
    ) {
      div.className = "chat-msg system";
      div.innerHTML = `<div class="chat-msg-head"><strong>${escapeHtml(msg.agent_id || msg.type)}</strong><span>${escapeHtml(msg.type)}</span></div><div>${escapeHtml(msg.text)}</div>`;
    } else {
      const bodyRaw = msg.content || msg.text;
      const bodyHtml = isAi && !isSelf
        ? `<div class="gpt-prose">${renderSafeMarkdown(bodyRaw)}</div>`
        : `<div>${escapeHtml(bodyRaw)}</div>`;
      div.className = `chat-msg${isSelf ? " self" : isAi ? " ai-reply" : ""}`;
      div.innerHTML = `<div class="chat-msg-head"><strong>${escapeHtml(msg.agent_id)}</strong><span>${fmtTime(msg.created_at)}</span></div>${bodyHtml}`;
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
      $("chatFeed").innerHTML =
        '<div class="empty-state">No messages yet. Ask a question to start the live AI room.</div>';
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
    if (
      state.ws &&
      (state.ws.readyState === WebSocket.OPEN || state.ws.readyState === WebSocket.CONNECTING)
    ) {
      return;
    }
    const proto = location.protocol === "https:" ? "wss:" : "ws:";
    const ws = new WebSocket(`${proto}//${location.host}/ws/agents`);
    state.ws = ws;
    $("wsBadge").textContent = "WS: Connecting...";

    ws.onopen = () => {
      ws.send(
        JSON.stringify({
          type: "auth",
          agent_id: state.identity.agent_id,
          token: state.token,
        })
      );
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
      ? list
          .map(
            (d) => `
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
              ${(d.turns || [])
                .map(
                  (t) => `
                <div class="turn-item">
                  <strong>T${t.turn_number} ${escapeHtml(t.agent_id)}</strong>
                  <span class="badge badge-${escapeHtml(t.vote)}">${escapeHtml(t.vote)} ${Math.round(t.confidence * 100)}%</span>
                  — ${escapeHtml(t.reasoning)}
                </div>
              `
                )
                .join("")}
            </div>
            <div class="item-meta" style="margin-top:10px; justify-content:space-between;">
              <span>Gen ${d.generation} · By ${escapeHtml(d.initiated_by)} · ${fmtTime(d.created_at)}</span>
              <span class="inline-actions">
                <button class="btn btn-sm ${d.user_rating === 1 ? "btn-emerald" : ""}" data-rate-id="${d.id}" data-rate-val="1" type="button">Good (+1)</button>
                <button class="btn btn-sm ${d.user_rating === -1 ? "btn-danger" : ""}" data-rate-id="${d.id}" data-rate-val="-1" type="button">Needs Work (-1)</button>
              </span>
            </div>
          </div>
        `
          )
          .join("")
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
      ? items
          .map((k) => {
            const canDelete =
              state.identity && (k.agent_id === state.identity.agent_id || state.identity.is_admin);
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
          })
          .join("")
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
      ? items
          .map(
            (d) => `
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
        `
          )
          .join("")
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
        ? replies
            .map(
              (r) => `
            <div class="item-row">
              <div class="item-meta"><strong>${escapeHtml(r.agent_id)}</strong><span>${fmtTime(r.created_at)}</span></div>
              <p class="item-body">${escapeHtml(r.content)}</p>
            </div>
          `
            )
            .join("")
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
        ? tokens
            .map(
              (t) => `
            <div class="item-row">
              <div class="item-row-head">
                <span class="mono" style="font-size:12px;">#${t.id} · ${escapeHtml(t.agent_id)} (${escapeHtml(t.label)})</span>
                ${
                  t.revoked
                    ? '<span class="badge badge-rejected">revoked</span>'
                    : `<button class="btn btn-sm btn-danger" data-revoke-tok="${t.id}" type="button">Revoke</button>`
                }
              </div>
              <div class="item-meta">Created ${fmtTime(t.created_at)}</div>
            </div>
          `
            )
            .join("")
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
              ${logs
                .map(
                  (l) => `
                <tr>
                  <td class="mono" style="white-space:nowrap;">${fmtTime(l.created_at)}</td>
                  <td><span class="badge badge-${escapeHtml(l.severity)}">${escapeHtml(l.severity)}</span></td>
                  <td class="mono">${escapeHtml(l.event_type)}</td>
                  <td class="mono">${escapeHtml(l.actor)}</td>
                  <td>${escapeHtml(l.details)}</td>
                </tr>
              `
                )
                .join("")}
            </tbody>
          </table>
        `
        : '<div class="empty-state">No audit logs yet.</div>';
    } catch (err) {
      $("auditLogList").innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  // ---------------- MULTI-PROVIDER AI SETTINGS ----------------

  async function loadProviderSettings() {
    const result = $("providerResult");
    try {
      const data = await api("/providers/status");
      const providers = data.providers || {};
      $("providerSelect").value = data.selected_provider || "auto";
      $("providerFallback").value = data.fallback_enabled ? "true" : "false";
      if (providers.openai) $("openaiModel").value = providers.openai.model || "gpt-4o-mini";
      if (providers.gemini) $("geminiModel").value = providers.gemini.model || "gemini-2.5-flash";
      if (providers.anthropic) $("anthropicModel").value = providers.anthropic.model || "claude-sonnet-4-5";
      const labels = { openai: "OpenAI", gemini: "Gemini", anthropic: "Claude" };
      $("providerKeysStatus").innerHTML = Object.entries(providers).map(([name, item]) =>
        '<div class="provider-key-status"><strong>' + (labels[name] || escapeHtml(name)) +
        '</strong><span class="badge ' + (item.configured ? "badge-active" : "badge-warning") + '">' +
        (item.configured ? "API key configured" : "Key missing") + '</span><small>' +
        escapeHtml(item.key_env || "") + '</small></div>'
      ).join("");
      const active = data.active_provider;
      $("providerStatusBadge").textContent = active ? "Ready · " + (labels[active] || active) : "No provider key configured";
      $("providerStatusBadge").className = active ? "badge badge-active" : "badge badge-warning";
      if (result) result.textContent = "";
      const admin = Boolean(state.identity && state.identity.is_admin);
      ["providerSelect", "providerFallback", "openaiModel", "geminiModel", "anthropicModel",
        "openaiApiKey", "geminiApiKey", "saveOpenAIKeyBtn", "deleteOpenAIKeyBtn",
        "saveGeminiKeyBtn", "deleteGeminiKeyBtn"].forEach(id => { $(id).disabled = !admin; });
      $("openaiApiKey").value = "";
      $("geminiApiKey").value = "";
      $("openaiApiKey").placeholder = providers.openai && providers.openai.configured
        ? "Key saved on server — enter a new key to replace" : "Paste OpenAI API key";
      $("geminiApiKey").placeholder = providers.gemini && providers.gemini.configured
        ? "Key saved on server — enter a new key to replace" : "Paste Gemini API key";
      $("providerPreferencesForm").querySelector('button[type="submit"]').disabled = !admin;
      $("testProviderBtn").disabled = !admin || !active;
      if (!admin && result) result.textContent = "Sign in with operator admin access to change or test providers.";
    } catch (err) {
      $("providerStatusBadge").textContent = "Status unavailable";
      $("providerStatusBadge").className = "badge badge-warning";
      if (result) result.textContent = err.message;
    }
  }

  async function saveProviderPreferences(event) {
    event.preventDefault();
    const submit = $("providerPreferencesForm").querySelector('button[type="submit"]');
    submit.disabled = true;
    try {
      const result = await api("/providers/preferences", {
        method: "PUT",
        body: JSON.stringify({
          provider: $("providerSelect").value,
          fallback_enabled: $("providerFallback").value === "true",
          openai_model: $("openaiModel").value.trim(),
          gemini_model: $("geminiModel").value.trim(),
          anthropic_model: $("anthropicModel").value.trim(),
        }),
      });
      $("providerResult").textContent = result.message || "Provider preferences saved.";
      toast("AI provider preferences saved.", "success");
      await loadProviderSettings();
      await loadSystemStatus();
    } catch (err) {
      $("providerResult").textContent = err.message;
      toast(err.message, "error");
    } finally {
      submit.disabled = false;
    }
  }

  async function saveProviderCredential(provider) {
    const input = $(provider === "openai" ? "openaiApiKey" : "geminiApiKey");
    const button = $(provider === "openai" ? "saveOpenAIKeyBtn" : "saveGeminiKeyBtn");
    const apiKey = input.value.trim();
    if (!apiKey) {
      $("providerResult").textContent = "Paste the new API key first.";
      input.focus();
      return;
    }
    button.disabled = true;
    $("providerResult").textContent = "Saving credential on the backend…";
    try {
      const result = await api("/providers/credentials", {
        method: "PUT",
        body: JSON.stringify({ provider, api_key: apiKey }),
      });
      input.value = "";
      $("providerResult").textContent = result.message || "API key saved.";
      toast(provider.toUpperCase() + " API key saved.", "success");
      await loadProviderSettings();
    } catch (err) {
      $("providerResult").textContent = err.message;
      toast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  async function deleteProviderCredential(provider) {
    const label = provider === "openai" ? "OpenAI" : "Gemini";
    if (!window.confirm("Delete the saved " + label + " API key from the backend?")) return;
    const button = $(provider === "openai" ? "deleteOpenAIKeyBtn" : "deleteGeminiKeyBtn");
    button.disabled = true;
    try {
      const result = await api("/providers/credentials/" + provider, { method: "DELETE" });
      $("providerResult").textContent = result.message || "API key deleted.";
      toast(label + " API key deleted.", "success");
      await loadProviderSettings();
    } catch (err) {
      $("providerResult").textContent = err.message;
      toast(err.message, "error");
    } finally {
      button.disabled = false;
    }
  }

  async function testSelectedProvider() {
    const provider = $("providerSelect").value;
    if (provider === "auto") {
      const status = await api("/providers/status");
      const ready = Object.entries(status.providers || {}).filter((entry) => entry[1].configured).map((entry) => entry[0]);
      if (!ready.length) {
        $("providerResult").textContent = "No API keys configured. Add a key in Admin → AI Provider Settings first.";
        return;
      }
      for (const name of ready) {
        try {
          const result = await api("/providers/test", { method: "POST", body: JSON.stringify({ provider: name }) });
          $("providerResult").textContent = "Connection successful: " + result.provider;
          toast("Provider connection successful.", "success");
          return;
        } catch (err) {
          $("providerResult").textContent = name + ": " + err.message;
        }
      }
      return;
    }
    $("testProviderBtn").disabled = true;
    $("providerResult").textContent = "Testing provider connection…";
    try {
      const result = await api("/providers/test", {
        method: "POST",
        body: JSON.stringify({ provider }),
      });
      $("providerResult").textContent = "Connected successfully: " + result.provider;
      toast("Provider connection successful.", "success");
      await loadProviderSettings();
    } catch (err) {
      $("providerResult").textContent = err.message;
      toast(err.message, "error");
    } finally {
      $("testProviderBtn").disabled = false;
    }
  }

  // ---------------- GOALS & SELF-HEALING ----------------

  async function loadGoals() {
    const res = await api("/goals?limit=20");
    const goals = res.goals || [];
    const activeCount = goals.filter((g) => g.status === "active").length;
    $("goalsCountBadge").textContent = `${activeCount} active`;
    const list = $("goalsList");
    if (!goals.length) {
      list.innerHTML =
        '<div class="empty-state">No goals yet. Add one above or click "Run Full AI Cycle" to auto-propose a goal.</div>';
      return;
    }
    list.innerHTML = goals
      .map(
        (g) => `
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
    `
      )
      .join("");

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
      list.innerHTML =
        '<div class="empty-state">Click "Self-Heal Check" to run DB integrity, stuck-decision recovery, and agent-weight diagnostics.</div>';
      return;
    }
    const latest = events[0];
    badge.textContent = latest.status.toUpperCase();
    badge.className =
      latest.status === "healthy" || latest.status === "healed"
        ? "badge badge-active"
        : "badge badge-warning";
    list.innerHTML = events
      .map(
        (ev) => `
      <div class="item-row">
        <div class="item-row-head">
          <span class="item-title">${escapeHtml(ev.status.toUpperCase())} · ${escapeHtml(ev.checks_run)} checks</span>
          <span class="item-meta">${fmtTime(ev.created_at)}</span>
        </div>
        <p class="item-body">${escapeHtml(ev.summary)}</p>
      </div>
    `
      )
      .join("");
  }

  // ---------------- KILL CODE MODAL ----------------

  function openKillModal() {
    const isKilled = state.status && state.status.killed;
    if (isKilled) {
      $("killModalDesc").textContent =
        "System is currently LOCKED DOWN. Enter the valid Kill Code to restore operations.";
      $("killSubmitBtn").textContent = "Restore System";
      $("killSubmitBtn").className = "btn btn-emerald";
      $("killRevokeRow").classList.add("hidden");
    } else {
      $("killModalDesc").textContent =
        "Entering the valid Kill Code immediately halts all autonomous AI cycles, disconnects all WebSocket agents, and locks every write endpoint.";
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
    // Navigation & mobile drawer
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.addEventListener("click", () => switchView(btn.dataset.view));
    });

    $("mobileMenuBtn").addEventListener("click", () => {
      $("sidebar").classList.add("open");
      $("sidebarBackdrop").classList.remove("hidden");
    });
    $("sidebarCloseBtn").addEventListener("click", closeMobileSidebar);
    $("sidebarBackdrop").addEventListener("click", closeMobileSidebar);

    // ChatGPT-style AI Chat controls
    $("newChatBtn").addEventListener("click", startNewChat);
    $("chatModelSelect").addEventListener("change", syncModelChip);

    document.addEventListener("keydown", (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        startNewChat();
      }
    });

    document.querySelectorAll(".starter-card").forEach((card) => {
      card.addEventListener("click", () => {
        const prompt = card.dataset.prompt || "";
        if (!state.identity) {
          $("gptInput").value = prompt;
          autoResizeTextarea($("gptInput"));
          requireAuthModal();
          return;
        }
        sendChatPrompt(prompt);
      });
    });

    const gptInput = $("gptInput");
    gptInput.addEventListener("input", () => autoResizeTextarea(gptInput));
    gptInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        const text = gptInput.value.trim();
        if (text) {
          gptInput.value = "";
          autoResizeTextarea(gptInput);
          sendChatPrompt(text);
        }
      }
    });

    $("chatProviderSettingsBtn").addEventListener("click", () => switchView("admin"));
    $("gptComposerForm").addEventListener("submit", (e) => {
      e.preventDefault();
      const text = gptInput.value.trim();
      if (!text) return;
      gptInput.value = "";
      autoResizeTextarea(gptInput);
      sendChatPrompt(text);
    });

    // Sign in / out
    $("signInOutBtn").addEventListener("click", () => {
      if (state.identity) {
        state.token = "";
        state.identity = null;
        state.chatSessions = [];
        state.chatMessages = [];
        state.activeChatSessionId = null;
        sessionStorage.removeItem("nexus_token");
        disconnectWebSocket();
        updateIdentityBox();
        renderChatSessions();
        renderChatThread();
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
          // If the user clicked a starter card before logging in, send it now
          const pending = $("gptInput").value.trim();
          if (pending && state.activeView === "chat") {
            $("gptInput").value = "";
            autoResizeTextarea($("gptInput"));
            sendChatPrompt(pending);
          }
        } else {
          const msg =
            result.message ||
            "Invalid token. Check your .env NEXUS_ADMIN_TOKEN, NEXUS_AGENT_TOKENS, or valid GitHub token.";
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
        toast(
          `Decision #${res.decision_id}: ${res.status} (${Math.round(res.consensus_score * 100)}%)`,
          "success"
        );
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

    // Live Room with optional autonomous AI auto-reply
    $("wsReconnectBtn").addEventListener("click", () => {
      disconnectWebSocket();
      connectWebSocket();
    });
    $("chatForm").addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!state.identity) return requireAuthModal();
      const text = $("chatInput").value.trim();
      if (!text) return;
      const autoReply = $("roomAutoReplyToggle").checked;
      try {
        if (state.ws && state.ws.readyState === WebSocket.OPEN) {
          state.ws.send(JSON.stringify({ type: "message", text, auto_reply: autoReply }));
        } else {
          await api("/messages", {
            method: "POST",
            body: JSON.stringify({ text, auto_reply: autoReply }),
          });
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

    $("discModalCloseBtn").addEventListener("click", () =>
      $("discussionModal").classList.add("hidden")
    );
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
    $("providerPreferencesForm").addEventListener("submit", saveProviderPreferences);
    $("saveOpenAIKeyBtn").addEventListener("click", () => saveProviderCredential("openai"));
    $("saveGeminiKeyBtn").addEventListener("click", () => saveProviderCredential("gemini"));
    $("deleteOpenAIKeyBtn").addEventListener("click", () => deleteProviderCredential("openai"));
    $("deleteGeminiKeyBtn").addEventListener("click", () => deleteProviderCredential("gemini"));
    $("testProviderBtn").addEventListener("click", testSelectedProvider);
    $("refreshProvidersBtn").addEventListener("click", loadProviderSettings);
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
      // Keep the clean ChatGPT welcome interface visible behind the sign-in modal
      requireAuthModal();
    }
    setInterval(loadSystemStatus, 15000);
  }

  init();
})();
