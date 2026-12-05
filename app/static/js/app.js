(() => {
  "use strict";

  const STATUS_LABELS = {
    to_read: "To Read",
    reading: "Reading",
    done: "Done",
    revisit: "Revisit",
  };

  const PAPER_TYPE_LABELS = {
    wet_lab: "Wet Lab",
    computational: "Computational",
    hybrid: "Hybrid",
  };

  const GROUP_COLORS = [
    "#4f46e5", "#0ea5e9", "#10b981", "#f59e0b",
    "#ec4899", "#8b5cf6", "#ef4444", "#14b8a6",
  ];

  const state = {
    user: null,
    appName: "PaperTrack",
    geminiConfigured: false,
    storageMode: "local",
    theme: localStorage.getItem("papertrack_theme") || "light",

    view: "library", // "library" | "detail"
    authTab: "login", // "login" | "register"
    prefillInvite: "",

    papers: [],
    totalInLibrary: 0,
    facets: {
      group_keys: [],
      topics: [],
      domains: [],
      journals: [],
      institutions: [],
      authors: [],
      uploaders: [],
    },
    filters: {
      q: "",
      group_key: "",
      topic: "",
      domain: "",
      journal: "",
      author: "",
      institution: "",
      uploaded_by: "",
      reading_status: "",
      sort: "newest",
    },
    mobileFiltersOpen: false,

    currentPaper: null,
    detailTab: "summary", // "summary" | "figures" | "notes" | "discuss"
    editingNoteId: null,
    editingCorrectionPath: null,
    replyingToCommentId: null,
    showDepartments: false,
    busyMessage: "",
  };

  // ---------- Utilities ----------

  function esc(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatDate(iso) {
    if (!iso) return "";
    try {
      return new Date(iso).toLocaleDateString(undefined, {
        year: "numeric",
        month: "short",
        day: "numeric",
      });
    } catch {
      return iso;
    }
  }

  function initials(name) {
    const parts = String(name || "?").trim().split(/\s+/);
    return ((parts[0]?.[0] || "") + (parts[1]?.[0] || "")).toUpperCase() || "?";
  }

  function renderMd(text) {
    if (!text) return "";
    const raw = String(text);
    if (window.marked && window.DOMPurify) {
      // Protect LaTeX math spans before Markdown parsing so underscores/asterisks aren't mangled into <em>
      const mathStore = [];
      const placeholder = (m) => {
        const idx = mathStore.length;
        mathStore.push(m);
        return `@@MATHBLOCK${idx}@@`;
      };
      const protectedText = raw
        .replace(/\$\$[\s\S]+?\$\$/g, placeholder)
        .replace(/\\\[[\s\S]+?\\\]/g, placeholder)
        .replace(/\\\([\s\S]+?\\\)/g, placeholder)
        .replace(/(^|[^\\])\$(?!\s)([^\n$]+?)(?<!\s)\$/g, (full, pre, inner) => {
          const idx = mathStore.length;
          mathStore.push(`$${inner}$`);
          return `${pre}@@MATHBLOCK${idx}@@`;
        });

      const html = window.DOMPurify.sanitize(window.marked.parse(protectedText, { breaks: true }));
      return html.replace(/@@MATHBLOCK(\d+)@@/g, (_m, i) => esc(mathStore[Number(i)] || ""));
    }
    return `<p>${esc(raw).replace(/\n/g, "<br/>")}</p>`;
  }

  function getTextCommentGroups(comments) {
    const all = Array.isArray(comments) ? comments : [];
    const byParent = new Map();
    for (const c of all) {
      const pid = c.parent_id || null;
      if (!byParent.has(pid)) byParent.set(pid, []);
      byParent.get(pid).push(c);
    }
    const countThread = (cid) => {
      const children = byParent.get(cid) || [];
      let total = 1;
      for (const ch of children) total += countThread(ch.id);
      return total;
    };
    const collectAuthors = (cid, set) => {
      const children = byParent.get(cid) || [];
      for (const ch of children) {
        if (ch.author_name) set.add(ch.author_name);
        collectAuthors(ch.id, set);
      }
    };

    const groupsMap = new Map();
    for (const c of all) {
      if (c.parent_id) continue;
      const q = (c.quote || "").trim();
      if (q.length < 2) continue;
      if (!groupsMap.has(q)) {
        groupsMap.set(q, {
          quote: q,
          section_ref: c.section_ref || "General",
          roots: [],
          totalCount: 0,
          authors: new Set(),
        });
      }
      const g = groupsMap.get(q);
      g.roots.push(c);
      g.totalCount += countThread(c.id);
      if (c.author_name) g.authors.add(c.author_name);
      collectAuthors(c.id, g.authors);
    }
    return {
      groups: Array.from(groupsMap.values()).map((g) => ({
        ...g,
        authorList: Array.from(g.authors),
      })),
      byParent,
    };
  }

  function applyTextCommentsToDom(rootEl, comments) {
    if (!rootEl || !["summary", "figures", "deep_dives"].includes(state.detailTab)) return;
    const { groups } = getTextCommentGroups(comments);
    if (!groups.length) return;
    const containers = rootEl.querySelectorAll(".section-card .md-body, .figure-block .md-body, .dd-card .md-body");

    for (const grp of groups) {
      const quote = grp.quote;
      let matched = false;
      const firstRoot = grp.roots[0];
      const previewBody = (firstRoot?.body_md || "").replace(/\s+/g, " ").trim().slice(0, 110);
      const tooltip = `💬 ${grp.authorList.join(", ")} (${grp.totalCount}): "${previewBody}${previewBody.length >= 110 ? "…" : ""}" — Click to view or reply`;

      for (const box of containers) {
        if (matched) break;
        const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT, {
          acceptNode(node) {
            const p = node.parentElement;
            if (
              !p ||
              p.closest(".katex") ||
              p.closest(".text-comment-anchor") ||
              p.closest(".text-comment-pill") ||
              p.closest("code") ||
              p.closest("button")
            ) {
              return NodeFilter.FILTER_REJECT;
            }
            return node.nodeValue && node.nodeValue.includes(quote)
              ? NodeFilter.FILTER_ACCEPT
              : NodeFilter.FILTER_SKIP;
          },
        });
        const textNode = walker.nextNode();
        if (textNode) {
          const val = textNode.nodeValue;
          const idx = val.indexOf(quote);
          if (idx !== -1) {
            const frag = document.createDocumentFragment();
            if (idx > 0) frag.appendChild(document.createTextNode(val.slice(0, idx)));

            const span = document.createElement("span");
            span.className = "text-comment-anchor";
            span.dataset.commentQuote = quote;
            span.title = tooltip;
            span.appendChild(document.createTextNode(quote));

            const pill = document.createElement("span");
            pill.className = "text-comment-pill";
            pill.textContent = grp.totalCount > 1 ? `💬 ${grp.totalCount}` : "💬";
            span.appendChild(pill);

            frag.appendChild(span);
            if (idx + quote.length < val.length) {
              frag.appendChild(document.createTextNode(val.slice(idx + quote.length)));
            }
            textNode.parentNode.replaceChild(frag, textNode);
            matched = true;
          }
        }
      }
    }
  }

  function applyHighlightsToDom(rootEl, highlights) {
    if (!rootEl || !Array.isArray(highlights) || !highlights.length) return;
    const containers = rootEl.querySelectorAll(".md-body");
    for (const hl of highlights) {
      const quote = (hl.quote || "").trim();
      if (quote.length < 2) continue;
      let matched = false;
      for (const box of containers) {
        if (matched) break;
        const walker = document.createTreeWalker(box, NodeFilter.SHOW_TEXT, {
          acceptNode(node) {
            const p = node.parentElement;
            if (
              !p ||
              p.closest(".katex") ||
              p.closest("mark.hl-mark") ||
              p.closest(".text-comment-pill") ||
              p.closest("code")
            ) {
              return NodeFilter.FILTER_REJECT;
            }
            return node.nodeValue && node.nodeValue.includes(quote)
              ? NodeFilter.FILTER_ACCEPT
              : NodeFilter.FILTER_SKIP;
          },
        });
        const textNode = walker.nextNode();
        if (textNode) {
          const val = textNode.nodeValue;
          const idx = val.indexOf(quote);
          if (idx !== -1) {
            const frag = document.createDocumentFragment();
            if (idx > 0) frag.appendChild(document.createTextNode(val.slice(0, idx)));
            const mark = document.createElement("mark");
            mark.className = `hl-mark hl-${hl.color || "yellow"}`;
            mark.dataset.hlId = hl.id;
            mark.title = `Highlighted by ${hl.author_name || "User"} (click to manage)`;
            mark.textContent = quote;
            frag.appendChild(mark);
            if (idx + quote.length < val.length) {
              frag.appendChild(document.createTextNode(val.slice(idx + quote.length)));
            }
            textNode.parentNode.replaceChild(frag, textNode);
            matched = true;
          }
        }
      }
    }
  }

  function typesetMath(rootEl) {
    if (!rootEl || typeof window.renderMathInElement !== "function") return;
    try {
      window.renderMathInElement(rootEl, {
        delimiters: [
          { left: "$$", right: "$$", display: true },
          { left: "\\[", right: "\\]", display: true },
          { left: "$", right: "$", display: false },
          { left: "\\(", right: "\\)", display: false },
        ],
        throwOnError: false,
      });
    } catch {
      // ignore katex render errors
    }
  }

  function toast(msg, kind = "info") {
    const root = document.getElementById("toast-root");
    if (!root) return;
    const el = document.createElement("div");
    el.className = `toast ${kind === "error" ? "toast-error" : kind === "success" ? "toast-success" : ""}`;
    el.textContent = msg;
    root.appendChild(el);
    setTimeout(() => el.remove(), 4200);
  }

  async function copyText(text, label = "Copied") {
    try {
      await navigator.clipboard.writeText(text);
      toast(`${label}: ${text}`, "success");
    } catch {
      toast("Unable to copy automatically — please select and copy.", "error");
    }
  }

  async function api(url, opts = {}) {
    const fetchOpts = { credentials: "same-origin", ...opts };
    if (fetchOpts.body && !(fetchOpts.body instanceof FormData)) {
      fetchOpts.headers = { "Content-Type": "application/json", ...(fetchOpts.headers || {}) };
      if (typeof fetchOpts.body !== "string") {
        fetchOpts.body = JSON.stringify(fetchOpts.body);
      }
    }
    const resp = await fetch(url, fetchOpts);
    const isJson = (resp.headers.get("content-type") || "").includes("application/json");
    const data = isJson ? await resp.json() : await resp.text();
    if (!resp.ok) {
      const detail = (data && data.detail) || (typeof data === "string" ? data : `HTTP ${resp.status}`);
      throw new Error(detail);
    }
    return data;
  }

  function applyTheme() {
    document.documentElement.setAttribute("data-theme", state.theme);
    localStorage.setItem("papertrack_theme", state.theme);
  }

  function toggleTheme() {
    state.theme = state.theme === "dark" ? "light" : "dark";
    applyTheme();
    render();
  }

  // ---------- Data Loading ----------

  async function loadMe() {
    const data = await api("/api/auth/me");
    state.appName = data.app_name || "PaperTrack";
    if (data.authenticated) {
      state.user = data.user;
      state.geminiConfigured = Boolean(data.gemini_configured);
      state.storageMode = data.storage_mode || "local";
      await loadLibrary();
    } else {
      state.user = null;
    }
    render();
  }

  async function loadLibrary() {
    const params = new URLSearchParams();
    for (const [k, v] of Object.entries(state.filters)) {
      if (v) params.set(k, v);
    }
    const data = await api(`/api/papers?${params.toString()}`);
    state.papers = data.papers || [];
    state.totalInLibrary = data.total_in_library || 0;
    state.facets = data.facets || state.facets;
  }

  async function openPaper(paperId, tab = "summary") {
    try {
      const data = await api(`/api/papers/${encodeURIComponent(paperId)}`);
      state.currentPaper = data.paper;
      state.view = "detail";
      state.detailTab = tab;
      state.editingNoteId = null;
      state.editingCorrectionPath = null;
      state.replyingToCommentId = null;
      state.showDepartments = false;
      window.scrollTo({ top: 0, behavior: "instant" });
      render();
    } catch (err) {
      toast(err.message, "error");
    }
  }

  async function refreshCurrentPaper() {
    if (!state.currentPaper) return;
    const data = await api(`/api/papers/${encodeURIComponent(state.currentPaper.id)}`);
    state.currentPaper = data.paper;
    render();
  }

  async function applyFilterAndShowLibrary(patch) {
    state.filters = { ...state.filters, ...patch };
    state.view = "library";
    state.currentPaper = null;
    await loadLibrary();
    render();
  }

  async function clearAllFilters() {
    state.filters = {
      q: "",
      group_key: "",
      topic: "",
      domain: "",
      journal: "",
      author: "",
      institution: "",
      uploaded_by: "",
      reading_status: "",
      sort: "newest",
    };
    await loadLibrary();
    render();
  }

  // ---------- Render Root ----------

  function render() {
    const root = document.getElementById("app");
    if (!state.user) {
      root.innerHTML = renderAuthPage();
      bindAuthEvents();
      return;
    }
    root.innerHTML = `
      ${renderTopbar()}
      ${state.view === "detail" && state.currentPaper ? renderDetailView() : renderLibraryView()}
    `;
    bindMainEvents();
    typesetMath(root);
    if (state.view === "detail" && state.currentPaper) {
      applyTextCommentsToDom(root, state.currentPaper.comments || []);
      applyHighlightsToDom(root, state.currentPaper.highlights || []);
      bindHighlightMarkClicks(root);
      bindTextCommentClicks(root);
      if (state.detailTab === "summary" || state.detailTab === "figures") {
        enhanceParagraphReadCheckboxes(root, state.currentPaper);
      }
    }
  }

  // ---------- Auth View ----------

  function renderAuthPage() {
    const isReg = state.authTab === "register";
    return `
      <div class="auth-page">
        <div class="auth-card">
          <div class="auth-brand">
            <img src="/icon.svg" alt="PaperTrack" />
            <div>
              <h1>PaperTrack</h1>
              <p>Private, Invite-Only Scientific Paper Library</p>
            </div>
          </div>
          <div class="seg-tabs">
            <button class="seg-tab ${!isReg ? "active" : ""}" data-auth-tab="login">Sign In</button>
            <button class="seg-tab ${isReg ? "active" : ""}" data-auth-tab="register">Join with Invite</button>
          </div>
          ${!isReg ? `
            <form id="login-form">
              <div class="field">
                <label for="login-email">Email</label>
                <input id="login-email" class="input" type="email" required autocomplete="email" placeholder="you@lab.edu" />
              </div>
              <div class="field">
                <label for="login-pass">Password</label>
                <input id="login-pass" class="input" type="password" required autocomplete="current-password" placeholder="Enter your password" />
              </div>
              <button class="btn btn-primary" style="width:100%" type="submit">Sign In</button>
            </form>
          ` : `
            <form id="register-form">
              <div class="field">
                <label for="reg-invite">Invite Code</label>
                <input id="reg-invite" class="input" type="text" required value="${esc(state.prefillInvite)}" placeholder="PT-xxxxxxxxxxxx" />
                <span class="field-hint">Accounts are invite-only. Ask an admin for an invite code.</span>
              </div>
              <div class="field">
                <label for="reg-name">Display Name (shown on uploads &amp; comments)</label>
                <input id="reg-name" class="input" type="text" required placeholder="Dr. Jane Doe" />
              </div>
              <div class="field">
                <label for="reg-email">Email</label>
                <input id="reg-email" class="input" type="email" required autocomplete="email" placeholder="jane@lab.edu" />
              </div>
              <div class="field">
                <label for="reg-pass">Password (min 8 characters)</label>
                <input id="reg-pass" class="input" type="password" required minlength="8" autocomplete="new-password" />
              </div>
              <button class="btn btn-primary" style="width:100%" type="submit">Create Account</button>
            </form>
          `}
          <div class="auth-notice">
            All papers, breakdowns, embedded figures, notes, and comments require authentication. Raw PDFs are never hosted publicly.
          </div>
        </div>
      </div>
    `;
  }

  function bindAuthEvents() {
    document.querySelectorAll("[data-auth-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.authTab = btn.dataset.authTab;
        render();
      });
    });

    const loginForm = document.getElementById("login-form");
    if (loginForm) {
      loginForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await api("/api/auth/login", {
            method: "POST",
            body: {
              email: document.getElementById("login-email").value,
              password: document.getElementById("login-pass").value,
            },
          });
          toast("Signed in successfully", "success");
          await loadMe();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    const regForm = document.getElementById("register-form");
    if (regForm) {
      regForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await api("/api/auth/register", {
            method: "POST",
            body: {
              invite_code: document.getElementById("reg-invite").value,
              display_name: document.getElementById("reg-name").value,
              email: document.getElementById("reg-email").value,
              password: document.getElementById("reg-pass").value,
            },
          });
          toast("Account created!", "success");
          window.history.replaceState({}, "", "/");
          await loadMe();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }
  }

  // ---------- Topbar ----------

  function renderTopbar() {
    return `
      <header class="topbar">
        <button class="brand-btn" id="btn-home">
          <img src="/icon.svg" alt="" />
          <span>PaperTrack</span>
        </button>

        <div class="search-wrap">
          <span class="search-icon">🔍</span>
          <input
            id="global-search"
            class="input"
            type="search"
            placeholder="Search titles, authors, institutions, topics, group keys, notes…"
            value="${esc(state.filters.q)}"
          />
        </div>

        <div class="topbar-actions">
          <button class="btn btn-primary btn-sm" id="btn-add-paper">+ Add Paper</button>
          <button class="btn btn-sm" id="btn-manage-groups" title="Custom Project / Interest Group Keys">Groups</button>
          ${state.user.role === "admin" ? `<button class="btn btn-sm" id="btn-admin-panel">Admin &amp; Invites</button>` : ""}
          <button class="btn btn-ghost btn-sm" id="btn-theme" title="Toggle Dark/Light Theme">${state.theme === "dark" ? "☀️" : "🌙"}</button>
          <button class="user-pill" id="btn-account-modal" title="Account & Local CLI Sync">
            <span class="avatar">${esc(initials(state.user.display_name))}</span>
            <span>${esc(state.user.display_name)}</span>
          </button>
        </div>
      </header>
    `;
  }

  // ---------- Library View ----------

  function renderLibraryView() {
    const f = state.filters;
    const facets = state.facets;

    const activeChips = [];
    if (f.group_key) {
      const grp = facets.group_keys.find((g) => g.id === f.group_key || g.name === f.group_key);
      activeChips.push({ key: "group_key", label: `Group: ${grp ? grp.name : f.group_key}` });
    }
    if (f.reading_status) activeChips.push({ key: "reading_status", label: `Status: ${STATUS_LABELS[f.reading_status] || f.reading_status}` });
    if (f.domain) activeChips.push({ key: "domain", label: `Domain: ${f.domain}` });
    if (f.topic) activeChips.push({ key: "topic", label: `Topic: ${f.topic}` });
    if (f.journal) activeChips.push({ key: "journal", label: `Journal: ${f.journal}` });
    if (f.institution) activeChips.push({ key: "institution", label: `Institution: ${f.institution}` });
    if (f.author) activeChips.push({ key: "author", label: `Author: ${f.author}` });
    if (f.uploaded_by) {
      const up = facets.uploaders.find((u) => u.id === f.uploaded_by);
      activeChips.push({ key: "uploaded_by", label: `Added by: ${up ? up.name : f.uploaded_by}` });
    }

    return `
      <div class="workspace">
        <aside class="sidebar ${state.mobileFiltersOpen ? "open" : ""}">
          <!-- Custom Group Keys -->
          <div class="side-card">
            <div class="side-card-head">
              <h3>Project / Group Keys</h3>
              <button class="btn btn-ghost btn-xs" id="btn-side-new-group">Edit</button>
            </div>
            <div class="filter-list">
              <button class="filter-item ${!f.group_key ? "active" : ""}" data-filter-key="group_key" data-filter-val="">
                <span class="filter-item-left">All Papers</span>
                <span class="count-badge">${state.totalInLibrary}</span>
              </button>
              ${facets.group_keys.map((g) => `
                <div class="filter-row">
                  <button class="filter-item ${f.group_key === g.id ? "active" : ""}" data-filter-key="group_key" data-filter-val="${esc(g.id)}">
                    <span class="filter-item-left">
                      <span class="dot" style="background:${esc(g.color)}"></span>
                      <span>${esc(g.name)}${g.is_restricted ? " 🔒" : ""}</span>
                    </span>
                    <span class="count-badge">${g.paper_count ?? 0}</span>
                  </button>
                  ${(g.created_by === state.user.id || state.user.role === "admin") ? `
                    <button type="button" class="filter-edit-btn" data-side-edit-group="${esc(g.id)}" title="Edit group key '${esc(g.name)}'">✎</button>
                  ` : ""}
                </div>
              `).join("")}
              ${facets.group_keys.length === 0 ? `<div class="field-hint" style="padding:4px 8px">No custom group keys yet. Create one by project or interest!</div>` : ""}
            </div>
          </div>

          <!-- Reading Status -->
          <div class="side-card">
            <div class="side-card-head"><h3>Reading Status</h3></div>
            <div class="filter-list">
              <button class="filter-item ${!f.reading_status ? "active" : ""}" data-filter-key="reading_status" data-filter-val="">All</button>
              ${Object.entries(STATUS_LABELS).map(([k, lbl]) => `
                <button class="filter-item ${f.reading_status === k ? "active" : ""}" data-filter-key="reading_status" data-filter-val="${k}">${lbl}</button>
              `).join("")}
            </div>
          </div>

          <!-- Domains & Topics -->
          <div class="side-card">
            <div class="side-card-head"><h3>Field / Metadata Filters</h3></div>
            <div class="field" style="margin-bottom:10px">
              <label>Domain</label>
              <select class="select" data-select-filter="domain">
                <option value="">All Domains</option>
                ${facets.domains.map((d) => `<option value="${esc(d)}" ${f.domain === d ? "selected" : ""}>${esc(d)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin-bottom:10px">
              <label>Topic</label>
              <select class="select" data-select-filter="topic">
                <option value="">All Topics</option>
                ${facets.topics.map((t) => `<option value="${esc(t)}" ${f.topic === t ? "selected" : ""}>${esc(t)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin-bottom:10px">
              <label>Journal / Venue</label>
              <select class="select" data-select-filter="journal">
                <option value="">All Journals</option>
                ${facets.journals.map((j) => `<option value="${esc(j)}" ${f.journal === j ? "selected" : ""}>${esc(j)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin-bottom:10px">
              <label>Institution</label>
              <select class="select" data-select-filter="institution">
                <option value="">All Institutions</option>
                ${facets.institutions.map((i) => `<option value="${esc(i)}" ${f.institution === i ? "selected" : ""}>${esc(i)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin-bottom:10px">
              <label>Author</label>
              <select class="select" data-select-filter="author">
                <option value="">All Authors</option>
                ${facets.authors.map((a) => `<option value="${esc(a)}" ${f.author === a ? "selected" : ""}>${esc(a)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin-bottom:0">
              <label>Added By</label>
              <select class="select" data-select-filter="uploaded_by">
                <option value="">Anyone</option>
                ${facets.uploaders.map((u) => `<option value="${esc(u.id)}" ${f.uploaded_by === u.id ? "selected" : ""}>${esc(u.name)}</option>`).join("")}
              </select>
            </div>
          </div>
        </aside>

        <main>
          <div class="library-toolbar">
            <div style="display:flex;align-items:center;gap:10px">
              <button class="btn btn-sm mobile-only" id="btn-toggle-mobile-filters">
                ${state.mobileFiltersOpen ? "Hide Filters" : "Filters"}
              </button>
              <span class="library-count">
                Showing <strong>${state.papers.length}</strong> of ${state.totalInLibrary} paper${state.totalInLibrary === 1 ? "" : "s"}
              </span>
            </div>
            <div style="display:flex;align-items:center;gap:8px">
              <select class="select" style="width:auto;padding:6px 10px;font-size:13px" data-select-filter="sort">
                <option value="newest" ${f.sort === "newest" ? "selected" : ""}>Sort: Recently Added</option>
                <option value="year_desc" ${f.sort === "year_desc" ? "selected" : ""}>Sort: Publication Year</option>
                <option value="title" ${f.sort === "title" ? "selected" : ""}>Sort: Title (A–Z)</option>
              </select>
            </div>
          </div>

          ${activeChips.length > 0 || f.q ? `
            <div class="active-filters">
              ${f.q ? `<span class="chip chip-primary">Search: "${esc(f.q)}" <button class="chip-remove" data-clear-filter="q">&times;</button></span>` : ""}
              ${activeChips.map((c) => `
                <span class="chip chip-primary">${esc(c.label)} <button class="chip-remove" data-clear-filter="${c.key}">&times;</button></span>
              `).join("")}
              <button class="btn btn-ghost btn-xs" id="btn-clear-all-filters">Clear all</button>
            </div>
          ` : ""}

          ${state.papers.length === 0 ? `
            <div class="empty-state">
              <h3 style="margin-top:0">No papers match your current view</h3>
              <p>Paste a DOI / bioRxiv / arXiv link or upload a local PDF to generate a deep technical breakdown with embedded figures.</p>
              <button class="btn btn-primary" id="btn-empty-add">+ Add Your First Paper</button>
            </div>
          ` : `
            <div class="paper-grid">
              ${state.papers.map(renderPaperCard).join("")}
            </div>
          `}
        </main>
      </div>
    `;
  }

  function renderPaperCard(p) {
    const authorNames = (p.authors || []).map((a) => a.name).filter(Boolean);
    const displayAuthors = authorNames.length > 5
      ? [...authorNames.slice(0, 4), "…", authorNames[authorNames.length - 1]]
      : authorNames;
    const instStr = (p.institutions || []).slice(0, 2).join(" · ") + ((p.institutions || []).length > 2 ? ` (+${p.institutions.length - 2})` : "");

    const rp = p.read_progress || { read_count: 0, total_count: 0, percent: 0 };
    const showReadingBar =
      (p.reading_status === "reading" || (rp.read_count > 0 && p.reading_status !== "done")) &&
      rp.total_count > 0;

    return `
      <article class="paper-card" data-open-paper="${esc(p.id)}">
        <div class="paper-card-top">
          ${p.journal || p.published_year ? `<span class="chip chip-primary">${esc(p.journal || "Preprint")}${p.published_year ? ` · ${p.published_year}` : ""}</span>` : ""}
          <span class="chip ${p.reading_status === "done" ? "chip-success" : ""}">${esc(STATUS_LABELS[p.reading_status] || p.reading_status)}</span>
          ${showReadingBar ? `
            <span class="chip card-read-progress-pill" title="Your reading progress: ${rp.read_count} of ${rp.total_count} paragraphs (${rp.percent}%)">
              <span class="mini-progress-track"><span class="mini-progress-fill" style="width:${rp.percent}%"></span></span>
              <span class="mini-progress-pct">${rp.percent}%</span>
            </span>
          ` : ""}
          ${p.ingestion_status === "needs_pdf" ? `<span class="chip chip-warn">PDF Needed for Breakdown</span>` : ""}
        </div>

        <h2 class="paper-title">${esc(p.title)}</h2>
        ${displayAuthors.length ? `
          <div class="paper-authors-line">
            ${displayAuthors.map((name, idx) => {
              if (name === "…") return `<span>…</span>`;
              const comma = idx < displayAuthors.length - 1 && displayAuthors[idx + 1] !== "…" ? "," : "";
              return `<button type="button" class="author-link-inline" data-card-author="${esc(name)}" title="Filter library by ${esc(name)}">${esc(name)}${comma}</button>`;
            }).join(" ")}
          </div>
        ` : ""}
        ${p.tldr ? `<p class="paper-tldr-preview">${esc(p.tldr)}</p>` : ""}

        <div class="paper-card-tags">
          ${(p.group_keys || []).map((g) => `
            <span class="chip" style="border-color:${esc(g.color)}44;background:${esc(g.color)}14;color:${esc(g.color)}">
              <span class="dot" style="background:${esc(g.color)}"></span>${esc(g.name)}
            </span>
          `).join("")}
          ${(p.domain_tags || []).map((d) => `<span class="chip">${esc(d)}</span>`).join("")}
          ${(p.topics || []).slice(0, 4).map((t) => `<span class="chip">${esc(t)}</span>`).join("")}
        </div>

        <div class="paper-card-foot">
          <span>Added by <strong>${esc(p.uploaded_by_name)}</strong> · ${formatDate(p.created_at)}</span>
          <span>
            ${p.has_pdf ? `📄 PDF · ` : ""}
            ${p.figure_count ? `🖼 ${p.figure_count} fig/table · ` : ""}
            ${p.deep_dive_count ? `🔬 ${p.deep_dive_count} deep dive${p.deep_dive_count === 1 ? "" : "s"} · ` : ""}
            💬 ${p.comment_count || 0} comment${p.comment_count === 1 ? "" : "s"}
          </span>
        </div>
      </article>
    `;
  }

  // ---------- Paper Detail Reader ----------

  function renderDetailView() {
    const p = state.currentPaper;
    const syn = p.synthesis || null;
    const figs = (syn && syn.figures_and_tables) || [];
    const deepDives = p.deep_dives || [];
    const { groups: textCommentGroups } = getTextCommentGroups(p.comments || []);
    const totalInlineComments = textCommentGroups.reduce((sum, g) => sum + g.totalCount, 0);
    const isAnnotatableTab = ["summary", "figures", "deep_dives"].includes(state.detailTab);

    return `
      <div class="detail-container">
        <div class="detail-topbar">
          <button class="btn btn-sm" id="btn-back-library">← Back to Library</button>
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <select id="detail-status-select" class="select" style="width:auto;padding:6px 10px;font-size:13px">
              ${Object.entries(STATUS_LABELS).map(([k, lbl]) => `
                <option value="${k}" ${p.reading_status === k ? "selected" : ""}>Status: ${lbl}</option>
              `).join("")}
            </select>
            ${p.has_pdf ? `<a class="btn btn-sm" href="/api/papers/${esc(p.id)}/pdf" target="_blank" rel="noopener noreferrer" title="Open shared PDF">Open PDF 📄</a>` : `<input type="file" id="attach-pdf-input" accept="application/pdf" style="display:none" /><button type="button" class="btn btn-sm" id="btn-attach-pdf" title="Upload PDF to share with authorized team members">+ Upload PDF 📄</button>`}
            ${p.publication_url ? `<a class="btn btn-sm btn-primary" href="${esc(p.publication_url)}" target="_blank" rel="noopener noreferrer">Open Official Link ↗</a>` : ""}
            <button class="btn btn-sm" id="btn-edit-paper">Edit Metadata</button>
            ${p.can_delete ? `<button class="btn btn-sm btn-danger" id="btn-delete-paper">Delete</button>` : ""}
          </div>
        </div>

        <section class="detail-hero">
          <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center">
            ${p.journal ? `<button class="chip chip-primary chip-clickable" data-jump-filter="journal" data-jump-val="${esc(p.journal)}">${esc(p.journal)}${p.published_year ? ` (${p.published_year})` : ""}</button>` : ""}
            ${p.doi ? `<span class="chip" style="font-family:var(--font-mono);font-size:11.5px">DOI: ${esc(p.doi)}</span>` : ""}
            ${p.paper_code ? `<button type="button" class="chip chip-clickable" style="font-family:var(--font-mono);font-size:11.5px" data-copy-paper-id="${esc(p.paper_code)}" title="Click to copy Paper ID">ID: ${esc(p.paper_code)}</button>` : ""}
            <span class="timestamp" style="margin-left:auto">Uploaded by <strong>${esc(p.uploaded_by_name)}</strong> · ${formatDate(p.created_at)}</span>
          </div>

          <h1>${esc(p.title)}</h1>

          ${(p.authors || []).length ? `
            <div style="display:flex;flex-wrap:wrap;gap:6px;margin-bottom:10px">
              ${p.authors.map((a) => `
                <button class="chip chip-clickable" data-jump-filter="author" data-jump-val="${esc(a.name)}" title="${esc((a.institutions || []).join('; '))}">
                  ${esc(a.name)}${a.is_corresponding ? " †" : ""}
                </button>
              `).join("")}
            </div>
          ` : ""}

          ${(p.institutions || []).length ? `
            <div style="margin-bottom:12px">
              <button type="button" class="btn btn-ghost btn-xs" id="btn-toggle-departments" style="padding-left:4px">
                🏛 ${state.showDepartments ? "Hide" : "Show"} Departments / Institutions (${p.institutions.length}) ${state.showDepartments ? "▴" : "▾"}
              </button>
              ${state.showDepartments ? `
                <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px">
                  ${p.institutions.map((inst) => `
                    <button class="chip chip-clickable" data-jump-filter="institution" data-jump-val="${esc(inst)}">🏛 ${esc(inst)}</button>
                  `).join("")}
                </div>
              ` : ""}
            </div>
          ` : ""}

          <div class="meta-grid">
            <div>
              <div class="meta-box-label">Custom Group Keys (Projects / Interests)</div>
              <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center">
                ${(p.group_keys || []).map((g) => `
                  <span class="chip" style="border-color:${esc(g.color)}55;background:${esc(g.color)}18;color:${esc(g.color)}">
                    <span class="dot" style="background:${esc(g.color)}"></span>
                    <button type="button" style="background:none;border:none;padding:0;color:inherit;cursor:pointer;font-weight:500" data-jump-filter="group_key" data-jump-val="${esc(g.id)}">${esc(g.name)}</button>
                    <button type="button" class="chip-remove" data-unassign-group="${esc(g.id)}" title="Remove group key from this paper">&times;</button>
                  </span>
                `).join("")}
                <button class="btn btn-xs" id="btn-assign-groups">+ Assign Groups</button>
              </div>
            </div>

            <div>
              <div class="meta-box-label">Topics &amp; Domains</div>
              <div style="display:flex;flex-wrap:wrap;gap:6px">
                ${(p.domain_tags || []).map((d) => `<button class="chip chip-clickable" data-jump-filter="domain" data-jump-val="${esc(d)}">${esc(d)}</button>`).join("")}
                ${(p.topics || []).map((t) => `<button class="chip chip-clickable" data-jump-filter="topic" data-jump-val="${esc(t)}">${esc(t)}</button>`).join("")}
              </div>
            </div>
          </div>
        </section>

        ${(p.highlights || []).length > 0 && isAnnotatableTab ? `
          <details class="hl-list-bar">
            <summary>🖍 Your Highlights (${p.highlights.length}) — select any text below to highlight or comment</summary>
            <div class="hl-list-items">
              ${p.highlights.map((h) => `
                <div class="hl-list-item">
                  <div>
                    <mark class="hl-mark hl-${esc(h.color)}">${esc(h.quote)}</mark>
                    <div class="timestamp" style="margin-top:4px">By <strong>${esc(h.author_name)}</strong> · ${formatDate(h.created_at)}</div>
                  </div>
                  ${h.can_delete ? `<button type="button" class="btn btn-ghost btn-xs" style="color:var(--danger)" data-delete-hl="${esc(h.id)}">Remove</button>` : ""}
                </div>
              `).join("")}
            </div>
          </details>
        ` : ""}

        ${textCommentGroups.length > 0 && isAnnotatableTab ? `
          <details class="hl-list-bar">
            <summary>💬 Team Text Comments (${totalInlineComments} across ${textCommentGroups.length} passage${textCommentGroups.length === 1 ? "" : "s"}) — click any underlined passage or item below to view &amp; reply</summary>
            <div class="hl-list-items">
              ${textCommentGroups.map((g) => `
                <div class="hl-list-item text-comment-bar-item" data-open-text-comment="${esc(g.quote)}">
                  <div style="min-width:0;flex:1">
                    <div style="font-style:italic;color:var(--text)">“${esc(g.quote.slice(0, 160))}${g.quote.length > 160 ? "…" : ""}”</div>
                    <div class="timestamp" style="margin-top:4px">
                      <span class="chip chip-primary" style="padding:1px 7px;font-size:11px">${esc(g.section_ref)}</span>
                      <strong>${esc(g.authorList.join(", "))}</strong> · ${g.totalCount} comment${g.totalCount === 1 ? "" : "s"}
                    </div>
                  </div>
                  <button type="button" class="btn btn-xs" data-open-text-comment="${esc(g.quote)}">Open Thread</button>
                </div>
              `).join("")}
            </div>
          </details>
        ` : ""}

        ${p.ingestion_status !== "ready" ? `
          <div class="callout-warn">
            <div>
              <strong>Breakdown Not Yet Generated:</strong> ${esc(p.ingestion_message || "Upload your local PDF to generate the deep technical breakdown and extract embedded figures.")}
            </div>
            <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
              <input type="file" id="inline-pdf-input" accept="application/pdf" style="display:none" />
              <button class="btn btn-primary btn-sm" id="btn-inline-upload-pdf">Upload Local PDF &amp; Run Gemini Breakdown</button>
              <span class="field-hint">Processed ephemerally in memory — raw PDF is immediately discarded and never stored on the server.</span>
            </div>
          </div>
        ` : ""}

        <nav class="reader-tabs">
          <button class="reader-tab ${state.detailTab === "summary" ? "active" : ""}" data-detail-tab="summary">Summary &amp; Methods</button>
          <button class="reader-tab ${state.detailTab === "figures" ? "active" : ""}" data-detail-tab="figures">Figures &amp; Tables (${figs.length})</button>
          <button class="reader-tab ${state.detailTab === "deep_dives" ? "active" : ""}" data-detail-tab="deep_dives">Deep Dives (${deepDives.length})</button>
          <button class="reader-tab ${state.detailTab === "notes" ? "active" : ""}" data-detail-tab="notes">Study Notes (${(p.notes || []).length})</button>
          <button class="reader-tab ${state.detailTab === "discuss" ? "active" : ""}" data-detail-tab="discuss">Discussion (${(p.comments || []).length})</button>
        </nav>

        ${state.detailTab === "summary" || state.detailTab === "figures" ? `<div id="tab-read-progress-slot"></div>` : ""}
        ${state.detailTab === "summary" ? renderSummaryTab(syn) : ""}
        ${state.detailTab === "figures" ? renderFiguresTab(figs) : ""}
        ${state.detailTab === "deep_dives" ? renderDeepDivesTab(p) : ""}
        ${state.detailTab === "notes" ? renderNotesTab(p) : ""}
        ${state.detailTab === "discuss" ? renderDiscussTab(p, figs) : ""}
      </div>
    `;
  }

  function aiValueToMarkdown(val, isList = false) {
    if (!val) return "";
    if (isList && Array.isArray(val)) {
      return val.map((item) => `- ${item}`).join("\n");
    }
    return String(val);
  }

  function renderEditableField(fieldPath, headingHtml, aiVal, isList = false) {
    const corrections = state.currentPaper?.corrections || {};
    const cor = corrections[fieldPath] || null;
    const rawOriginal = aiValueToMarkdown(aiVal, isList);
    if (!cor && !rawOriginal) return "";

    const isEditing = state.editingCorrectionPath === fieldPath;
    const displayMd = cor ? cor.corrected_text : rawOriginal;
    const tooltip = cor
      ? `Corrected by ${cor.author_name}${cor.updated_at ? " · " + formatDate(cor.updated_at) : ""}`
      : "";

    if (isEditing) {
      return `
        <div class="editable-field-wrap">
          <div class="editable-field-head">
            ${headingHtml}
            ${cor ? `<span class="correction-badge">User Correction</span>` : ""}
          </div>
          <form class="correction-editor-box correction-edit-form" data-field-path="${esc(fieldPath)}">
            <textarea class="textarea correction-textarea" rows="5" required>${esc(displayMd)}</textarea>
            <input type="hidden" class="correction-orig-input" value="${esc(rawOriginal)}" />
            <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px;margin-top:8px">
              <div>
                ${cor && cor.can_revert ? `<button type="button" class="btn btn-xs btn-danger btn-revert-correction" data-revert-path="${esc(fieldPath)}">Revert to AI Original</button>` : `<span class="field-hint">Supports Markdown &amp; LaTeX ($...$ / $$...$$)</span>`}
              </div>
              <div style="display:flex;gap:8px">
                <button type="button" class="btn btn-xs btn-cancel-correction">Cancel</button>
                <button type="submit" class="btn btn-xs btn-primary">Save Correction</button>
              </div>
            </div>
          </form>
        </div>
      `;
    }

    const renderedBody = !cor && isList && Array.isArray(aiVal)
      ? `<div class="md-body"><ul>${aiVal.map((item) => `<li>${renderMd(item)}</li>`).join("")}</ul></div>`
      : `<div class="md-body">${renderMd(displayMd)}</div>`;

    return `
      <div class="editable-field-wrap">
        <div class="editable-field-head">
          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            ${headingHtml}
            ${cor ? `<span class="correction-badge" title="${esc(tooltip)}">User Correction</span>` : ""}
          </div>
          <button type="button" class="correct-trigger-btn" data-start-correct="${esc(fieldPath)}" title="Correct AI-generated text">✎ Correct</button>
        </div>
        ${cor ? `<div class="user-corrected-block" data-corrected-by="${esc(tooltip)}" title="${esc(tooltip)}">${renderedBody}</div>` : renderedBody}
      </div>
    `;
  }

  function renderSummaryTab(syn) {
    if (!syn) {
      return `
        <div class="empty-state">
          <p>No structured breakdown yet. Upload a local PDF above (or sync via <code>scripts/local_sync.py</code>) to generate the deep technical synthesis.</p>
        </div>
      `;
    }
    const ex = syn.executive_summary || {};
    const meth = syn.methodology || {};
    const exp = meth.experimental_and_ngs;
    const comp = meth.computational_and_ml;
    const crit = syn.critical_appraisal || {};
    const res = syn.resources || {};

    return `
      <div class="section-card">
        <h2>Executive Technical Summary</h2>
        ${renderEditableField("executive_summary.tldr", "<h3>TL;DR (Problem, Approach &amp; Results)</h3>", ex.tldr)}
        ${renderEditableField("executive_summary.knowledge_gap", "<h3>Knowledge Gap &amp; Bottleneck</h3>", ex.knowledge_gap)}
        ${renderEditableField("executive_summary.hypothesis", "<h3>Core Hypothesis</h3>", ex.hypothesis)}
        ${renderEditableField("executive_summary.key_contributions", "<h3>Key Technical Contributions</h3>", ex.key_contributions, true)}
      </div>

      ${exp ? `
        <div class="section-card">
          <h2>Experimental, Biological &amp; NGS Methodology</h2>
          ${renderEditableField("methodology.experimental_and_ngs.model_systems_and_cohorts", "<h3>Model Systems, Cohorts &amp; Regimens</h3>", exp.model_systems_and_cohorts)}
          ${renderEditableField("methodology.experimental_and_ngs.assays_and_readouts", "<h3>Assays &amp; Readouts</h3>", exp.assays_and_readouts, true)}
          ${renderEditableField("methodology.experimental_and_ngs.ngs_and_bioinformatics_pipeline", "<h3>NGS &amp; Bioinformatics Pipeline</h3>", exp.ngs_and_bioinformatics_pipeline)}
          ${renderEditableField("methodology.experimental_and_ngs.controls_and_statistics", "<h3>Controls &amp; Statistical Framework</h3>", exp.controls_and_statistics)}
        </div>
      ` : ""}

      ${comp ? `
        <div class="section-card">
          <h2>Computational, ML &amp; Statistical Methodology</h2>
          ${renderEditableField("methodology.computational_and_ml.task_formulation", "<h3>Task Formulation</h3>", comp.task_formulation)}
          ${renderEditableField("methodology.computational_and_ml.architecture_and_representations", "<h3>Architecture &amp; Representations</h3>", comp.architecture_and_representations)}
          ${renderEditableField("methodology.computational_and_ml.training_objective_and_losses", "<h3>Training Objective, Losses &amp; Formulas</h3>", comp.training_objective_and_losses)}
          ${renderEditableField("methodology.computational_and_ml.datasets_and_leakage_controls", "<h3>Datasets, Splits &amp; Leakage Controls</h3>", comp.datasets_and_leakage_controls)}
          ${renderEditableField("methodology.computational_and_ml.baselines_and_metrics", "<h3>Baselines &amp; Evaluation Metrics</h3>", comp.baselines_and_metrics)}
        </div>
      ` : ""}

      <div class="section-card">
        <h2>Critical Appraisal &amp; Open Questions</h2>
        ${renderEditableField("critical_appraisal.strengths", "<h3>Strengths</h3>", crit.strengths, true)}
        ${renderEditableField("critical_appraisal.limitations_and_caveats", "<h3>Limitations &amp; Methodological Caveats</h3>", crit.limitations_and_caveats, true)}
        ${renderEditableField("critical_appraisal.open_questions", "<h3>Open Questions &amp; Follow-up Ideas</h3>", crit.open_questions, true)}
      </div>

      <div class="section-card">
        <h2>Code, Data, Accessions &amp; Key References</h2>
        ${(res.code_repos || []).length ? `<h3>Code Repositories</h3><div class="md-body"><ul>${res.code_repos.map((r) => `<li>${renderMd(r)}</li>`).join("")}</ul></div>` : ""}
        ${(res.datasets_and_accessions || []).length ? `<h3>Datasets, Accessions &amp; Structures</h3><div class="md-body"><ul>${res.datasets_and_accessions.map((r) => `<li>${renderMd(r)}</li>`).join("")}</ul></div>` : ""}
        ${(res.model_weights || []).length ? `<h3>Model Weights</h3><div class="md-body"><ul>${res.model_weights.map((r) => `<li>${renderMd(r)}</li>`).join("")}</ul></div>` : ""}
        ${(res.key_references || []).length ? `<h3>Key Cited References</h3><div class="md-body"><ul>${res.key_references.map((r) => `<li>${renderMd(r)}</li>`).join("")}</ul></div>` : ""}
      </div>
    `;
  }

  function renderFiguresTab(figs) {
    if (!figs.length) {
      return `
        <div class="empty-state">
          <p>No per-figure / per-table breakdowns available for this paper yet.</p>
        </div>
      `;
    }
    return figs.map((fig, figIdx) => `
      <article class="figure-card">
        <div class="figure-card-head">
          <h3>${esc(fig.id)}: ${esc(fig.title)}</h3>
          <div style="display:flex;gap:6px;align-items:center">
            <span class="chip">${esc(fig.kind || "figure")}</span>
            ${fig.page_number ? `<span class="chip">PDF p. ${fig.page_number}</span>` : ""}
          </div>
        </div>

        ${fig.image_url ? `
          <div class="figure-visual" data-zoom-src="${esc(fig.image_url)}" data-zoom-title="${esc(fig.id + ': ' + fig.title)}">
            <img src="${esc(fig.image_url)}" alt="${esc(fig.id + ' ' + fig.title)}" loading="lazy" />
            <div class="figure-zoom-hint">Click image to zoom full-screen</div>
          </div>
        ` : ""}

        <div class="figure-body">
          <div class="figure-block">
            ${renderEditableField(`figures_and_tables.${figIdx}.goal_and_takeaway`, `<div class="figure-block-title">Goal &amp; Takeaway</div>`, fig.goal_and_takeaway)}
          </div>

          <div class="figure-block">
            ${renderEditableField(`figures_and_tables.${figIdx}.experiment_design`, `<div class="figure-block-title">Experiment / Computational Design</div>`, fig.experiment_design)}
          </div>

          <div class="figure-block">
            ${renderEditableField(`figures_and_tables.${figIdx}.results`, `<div class="figure-block-title">Results</div>`, fig.results)}
            ${(fig.panels || []).length ? `
              <div class="panels-list">
                ${fig.panels.map((pn) => `
                  <div class="panel-item">
                    <span class="panel-label">${esc(pn.panel_label)}</span>
                    <span>${renderMd(pn.summary)}</span>
                  </div>
                `).join("")}
              </div>
            ` : ""}
          </div>
        </div>
      </article>
    `).join("");
  }

  function orderDeepDivesTree(entries) {
    const list = Array.isArray(entries) ? entries : [];
    const byId = new Map();
    const childrenMap = new Map();
    for (const e of list) {
      if (!e || !e.id) continue;
      byId.set(e.id, e);
      const pid = e.parent_id || null;
      if (!childrenMap.has(pid)) childrenMap.set(pid, []);
      childrenMap.get(pid).push(e);
    }

    const ordered = [];
    const visited = new Set();
    const visit = (node, depth) => {
      if (!node || visited.has(node.id)) return;
      visited.add(node.id);
      ordered.push({ entry: node, depth });
      for (const ch of childrenMap.get(node.id) || []) {
        visit(ch, depth + 1);
      }
    };

    for (const root of childrenMap.get(null) || []) {
      visit(root, 0);
    }
    // Include any orphan entries whose parent_id wasn't found
    for (const e of list) {
      if (e && e.id && !visited.has(e.id)) {
        visit(e, 0);
      }
    }
    return ordered;
  }

  function ddDomId(ddId) {
    return `dd-card-${String(ddId || "").replace(/[^A-Za-z0-9_-]/g, "-")}`;
  }

  function renderDeepDivesTab(paper) {
    const entries = paper.deep_dives || [];
    const ordered = orderDeepDivesTree(entries);

    const toolbar = `
      <div class="dd-toolbar">
        <div>
          <strong style="font-size:15px">Deep Dive Knowledge Log (${entries.length})</strong>
          <div class="field-hint">Conceptual scientific deep dives &amp; paper evidence audits, organized with nested sub-questions and chained follow-ups.</div>
        </div>
        <div style="display:flex;gap:8px;flex-wrap:wrap">
          <button type="button" class="btn btn-sm" id="btn-import-deep-dives">Import JSON</button>
          <button type="button" class="btn btn-primary btn-sm" id="btn-add-deep-dive">+ Add Deep Dive</button>
        </div>
      </div>
    `;

    if (!ordered.length) {
      return `
        ${toolbar}
        <div class="empty-state">
          <h3 style="margin-top:0">No deep dives logged for this paper yet</h3>
          <p>Run the <code>paper_deep_dive</code> skill on this paper (which writes <code>deep_dives.json</code> into its folder) or click <strong>+ Add Deep Dive</strong> / <strong>Import JSON</strong> above.</p>
        </div>
      `;
    }

    const verdictChipClass = (verdict) => {
      const v = String(verdict || "").toLowerCase();
      if (v.includes("explicitly")) return "chip-success";
      if (v.includes("partially")) return "chip-warn";
      if (v.includes("inferred")) return "chip-primary";
      return "";
    };

    const mapHtml = `
      <div class="dd-map-card">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:8px">
          <h3 style="margin:0;font-size:13px;text-transform:uppercase;letter-spacing:0.05em;color:var(--text-subtle)">Deep Dive Map</h3>
          <span class="field-hint">Click any question to jump to its answer</span>
        </div>
        <div class="dd-map-list">
          ${ordered.map(({ entry, depth }) => {
            const isAudit = entry.mode === "paper_audit";
            const chained = Array.isArray(entry.chained_from) ? entry.chained_from : [];
            return `
              <button type="button" class="dd-map-item" style="margin-left:${Math.min(depth, 4) * 20}px;text-align:left" data-dd-jump="${esc(ddDomId(entry.id))}">
                ${depth > 0 ? `<span style="color:var(--text-subtle)">↳</span>` : ""}
                <span class="dd-id-badge">${esc(entry.id)}</span>
                <span class="chip ${isAudit ? "dd-mode-audit" : "dd-mode-conceptual"}" style="padding:1px 7px;font-size:11px">${isAudit ? "Paper Audit" : "Conceptual"}</span>
                ${isAudit && entry.verdict ? `<span class="chip ${verdictChipClass(entry.verdict)}" style="padding:1px 7px;font-size:11px">${esc(entry.verdict)}</span>` : ""}
                <span style="flex:1;min-width:180px;font-weight:500">${esc(entry.question)}</span>
                ${chained.length ? `<span class="field-hint">🔗 from ${esc(chained.join(", "))}</span>` : ""}
              </button>
            `;
          }).join("")}
        </div>
      </div>
    `;

    const cardsHtml = ordered.map(({ entry, depth }) => {
      const isAudit = entry.mode === "paper_audit";
      const chained = Array.isArray(entry.chained_from) ? entry.chained_from : [];
      const evidence = Array.isArray(entry.evidence) ? entry.evidence : [];
      const refs = Array.isArray(entry.references) ? entry.references : [];
      const searched = Array.isArray(entry.searched_locations) ? entry.searched_locations : [];
      const caveats = Array.isArray(entry.caveats_and_gaps) ? entry.caveats_and_gaps : [];
      const followups = Array.isArray(entry.suggested_followups) ? entry.suggested_followups : [];
      const anchors = Array.isArray(entry.anchor_sections) ? entry.anchor_sections : [];
      const canDelete = state.user.role === "admin" || (entry.asked_by && entry.asked_by === state.user.display_name);

      return `
        <article class="dd-card ${depth > 0 ? "dd-card-nested" : ""}" id="${esc(ddDomId(entry.id))}" data-dd-id="${esc(entry.id)}" style="margin-left:${Math.min(depth, 3) * 24}px">
          <div class="dd-card-head">
            <div style="display:flex;align-items:center;gap:7px;flex-wrap:wrap">
              <span class="dd-id-badge">${esc(entry.id)}</span>
              <span class="chip ${isAudit ? "dd-mode-audit" : "dd-mode-conceptual"}">${isAudit ? "Paper Audit" : "Conceptual Deep Dive"}</span>
              ${isAudit && entry.verdict ? `<span class="chip ${verdictChipClass(entry.verdict)}">${esc(entry.verdict)}</span>` : ""}
              ${anchors.map((a) => `<span class="chip">${esc(a)}</span>`).join("")}
            </div>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
              ${entry.asked_by ? `<span class="timestamp">Asked by <strong>${esc(entry.asked_by)}</strong></span>` : ""}
              ${entry.created_at ? `<span class="timestamp">${formatDate(entry.created_at)}</span>` : ""}
              <button type="button" class="btn btn-ghost btn-xs" data-dd-sub="${esc(entry.id)}" title="Add nested sub-question under ${esc(entry.id)}">+ Sub-question</button>
              ${canDelete ? `<button type="button" class="btn btn-ghost btn-xs" style="color:var(--danger)" data-dd-delete="${esc(entry.id)}">Delete</button>` : ""}
            </div>
          </div>

          ${entry.parent_id || chained.length || entry.chain_context ? `
            <div class="dd-lineage-box">
              <div style="display:flex;flex-wrap:wrap;gap:10px;align-items:center">
                ${entry.parent_id ? `<span>↳ Nested under <button type="button" class="author-link-inline" style="color:var(--primary);font-weight:600" data-dd-jump="${esc(ddDomId(entry.parent_id))}">${esc(entry.parent_id)}</button></span>` : ""}
                ${chained.length ? `<span>🔗 Chained from ${chained.map((cid) => `<button type="button" class="author-link-inline" style="color:var(--primary);font-weight:600" data-dd-jump="${esc(ddDomId(cid))}">${esc(cid)}</button>`).join(", ")}</span>` : ""}
              </div>
              ${entry.chain_context ? `<div style="margin-top:4px">${esc(entry.chain_context)}</div>` : ""}
            </div>
          ` : ""}

          <h3 class="dd-question">${esc(entry.question)}</h3>

          <div class="md-body">${renderMd(entry.answer)}</div>

          ${entry.paper_connection ? `
            <div class="dd-connection-box">
              <div class="dd-connection-box-title">Connection to This Paper</div>
              <div class="md-body">${renderMd(entry.paper_connection)}</div>
            </div>
          ` : ""}

          ${evidence.length ? `
            <div class="dd-sub-section">
              <div class="dd-sub-title">Verbatim Paper Evidence (${evidence.length})</div>
              ${evidence.map((ev) => `
                <div class="dd-evidence-card">
                  <div style="font-style:italic;margin-bottom:4px">“${esc(ev.quote)}”</div>
                  <div class="timestamp">
                    <strong>${esc(ev.section || "Paper")}</strong>
                    ${ev.page != null ? ` · p. ${esc(ev.page)}` : ""}
                    ${ev.figure_or_table ? ` · ${esc(ev.figure_or_table)}` : ""}
                    ${ev.source_type ? ` · <code>${esc(ev.source_type)}</code>` : ""}
                  </div>
                </div>
              `).join("")}
            </div>
          ` : ""}

          ${searched.length ? `
            <details class="dd-details-box">
              <summary>Searched Locations in Paper (${searched.length})</summary>
              <ul style="margin:8px 0 2px;padding-left:20px;font-size:13px">
                ${searched.map((s) => `<li>${esc(s)}</li>`).join("")}
              </ul>
            </details>
          ` : ""}

          ${caveats.length ? `
            <div class="dd-sub-section">
              <div class="dd-sub-title">Caveats &amp; Nuances</div>
              <div class="md-body">
                <ul>${caveats.map((c) => `<li>${renderMd(c)}</li>`).join("")}</ul>
              </div>
            </div>
          ` : ""}

          ${refs.length ? `
            <details class="dd-details-box">
              <summary>Primary Literature References (${refs.length})</summary>
              <ol style="margin:8px 0 2px;padding-left:20px;font-size:12.5px;color:var(--text-muted)">
                ${refs.map((r) => `<li style="margin-bottom:4px">${renderMd(r)}</li>`).join("")}
              </ol>
            </details>
          ` : ""}

          ${followups.length ? `
            <div class="dd-sub-section">
              <div class="dd-sub-title">Suggested Follow-up Questions</div>
              ${followups.map((fq) => `
                <div class="dd-followup-item">
                  <span>${esc(fq)}</span>
                  <button type="button" class="btn btn-xs" style="flex-shrink:0" data-dd-followup-parent="${esc(entry.id)}" data-dd-followup-q="${esc(fq)}">+ Log</button>
                </div>
              `).join("")}
            </div>
          ` : ""}
        </article>
      `;
    }).join("");

    return `${toolbar}${mapHtml}${cardsHtml}`;
  }

  function renderNotesTab(paper) {
    const notes = paper.notes || [];
    return `
      <div class="section-card">
        <h2>Add Study Note</h2>
        <form id="new-note-form">
          <div class="field">
            <label for="note-title">Note Title</label>
            <input id="note-title" class="input" type="text" placeholder="e.g., Ideas for our pLM TCR screen" value="Study Notes" required />
          </div>
          <div class="field">
            <label for="note-body">Markdown Content (supports LaTeX math with $...$)</label>
            <textarea id="note-body" class="textarea" rows="5" placeholder="Write personal takeaways, protocol tweaks, follow-up questions…"></textarea>
          </div>
          <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:10px">
            <label style="display:inline-flex;align-items:center;gap:7px;font-size:13.5px;cursor:pointer">
              <input id="note-shared" type="checkbox" />
              Share this note with invited team members (unchecked = private to you)
            </label>
            <button class="btn btn-primary btn-sm" type="submit">Save Note</button>
          </div>
        </form>
      </div>

      ${notes.length === 0 ? `<div class="empty-state"><p>No study notes yet. Add your first private or shared note above.</p></div>` : ""}

      ${notes.map((n) => {
        if (state.editingNoteId === n.id) {
          return `
            <div class="note-card">
              <form class="edit-note-form" data-note-id="${esc(n.id)}">
                <div class="field">
                  <label>Title</label>
                  <input class="input edit-note-title" type="text" value="${esc(n.title)}" required />
                </div>
                <div class="field">
                  <label>Markdown</label>
                  <textarea class="textarea edit-note-body" rows="6">${esc(n.content_md)}</textarea>
                </div>
                <div style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:8px">
                  <label style="display:inline-flex;align-items:center;gap:6px;font-size:13px">
                    <input type="checkbox" class="edit-note-shared" ${n.is_shared ? "checked" : ""} /> Shared with team
                  </label>
                  <div style="display:flex;gap:8px">
                    <button type="button" class="btn btn-sm btn-cancel-edit-note">Cancel</button>
                    <button type="submit" class="btn btn-sm btn-primary">Save Changes</button>
                  </div>
                </div>
              </form>
            </div>
          `;
        }
        return `
          <div class="note-card">
            <div class="note-head">
              <div>
                <strong>${esc(n.title)}</strong>
                <span class="chip ${n.is_shared ? "chip-success" : ""}" style="margin-left:8px">${n.is_shared ? "Shared" : "Private"}</span>
              </div>
              <div style="display:flex;align-items:center;gap:8px">
                <span class="timestamp">By <strong>${esc(n.author_name)}</strong> · Updated ${formatDate(n.updated_at)}</span>
                ${n.can_edit ? `<button class="btn btn-ghost btn-xs" data-edit-note="${esc(n.id)}">Edit</button>` : ""}
                ${n.can_edit ? `<button class="btn btn-ghost btn-xs" style="color:var(--danger)" data-delete-note="${esc(n.id)}">Delete</button>` : ""}
              </div>
            </div>
            <div class="md-body">${renderMd(n.content_md)}</div>
          </div>
        `;
      }).join("")}
    `;
  }

  function renderDiscussTab(paper, figs) {
    const comments = paper.comments || [];
    const anchors = ["General", "TL;DR", "Methodology", ...figs.map((f) => f.id), "Deep Dives", "Critical Appraisal"];

    const byParent = new Map();
    for (const c of comments) {
      const pid = c.parent_id || null;
      if (!byParent.has(pid)) byParent.set(pid, []);
      byParent.get(pid).push(c);
    }

    const renderReplyForm = (parentComment) => `
      <form class="reply-form-box reply-comment-form" data-parent-id="${esc(parentComment.id)}">
        <div class="field" style="margin-bottom:8px">
          <label>Reply to <strong>${esc(parentComment.author_name)}</strong></label>
          <textarea class="textarea reply-body-input" rows="2" required placeholder="Write your reply…"></textarea>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <button type="button" class="btn btn-xs btn-cancel-reply">Cancel</button>
          <button type="submit" class="btn btn-xs btn-primary">Post Reply</button>
        </div>
      </form>
    `;

    const renderThread = (parentId, depth = 0) => {
      const items = byParent.get(parentId) || [];
      return items.map((c) => {
        const children = byParent.get(c.id) || [];
        const isReplying = state.replyingToCommentId === c.id;
        return `
          <div class="${depth === 0 ? "comment-card" : "comment-reply-card"}">
            <div class="comment-head">
              <div class="author-meta">
                <span class="avatar">${esc(initials(c.author_name))}</span>
                <span class="author-name">${esc(c.author_name)}</span>
                ${depth === 0 ? `<span class="chip chip-primary">${esc(c.section_ref)}</span>` : ""}
                <span class="timestamp">${formatDate(c.created_at)}</span>
              </div>
              <div style="display:flex;align-items:center;gap:6px">
                <button type="button" class="btn btn-ghost btn-xs" data-reply-comment="${esc(c.id)}">Reply</button>
                ${c.can_delete ? `<button type="button" class="btn btn-ghost btn-xs" style="color:var(--danger)" data-delete-comment="${esc(c.id)}">Delete</button>` : ""}
              </div>
            </div>
            ${depth === 0 && c.quote ? `
              <div class="comment-quote-box">
                <strong>Comment on text</strong>
                “${esc(c.quote)}”
              </div>
            ` : ""}
            <div class="md-body">${renderMd(c.body_md)}</div>
            ${isReplying ? renderReplyForm(c) : ""}
            ${children.length ? `<div class="comment-replies">${renderThread(c.id, depth + 1)}</div>` : ""}
          </div>
        `;
      }).join("");
    };

    return `
      <div class="section-card">
        <h2>Team Discussion (${comments.length})</h2>
        <form id="new-comment-form">
          <div style="display:grid;grid-template-columns:200px 1fr;gap:10px;margin-bottom:10px">
            <div class="field" style="margin:0">
              <label for="comment-anchor">Section / Figure</label>
              <select id="comment-anchor" class="select">
                ${anchors.map((a) => `<option value="${esc(a)}">${esc(a)}</option>`).join("")}
              </select>
            </div>
            <div class="field" style="margin:0">
              <label for="comment-body">Comment (attributed to ${esc(state.user.display_name)})</label>
              <textarea id="comment-body" class="textarea" rows="3" required placeholder="Share observations, critiques, or protocol questions…"></textarea>
            </div>
          </div>
          <div style="display:flex;justify-content:flex-end">
            <button class="btn btn-primary btn-sm" type="submit">Post Comment</button>
          </div>
        </form>
      </div>

      ${comments.length === 0 ? `<div class="empty-state"><p>No discussion comments yet. Start the conversation above!</p></div>` : renderThread(null, 0)}
    `;
  }

  // ---------- Event Binding ----------

  let searchTimer = null;

  function bindMainEvents() {
    document.getElementById("btn-home")?.addEventListener("click", async () => {
      state.view = "library";
      state.currentPaper = null;
      await loadLibrary();
      render();
    });

    document.getElementById("btn-theme")?.addEventListener("click", toggleTheme);
    document.getElementById("btn-add-paper")?.addEventListener("click", () => openAddPaperModal());
    document.getElementById("btn-empty-add")?.addEventListener("click", () => openAddPaperModal());
    document.getElementById("btn-manage-groups")?.addEventListener("click", () => openGroupsModal());
    document.getElementById("btn-side-new-group")?.addEventListener("click", () => openGroupsModal());
    document.getElementById("btn-admin-panel")?.addEventListener("click", () => openAdminModal());
    document.getElementById("btn-account-modal")?.addEventListener("click", () => openAccountModal());

    const searchInput = document.getElementById("global-search");
    if (searchInput) {
      searchInput.addEventListener("input", () => {
        clearTimeout(searchTimer);
        searchTimer = setTimeout(async () => {
          state.filters.q = searchInput.value;
          state.view = "library";
          state.currentPaper = null;
          await loadLibrary();
          render();
          // Keep cursor in search box cleanly
          const next = document.getElementById("global-search");
          if (next) {
            next.focus();
            next.setSelectionRange(next.value.length, next.value.length);
          }
        }, 260);
      });
    }

    // Sidebar edit group key buttons
    document.querySelectorAll("[data-side-edit-group]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const grp = (state.facets.group_keys || []).find((g) => g.id === btn.dataset.sideEditGroup);
        if (grp) openEditGroupModal(grp);
      });
    });

    // Sidebar filter buttons & selects
    document.querySelectorAll("[data-filter-key]").forEach((btn) => {
      btn.addEventListener("click", () => applyFilterAndShowLibrary({ [btn.dataset.filterKey]: btn.dataset.filterVal }));
    });
    document.querySelectorAll("[data-select-filter]").forEach((sel) => {
      sel.addEventListener("change", () => applyFilterAndShowLibrary({ [sel.dataset.selectFilter]: sel.value }));
    });
    document.querySelectorAll("[data-clear-filter]").forEach((btn) => {
      btn.addEventListener("click", () => applyFilterAndShowLibrary({ [btn.dataset.clearFilter]: "" }));
    });
    document.getElementById("btn-clear-all-filters")?.addEventListener("click", clearAllFilters);
    document.getElementById("btn-toggle-mobile-filters")?.addEventListener("click", () => {
      state.mobileFiltersOpen = !state.mobileFiltersOpen;
      render();
    });

    // Clickable author names on Library paper cards (filter by author without opening card)
    document.querySelectorAll("[data-card-author]").forEach((btn) => {
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        applyFilterAndShowLibrary({ author: btn.dataset.cardAuthor });
      });
    });

    // Open paper cards
    document.querySelectorAll("[data-open-paper]").forEach((card) => {
      card.addEventListener("click", () => openPaper(card.dataset.openPaper));
    });

    // Detail actions
    document.getElementById("btn-back-library")?.addEventListener("click", async () => {
      state.view = "library";
      state.currentPaper = null;
      await loadLibrary();
      render();
    });

    document.getElementById("detail-status-select")?.addEventListener("change", async (e) => {
      try {
        const data = await api(`/api/papers/${state.currentPaper.id}`, {
          method: "PATCH",
          body: { reading_status: e.target.value },
        });
        state.currentPaper = data.paper;
        toast("Reading status updated", "success");
        render();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.getElementById("btn-toggle-departments")?.addEventListener("click", () => {
      state.showDepartments = !state.showDepartments;
      render();
    });

    document.querySelectorAll("[data-delete-hl]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        try {
          await api(`/api/highlights/${btn.dataset.deleteHl}`, { method: "DELETE" });
          toast("Highlight removed", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    document.querySelectorAll("[data-open-text-comment]").forEach((el) => {
      el.addEventListener("click", (e) => {
        e.stopPropagation();
        openTextCommentThreadModal(el.dataset.openTextComment);
      });
    });

    document.getElementById("btn-assign-groups")?.addEventListener("click", () => openAssignGroupsModal(state.currentPaper));
    document.querySelectorAll("[data-unassign-group]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        try {
          const data = await api(`/api/papers/${state.currentPaper.id}/groups/${btn.dataset.unassignGroup}`, {
            method: "DELETE",
          });
          state.currentPaper = data.paper;
          toast("Group key removed from paper", "success");
          await loadLibrary();
          render();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    document.getElementById("btn-edit-paper")?.addEventListener("click", () => openEditPaperModal(state.currentPaper));

    document.getElementById("btn-delete-paper")?.addEventListener("click", async () => {
      if (!confirm(`Delete "${state.currentPaper.title}" and all its notes, comments, and figures?`)) return;
      try {
        await api(`/api/papers/${state.currentPaper.id}`, { method: "DELETE" });
        toast("Paper deleted", "success");
        state.view = "library";
        state.currentPaper = null;
        await loadLibrary();
        render();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    // Jump-to-filter clickable chips in detail hero
    document.querySelectorAll("[data-jump-filter]").forEach((btn) => {
      btn.addEventListener("click", () => applyFilterAndShowLibrary({ [btn.dataset.jumpFilter]: btn.dataset.jumpVal }));
    });
    document.querySelectorAll("[data-copy-paper-id]").forEach((btn) => {
      btn.addEventListener("click", () => copyText(btn.dataset.copyPaperId, "Paper ID copied"));
    });

    // Attach/share PDF on existing paper
    const attachPdfBtn = document.getElementById("btn-attach-pdf");
    const attachPdfInput = document.getElementById("attach-pdf-input");
    if (attachPdfBtn && attachPdfInput) {
      attachPdfBtn.addEventListener("click", () => attachPdfInput.click());
      attachPdfInput.addEventListener("change", async () => {
        const file = attachPdfInput.files?.[0];
        if (!file) return;
        attachPdfBtn.disabled = true;
        attachPdfBtn.textContent = "Uploading PDF…";
        try {
          const fd = new FormData();
          fd.append("file", file);
          const data = await api(`/api/papers/${state.currentPaper.id}/pdf`, { method: "POST", body: fd });
          state.currentPaper = data.paper;
          toast("PDF uploaded and shared with authorized members", "success");
          render();
        } catch (err) {
          toast(err.message, "error");
          attachPdfBtn.disabled = false;
          attachPdfBtn.textContent = "+ Upload PDF 📄";
        }
      });
    }

    // Inline PDF upload on needs_pdf papers
    const inlineBtn = document.getElementById("btn-inline-upload-pdf");
    const inlineInput = document.getElementById("inline-pdf-input");
    if (inlineBtn && inlineInput) {
      inlineBtn.addEventListener("click", () => inlineInput.click());
      inlineInput.addEventListener("change", async () => {
        const file = inlineInput.files?.[0];
        if (!file) return;
        inlineBtn.disabled = true;
        inlineBtn.innerHTML = `<span class="spinner spinner-sm"></span> Running Gemini breakdown &amp; extracting figures…`;
        try {
          const fd = new FormData();
          fd.append("file", file);
          fd.append("paper_id", state.currentPaper.id);
          const data = await api("/api/papers/ingest/pdf", { method: "POST", body: fd });
          state.currentPaper = data.paper;
          toast("Breakdown & figures generated! Raw PDF discarded.", "success");
          render();
        } catch (err) {
          toast(err.message, "error");
          inlineBtn.disabled = false;
          inlineBtn.textContent = "Upload Local PDF & Run Gemini Breakdown";
        }
      });
    }

    // Detail tabs
    document.querySelectorAll("[data-detail-tab]").forEach((tabBtn) => {
      tabBtn.addEventListener("click", () => {
        state.detailTab = tabBtn.dataset.detailTab;
        state.editingCorrectionPath = null;
        render();
      });
    });

    // User corrections to AI-generated text
    document.querySelectorAll("[data-start-correct]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.editingCorrectionPath = btn.dataset.startCorrect;
        render();
        const ta = document.querySelector(".correction-textarea");
        if (ta) {
          ta.focus();
          ta.setSelectionRange(ta.value.length, ta.value.length);
        }
      });
    });
    document.querySelectorAll(".btn-cancel-correction").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.editingCorrectionPath = null;
        render();
      });
    });
    document.querySelectorAll(".correction-edit-form").forEach((form) => {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        const fieldPath = form.dataset.fieldPath;
        const correctedText = form.querySelector(".correction-textarea").value;
        const originalText = form.querySelector(".correction-orig-input").value;
        try {
          await api(`/api/papers/${state.currentPaper.id}/corrections`, {
            method: "PUT",
            body: {
              field_path: fieldPath,
              corrected_text: correctedText,
              original_text: originalText,
            },
          });
          state.editingCorrectionPath = null;
          toast("Correction saved", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    document.querySelectorAll(".btn-revert-correction").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Revert this section back to the original AI-generated text?")) return;
        const fieldPath = btn.dataset.revertPath;
        try {
          await api(
            `/api/papers/${state.currentPaper.id}/corrections?field_path=${encodeURIComponent(fieldPath)}`,
            { method: "DELETE" }
          );
          state.editingCorrectionPath = null;
          toast("Reverted to AI original", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    // Figure lightbox zoom
    document.querySelectorAll("[data-zoom-src]").forEach((box) => {
      box.addEventListener("click", () => openLightbox(box.dataset.zoomSrc, box.dataset.zoomTitle));
    });

    // Deep Dive handlers
    document.getElementById("btn-add-deep-dive")?.addEventListener("click", () => {
      openAddDeepDiveModal(state.currentPaper, {});
    });
    document.getElementById("btn-import-deep-dives")?.addEventListener("click", () => {
      openImportDeepDivesModal(state.currentPaper);
    });
    document.querySelectorAll("[data-dd-jump]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const el = document.getElementById(btn.dataset.ddJump);
        if (el) el.scrollIntoView({ behavior: "smooth", block: "start" });
      });
    });
    document.querySelectorAll("[data-dd-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openAddDeepDiveModal(state.currentPaper, {
          parent_id: btn.dataset.ddSub,
          chained_from: [btn.dataset.ddSub],
        });
      });
    });
    document.querySelectorAll("[data-dd-followup-q]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const pid = btn.dataset.ddFollowupParent;
        openAddDeepDiveModal(state.currentPaper, {
          parent_id: pid,
          chained_from: [pid],
          question: btn.dataset.ddFollowupQ,
        });
      });
    });
    document.querySelectorAll("[data-dd-delete]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const eid = btn.dataset.ddDelete;
        if (!confirm(`Delete deep dive ${eid} (and any nested sub-questions)?`)) return;
        try {
          await api(`/api/papers/${state.currentPaper.id}/deep-dives/${encodeURIComponent(eid)}`, {
            method: "DELETE",
          });
          toast(`Deleted ${eid}`, "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    // Notes handlers
    document.getElementById("new-note-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api(`/api/papers/${state.currentPaper.id}/notes`, {
          method: "POST",
          body: {
            title: document.getElementById("note-title").value,
            content_md: document.getElementById("note-body").value,
            is_shared: document.getElementById("note-shared").checked,
          },
        });
        toast("Note saved", "success");
        await refreshCurrentPaper();
      } catch (err) {
        toast(err.message, "error");
      }
    });

    document.querySelectorAll("[data-edit-note]").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.editingNoteId = btn.dataset.editNote;
        render();
      });
    });
    document.querySelectorAll(".btn-cancel-edit-note").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.editingNoteId = null;
        render();
      });
    });
    document.querySelectorAll(".edit-note-form").forEach((form) => {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await api(`/api/notes/${form.dataset.noteId}`, {
            method: "PATCH",
            body: {
              title: form.querySelector(".edit-note-title").value,
              content_md: form.querySelector(".edit-note-body").value,
              is_shared: form.querySelector(".edit-note-shared").checked,
            },
          });
          state.editingNoteId = null;
          toast("Note updated", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    document.querySelectorAll("[data-delete-note]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Delete this note?")) return;
        try {
          await api(`/api/notes/${btn.dataset.deleteNote}`, { method: "DELETE" });
          toast("Note deleted", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    // Comments & Replies handlers
    document.getElementById("new-comment-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await api(`/api/papers/${state.currentPaper.id}/comments`, {
          method: "POST",
          body: {
            section_ref: document.getElementById("comment-anchor").value,
            body_md: document.getElementById("comment-body").value,
          },
        });
        toast("Comment posted", "success");
        await refreshCurrentPaper();
      } catch (err) {
        toast(err.message, "error");
      }
    });
    document.querySelectorAll("[data-reply-comment]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const cid = btn.dataset.replyComment;
        state.replyingToCommentId = state.replyingToCommentId === cid ? null : cid;
        render();
      });
    });
    document.querySelectorAll(".btn-cancel-reply").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.replyingToCommentId = null;
        render();
      });
    });
    document.querySelectorAll(".reply-comment-form").forEach((form) => {
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await api(`/api/papers/${state.currentPaper.id}/comments`, {
            method: "POST",
            body: {
              parent_id: form.dataset.parentId,
              body_md: form.querySelector(".reply-body-input").value,
            },
          });
          state.replyingToCommentId = null;
          toast("Reply posted", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
    document.querySelectorAll("[data-delete-comment]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        if (!confirm("Delete this comment (and any replies)?")) return;
        try {
          await api(`/api/comments/${btn.dataset.deleteComment}`, { method: "DELETE" });
          toast("Comment deleted", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // ---------- Lightbox ----------

  function openLightbox(src, title) {
    const root = document.getElementById("lightbox-root");
    root.innerHTML = `
      <div class="lightbox" id="lightbox-overlay">
        <div class="lightbox-bar">
          <strong>${esc(title)}</strong>
          <button class="btn btn-sm" id="btn-close-lightbox">Close (Esc)</button>
        </div>
        <img src="${esc(src)}" alt="${esc(title)}" />
      </div>
    `;
    const close = () => { root.innerHTML = ""; };
    document.getElementById("btn-close-lightbox")?.addEventListener("click", close);
    document.getElementById("lightbox-overlay")?.addEventListener("click", (e) => {
      if (e.target.id === "lightbox-overlay") close();
    });
    const onKey = (e) => {
      if (e.key === "Escape") {
        close();
        window.removeEventListener("keydown", onKey);
      }
    };
    window.addEventListener("keydown", onKey);
  }

  // ---------- Modals ----------

  function showModal(title, bodyHtml, onBind) {
    const root = document.getElementById("modal-root");
    root.innerHTML = `
      <div class="modal-backdrop" id="modal-backdrop">
        <div class="modal" role="dialog" aria-modal="true">
          <div class="modal-head">
            <h2>${esc(title)}</h2>
            <button class="btn btn-ghost btn-sm" id="btn-modal-close">&times;</button>
          </div>
          <div class="modal-body">${bodyHtml}</div>
        </div>
      </div>
    `;
    const close = () => { root.innerHTML = ""; };
    document.getElementById("btn-modal-close")?.addEventListener("click", close);
    document.getElementById("modal-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "modal-backdrop") close();
    });
    if (onBind) onBind(close);
  }

  function renderGroupCheckboxes(selectedIds = []) {
    const groups = state.facets.group_keys || [];
    if (!groups.length) return `<div class="field-hint">No group keys created yet (use "Groups" in the top bar).</div>`;
    const sel = new Set(selectedIds);
    return `
      <div style="display:flex;flex-wrap:wrap;gap:8px">
        ${groups.map((g) => `
          <label class="chip" style="cursor:pointer;border-color:${esc(g.color)}55">
            <input type="checkbox" class="group-key-checkbox" value="${esc(g.id)}" ${sel.has(g.id) ? "checked" : ""} />
            <span class="dot" style="background:${esc(g.color)}"></span>
            ${esc(g.name)}
          </label>
        `).join("")}
      </div>
    `;
  }

  // 1. Add Paper Modal
  function openAddPaperModal(initialTab = "link") {
    let tab = initialTab;
    const renderBody = () => `
      <div class="seg-tabs" style="grid-template-columns:1fr 1fr 1fr">
        <button class="seg-tab ${tab === "link" ? "active" : ""}" data-add-tab="link">Link / DOI</button>
        <button class="seg-tab ${tab === "pdf" ? "active" : ""}" data-add-tab="pdf">Upload PDF</button>
        <button class="seg-tab ${tab === "manual" ? "active" : ""}" data-add-tab="manual">Manual</button>
      </div>

      ${tab === "link" ? `
        <form id="add-link-form">
          <div class="field">
            <label for="add-url">Publication Link, DOI, bioRxiv, or arXiv ID</label>
            <input id="add-url" class="input" type="text" required placeholder="https://doi.org/10.64898/... or 2401.12345" />
            <span class="field-hint">Automatically fetches metadata &amp; downloads open-access PDFs ephemerally for Gemini breakdown. If paywalled, metadata is saved and you can drop your local PDF next.</span>
          </div>
          <div class="field">
            <label>Assign Custom Group Keys</label>
            ${renderGroupCheckboxes()}
          </div>
          <div class="field">
            <label for="add-link-topics">Additional Topics (comma-separated)</label>
            <input id="add-link-topics" class="input" type="text" placeholder="e.g., TCR-pMHC, mRNA-LNP, pLM" />
          </div>
          <button class="btn btn-primary" style="width:100%" id="btn-submit-link" type="submit">Fetch &amp; Analyze Paper</button>
        </form>
      ` : ""}

      ${tab === "pdf" ? `
        <form id="add-pdf-form">
          <div class="field">
            <label>Local PDF File (never stored on server)</label>
            <div class="dropzone" id="pdf-dropzone">
              <input type="file" id="add-pdf-file" accept="application/pdf" style="display:none" required />
              <div id="pdf-drop-label"><strong>Click to select a PDF</strong> or drag &amp; drop here</div>
              <div class="field-hint" style="margin-top:6px">
                Ephemerally processed by Gemini API to extract deep breakdown, figures, standardized local filename, and reverse-lookup the official publication link.
              </div>
            </div>
          </div>
          <div class="field">
            <label>Assign Custom Group Keys</label>
            ${renderGroupCheckboxes()}
          </div>
          <div class="field">
            <label for="add-pdf-topics">Additional Topics (comma-separated)</label>
            <input id="add-pdf-topics" class="input" type="text" placeholder="e.g., Vaccine Design, scRNA-seq" />
          </div>
          <button class="btn btn-primary" style="width:100%" id="btn-submit-pdf" type="submit">Analyze Local PDF</button>
        </form>
      ` : ""}

      ${tab === "manual" ? `
        <form id="add-manual-form">
          <div class="field">
            <label for="man-title">Paper Title *</label>
            <input id="man-title" class="input" type="text" required />
          </div>
          <div style="display:grid;grid-template-columns:2fr 1fr;gap:10px">
            <div class="field">
              <label for="man-journal">Journal / Venue</label>
              <input id="man-journal" class="input" type="text" placeholder="Nature Biotechnology" />
            </div>
            <div class="field">
              <label for="man-year">Year</label>
              <input id="man-year" class="input" type="number" min="1900" max="2100" placeholder="2026" />
            </div>
          </div>
          <div class="field">
            <label for="man-authors">Authors (comma-separated)</label>
            <input id="man-authors" class="input" type="text" placeholder="Jane Doe, John Smith" />
          </div>
          <div class="field">
            <label for="man-insts">Institutions (semicolon-separated)</label>
            <input id="man-insts" class="input" type="text" placeholder="Stanford University; UC Berkeley" />
          </div>
          <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
            <div class="field">
              <label for="man-doi">DOI</label>
              <input id="man-doi" class="input" type="text" placeholder="10.1038/..." />
            </div>
            <div class="field">
              <label for="man-url">Publication URL</label>
              <input id="man-url" class="input" type="url" placeholder="https://..." />
            </div>
          </div>
          <div class="field">
            <label for="man-topics">Topics (comma-separated)</label>
            <input id="man-topics" class="input" type="text" placeholder="Immunology, NGS" />
          </div>
          <div class="field">
            <label>Assign Custom Group Keys</label>
            ${renderGroupCheckboxes()}
          </div>
          <button class="btn btn-primary" style="width:100%" type="submit">Save Paper</button>
        </form>
      ` : ""}
    `;

    const mount = () => {
      showModal("Add Paper", renderBody(), (close) => {
        document.querySelectorAll("[data-add-tab]").forEach((b) => {
          b.addEventListener("click", () => {
            tab = b.dataset.addTab;
            mount();
          });
        });

        const getSelectedGroups = () =>
          Array.from(document.querySelectorAll(".group-key-checkbox:checked")).map((el) => el.value);
        const parseCsv = (val) => val.split(",").map((s) => s.trim()).filter(Boolean);

        // Link submit
        document.getElementById("add-link-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const btn = document.getElementById("btn-submit-link");
          btn.disabled = true;
          btn.innerHTML = `<span class="spinner spinner-sm"></span> Resolving metadata &amp; attempting open-access breakdown…`;
          try {
            const data = await api("/api/papers/ingest/link", {
              method: "POST",
              body: {
                url_or_id: document.getElementById("add-url").value,
                group_key_ids: getSelectedGroups(),
                topics: parseCsv(document.getElementById("add-link-topics").value),
              },
            });
            close();
            toast(
              data.paper.ingestion_status === "ready"
                ? "Paper added with full Gemini breakdown & figures!"
                : "Metadata saved — upload local PDF inside to generate breakdown.",
              "success"
            );
            await loadLibrary();
            await openPaper(data.paper.id);
          } catch (err) {
            toast(err.message, "error");
            btn.disabled = false;
            btn.textContent = "Fetch & Analyze Paper";
          }
        });

        // PDF dropzone & submit
        const dropzone = document.getElementById("pdf-dropzone");
        const fileInput = document.getElementById("add-pdf-file");
        const dropLabel = document.getElementById("pdf-drop-label");
        if (dropzone && fileInput) {
          dropzone.addEventListener("click", () => fileInput.click());
          dropzone.addEventListener("dragover", (e) => { e.preventDefault(); dropzone.classList.add("dragover"); });
          dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
          dropzone.addEventListener("drop", (e) => {
            e.preventDefault();
            dropzone.classList.remove("dragover");
            if (e.dataTransfer.files?.[0]) {
              fileInput.files = e.dataTransfer.files;
              dropLabel.innerHTML = `Selected: <strong>${esc(e.dataTransfer.files[0].name)}</strong>`;
            }
          });
          fileInput.addEventListener("change", () => {
            if (fileInput.files?.[0]) {
              dropLabel.innerHTML = `Selected: <strong>${esc(fileInput.files[0].name)}</strong>`;
            }
          });
        }

        document.getElementById("add-pdf-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          const file = fileInput?.files?.[0];
          if (!file) { toast("Please select a PDF file", "error"); return; }
          const btn = document.getElementById("btn-submit-pdf");
          btn.disabled = true;
          btn.innerHTML = `<span class="spinner spinner-sm"></span> Running Gemini breakdown, link lookup &amp; figure extraction…`;
          try {
            const fd = new FormData();
            fd.append("file", file);
            fd.append("group_key_ids_json", JSON.stringify(getSelectedGroups()));
            fd.append("topics_json", JSON.stringify(parseCsv(document.getElementById("add-pdf-topics").value)));
            const data = await api("/api/papers/ingest/pdf", { method: "POST", body: fd });
            close();
            toast("Breakdown ready & official link resolved! Raw PDF discarded.", "success");
            await loadLibrary();
            await openPaper(data.paper.id);
          } catch (err) {
            toast(err.message, "error");
            btn.disabled = false;
            btn.textContent = "Analyze Local PDF";
          }
        });

        // Manual submit
        document.getElementById("add-manual-form")?.addEventListener("submit", async (e) => {
          e.preventDefault();
          try {
            const insts = document.getElementById("man-insts").value.split(";").map((s) => s.trim()).filter(Boolean);
            const authors = parseCsv(document.getElementById("man-authors").value).map((name) => ({
              name,
              institutions: [],
              is_corresponding: false,
            }));
            const yrVal = document.getElementById("man-year").value;
            const data = await api("/api/papers/manual", {
              method: "POST",
              body: {
                title: document.getElementById("man-title").value,
                journal: document.getElementById("man-journal").value || null,
                published_year: yrVal ? parseInt(yrVal, 10) : null,
                authors,
                institutions: insts,
                doi: document.getElementById("man-doi").value || null,
                publication_url: document.getElementById("man-url").value || null,
                topics: parseCsv(document.getElementById("man-topics").value),
                group_key_ids: getSelectedGroups(),
              },
            });
            close();
            toast("Paper added", "success");
            await loadLibrary();
            await openPaper(data.paper.id);
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    };
    mount();
  }

  // 2. Manage Custom Group Keys Modal
  async function openGroupsModal() {
    const data = await api("/api/groups");
    const groups = data.groups || [];
    const bodyHtml = `
      <form id="create-group-form" style="margin-bottom:18px;padding-bottom:16px;border-bottom:1px solid var(--border)">
        <div class="field">
          <label for="grp-name">New Custom Group Key (Project Name or Research Interest)</label>
          <input id="grp-name" class="input" type="text" required placeholder="e.g., TCR_Deorphanization or pLM_Vaccines" />
        </div>
        <div class="field">
          <label for="grp-desc">Description (optional)</label>
          <input id="grp-desc" class="input" type="text" placeholder="Papers for Q3 vaccine design sprint" />
        </div>
        <div class="field">
          <label>Badge Color</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${GROUP_COLORS.map((c, idx) => `
              <label style="cursor:pointer;display:inline-flex;align-items:center;gap:4px">
                <input type="radio" name="grp-color" value="${c}" ${idx === 0 ? "checked" : ""} />
                <span class="dot" style="width:16px;height:16px;background:${c}"></span>
              </label>
            `).join("")}
          </div>
        </div>
        <button class="btn btn-primary btn-sm" type="submit">+ Create Group Key</button>
      </form>

      <h3 style="margin:0 0 10px;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Existing Group Keys (${groups.length})</h3>
      ${groups.length === 0 ? `<p class="field-hint">No group keys yet.</p>` : `
        <div style="display:flex;flex-direction:column;gap:8px">
          ${groups.map((g) => `
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px;padding:10px 12px;border:1px solid var(--border);border-radius:10px">
              <div>
                <div style="display:flex;align-items:center;gap:8px;font-weight:600">
                  <span class="dot" style="background:${esc(g.color)}"></span>
                  <span>${esc(g.name)}</span>
                  <span class="count-badge">${g.paper_count || 0} papers</span>
                </div>
                <div class="field-hint">${esc(g.description || "No description")} · Created by ${esc(g.created_by_name)}</div>
              </div>
              ${(g.created_by === state.user.id || state.user.role === "admin") ? `
                <div style="display:flex;gap:4px">
                  <button class="btn btn-ghost btn-xs" data-edit-group="${esc(g.id)}">Edit</button>
                  <button class="btn btn-ghost btn-xs" style="color:var(--danger)" data-del-group="${esc(g.id)}">Delete</button>
                </div>
              ` : ""}
            </div>
          `).join("")}
        </div>
      `}
    `;

    showModal("Custom Project / Interest Group Keys", bodyHtml, () => {
      document.getElementById("create-group-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const color = document.querySelector("input[name='grp-color']:checked")?.value || "#4f46e5";
          await api("/api/groups", {
            method: "POST",
            body: {
              name: document.getElementById("grp-name").value,
              description: document.getElementById("grp-desc").value,
              color,
            },
          });
          toast("Group key created!", "success");
          await loadLibrary();
          render();
          openGroupsModal();
        } catch (err) {
          toast(err.message, "error");
        }
      });

      document.querySelectorAll("[data-edit-group]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const grp = groups.find((g) => g.id === btn.dataset.editGroup);
          if (grp) openEditGroupModal(grp, true);
        });
      });

      document.querySelectorAll("[data-del-group]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Delete this group key?")) return;
          try {
            await api(`/api/groups/${btn.dataset.delGroup}`, { method: "DELETE" });
            toast("Group key deleted", "success");
            await loadLibrary();
            render();
            openGroupsModal();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    });
  }

  // 2b. Edit Custom Group Key Modal
  function openEditGroupModal(group, reopenManage = false) {
    const bodyHtml = `
      <form id="edit-group-form">
        <div class="field">
          <label for="eg-name">Group Key Name</label>
          <input id="eg-name" class="input" type="text" required value="${esc(group.name)}" />
        </div>
        <div class="field">
          <label for="eg-desc">Description</label>
          <input id="eg-desc" class="input" type="text" value="${esc(group.description || "")}" />
        </div>
        <div class="field">
          <label>Badge Color</label>
          <div style="display:flex;gap:8px;flex-wrap:wrap">
            ${GROUP_COLORS.map((c) => `
              <label style="cursor:pointer;display:inline-flex;align-items:center;gap:4px">
                <input type="radio" name="eg-color" value="${c}" ${group.color === c ? "checked" : ""} />
                <span class="dot" style="width:16px;height:16px;background:${c}"></span>
              </label>
            `).join("")}
          </div>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:14px">
          <button type="button" class="btn btn-sm" id="btn-cancel-eg">Cancel</button>
          <button type="submit" class="btn btn-primary btn-sm">Save Changes</button>
        </div>
      </form>
    `;
    showModal(`Edit Group Key: ${group.name}`, bodyHtml, (close) => {
      document.getElementById("btn-cancel-eg")?.addEventListener("click", () => {
        close();
        if (reopenManage) openGroupsModal();
      });
      document.getElementById("edit-group-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const color = document.querySelector("input[name='eg-color']:checked")?.value || group.color;
          await api(`/api/groups/${group.id}`, {
            method: "PATCH",
            body: {
              name: document.getElementById("eg-name").value,
              description: document.getElementById("eg-desc").value,
              color,
            },
          });
          close();
          toast("Group key updated", "success");
          await loadLibrary();
          if (state.currentPaper) {
            await refreshCurrentPaper();
          } else {
            render();
          }
          if (reopenManage) openGroupsModal();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // Paragraph-level Mark Read enhancer (runs after KaTeX & highlights so math/highlights stay intact)
  function enhanceParagraphReadCheckboxes(rootEl, paper) {
    const readSet = new Set(paper.read_blocks || []);
    const tabPrefix = state.detailTab;
    const allKeys = [];

    const mdBodies = rootEl.querySelectorAll(".section-card .md-body, .figure-block .md-body");
    mdBodies.forEach((box, secIdx) => {
      let paraIdx = 0;

      const wrapElement = (el, isListItem) => {
        const key = `${tabPrefix}:s${secIdx}:p${paraIdx++}`;
        allKeys.push(key);
        const isRead = readSet.has(key);

        const row = document.createElement(isListItem ? "li" : "div");
        row.className = `readable-row${isRead ? " is-read" : ""}`;
        row.dataset.readKey = key;

        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "read-toggle-btn";
        btn.title = isRead ? "Mark paragraph as unread" : "Mark paragraph as read";
        btn.setAttribute("aria-pressed", String(isRead));
        btn.textContent = "✓";

        const contentWrap = document.createElement("div");
        contentWrap.className = "readable-content";

        if (isListItem) {
          while (el.firstChild) contentWrap.appendChild(el.firstChild);
        } else {
          el.parentNode.insertBefore(row, el);
          contentWrap.appendChild(el);
        }

        row.appendChild(btn);
        row.appendChild(contentWrap);
        if (isListItem) {
          el.parentNode.replaceChild(row, el);
        }

        btn.addEventListener("click", async (e) => {
          e.stopPropagation();
          const nextRead = !row.classList.contains("is-read");
          row.classList.toggle("is-read", nextRead);
          btn.setAttribute("aria-pressed", String(nextRead));
          btn.title = nextRead ? "Mark paragraph as unread" : "Mark paragraph as read";
          if (nextRead) readSet.add(key);
          else readSet.delete(key);
          updateReadProgressBar();

          try {
            const res = await api(`/api/papers/${paper.id}/read-blocks/toggle`, {
              method: "POST",
              body: { block_key: key, read: nextRead },
            });
            paper.read_blocks = res.read_blocks || [];
          } catch (err) {
            // Rollback on error
            row.classList.toggle("is-read", !nextRead);
            if (!nextRead) readSet.add(key);
            else readSet.delete(key);
            updateReadProgressBar();
            toast(err.message, "error");
          }
        });
      };

      const directChildren = Array.from(box.children);
      for (const child of directChildren) {
        if (child.tagName === "P" || child.tagName === "BLOCKQUOTE") {
          wrapElement(child, false);
        } else if (child.tagName === "UL" || child.tagName === "OL") {
          child.classList.add("readable-list");
          Array.from(child.children)
            .filter((li) => li.tagName === "LI")
            .forEach((li) => wrapElement(li, true));
        }
      }
    });

    const slot = rootEl.querySelector("#tab-read-progress-slot");
    function updateReadProgressBar() {
      if (!slot || allKeys.length === 0) return;
      const done = allKeys.filter((k) => readSet.has(k)).length;
      const pct = Math.round((done / allKeys.length) * 100);
      slot.innerHTML = `
        <div class="read-progress-bar-wrap">
          <div class="read-progress-top">
            <span>Reading progress (${tabPrefix === "summary" ? "Summary & Methods" : "Figures & Tables"}): <strong>${done} / ${allKeys.length}</strong> paragraphs (${pct}%)</span>
            <div style="display:flex;gap:6px">
              ${done < allKeys.length ? `<button type="button" class="btn btn-ghost btn-xs" id="btn-mark-tab-read">Mark all read</button>` : ""}
              ${done > 0 ? `<button type="button" class="btn btn-ghost btn-xs" id="btn-mark-tab-unread">Reset</button>` : ""}
            </div>
          </div>
          <div class="read-progress-track">
            <div class="read-progress-fill" style="width:${pct}%"></div>
          </div>
        </div>
      `;
      slot.querySelector("#btn-mark-tab-read")?.addEventListener("click", async () => {
        try {
          const res = await api(`/api/papers/${paper.id}/read-blocks/bulk`, {
            method: "POST",
            body: { block_keys: allKeys, read: true },
          });
          paper.read_blocks = res.read_blocks || [];
          allKeys.forEach((k) => readSet.add(k));
          rootEl.querySelectorAll(".readable-row").forEach((r) => r.classList.add("is-read"));
          updateReadProgressBar();
        } catch (err) {
          toast(err.message, "error");
        }
      });
      slot.querySelector("#btn-mark-tab-unread")?.addEventListener("click", async () => {
        try {
          const res = await api(`/api/papers/${paper.id}/read-blocks/bulk`, {
            method: "POST",
            body: { block_keys: allKeys, read: false },
          });
          paper.read_blocks = res.read_blocks || [];
          allKeys.forEach((k) => readSet.delete(k));
          rootEl.querySelectorAll(".readable-row").forEach((r) => r.classList.remove("is-read"));
          updateReadProgressBar();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    }

    updateReadProgressBar();
  }

  // Highlighting interactions (floating selection toolbar + clicking existing marks)
  function removeHighlightToolbar() {
    document.getElementById("hl-floating-toolbar")?.remove();
  }

  function bindHighlightMarkClicks(rootEl) {
    rootEl.querySelectorAll("mark.hl-mark[data-hl-id]").forEach((mark) => {
      mark.addEventListener("click", async (e) => {
        e.stopPropagation();
        const hlId = mark.dataset.hlId;
        const hl = (state.currentPaper?.highlights || []).find((h) => h.id === hlId);
        if (!hl) return;
        if (!hl.can_delete) {
          toast(`Highlighted by ${hl.author_name}`, "info");
          return;
        }
        if (confirm(`Remove highlight by ${hl.author_name}?\n\n"${hl.quote.slice(0, 120)}"`)) {
          try {
            await api(`/api/highlights/${hlId}`, { method: "DELETE" });
            toast("Highlight removed", "success");
            await refreshCurrentPaper();
          } catch (err) {
            toast(err.message, "error");
          }
        }
      });
    });
  }

  function detectSelectionSectionRef(anchorEl) {
    const ddCard = anchorEl?.closest?.(".dd-card");
    if (ddCard && ddCard.dataset.ddId) {
      return `Deep Dive ${ddCard.dataset.ddId}`.slice(0, 78);
    }
    const figCard = anchorEl?.closest?.(".figure-card");
    if (figCard) {
      const figTitle = figCard.querySelector(".figure-card-head h3")?.textContent?.trim() || "";
      const figId = figTitle.split(":")[0].trim();
      if (figId) return figId.slice(0, 78);
    }
    const fieldWrap = anchorEl?.closest?.(".editable-field-wrap");
    if (fieldWrap) {
      const h = fieldWrap.querySelector(".editable-field-head h3, .editable-field-head .figure-block-title")?.textContent?.trim();
      if (h) return h.slice(0, 78);
    }
    const secCard = anchorEl?.closest?.(".section-card");
    if (secCard) {
      const h2 = secCard.querySelector("h2")?.textContent?.trim();
      if (h2) return h2.slice(0, 78);
    }
    if (state.detailTab === "deep_dives") return "Deep Dives";
    return state.detailTab === "figures" ? "Figures" : "Summary";
  }

  function bindTextCommentClicks(rootEl) {
    rootEl.querySelectorAll(".text-comment-anchor[data-comment-quote]").forEach((el) => {
      el.addEventListener("click", (e) => {
        const selText = window.getSelection()?.toString().trim() || "";
        if (selText.length > 0) return; // Allow user to select/highlight text inside commented spans
        e.stopPropagation();
        openTextCommentThreadModal(el.dataset.commentQuote);
      });
    });
  }

  function openNewTextCommentModal(quote, sectionRef) {
    const bodyHtml = `
      <form id="new-text-comment-form">
        <div class="comment-quote-box">
          <strong>Selected Text · ${esc(sectionRef)}</strong>
          “${esc(quote)}”
        </div>
        <div class="field">
          <label for="tc-body">Your Comment (visible to all team members · attributed to ${esc(state.user.display_name)})</label>
          <textarea id="tc-body" class="textarea" rows="4" required placeholder="Ask a question, share an insight, or critique this passage… (supports Markdown &amp; LaTeX)"></textarea>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px">
          <button type="button" class="btn btn-sm" id="btn-cancel-tc">Cancel</button>
          <button type="submit" class="btn btn-primary btn-sm">Post Comment</button>
        </div>
      </form>
    `;
    showModal("Comment on Text", bodyHtml, (close) => {
      document.getElementById("btn-cancel-tc")?.addEventListener("click", close);
      const ta = document.getElementById("tc-body");
      if (ta) ta.focus();
      document.getElementById("new-text-comment-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          await api(`/api/papers/${state.currentPaper.id}/comments`, {
            method: "POST",
            body: {
              section_ref: sectionRef,
              quote,
              body_md: ta.value,
            },
          });
          close();
          toast("Comment posted on text", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  function openTextCommentThreadModal(quoteKey) {
    const paper = state.currentPaper;
    if (!paper) return;
    const { groups, byParent } = getTextCommentGroups(paper.comments || []);
    const group = groups.find((g) => g.quote === quoteKey);
    if (!group) return;

    const renderModalThread = (items, depth = 0) =>
      items.map((c) => {
        const children = byParent.get(c.id) || [];
        return `
          <div class="${depth === 0 ? "comment-card" : "comment-reply-card"}" style="margin-bottom:8px">
            <div class="comment-head">
              <div class="author-meta">
                <span class="avatar">${esc(initials(c.author_name))}</span>
                <span class="author-name">${esc(c.author_name)}</span>
                <span class="timestamp">${formatDate(c.created_at)}</span>
              </div>
              <div style="display:flex;align-items:center;gap:6px">
                <button type="button" class="btn btn-ghost btn-xs" data-modal-reply-target="${esc(c.id)}" data-modal-reply-author="${esc(c.author_name)}">Reply</button>
                ${c.can_delete ? `<button type="button" class="btn btn-ghost btn-xs" style="color:var(--danger)" data-modal-delete-comment="${esc(c.id)}">Delete</button>` : ""}
              </div>
            </div>
            <div class="md-body">${renderMd(c.body_md)}</div>
            ${children.length ? `<div class="comment-replies">${renderModalThread(children, depth + 1)}</div>` : ""}
          </div>
        `;
      }).join("");

    const defaultParent = group.roots[group.roots.length - 1];
    const bodyHtml = `
      <div class="comment-quote-box">
        <strong>Quoted Text · ${esc(group.section_ref)}</strong>
        “${esc(group.quote)}”
      </div>
      <div id="tc-thread-list" style="margin-bottom:14px">
        ${renderModalThread(group.roots, 0)}
      </div>
      <form id="tc-modal-reply-form" style="padding-top:12px;border-top:1px solid var(--border)">
        <input type="hidden" id="tc-reply-parent-id" value="${esc(defaultParent.id)}" />
        <div class="field" style="margin-bottom:8px">
          <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px">
            <label for="tc-reply-body" id="tc-reply-label" style="margin:0">
              Reply to <strong>${esc(defaultParent.author_name)}</strong> (visible to all users)
            </label>
            <button type="button" class="btn btn-ghost btn-xs" id="btn-tc-new-root" title="Start a separate comment on this same passage">+ New comment on quote</button>
          </div>
          <textarea id="tc-reply-body" class="textarea" rows="3" required placeholder="Write a reply… (supports Markdown &amp; LaTeX)"></textarea>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px">
          <button type="button" class="btn btn-ghost btn-xs" id="btn-tc-go-discuss">View all in Discussion tab →</button>
          <button type="submit" class="btn btn-primary btn-sm" id="btn-tc-submit">Post Reply</button>
        </div>
      </form>
    `;

    showModal(`Comments on Text (${group.totalCount})`, bodyHtml, (close) => {
      const modalRoot = document.getElementById("modal-root");
      typesetMath(modalRoot);

      const parentInput = document.getElementById("tc-reply-parent-id");
      const labelEl = document.getElementById("tc-reply-label");
      const submitBtn = document.getElementById("btn-tc-submit");
      const bodyTa = document.getElementById("tc-reply-body");

      modalRoot.querySelectorAll("[data-modal-reply-target]").forEach((btn) => {
        btn.addEventListener("click", () => {
          parentInput.value = btn.dataset.modalReplyTarget;
          labelEl.innerHTML = `Reply to <strong>${esc(btn.dataset.modalReplyAuthor)}</strong> (visible to all users)`;
          submitBtn.textContent = "Post Reply";
          bodyTa?.focus();
        });
      });

      document.getElementById("btn-tc-new-root")?.addEventListener("click", () => {
        parentInput.value = "";
        labelEl.innerHTML = `New comment on this text (attributed to <strong>${esc(state.user.display_name)}</strong>)`;
        submitBtn.textContent = "Post Comment";
        bodyTa?.focus();
      });

      document.getElementById("btn-tc-go-discuss")?.addEventListener("click", () => {
        close();
        state.detailTab = "discuss";
        render();
      });

      modalRoot.querySelectorAll("[data-modal-delete-comment]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          if (!confirm("Delete this comment (and any replies)?")) return;
          try {
            await api(`/api/comments/${btn.dataset.modalDeleteComment}`, { method: "DELETE" });
            toast("Comment deleted", "success");
            await refreshCurrentPaper();
            const updated = getTextCommentGroups(state.currentPaper?.comments || []).groups.find((g) => g.quote === quoteKey);
            if (updated) openTextCommentThreadModal(quoteKey);
            else close();
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });

      document.getElementById("tc-modal-reply-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const pid = parentInput.value.trim() || null;
        try {
          await api(`/api/papers/${state.currentPaper.id}/comments`, {
            method: "POST",
            body: pid
              ? { parent_id: pid, body_md: bodyTa.value }
              : { section_ref: group.section_ref, quote: group.quote, body_md: bodyTa.value },
          });
          toast(pid ? "Reply posted" : "Comment posted", "success");
          await refreshCurrentPaper();
          openTextCommentThreadModal(quoteKey);
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  document.addEventListener("mouseup", (e) => {
    if (e.target.closest?.("#hl-floating-toolbar")) return;
    removeHighlightToolbar();
    if (!state.user || state.view !== "detail" || !state.currentPaper) return;
    if (!["summary", "figures", "deep_dives"].includes(state.detailTab)) return;

    const sel = window.getSelection();
    if (!sel || sel.isCollapsed) return;
    const quote = sel.toString().replace(/\s+/g, " ").trim();
    if (quote.length < 3 || quote.length > 1500) return;

    const anchorEl = sel.anchorNode?.nodeType === 1 ? sel.anchorNode : sel.anchorNode?.parentElement;
    if (!anchorEl || !anchorEl.closest(".md-body")) return;
    const sectionRef = detectSelectionSectionRef(anchorEl);

    const rect = sel.getRangeAt(0).getBoundingClientRect();
    if (!rect || (rect.width === 0 && rect.height === 0)) return;

    const bar = document.createElement("div");
    bar.id = "hl-floating-toolbar";
    bar.className = "hl-toolbar";
    bar.style.left = `${Math.max(140, Math.min(window.innerWidth - 140, rect.left + rect.width / 2))}px`;
    bar.style.top = `${Math.max(46, rect.top - 10)}px`;
    bar.innerHTML = `
      <span>Highlight:</span>
      <button type="button" class="hl-swatch hl-swatch-yellow" data-hl-color="yellow" title="Yellow"></button>
      <button type="button" class="hl-swatch hl-swatch-green" data-hl-color="green" title="Green"></button>
      <button type="button" class="hl-swatch hl-swatch-blue" data-hl-color="blue" title="Blue"></button>
      <button type="button" class="hl-swatch hl-swatch-pink" data-hl-color="pink" title="Pink"></button>
      <span class="hl-toolbar-sep"></span>
      <button type="button" class="hl-comment-btn" id="btn-hl-comment" title="Add a shared team comment on this text">💬 Comment</button>
    `;
    document.body.appendChild(bar);

    bar.querySelectorAll("[data-hl-color]").forEach((btn) => {
      btn.addEventListener("mousedown", (ev) => ev.preventDefault());
      btn.addEventListener("click", async () => {
        const color = btn.dataset.hlColor;
        removeHighlightToolbar();
        try {
          await api(`/api/papers/${state.currentPaper.id}/highlights`, {
            method: "POST",
            body: {
              section_key: state.detailTab,
              quote,
              color,
            },
          });
          window.getSelection()?.removeAllRanges();
          toast("Text highlighted", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });

    const commentBtn = bar.querySelector("#btn-hl-comment");
    if (commentBtn) {
      commentBtn.addEventListener("mousedown", (ev) => ev.preventDefault());
      commentBtn.addEventListener("click", () => {
        removeHighlightToolbar();
        window.getSelection()?.removeAllRanges();
        openNewTextCommentModal(quote, sectionRef);
      });
    }
  });

  document.addEventListener("mousedown", (e) => {
    if (!e.target.closest?.("#hl-floating-toolbar")) {
      removeHighlightToolbar();
    }
  });

  // 2c. Add & Import Deep Dive Modals
  function openAddDeepDiveModal(paper, prefill = {}) {
    const existing = paper.deep_dives || [];
    const preParent = prefill.parent_id || "";
    const preChained = Array.isArray(prefill.chained_from) ? prefill.chained_from.join(", ") : "";
    const bodyHtml = `
      <form id="add-dd-form">
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div class="field">
            <label for="dd-mode">Mode</label>
            <select id="dd-mode" class="select">
              <option value="conceptual">Conceptual Deep Dive</option>
              <option value="paper_audit">Paper Evidence Audit</option>
            </select>
          </div>
          <div class="field">
            <label for="dd-parent">Nested Under (Optional)</label>
            <select id="dd-parent" class="select">
              <option value="">Top-level (new root DD-#)</option>
              ${existing.map((e) => `
                <option value="${esc(e.id)}" ${preParent === e.id ? "selected" : ""}>${esc(e.id)}: ${esc((e.question || "").slice(0, 60))}</option>
              `).join("")}
            </select>
          </div>
        </div>
        <div id="dd-verdict-wrap" class="field" style="display:none">
          <label for="dd-verdict">Audit Verdict</label>
          <select id="dd-verdict" class="select">
            <option value="">None</option>
            <option value="Explicitly Reported">Explicitly Reported</option>
            <option value="Partially Reported">Partially Reported</option>
            <option value="Inferred from Figures / Data / Code">Inferred from Figures / Data / Code</option>
            <option value="Not Mentioned in Paper">Not Mentioned in Paper</option>
          </select>
        </div>
        <div class="field">
          <label for="dd-question">Question</label>
          <input id="dd-question" class="input" type="text" required value="${esc(prefill.question || "")}" placeholder="e.g., How well does TCR-pMHC affinity translate to NFAT signaling?" />
        </div>
        <div class="field">
          <label for="dd-answer">Answer (supports Markdown, tables &amp; LaTeX $...$)</label>
          <textarea id="dd-answer" class="textarea" rows="6" required placeholder="Write a rigorous technical answer…"></textarea>
        </div>
        <div class="field">
          <label for="dd-connection">Connection to This Paper (Optional)</label>
          <textarea id="dd-connection" class="textarea" rows="2" placeholder="How this connects back to the paper's specific figures, assays, or constructs…"></textarea>
        </div>
        <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px">
          <div class="field">
            <label for="dd-chained">Chained From IDs (comma-separated)</label>
            <input id="dd-chained" class="input" type="text" value="${esc(preChained)}" placeholder="e.g., DD-1, DD-1.1" />
          </div>
          <div class="field">
            <label for="dd-anchors">Topic / Section Tags (comma-separated)</label>
            <input id="dd-anchors" class="input" type="text" placeholder="e.g., Figure 2a-b, NFAT Signaling" />
          </div>
        </div>
        <div class="field">
          <label for="dd-refs">Primary Literature References (one per line, optional)</label>
          <textarea id="dd-refs" class="textarea" rows="2" placeholder="Author et al. Title. Journal (Year)."></textarea>
        </div>
        <div style="display:flex;justify-content:flex-end;gap:8px;margin-top:12px">
          <button type="button" class="btn btn-sm" id="btn-cancel-dd">Cancel</button>
          <button type="submit" class="btn btn-primary btn-sm">Save Deep Dive</button>
        </div>
      </form>
    `;
    showModal(preParent ? `Add Sub-question under ${preParent}` : "Add Deep Dive", bodyHtml, (close) => {
      document.getElementById("btn-cancel-dd")?.addEventListener("click", close);
      const modeSel = document.getElementById("dd-mode");
      const verdictWrap = document.getElementById("dd-verdict-wrap");
      modeSel?.addEventListener("change", () => {
        verdictWrap.style.display = modeSel.value === "paper_audit" ? "" : "none";
      });
      document.getElementById("add-dd-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const chained = document.getElementById("dd-chained").value.split(",").map((s) => s.trim()).filter(Boolean);
          const anchors = document.getElementById("dd-anchors").value.split(",").map((s) => s.trim()).filter(Boolean);
          const refs = document.getElementById("dd-refs").value.split("\n").map((s) => s.trim()).filter(Boolean);
          await api(`/api/papers/${paper.id}/deep-dives`, {
            method: "POST",
            body: {
              mode: modeSel.value,
              parent_id: document.getElementById("dd-parent").value || null,
              verdict: modeSel.value === "paper_audit" ? (document.getElementById("dd-verdict").value || null) : null,
              question: document.getElementById("dd-question").value,
              answer: document.getElementById("dd-answer").value,
              paper_connection: document.getElementById("dd-connection").value || null,
              chained_from: chained,
              anchor_sections: anchors,
              references: refs,
            },
          });
          close();
          toast("Deep dive saved", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  function openImportDeepDivesModal(paper) {
    const bodyHtml = `
      <form id="import-dd-form">
        <div class="field">
          <label for="dd-import-json">Paste <code>deep_dives.json</code> content (or an array of entries)</label>
          <textarea id="dd-import-json" class="textarea" rows="8" required placeholder='{"entries": [{"id": "DD-1", "mode": "conceptual", "question": "...", "answer": "..."}]}'></textarea>
        </div>
        <label style="display:inline-flex;align-items:center;gap:7px;font-size:13px;margin-bottom:12px;cursor:pointer">
          <input id="dd-import-merge" type="checkbox" checked />
          Merge with existing deep dives (uncheck to replace all)
        </label>
        <div style="display:flex;justify-content:flex-end;gap:8px">
          <button type="button" class="btn btn-sm" id="btn-cancel-dd-import">Cancel</button>
          <button type="submit" class="btn btn-primary btn-sm">Import Deep Dives</button>
        </div>
      </form>
    `;
    showModal("Import Deep Dives JSON", bodyHtml, (close) => {
      document.getElementById("btn-cancel-dd-import")?.addEventListener("click", close);
      document.getElementById("import-dd-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const parsed = JSON.parse(document.getElementById("dd-import-json").value);
          const entries = Array.isArray(parsed) ? parsed : (parsed.entries || []);
          await api(`/api/papers/${paper.id}/deep-dives/import`, {
            method: "POST",
            body: {
              entries,
              merge: document.getElementById("dd-import-merge").checked,
            },
          });
          close();
          toast("Deep dives imported", "success");
          await refreshCurrentPaper();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // 3. Assign Groups to Paper Modal
  function openAssignGroupsModal(paper) {
    const selectedIds = (paper.group_keys || []).map((g) => g.id);
    const bodyHtml = `
      <form id="assign-groups-form">
        <div class="field">
          <label>Select Custom Group Keys for this Paper</label>
          ${renderGroupCheckboxes(selectedIds)}
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center;margin-top:16px">
          <button type="button" class="btn btn-sm" id="btn-open-manage-from-assign">+ Create New Group Key</button>
          <button type="submit" class="btn btn-primary btn-sm">Save Group Keys</button>
        </div>
      </form>
    `;
    showModal("Assign Group Keys", bodyHtml, (close) => {
      document.getElementById("btn-open-manage-from-assign")?.addEventListener("click", () => {
        close();
        openGroupsModal();
      });
      document.getElementById("assign-groups-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const ids = Array.from(document.querySelectorAll(".group-key-checkbox:checked")).map((el) => el.value);
        try {
          const data = await api(`/api/papers/${paper.id}`, {
            method: "PATCH",
            body: { group_key_ids: ids },
          });
          state.currentPaper = data.paper;
          close();
          toast("Group keys updated", "success");
          await loadLibrary();
          render();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // 4. Edit Paper Metadata Modal
  function openEditPaperModal(paper) {
    const bodyHtml = `
      <form id="edit-paper-form">
        <div class="field">
          <label>Title</label>
          <input id="ep-title" class="input" type="text" value="${esc(paper.title)}" required />
        </div>
        <div style="display:grid;grid-template-columns:2fr 1fr;gap:10px">
          <div class="field">
            <label>Journal / Venue</label>
            <input id="ep-journal" class="input" type="text" value="${esc(paper.journal || "")}" />
          </div>
          <div class="field">
            <label>Year</label>
            <input id="ep-year" class="input" type="number" value="${esc(paper.published_year || "")}" />
          </div>
        </div>
        <div class="field">
          <label>DOI</label>
          <input id="ep-doi" class="input" type="text" value="${esc(paper.doi || "")}" />
        </div>
        <div class="field">
          <label>Official Publication URL</label>
          <input id="ep-url" class="input" type="url" value="${esc(paper.publication_url || "")}" />
        </div>
        <div class="field">
          <label>Topics (comma-separated)</label>
          <input id="ep-topics" class="input" type="text" value="${esc((paper.topics || []).join(", "))}" />
        </div>
        <div class="field">
          <label>Institutions (semicolon-separated)</label>
          <input id="ep-insts" class="input" type="text" value="${esc((paper.institutions || []).join("; "))}" />
        </div>
        <button class="btn btn-primary" style="width:100%" type="submit">Save Metadata</button>
      </form>
    `;
    showModal("Edit Paper Metadata", bodyHtml, (close) => {
      document.getElementById("edit-paper-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const yr = document.getElementById("ep-year").value;
          const data = await api(`/api/papers/${paper.id}`, {
            method: "PATCH",
            body: {
              title: document.getElementById("ep-title").value,
              journal: document.getElementById("ep-journal").value,
              published_year: yr ? parseInt(yr, 10) : null,
              doi: document.getElementById("ep-doi").value,
              publication_url: document.getElementById("ep-url").value,
              topics: document.getElementById("ep-topics").value.split(",").map((s) => s.trim()).filter(Boolean),
              institutions: document.getElementById("ep-insts").value.split(";").map((s) => s.trim()).filter(Boolean),
            },
          });
          state.currentPaper = data.paper;
          close();
          toast("Paper metadata updated", "success");
          await loadLibrary();
          render();
        } catch (err) {
          toast(err.message, "error");
        }
      });
    });
  }

  // 5. Admin — Invites, Members & Topic/Group Sharing Permissions Modal
  async function openAdminModal(activeTab = "invites") {
    const [invData, userData, permData] = await Promise.all([
      api("/api/admin/invites"),
      api("/api/admin/users"),
      api("/api/admin/permissions"),
    ]);
    const invites = invData.invites || [];
    const users = userData.users || [];
    const members = permData.members || [];
    const groupPerms = permData.group_keys || [];
    const topicPerms = permData.topics || [];
    const restrictedCount =
      groupPerms.filter((g) => g.is_restricted).length +
      topicPerms.filter((t) => t.is_restricted).length;

    const renderPermRow = (item) => {
      const allowedSet = new Set(item.allowed_user_ids || []);
      const statusBadge = !item.is_restricted
        ? `<span class="chip chip-success">All Members</span>`
        : allowedSet.size === 0
          ? `<span class="chip chip-warn">🔒 Admin Only</span>`
          : `<span class="chip chip-primary">🔒 ${allowedSet.size} Member${allowedSet.size === 1 ? "" : "s"}</span>`;

      return `
        <details class="perm-row" data-perm-search="${esc((item.display_label || "").toLowerCase())}">
          <summary class="perm-row-head">
            <div style="display:flex;align-items:center;gap:8px;min-width:0;flex:1">
              ${item.color ? `<span class="dot" style="background:${esc(item.color)}"></span>` : ""}
              <strong style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(item.display_label)}</strong>
              <span class="field-hint">(${item.paper_count} paper${item.paper_count === 1 ? "" : "s"})</span>
            </div>
            <div style="display:flex;align-items:center;gap:6px">
              ${statusBadge}
              <span class="btn btn-ghost btn-xs">Edit ▾</span>
            </div>
          </summary>
          <form class="perm-row-form" data-scope-type="${esc(item.scope_type)}" data-scope-value="${esc(item.scope_value)}" data-display-label="${esc(item.display_label)}">
            <label style="display:flex;align-items:center;gap:8px;font-size:13px;font-weight:600;margin-bottom:10px;cursor:pointer">
              <input type="checkbox" class="perm-restrict-toggle" ${item.is_restricted ? "checked" : ""} />
              Restrict access (keep private from non-selected members)
            </label>
            <div class="perm-members-box" style="${item.is_restricted ? "" : "opacity:0.45;pointer-events:none"}">
              ${members.length === 0 ? `
                <div class="field-hint" style="margin-bottom:8px">No non-admin members registered yet. Restricting this keeps it <strong>Admin Only</strong>.</div>
              ` : `
                <div class="field-hint" style="margin-bottom:6px">Select members allowed to see papers with this ${item.scope_type === "group_key" ? "group key" : "topic"} (leave all unchecked for Admin Only):</div>
                <div class="perm-member-list">
                  ${members.map((m) => `
                    <label class="perm-member-check">
                      <input type="checkbox" class="perm-user-cb" value="${esc(m.id)}" ${allowedSet.has(m.id) ? "checked" : ""} />
                      <span><strong>${esc(m.display_name)}</strong> <span class="field-hint">(${esc(m.email)})</span></span>
                    </label>
                  `).join("")}
                </div>
              `}
            </div>
            <div style="display:flex;justify-content:flex-end;margin-top:10px">
              <button type="submit" class="btn btn-primary btn-xs">Save Permission</button>
            </div>
          </form>
        </details>
      `;
    };

    const invitesTabHtml = `
      <form id="create-invite-form" style="margin-bottom:18px;padding-bottom:16px;border-bottom:1px solid var(--border)">
        <h3 style="margin:0 0 10px;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Generate Invite Code</h3>
        <div style="display:grid;grid-template-columns:2fr 1fr 1fr;gap:8px">
          <div class="field" style="margin:0">
            <label>Label (who is this for?)</label>
            <input id="inv-label" class="input" type="text" placeholder="Lab mate / Postdoc" />
          </div>
          <div class="field" style="margin:0">
            <label>Max Uses</label>
            <input id="inv-max" class="input" type="number" min="1" max="100" value="1" />
          </div>
          <div class="field" style="margin:0">
            <label>Expires (days)</label>
            <input id="inv-days" class="input" type="number" min="1" max="365" value="30" />
          </div>
        </div>
        <button class="btn btn-primary btn-sm" style="margin-top:10px" type="submit">+ Generate Invite Code</button>
      </form>

      <h3 style="margin:0 0 8px;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Invite Codes (${invites.length})</h3>
      <div style="display:flex;flex-direction:column;gap:8px;margin-bottom:20px">
        ${invites.map((inv) => {
          const shareUrl = `${window.location.origin}/?invite=${encodeURIComponent(inv.code)}`;
          return `
            <div style="padding:10px 12px;border:1px solid var(--border);border-radius:10px;display:flex;align-items:center;justify-content:space-between;gap:8px;flex-wrap:wrap">
              <div>
                <div style="font-family:var(--font-mono);font-weight:700;font-size:13px">
                  ${esc(inv.code)}
                  <span class="chip ${inv.is_valid ? "chip-success" : "chip-warn"}" style="margin-left:6px">${esc(inv.status_reason)}</span>
                </div>
                <div class="field-hint">${esc(inv.label || "No label")} · Used ${inv.use_count}/${inv.max_uses}</div>
              </div>
              <div style="display:flex;gap:6px">
                <button class="btn btn-xs" data-copy-val="${esc(shareUrl)}">Copy Link</button>
                ${inv.is_valid ? `<button class="btn btn-xs btn-danger" data-revoke-inv="${esc(inv.id)}">Revoke</button>` : ""}
              </div>
            </div>
          `;
        }).join("") || `<div class="field-hint">No invite codes generated yet.</div>`}
      </div>

      <h3 style="margin:0 0 8px;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Registered Members (${users.length})</h3>
      <div style="display:flex;flex-direction:column;gap:6px">
        ${users.map((u) => `
          <div style="padding:8px 12px;border:1px solid var(--border);border-radius:8px;display:flex;align-items:center;justify-content:space-between;font-size:13px">
            <div>
              <strong>${esc(u.display_name)}</strong> <span class="field-hint">(${esc(u.email)})</span>
              <span class="chip" style="margin-left:6px">${esc(u.role)}</span>
            </div>
            <span class="field-hint">${u.paper_count} papers · ${u.comment_count} comments</span>
          </div>
        `).join("")}
      </div>
    `;

    const permsTabHtml = `
      <div class="field-hint" style="margin-bottom:14px;padding:10px 12px;border-radius:9px;background:var(--bg);border:1px solid var(--border)">
        By default, all invited members can view every Project/Group Key and Topic. Restrict any item below to make it <strong>Admin Only</strong> or share it with <strong>selected members only</strong>. Papers tagged with a restricted group or topic (along with their PDFs &amp; figures) are completely hidden from unauthorized users.
      </div>

      <h3 style="margin:0 0 8px;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Project / Group Key Sharing (${groupPerms.length})</h3>
      <div style="display:flex;flex-direction:column;gap:6px;margin-bottom:18px">
        ${groupPerms.map(renderPermRow).join("") || `<div class="field-hint">No group keys created yet.</div>`}
      </div>

      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:8px;flex-wrap:wrap">
        <h3 style="margin:0;font-size:13px;text-transform:uppercase;color:var(--text-subtle)">Topic Sharing (${topicPerms.length})</h3>
        <input id="perm-topic-search" class="input" type="search" placeholder="Filter topics…" style="width:220px;padding:5px 10px;font-size:12.5px" />
      </div>
      <div id="perm-topics-list" style="display:flex;flex-direction:column;gap:6px;max-height:320px;overflow-y:auto">
        ${topicPerms.map(renderPermRow).join("") || `<div class="field-hint">No topics yet.</div>`}
      </div>
    `;

    const bodyHtml = `
      <div class="seg-tabs" style="margin-bottom:16px">
        <button type="button" class="seg-tab ${activeTab === "invites" ? "active" : ""}" data-admin-tab="invites">Invites &amp; Members</button>
        <button type="button" class="seg-tab ${activeTab === "permissions" ? "active" : ""}" data-admin-tab="permissions">Sharing Permissions${restrictedCount ? ` (${restrictedCount} 🔒)` : ""}</button>
      </div>
      ${activeTab === "permissions" ? permsTabHtml : invitesTabHtml}
    `;

    showModal("Admin — Access & Sharing Permissions", bodyHtml, () => {
      document.querySelectorAll("[data-admin-tab]").forEach((btn) => {
        btn.addEventListener("click", () => openAdminModal(btn.dataset.adminTab));
      });

      document.getElementById("create-invite-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        try {
          const res = await api("/api/admin/invites", {
            method: "POST",
            body: {
              label: document.getElementById("inv-label").value,
              max_uses: parseInt(document.getElementById("inv-max").value, 10) || 1,
              expires_days: parseInt(document.getElementById("inv-days").value, 10) || 30,
            },
          });
          toast(`Invite created: ${res.invite.code}`, "success");
          openAdminModal("invites");
        } catch (err) {
          toast(err.message, "error");
        }
      });

      document.querySelectorAll("[data-copy-val]").forEach((btn) => {
        btn.addEventListener("click", () => copyText(btn.dataset.copyVal, "Invite link copied"));
      });
      document.querySelectorAll("[data-revoke-inv]").forEach((btn) => {
        btn.addEventListener("click", async () => {
          try {
            await api(`/api/admin/invites/${btn.dataset.revokeInv}/revoke`, { method: "POST" });
            toast("Invite revoked", "success");
            openAdminModal("invites");
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });

      // Permissions tab interactions
      const topicSearch = document.getElementById("perm-topic-search");
      if (topicSearch) {
        topicSearch.addEventListener("input", () => {
          const q = topicSearch.value.trim().toLowerCase();
          document.querySelectorAll("#perm-topics-list .perm-row").forEach((row) => {
            row.style.display = !q || (row.dataset.permSearch || "").includes(q) ? "" : "none";
          });
        });
      }

      document.querySelectorAll(".perm-row-form").forEach((form) => {
        const toggle = form.querySelector(".perm-restrict-toggle");
        const box = form.querySelector(".perm-members-box");
        toggle?.addEventListener("change", () => {
          if (box) {
            box.style.opacity = toggle.checked ? "1" : "0.45";
            box.style.pointerEvents = toggle.checked ? "auto" : "none";
          }
        });
        form.addEventListener("submit", async (e) => {
          e.preventDefault();
          const isRestricted = Boolean(toggle?.checked);
          const allowedIds = Array.from(form.querySelectorAll(".perm-user-cb:checked")).map((cb) => cb.value);
          try {
            await api("/api/admin/permissions", {
              method: "PUT",
              body: {
                scope_type: form.dataset.scopeType,
                scope_value: form.dataset.scopeValue,
                display_label: form.dataset.displayLabel,
                is_restricted: isRestricted,
                allowed_user_ids: isRestricted ? allowedIds : [],
              },
            });
            toast(`Updated sharing for "${form.dataset.displayLabel}"`, "success");
            await loadLibrary();
            render();
            openAdminModal("permissions");
          } catch (err) {
            toast(err.message, "error");
          }
        });
      });
    });
  }

  // 6. Account & Local CLI Sync Modal
  async function openAccountModal() {
    let token = "";
    try {
      const t = await api("/api/auth/token", { method: "POST" });
      token = t.api_token;
    } catch {
      token = "";
    }
    const cliCmd = `python scripts/local_sync.py --pdf /path/to/paper.pdf --server ${window.location.origin} --token ${token} --rename`;

    const bodyHtml = `
      <div style="margin-bottom:16px">
        <div style="font-weight:700;font-size:16px">${esc(state.user.display_name)}</div>
        <div class="field-hint">${esc(state.user.email)} · Role: <strong>${esc(state.user.role)}</strong></div>
        <div class="field-hint" style="margin-top:4px">
          Gemini API: <strong>${state.geminiConfigured ? "Configured" : "Not set (set GEMINI_API_KEY in .env)"}</strong> ·
          Figure Storage: <strong>${esc(state.storageMode)}</strong>
        </div>
      </div>

      <div style="padding:12px;border:1px solid var(--border);border-radius:10px;background:var(--bg);margin-bottom:16px">
        <div class="meta-box-label">Local PDF Sync &amp; Rename CLI Token</div>
        <div class="filename-pill" style="margin-bottom:8px">
          <span id="cli-token-val">${esc(token)}</span>
          <button class="btn btn-ghost btn-xs" id="btn-copy-token">Copy</button>
          <button class="btn btn-ghost btn-xs" id="btn-rotate-token">Rotate</button>
        </div>
        <div class="meta-box-label">Example Local Sync Command (PDF stays strictly on your computer)</div>
        <div class="filename-pill">
          <span id="cli-cmd-val">${esc(cliCmd)}</span>
          <button class="btn btn-ghost btn-xs" id="btn-copy-cmd">Copy</button>
        </div>
      </div>

      <button class="btn btn-danger" style="width:100%" id="btn-sign-out">Sign Out</button>
    `;

    showModal("Account & Local CLI Sync", bodyHtml, (close) => {
      document.getElementById("btn-copy-token")?.addEventListener("click", () => {
        copyText(document.getElementById("cli-token-val").textContent, "API token copied");
      });
      document.getElementById("btn-copy-cmd")?.addEventListener("click", () => {
        copyText(document.getElementById("cli-cmd-val").textContent, "CLI command copied");
      });
      document.getElementById("btn-rotate-token")?.addEventListener("click", async () => {
        const res = await api("/api/auth/token?rotate=true", { method: "POST" });
        toast("API token rotated", "success");
        openAccountModal();
      });
      document.getElementById("btn-sign-out")?.addEventListener("click", async () => {
        await api("/api/auth/logout", { method: "POST" });
        close();
        state.user = null;
        state.currentPaper = null;
        state.view = "library";
        toast("Signed out", "success");
        render();
      });
    });
  }

  // ---------- Bootstrap ----------

  applyTheme();
  const urlParams = new URLSearchParams(window.location.search);
  const invParam = urlParams.get("invite");
  if (invParam) {
    state.authTab = "register";
    state.prefillInvite = invParam;
  }

  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }

  loadMe().catch((err) => {
    document.getElementById("app").innerHTML = `
      <div class="boot-loader">
        <p style="color:var(--danger)">Failed to connect to PaperTrack server: ${esc(err.message)}</p>
      </div>
    `;
  });
})();
