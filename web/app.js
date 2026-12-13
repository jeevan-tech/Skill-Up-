/* Skill Up — single-page client. Vanilla JS, no build step, no third-party scripts.
 * Every value that came from the server or the user is passed through esc() before it touches HTML.
 */
(() => {
  "use strict";

  const AXIS_SHORT = { problem: "Problem", code: "Coding", bigo: "Big-O", system: "System", comms: "Comms", ai: "AI/Data" };
  const AXES = Object.keys(AXIS_SHORT);
  const TRACKS = {
    backend: "Backend SWE", frontend: "Frontend SWE", fullstack: "Full-Stack SWE", devops: "Cloud / DevOps / SRE",
    dataai: "Data / AI Engineering", appsec: "Cybersecurity / AppSec", support: "Staff Support / Enterprise SaaS", qa: "QA / SDET",
  };
  const TIERS = [["FAANG", "FAANG / Big Tech"], ["HIGH_GROWTH", "High-Growth Product"], ["ENTERPRISE_IT", "Global IT / Enterprise"]];
  const LEVELS = ["Junior", "Mid", "Senior", "Staff"];
  const MAX_UPLOAD = 3 * 1024 * 1024;

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const options = (pairs, selected) => pairs.map(([value, label]) =>
    `<option value="${esc(value)}"${value === selected ? " selected" : ""}>${esc(label)}</option>`).join("");

  const session = {
    token: localStorage.getItem("apexhire.token"),
    profile: null,
    user: null,
    drillAxis: null,
    question: null,
    stoppers: [],
  };
  let renderSeq = 0;

  /* ---------- Plumbing ---------- */

  function toast(message, kind = "info") {
    const el = document.createElement("div");
    el.className = `toast ${kind}`;
    el.setAttribute("role", kind === "error" ? "alert" : "status");
    el.textContent = message;
    const stack = $("#toasts");
    while (stack.children.length >= 4) stack.firstElementChild.remove();
    stack.appendChild(el);
    setTimeout(() => el.remove(), 4800);
  }

  async function api(method, path, body) {
    const headers = { "Content-Type": "application/json" };
    if (session.token) headers.Authorization = `Bearer ${session.token}`;
    let response;
    try {
      response = await fetch(path, { method, headers, body: body === undefined ? undefined : JSON.stringify(body) });
    } catch (_networkError) {
      throw new Error("Cannot reach the Skill Up server. Check that it is running.");
    }
    let data = {};
    try { data = await response.json(); } catch (_notJson) { data = {}; }
    if (!response.ok) {
      if (response.status === 401 && !path.startsWith("/api/auth/") && session.token) {
        signOutLocal("Your session ended. Please sign in again.");
      }
      const error = new Error(data.error || `Request failed (${response.status}).`);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function stopAnimations() {
    session.stoppers.splice(0).forEach((stop) => stop());
  }

  function setReadiness(value) {
    const pill = $("#readiness-pill");
    if (pill && Number.isFinite(value)) pill.textContent = `Readiness ${value}`;
  }

  function go(hash) {
    if (location.hash === hash) render();
    else location.hash = hash;
  }

  function signOutLocal(message) {
    session.token = null;
    session.profile = null;
    session.user = null;
    localStorage.removeItem("apexhire.token");
    if (message) toast(message, "error");
    render();
  }

  /* ---------- Visual components ---------- */

  function hexToRgba(hex, alpha) {
    const n = parseInt(hex.slice(1), 16);
    return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
  }

  // Animated 2D "Bar-Raiser Core" orb. Returns a stop function.
  function mountOrb(host, color) {
    const canvas = document.createElement("canvas");
    canvas.width = 520;
    canvas.height = 520;
    canvas.className = "orb";
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", "Animated interviewer core");
    host.appendChild(canvas);
    const ctx = canvas.getContext("2d");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    let t = 0;
    let frame = 0;
    const cx = 260;
    const cy = 260;
    const base = 150;

    function draw() {
      t += reduce ? 0 : 0.02;
      ctx.clearRect(0, 0, 520, 520);
      for (let i = 0; i < 3; i += 1) {
        ctx.beginPath();
        ctx.strokeStyle = hexToRgba(color, 0.2 - i * 0.05);
        ctx.lineWidth = 1.2;
        ctx.arc(cx, cy, base + 48 + i * 22 + Math.sin(t + i) * 4, 0, Math.PI * 2);
        ctx.stroke();
      }
      ctx.beginPath();
      for (let a = 0; a <= Math.PI * 2 + 0.01; a += 0.04) {
        const wobble = Math.sin(a * 3 + t * 2) * 10 + Math.sin(a * 5 - t * 1.3) * 6 + Math.sin(a * 9 + t * 3.1) * 3;
        const r = base + wobble;
        const x = cx + Math.cos(a) * r;
        const y = cy + Math.sin(a) * r;
        if (a === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.closePath();
      const gradient = ctx.createRadialGradient(cx, cy, 20, cx, cy, base + 30);
      gradient.addColorStop(0, hexToRgba(color, 0.95));
      gradient.addColorStop(0.7, hexToRgba(color, 0.35));
      gradient.addColorStop(1, hexToRgba(color, 0.05));
      ctx.fillStyle = gradient;
      ctx.fill();
      if (!reduce) frame = requestAnimationFrame(draw);
    }
    draw();
    return () => cancelAnimationFrame(frame);
  }

  function radarSVG(skill, bar) {
    const size = 440;
    const cx = 220;
    const cy = 220;
    const R = 124;
    const point = (i, value) => {
      const angle = -Math.PI / 2 + (i * 2 * Math.PI) / AXES.length;
      const r = (R * value) / 100;
      return [cx + Math.cos(angle) * r, cy + Math.sin(angle) * r];
    };
    const polygon = (values) => values.map((v, i) => point(i, v).map((n) => n.toFixed(1)).join(",")).join(" ");
    const rings = [25, 50, 75, 100].map((v) =>
      `<polygon points="${polygon(AXES.map(() => v))}" fill="none" stroke="rgba(148,163,184,.13)"/>`).join("");
    const spokes = AXES.map((_, i) => {
      const [x, y] = point(i, 100);
      return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" stroke="rgba(148,163,184,.16)"/>`;
    }).join("");
    const labels = AXES.map((axis, i) => {
      const [x, y] = point(i, 118);
      const anchor = x < cx - 6 ? "end" : x > cx + 6 ? "start" : "middle";
      return `<text x="${x.toFixed(1)}" y="${(y + 4).toFixed(1)}" text-anchor="${anchor}">${esc(AXIS_SHORT[axis])} ${skill[axis]}</text>`;
    }).join("");
    const weakest = [...AXES].sort((a, b) => skill[a] - skill[b]).slice(0, 3);
    const beacons = weakest.map((axis) => {
      const i = AXES.indexOf(axis);
      const [x, y] = point(i, skill[axis]);
      return `<circle class="beacon-ring" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="7"/>` +
        `<circle class="beacon" data-drill="${esc(axis)}" role="button" tabindex="0" aria-label="Drill ${esc(AXIS_SHORT[axis])}" cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="6"><title>Drill ${esc(AXIS_SHORT[axis])}</title></circle>`;
    }).join("");
    return `<svg class="radar" viewBox="0 0 ${size} ${size}" role="img" aria-label="Six-axis skill radar against the Staff bar of ${bar}">
      <defs><linearGradient id="radarFill" x1="0" x2="1" y1="0" y2="1">
        <stop offset="0" stop-color="#38bdf8" stop-opacity=".55"/><stop offset="1" stop-color="#a855f7" stop-opacity=".35"/></linearGradient></defs>
      ${rings}${spokes}
      <polygon points="${polygon(AXES.map(() => bar))}" fill="none" stroke="#fbbf24" stroke-dasharray="4 4" stroke-opacity=".7"/>
      <polygon points="${polygon(AXES.map((a) => skill[a]))}" fill="url(#radarFill)" stroke="#38bdf8" stroke-width="2"/>
      ${labels}${beacons}
    </svg>`;
  }

  function sparkSVG(scores) {
    if (!scores.length) return `<div class="empty">Answer a question to start your trajectory.</div>`;
    const w = 600;
    const h = 90;
    const step = scores.length > 1 ? w / (scores.length - 1) : w;
    const pts = scores.map((s, i) => `${(i * step).toFixed(1)},${(h - (s / 100) * (h - 10) - 5).toFixed(1)}`).join(" ");
    const dots = scores.map((s, i) => `<circle cx="${(i * step).toFixed(1)}" cy="${(h - (s / 100) * (h - 10) - 5).toFixed(1)}" r="3.2" fill="#10b981"><title>${esc(s)}</title></circle>`).join("");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" role="img" aria-label="Score trajectory">
      <line x1="0" x2="${w}" y1="${h - 0.88 * (h - 10) - 5}" y2="${h - 0.88 * (h - 10) - 5}" stroke="#fbbf24" stroke-dasharray="4 4" stroke-opacity=".6"/>
      <polyline points="${pts}" fill="none" stroke="#38bdf8" stroke-width="2.5" stroke-linejoin="round"/>${dots}</svg>`;
  }

  function ringHTML(value, size = 132) {
    const v = Math.max(0, Math.min(100, Number(value) || 0));
    return `<div class="ring-wrap" style="width:${size}px;height:${size}px">
      <div class="ring" style="--p:${v};width:${size}px;height:${size}px"></div>
      <div class="ring-inner" style="font-size:${Math.round(size / 3.6)}px">${esc(v)}</div></div>`;
  }

  /* ---------- Shell & routing ---------- */

  const NAV = [
    ["#/command", "Command Center"], ["#/resume", "Resume Scorer"], ["#/studio", "Interview Studio"],
    ["#/board", "Board"], ["#/roadmap", "14-Day Roadmap"], ["#/passport", "Passport"], ["#/profile", "Profile"],
  ];
  const VIEWS = {
    "#/command": viewCommand, "#/resume": viewResume, "#/studio": viewStudio, "#/board": viewBoard,
    "#/roadmap": viewRoadmap, "#/passport": viewPassport, "#/profile": viewProfile,
  };

  function shell(current) {
    const links = NAV.map(([hash, label]) =>
      `<a href="${hash}"${hash === current ? ' aria-current="page"' : ""}>${esc(label)}</a>`).join("");
    return `<header class="topbar">
        <div class="brand">Skill<span> Up</span></div>
        <nav class="nav" aria-label="Primary">${links}</nav>
        <span class="readiness-pill" id="readiness-pill">Readiness —</span>
        <button class="btn ghost small-btn" id="logout" type="button">Sign out</button>
      </header>
      <main class="main" id="view" tabindex="-1"></main>`;
  }

  async function render() {
    stopAnimations();
    const seq = ++renderSeq;
    const app = $("#app");
    if (!session.token) {
      renderAuth(app);
      return;
    }
    const current = VIEWS[location.hash] ? location.hash : "#/command";
    app.innerHTML = shell(current);
    $("#logout").addEventListener("click", logout);
    const view = $("#view");
    try {
      if (!session.profile) session.profile = await api("GET", "/api/profile");
      if (seq !== renderSeq) return;
      setReadiness(session.profile.readiness_index);
      await VIEWS[current](view, () => seq === renderSeq);
    } catch (error) {
      if (seq === renderSeq) view.innerHTML = `<div class="card"><h2>Something went wrong</h2><p class="muted">${esc(error.message)}</p></div>`;
    }
  }

  async function logout() {
    try { await api("POST", "/api/auth/logout"); } catch (_ignored) { /* token may already be gone */ }
    signOutLocal("Signed out.");
  }

  /* ---------- Auth ---------- */

  function renderAuth(app) {
    app.innerHTML = `<div class="auth-wrap"><section class="card auth-card" aria-labelledby="auth-title">
        <div class="brand" id="auth-title">Skill<span> Up</span></div>
        <p class="muted">The autonomous IT interview command center. Sign in to keep your profile, board, and passport.</p>
        <div class="tabs" role="tablist" aria-label="Account">
          <button type="button" role="tab" aria-selected="true" data-mode="login">Sign in</button>
          <button type="button" role="tab" aria-selected="false" data-mode="register">Create account</button>
        </div>
        <form id="auth-form" class="stack" novalidate style="margin-top:1rem">
          <div class="field" data-register hidden><label for="auth-name">Full name</label>
            <input id="auth-name" name="name" autocomplete="name" maxlength="80"></div>
          <div class="field"><label for="auth-email">Email</label>
            <input id="auth-email" name="email" type="email" autocomplete="email" required maxlength="160"></div>
          <div class="field"><label for="auth-pass">Password</label>
            <input id="auth-pass" name="password" type="password" autocomplete="current-password" required minlength="8" maxlength="200">
            <p class="small muted" data-register hidden>8+ characters with at least two of: lower case, upper case, digits, symbols.</p></div>
          <button class="btn" type="submit" id="auth-submit">Sign in</button>
        </form>
        <p class="small muted" style="margin-top:1rem">Passwords are stored as salted PBKDF2-SHA256 hashes. Sessions last 14 days. Five failed sign-ins lock the account for 15 minutes.</p>
      </section></div>`;

    let mode = "login";
    const setMode = (next) => {
      mode = next;
      $$("[role=tab]", app).forEach((tab) => tab.setAttribute("aria-selected", String(tab.dataset.mode === next)));
      $$("[data-register]", app).forEach((el) => { el.hidden = next !== "register"; });
      $("#auth-submit").textContent = next === "register" ? "Create account" : "Sign in";
      $("#auth-pass").autocomplete = next === "register" ? "new-password" : "current-password";
    };
    $$("[role=tab]", app).forEach((tab) => tab.addEventListener("click", () => setMode(tab.dataset.mode)));

    $("#auth-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const email = $("#auth-email").value.trim();
      const password = $("#auth-pass").value;
      const name = $("#auth-name").value.trim();
      if (!email || !password || (mode === "register" && !name)) {
        toast("Fill in every required field.", "error");
        return;
      }
      const button = $("#auth-submit");
      button.disabled = true;
      try {
        const payload = mode === "register"
          ? await api("POST", "/api/auth/register", { email, name, password })
          : await api("POST", "/api/auth/login", { email, password });
        session.token = payload.token;
        session.user = payload.user;
        session.profile = payload.profile;
        localStorage.setItem("apexhire.token", payload.token);
        toast(mode === "register" ? `Welcome, ${payload.user.name}. Your profile is saved to your account.` : `Welcome back, ${payload.user.name}.`, "success");
        go("#/command");
      } catch (error) {
        toast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
    setMode("login");
  }

  /* ---------- Views ---------- */

  async function viewCommand(view, alive) {
    const data = await api("GET", "/api/dashboard");
    if (!alive()) return;
    setReadiness(data.readiness_index);
    const lagHTML = data.lagging.map((lag) => `
      <div class="lag-item">
        <div style="flex:1">
          <strong>${esc(lag.label)}</strong>
          <div class="small muted">Score ${esc(lag.score)} · ${esc(lag.gap)} points below the Staff bar of ${esc(data.staff_bar)}</div>
          <div class="bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" aria-valuenow="${esc(lag.score)}" aria-label="${esc(lag.label)}"><span style="width:${esc(lag.score)}%"></span></div>
        </div>
        <button class="btn small-btn" type="button" data-drill="${esc(lag.axis)}">Drill</button>
      </div>`).join("");
    view.innerHTML = `
      <div class="page-head">
        <div><h1>Command Center</h1>
          <p class="muted">${esc(data.track_label)} · ${esc(data.answered)} answers evaluated · Staff bar ${esc(data.staff_bar)}</p></div>
        <div class="row"><a class="btn ghost" href="#/studio">Interview Studio</a><a class="btn" href="#/resume">Audit my resume</a></div>
      </div>
      <div class="grid grid-3">
        <section class="card" aria-labelledby="orb-h">
          <h2 id="orb-h">Bar-Raiser Core</h2>
          <div class="orb-wrap" id="orb-host"></div>
          <p class="orb-caption small muted">Idle. Your next answer will light the core up.</p>
        </section>
        <section class="card span-2" aria-labelledby="radar-h">
          <h2 id="radar-h">Skill Constellation</h2>
          <div class="grid grid-2" style="align-items:center">
            <div>${radarSVG(data.skill_scores, data.staff_bar)}</div>
            <div>
              <h3>Where you are lagging</h3>
              ${lagHTML}
              <p class="small muted" style="margin-top:.8rem">Gold dashed ring = Staff bar (${esc(data.staff_bar)}). Red beacons mark your weakest axes; click one to drill it.</p>
            </div>
          </div>
        </section>
      </div>
      <div class="grid grid-2" style="margin-top:1rem">
        <section class="card"><h2>Score trajectory</h2>${sparkSVG(data.trajectory)}
          <p class="small muted">Last ${esc(data.trajectory.length)} answers, oldest to newest.</p></section>
        <section class="card"><h2>Digital Readiness Index</h2>
          <div class="row" style="gap:1.4rem;align-items:center">${ringHTML(data.readiness_index)}
            <div><div class="stat">${esc(data.readiness_index)}<span class="small muted"> / 100</span></div>
            <p class="small muted">Average of your six axes. ${esc(data.percentile_note)}</p></div></div></section>
      </div>`;
    session.stoppers.push(mountOrb($("#orb-host", view), "#38bdf8"));
    wireDrills(view);
  }

  function wireDrills(root) {
    $$("[data-drill]", root).forEach((el) => {
      const open = (event) => {
        if (event.type === "keydown" && event.key !== "Enter" && event.key !== " ") return;
        session.drillAxis = el.dataset.drill;
        go("#/studio");
      };
      el.addEventListener("click", open);
      el.addEventListener("keydown", open);
    });
  }

  async function viewProfile(view, alive) {
    const p = await api("GET", "/api/profile");
    if (!alive()) return;
    view.innerHTML = `
      <div class="page-head"><div><h1>Candidate profile</h1>
        <p class="muted">Saved to your account on the server. Your track, target company, and tier shape every question.</p></div></div>
      <form id="profile-form" class="card strong grid grid-2" novalidate>
        <div class="field"><label for="pf-company">Target company</label>
          <input id="pf-company" maxlength="120" value="${esc(p.target_company)}" placeholder="e.g. Stripe, Acme Cloud"></div>
        <div class="field"><label for="pf-role">Target role</label>
          <input id="pf-role" maxlength="120" value="${esc(p.target_role)}" placeholder="e.g. Senior Backend Engineer"></div>
        <div class="field"><label for="pf-tier">Company tier</label>
          <select id="pf-tier">${options(TIERS, p.company_tier)}</select></div>
        <div class="field"><label for="pf-level">Level</label>
          <select id="pf-level">${options(LEVELS.map((l) => [l, l]), p.level)}</select></div>
        <div class="field span-2"><label for="pf-track">IT track</label>
          <select id="pf-track">${options(Object.entries(TRACKS), p.track_id)}</select></div>
        <div class="span-2 row between">
          <span class="small muted" id="pf-meta">Last saved ${esc(p.updated_at || "never")} (UTC)</span>
          <button class="btn" type="submit" id="pf-save">Save profile</button>
        </div>
      </form>`;
    $("#profile-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = $("#pf-save");
      button.disabled = true;
      try {
        const saved = await api("PUT", "/api/profile", {
          target_company: $("#pf-company").value.trim(),
          target_role: $("#pf-role").value.trim(),
          company_tier: $("#pf-tier").value,
          level: $("#pf-level").value,
          track_id: $("#pf-track").value,
        });
        session.profile = saved;
        setReadiness(saved.readiness_index);
        $("#pf-meta").textContent = `Last saved ${saved.updated_at} (UTC)`;
        toast("Profile saved to your account.", "success");
      } catch (error) {
        toast(error.message, "error");
      } finally {
        button.disabled = false;
      }
    });
  }

  function readFileBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(new Error("Could not read that file."));
      reader.readAsDataURL(file);
    });
  }

  function renderAudit(r) {
    const verdictClass = r.verdict.startsWith("STRONG") ? "STRONG" : r.verdict.startsWith("NEEDS") ? "NEEDS" : "HIGH";
    const mistakes = r.mistakes.length
      ? r.mistakes.map((m) => `<div class="mistake ${esc(m.severity)}"><span class="tag ${esc(m.severity)}">${esc(m.severity)}</span>
          <strong> ${esc(m.title)}</strong><div class="small muted">${esc(m.detail)}</div></div>`).join("")
      : `<p class="muted">No mistakes detected.</p>`;
    const chips = r.matched_keywords.map((k) => `<span class="chip hit">✓ ${esc(k)}</span>`)
      .concat(r.missing_keywords.map((k) => `<span class="chip gap">+ ${esc(k)}</span>`)).join("")
      || `<span class="muted small">No recognised IT keywords in the job description.</span>`;
    const rewrites = r.rewrites.length
      ? r.rewrites.map((x) => `<div class="rewrite"><div class="before">${esc(x.before)}</div><div class="after">${esc(x.after)}</div></div>`).join("")
      : `<p class="muted">Every bullet already shows measurable impact.</p>`;
    const improvements = r.improvements.map((i) => `<li>${esc(i)}</li>`).join("");
    const b = r.score_breakdown;
    return `
      <div class="row between"><h2>${esc(r.company)} · ${esc(r.role)}</h2><span class="verdict ${verdictClass}">${esc(r.verdict)}</span></div>
      <div class="row" style="gap:1.2rem;align-items:center;margin:.6rem 0 1rem">
        ${ringHTML(r.match_score)}
        <div class="small muted">
          Keywords ${esc(b.keywords)} · Impact ${esc(b.impact_metrics)} · Verbs ${esc(b.action_verbs)} · Length ${esc(b.length)} · Filler penalty ${esc(b.filler_penalty)}<br>
          ${esc(r.stats.words)} words · ${esc(r.stats.quantified_bullets)} of ${esc(r.stats.bullets)} bullets show measurable impact<br>
          <strong>Improvement Board:</strong> ${esc(r.board.added)} new item(s) synced.
        </div>
      </div>
      <h3>Mistakes and red flags</h3>${mistakes}
      <h3 style="margin-top:1rem">Keywords</h3><div class="chips">${chips}</div>
      <h3 style="margin-top:1rem">Google-XYZ rewrites</h3>${rewrites}
      <h3 style="margin-top:1rem">Next actions</h3><ul class="small">${improvements}</ul>`;
  }

  function tailorPromptHTML(r) {
    return `
      <div class="card" id="tailor-ask" style="margin-top:1rem">
        <h3>Create a tailored resume for ${esc(r.company)} · ${esc(r.role)}?</h3>
        <p class="small muted">I can draft a version of your resume that leads with this job's keywords. It uses only what is already in your resume. Anything I cannot know, such as a result or a missing number, stays in [brackets] for you to fill in. You can download it as Word (.docx) or Markdown. Nothing is created unless you say yes.</p>
        <div class="row" style="gap:.6rem">
          <button class="btn" type="button" id="tailor-yes">Yes, create it</button>
          <button class="btn ghost" type="button" id="tailor-no">No, not now</button>
        </div>
      </div>`;
  }

  function splitResumeDates(text) {
    const matches = [...text.matchAll(/\s\|\s(?=(?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s\d{4}|\d{4}\b))/g)];
    if (!matches.length) return [text, ""];
    const last = matches[matches.length - 1];
    return [text.slice(0, last.index), text.slice(last.index + last[0].length)];
  }

  function previewHTML(blocks) {
    let html = "";
    let inList = false;
    for (const b of blocks) {
      if (b.type !== "bullet" && inList) { html += "</ul>"; inList = false; }
      if (b.type === "name") html += `<h2 class="rp-name">${esc(b.text)}</h2>`;
      else if (b.type === "line") html += `<p class="rp-line">${esc(b.text)}</p>`;
      else if (b.type === "heading") html += `<h3 class="rp-heading">${esc(b.text)}</h3>`;
      else if (b.type === "jobhead") {
        const [left, right] = splitResumeDates(b.text);
        html += `<p class="rp-job"><strong>${esc(left)}</strong>${right ? `<span class="rp-date">${esc(right)}</span>` : ""}</p>`;
      }
      else if (b.type === "role") html += `<p class="rp-role"><strong><em>${esc(b.text)}</em></strong></p>`;
      else if (b.type === "desc") html += `<p class="rp-desc"><em>${esc(b.text)}</em></p>`;
      else if (b.type === "bullet") {
        if (!inList) { html += `<ul class="rp-bullets">`; inList = true; }
        html += `<li>${esc(b.text)}</li>`;
      }
      else if (b.type === "skill") html += `<p class="rp-skill"><strong>${esc(b.label)}:</strong> ${esc(b.text)}</p>`;
      else html += `<p class="rp-para">${esc(b.text)}</p>`;
    }
    if (inList) html += "</ul>";
    return `<div class="rp-page" aria-label="Resume preview">${html}</div>`;
  }

  function tailorResultHTML(d) {
    return `
      <div class="card" id="tailor-result" style="margin-top:1rem">
        <h3>Your tailored resume</h3>
        <p class="small muted">Wording: ${d.source === "ai" ? "AI-refined, with every number and tool checked against your resume" : "rule-based (AI is not configured)"}</p>
        <ul class="small">${d.notes.map((n) => `<li>${esc(n)}</li>`).join("")}</ul>
        ${d.results_needed && d.results_needed.length ? `
          <details class="small" style="margin:.4rem 0 .8rem"><summary>${esc(d.results_needed.length)} bullet(s) need a measurable result (add one only if it is true)</summary>
            <ol>${d.results_needed.map((b) => `<li>${esc(b)}</li>`).join("")}</ol>
          </details>` : ""}
        <div class="row" style="gap:.6rem;margin:.6rem 0">
          <button class="btn" type="button" id="tailor-dl-docx">Download .docx</button>
          <button class="btn ghost" type="button" id="tailor-dl-md">Download .md</button>
        </div>
        ${previewHTML(d.preview || [])}
      </div>`;
  }

  function downloadFile(name, blob) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function base64ToBlob(b64, type) {
    const binary = atob(b64);
    const bytes = new Uint8Array(binary.length);
    for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i);
    return new Blob([bytes], { type });
  }

  function bindTailorDownloads(d) {
    $("#tailor-dl-docx").addEventListener("click", () => downloadFile(
      `${d.filename_stem}.docx`,
      base64ToBlob(d.docx_base64, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")));
    $("#tailor-dl-md").addEventListener("click", () => downloadFile(
      `${d.filename_stem}.md`, new Blob([d.markdown], { type: "text/markdown" })));
  }

  function bindTailor(r) {
    const ask = $("#tailor-ask");
    if (!ask) return;
    $("#tailor-no").addEventListener("click", () => {
      ask.innerHTML = `<p class="small muted">No problem. Nothing was created.</p>`;
    });
    $("#tailor-yes").addEventListener("click", async (event) => {
      const button = event.currentTarget;
      button.disabled = true;
      button.textContent = "Creating…";
      try {
        // The server also checks confirmed: true, so the draft is made only after this click.
        const draft = await api("POST", `/api/resume/audits/${encodeURIComponent(r.id)}/tailor`, { confirmed: true });
        ask.outerHTML = tailorResultHTML(draft);
        bindTailorDownloads(draft);
        toast("Tailored resume ready. Check the notes before you send it.", "success");
      } catch (error) {
        button.disabled = false;
        button.textContent = "Yes, create it";
        toast(error.message, "error");
      }
    });
  }

  async function loadAuditHistory() {
    const target = $("#audit-history");
    if (!target) return;
    const { audits } = await api("GET", "/api/resume/audits");
    if (!audits.length) {
      target.textContent = "No audits yet.";
      return;
    }
    target.innerHTML = `<div class="table-wrap"><table class="tables"><thead><tr><th>When (UTC)</th><th>Company</th><th>Role</th><th>Score</th><th>Verdict</th></tr></thead><tbody>
      ${audits.map((a) => `<tr><td>${esc(a.created_at)}</td><td>${esc(a.company)}</td><td>${esc(a.role)}</td><td>${esc(a.match_score)}</td><td>${esc(a.verdict)}</td></tr>`).join("")}
      </tbody></table></div>`;
  }

  async function viewResume(view, alive) {
    const p = session.profile || (await api("GET", "/api/profile"));
    if (!alive()) return;
    view.innerHTML = `
      <div class="page-head"><div><h1>Round 1 · Resume and JD auditor</h1>
        <p class="muted">Paste or upload your resume. Every finding is synced to your Improvement Board.</p></div></div>
      <div class="grid grid-2">
        <form id="audit-form" class="card strong stack" novalidate>
          <div class="grid grid-2">
            <div class="field"><label for="ra-company">Company</label><input id="ra-company" maxlength="120" value="${esc(p.target_company)}"></div>
            <div class="field"><label for="ra-role">Role</label><input id="ra-role" maxlength="120" value="${esc(p.target_role)}"></div>
          </div>
          <div class="field"><label for="ra-tier">Company tier</label><select id="ra-tier">${options(TIERS, p.company_tier)}</select></div>
          <div class="field"><label for="ra-jd">Job description</label>
            <textarea id="ra-jd" rows="7" maxlength="30000" placeholder="Paste the full posting, including the tech stack"></textarea></div>
          <div class="field"><label for="ra-resume">Resume text</label>
            <textarea id="ra-resume" rows="9" maxlength="60000" placeholder="Paste your resume here, or upload a file below"></textarea></div>
          <div class="field"><label for="ra-file">Or upload (.pdf, .docx, .md, .txt, up to 3 MB)</label>
            <input id="ra-file" type="file" accept=".pdf,.docx,.md,.txt"></div>
          <button class="btn" type="submit" id="ra-submit">Audit my resume</button>
        </form>
        <section class="card" id="audit-result" aria-live="polite">
          <div class="empty">Your score, verdict, mistakes, keyword gaps, and XYZ rewrites appear here.</div>
        </section>
      </div>
      <section class="card" style="margin-top:1rem"><h2>Past audits</h2><div id="audit-history" class="small muted">Loading…</div></section>`;

    $("#audit-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const button = $("#ra-submit");
      const file = $("#ra-file").files[0];
      const body = {
        company: $("#ra-company").value.trim(),
        role: $("#ra-role").value.trim(),
        company_tier: $("#ra-tier").value,
        jd_text: $("#ra-jd").value,
        resume_text: $("#ra-resume").value,
      };
      button.disabled = true;
      button.textContent = "Auditing…";
      try {
        if (file) {
          if (file.size > MAX_UPLOAD) throw new Error("That file is larger than 3 MB.");
          body.file_base64 = await readFileBase64(file);
          body.filename = file.name;
        }
        const result = await api("POST", "/api/resume/audit", body);
        $("#audit-result").innerHTML = renderAudit(result) + tailorPromptHTML(result);
        bindTailor(result);
        setReadiness(session.profile && session.profile.readiness_index);
        toast(`Audit complete: ${result.verdict}. ${result.board.added} item(s) synced to the board.`, "success");
        loadAuditHistory().catch(() => {});
      } catch (error) {
        toast(error.message, "error");
      } finally {
        button.disabled = false;
        button.textContent = "Audit my resume";
      }
    });
    loadAuditHistory().catch((error) => toast(error.message, "error"));
  }

  const DRILL_LEVELS = ["easy", "medium", "hard", "expert"];
  const DRILL_LEVEL_NAMES = { easy: "Easy", medium: "Medium", hard: "Hard", expert: "Expert", standard: "Standard" };

  function levelDots(level) {
    const index = DRILL_LEVELS.indexOf(level);
    return `<span class="level-dots" aria-hidden="true">${DRILL_LEVELS.map((_, i) => `<i class="${i <= index ? "on" : ""}"></i>`).join("")}</span>`;
  }

  function renderQuestion(q) {
    const d = q.drill;
    return `
      <div class="row between"><span class="tag cyan">${esc(d ? d.kind_label : q.axis_label)}</span>
        <span class="tag">${d ? levelDots(q.difficulty) + " " : ""}${esc(DRILL_LEVEL_NAMES[q.difficulty] || q.difficulty)} · ${esc(q.track_label)}</span></div>
      ${d ? `<p class="small muted" style="margin-top:.6rem">Drill on <strong>${esc(d.title || d.topic)}</strong> · ${esc(d.reason_text)}</p>` : ""}
      <p class="question" style="margin-top:.85rem">${esc(q.text)}</p>
      ${q.focus_keyword ? `<p class="small muted">Tailored to a gap in your JD audit: <span class="tag improve">${esc(q.focus_keyword)}</span></p>` : ""}
      <form id="ans-form" class="stack" style="margin-top:.6rem">
        <label for="ans">Your answer</label>
        <textarea id="ans" rows="8" maxlength="8000" placeholder="Context, then your approach, then the trade-off, then a measurable result. Ctrl/Cmd+Enter to submit."></textarea>
        <div class="row between"><span class="small muted" id="ans-count">0 / 8000</span>
          <button class="btn" type="submit" id="ans-submit">Submit answer</button></div>
      </form>`;
  }

  function renderScore(result, q) {
    const cls = result.score >= 80 ? "emerald" : result.score >= 60 ? "amber" : "crimson";
    const label = result.score >= 80 ? "Staff-ready" : result.score >= 60 ? "Solid" : "Needs work";
    const max = { concepts: 50, structure: 20, depth: 15, communication: 15 };
    const bars = Object.keys(max).map((key) => {
      const value = result.breakdown[key];
      const pct = Math.round((value / max[key]) * 100);
      return `<div><span>${esc(key)}</span><div class="bar"><span style="width:${pct}%"></span></div><span>${esc(value)}</span></div>`;
    }).join("");
    return `
      <h2>Live scorecard</h2>
      <div class="score-meter">
        ${ringHTML(result.score, 120)}
        <div><span class="tag ${cls}">${esc(label)}</span>
          <p class="small muted" style="margin-top:.5rem">${esc(result.category)} · feedback: ${esc(result.feedback_source)} · readiness now ${esc(result.readiness_index)}</p></div>
      </div>
      <h3 style="margin-top:1rem">Strength</h3><p>${esc(result.strength_note)}</p>
      <h3>Improve next</h3><p>${esc(result.improvement_area)}</p>
      <div class="breakdown">${bars}</div>
      <div class="row" style="margin-top:1rem"><button class="btn" type="button" id="next-after">${q && q.drill ? "Next drill" : "Next question"}</button></div>`;
  }

  async function loadNextQuestion(axis) {
    showQuestion(await api("POST", "/api/interview/next", axis ? { axis } : {}));
  }

  async function loadDrill(topic) {
    showQuestion(await api("POST", "/api/drills/next", topic ? { topic } : {}));
  }

  function nextPractice() {
    const load = session.drills ? loadDrill(null) : loadNextQuestion(($("#st-axis") || {}).value || null);
    return load.catch((error) => toast(error.message, "error"));
  }

  function showQuestion(q) {
    session.question = q;
    $("#q-card").innerHTML = renderQuestion(q);
    $("#score-card").innerHTML = `<h2>Live scorecard</h2><div class="empty">Submit your answer to see the score, strengths, and the exact improvement tip.</div>`;
    const ans = $("#ans");
    ans.addEventListener("input", () => { $("#ans-count").textContent = `${ans.value.length} / 8000`; });
    ans.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.metaKey || event.ctrlKey)) $("#ans-form").requestSubmit();
    });
    $("#ans-form").addEventListener("submit", submitAnswer);
    ans.focus();
  }

  async function submitAnswer(event) {
    event.preventDefault();
    const button = $("#ans-submit");
    button.disabled = true;
    button.textContent = "Scoring…";
    try {
      const result = await api("POST", "/api/interview/answer", {
        question_hash: session.question.question_hash,
        answer: $("#ans").value,
      });
      session.profile.skill_scores = result.skill_scores;
      session.profile.readiness_index = result.readiness_index;
      setReadiness(result.readiness_index);
      $("#score-card").innerHTML = renderScore(result, session.question);
      $("#ans").readOnly = true;
      button.textContent = "Scored";
      const scoreCard = $("#score-card");
      scoreCard.setAttribute("tabindex", "-1");
      scoreCard.focus();
      const orb = $("#q-card");
      orb.classList.toggle("flash", result.score < 60);
      $("#next-after").addEventListener("click", nextPractice);
      if (session.question.drill) refreshDrills();
      toast(`Scored ${result.score}/100 on ${result.category}.`, result.score >= 60 ? "success" : "info");
    } catch (error) {
      toast(error.message, "error");
      button.disabled = false;
      button.textContent = "Submit answer";
    }
  }

  function renderSqlResult(r) {
    if (r.error) return `<div class="mistake critical">${esc(r.error)}</div>`;
    const head = `<tr>${r.columns.map((c) => `<th>${esc(c)}</th>`).join("")}</tr>`;
    const body = r.rows.map((row) => `<tr>${row.map((cell) => `<td class="mono">${esc(cell)}</td>`).join("")}</tr>`).join("");
    return `
      <div class="row"><span class="tag ${r.correct ? "emerald" : "crimson"}">${r.correct ? "Correct" : "Not yet"}</span>
        <span class="tag ${r.uses_index ? "emerald" : ""}">${r.uses_index ? "Index used" : "No index"}</span>
        <span class="tag">Score ${esc(r.score)}</span></div>
      <p class="small" style="margin:.5rem 0">${esc(r.tip)} Rows: ${esc(r.row_count)} (expected ${esc(r.expected_row_count)}).</p>
      ${r.rows.length ? `<div class="table-wrap"><table class="tables"><thead>${head}</thead><tbody>${body}</tbody></table></div>` : ""}
      <h3 style="margin-top:.8rem">Query plan</h3><pre class="plan">${esc(r.plan.join("\n") || "(no plan)")}</pre>`;
  }

  function renderDrillPlan(plan) {
    if (!plan.targets.length) return "";
    return `<div class="drill-list">${plan.targets.map((t) => `
        <button type="button" class="drill" data-topic="${esc(t.topic)}">
          <span class="drill-top"><strong>${esc(t.title || t.topic)}</strong><span class="small muted">${esc(t.kind_label)}</span></span>
          <span class="small drill-level">${levelDots(t.level)} ${esc(DRILL_LEVEL_NAMES[t.level] || t.level)}${t.last_score == null ? "" : ` · last ${esc(t.last_score)}/100`}</span>
          <span class="small muted">${esc(t.reason_text)}</span>
        </button>`).join("")}</div>`;
  }

  function bindDrillPlan() {
    document.querySelectorAll("#drill-plan [data-topic]").forEach((button) => button.addEventListener("click", () => {
      loadDrill(button.dataset.topic).catch((error) => toast(error.message, "error"));
      $("#q-card").scrollIntoView({ block: "nearest", behavior: "smooth" });
    }));
  }

  async function refreshDrills() {
    try {
      const plan = await api("GET", "/api/drills");
      const host = $("#drill-plan-list");
      if (host) { host.innerHTML = renderDrillPlan(plan); bindDrillPlan(); }
    } catch (error) { /* the list stays as it was */ }
  }

  function sqlLabHtml(challenges) {
    return `<h2>SQL Lab · read-only sandbox</h2>
        <p class="small muted">Runs on a fresh seeded copy of users, orders, and ledger_entries. Only SELECT or WITH statements are allowed.</p>
        <div class="grid grid-2">
          <div class="field"><label for="sql-challenge">Challenge</label>
            <select id="sql-challenge">${options(challenges.challenges.map((c) => [c.id, c.title]), "")}</select></div>
          <div class="field"><span class="small muted" id="sql-prompt"></span></div>
        </div>
        <div class="field" style="margin-top:.6rem"><label for="sql-query">Query</label>
          <textarea id="sql-query" class="code" spellcheck="false" placeholder="SELECT ..."></textarea></div>
        <div class="row between" style="margin-top:.6rem"><span class="small muted">Filter on indexed columns to earn the index bonus.</span>
          <button class="btn" type="button" id="sql-run">Run and grade</button></div>
        <div id="sql-result" aria-live="polite" style="margin-top:.8rem"></div>`;
  }

  async function viewStudio(view, alive) {
    const [profile, challenges, plan] = await Promise.all([
      api("GET", "/api/profile"), api("GET", "/api/sql/challenges"),
      api("GET", "/api/drills").catch(() => ({ targets: [], source: null, sql: true })),
    ]);
    if (!alive()) return;
    session.profile = profile;
    session.drills = plan.targets.length > 0;
    setReadiness(profile.readiness_index);
    const axisOptions = [["", "All skill axes"]].concat(AXES.map((a) => [a, AXIS_SHORT[a]]));
    const preselect = session.drillAxis && AXES.includes(session.drillAxis) ? session.drillAxis : "";
    session.drillAxis = null;
    const src = plan.source || {};
    const job = [src.role, src.company].filter(Boolean).join(" at ");
    const head = session.drills
      ? `<div class="page-head"><div><h1>Round 2 · Interview Studio</h1>
          <p class="muted">Practice drills for <strong>${esc(job || "your target job")}</strong>, built from your resume audit${src.last_interview ? " and your last interview" : ""}. Each drill gets harder as you get it right.</p></div>
          <div class="row"><button class="btn" type="button" id="st-next">Next drill</button></div></div>
        <section class="card" id="drill-plan" style="margin-bottom:1rem" aria-label="Your drills">
          <div class="row between"><h2>Your drills</h2><span class="small muted">Pick one, or press “Next drill” for the most useful one.</span></div>
          <div id="drill-plan-list">${renderDrillPlan(plan)}</div></section>`
      : `<div class="page-head"><div><h1>Round 2 · Interview Studio</h1>
          <p class="muted">${esc(profile.track_label)} · questions never repeat for your account and adapt to your scores.
            <a href="#/resume">Run a resume audit</a> with the job description to get drills built for that job.</p></div>
          <div class="row"><label class="sr-only" for="st-axis">Skill axis</label>
            <select id="st-axis" style="width:auto">${options(axisOptions, preselect)}</select>
            <button class="btn" type="button" id="st-next">Next question</button></div></div>`;
    const sql = plan.sql
      ? `<section class="card" id="sql-card" style="margin-top:1rem">${sqlLabHtml(challenges)}</section>`
      : `<details class="card more-practice" id="sql-card" style="margin-top:1rem"><summary>More practice: SQL Lab</summary>${sqlLabHtml(challenges)}</details>`;
    view.innerHTML = `
      <section class="card strong" id="rounds-host" style="margin-bottom:1rem" aria-label="Interview rounds"></section>
      ${head}
      <div class="grid grid-2">
        <section class="card strong" id="q-card" aria-live="polite">
          <div class="empty">${session.drills ? "Press “Next drill” or pick a drill above to start." : `Press “Next question” to start. Target company: ${esc(profile.target_company || "set it on the Profile page")}.`}</div></section>
        <section class="card" id="score-card"><h2>Live scorecard</h2>
          <div class="empty">Your score, strengths, and the exact improvement tip appear here after each answer.</div></section>
      </div>
      ${sql}`;

    if (window.SkillUpRounds) {
      window.SkillUpRounds.mount($("#rounds-host"), {
        api: api, esc: esc, toast: toast,
      });
    }
    bindDrillPlan();

    const sqlSelect = $("#sql-challenge");
    const syncPrompt = () => {
      const c = challenges.challenges.find((x) => x.id === sqlSelect.value);
      $("#sql-prompt").textContent = c ? c.prompt : "";
    };
    sqlSelect.addEventListener("change", syncPrompt);
    syncPrompt();
    $("#sql-run").addEventListener("click", async () => {
      const button = $("#sql-run");
      button.disabled = true;
      try {
        const result = await api("POST", "/api/sql/run", { challenge_id: sqlSelect.value, query: $("#sql-query").value });
        $("#sql-result").innerHTML = renderSqlResult(result);
      } catch (error) {
        $("#sql-result").innerHTML = `<div class="mistake critical">${esc(error.message)}</div>`;
      } finally {
        button.disabled = false;
      }
    });
    $("#st-next").addEventListener("click", nextPractice);
  }

  async function viewBoard(view, alive) {
    const [board, ledger] = await Promise.all([api("GET", "/api/board"), api("GET", "/api/ledger")]);
    if (!alive()) return;
    const cols = [
      ["critical", "Critical mistakes and gaps", [["improve", "Move to improve"], ["fixed", "Mark fixed"]]],
      ["improve", "Areas to improve", [["critical", "Back to critical"], ["fixed", "Mark fixed"]]],
      ["fixed", "Fixed and mastered", [["improve", "Reopen"]]],
    ];
    const cardsFor = (key, actions) => (board.columns[key].length
      ? board.columns[key].map((item) => `
          <article class="kcard">
            <span class="tag ${esc(key)}">${esc(item.source_label)}</span>
            <h3 style="margin-top:.5rem">${esc(item.title)}</h3>
            <p>${esc(item.detail)}</p>
            <div class="row">${actions.map(([to, label]) =>
              `<button class="btn ghost small-btn" type="button" data-move="${esc(item.id)}" data-to="${esc(to)}">${esc(label)}</button>`).join("")}</div>
          </article>`).join("")
      : `<div class="empty" style="margin-top:.7rem">Nothing here.</div>`);
    const colHTML = cols.map(([key, title, actions]) => `
      <section class="kanban-col" id="board-${key}" aria-labelledby="col-${key}">
        <h2 id="col-${key}">${esc(title)} <span class="tag">${esc(board.counts[key])}</span></h2>
        ${cardsFor(key, actions)}
      </section>`).join("");
    const ledgerRows = ledger.items.map((i) => `<tr>
        <td>${esc(i.question_text)}</td><td>${esc(AXIS_SHORT[i.axis] || i.axis)}</td>
        <td><span class="tag ${i.score >= 80 ? "emerald" : i.score >= 60 ? "amber" : "crimson"}">${esc(i.score)}</span></td>
        <td>${esc(i.strength_note)}</td><td>${esc(i.improvement_area)}</td></tr>`).join("");
    view.innerHTML = `
      <div class="page-head"><div><h1>Improvement Board</h1>
        <p class="muted">Resume findings and JD gaps sync here automatically. Move items as you fix them.</p></div></div>
      <div class="kanban">${colHTML}</div>
      <section class="card" style="margin-top:1rem"><h2>Question-by-question ledger</h2>
        ${ledger.items.length ? `<div class="table-wrap"><table class="tables"><thead><tr>
          <th>Question</th><th>Axis</th><th>Score</th><th>Strength</th><th>Coaching</th></tr></thead>
          <tbody>${ledgerRows}</tbody></table></div>` : `<div class="empty">Answered questions appear here with their scores and coaching.</div>`}
      </section>`;
    $$("[data-move]", view).forEach((btn) => btn.addEventListener("click", async () => {
      btn.disabled = true;
      try {
        await api("PATCH", `/api/board/${encodeURIComponent(btn.dataset.move)}`, { column_state: btn.dataset.to });
        viewBoard(view, () => true);
      } catch (error) {
        toast(error.message, "error");
        btn.disabled = false;
      }
    }));
  }

  async function viewRoadmap(view, alive) {
    const r = await api("GET", "/api/roadmap");
    if (!alive()) return;
    const pct = r.total ? Math.round((r.done / r.total) * 100) : 0;
    const days = r.days.map((d) => `
      <section class="card day" aria-labelledby="day-${d.day}">
        <h3 id="day-${d.day}">Day ${esc(d.day)}</h3>
        ${d.tasks.map((t) => {
          const done = !!r.progress[t.key];
          const drill = t.axis ? `<button class="btn ghost small-btn" type="button" data-drill="${esc(t.axis)}">Open drill</button>` : "";
          return `<div class="task ${done ? "done" : ""}">
            <input type="checkbox" id="${esc(t.key)}" data-key="${esc(t.key)}" ${done ? "checked" : ""} aria-label="${esc(t.label)}">
            <div><label for="${esc(t.key)}" style="color:inherit;margin:0"><span>${esc(t.label)}</span></label>${drill ? `<div>${drill}</div>` : ""}</div></div>`;
        }).join("")}
      </section>`).join("");
    view.innerHTML = `
      <div class="page-head"><div><h1>14-day gap-to-offer roadmap</h1>
        <p class="muted">Built from your board and lagging axes. Tick tasks as you complete them.</p></div></div>
      <section class="card" style="margin-bottom:1rem">
        <div class="row between"><strong id="rm-count">${esc(r.done)} of ${esc(r.total)} tasks complete</strong><span class="small muted" id="rm-pct">${esc(pct)}%</span></div>
        <div class="progress" style="margin-top:.5rem"><span id="rm-bar" style="width:${pct}%"></span></div>
      </section>
      <div class="grid grid-4">${days}</div>`;
    $$("input[type=checkbox][data-key]", view).forEach((box) => box.addEventListener("change", async () => {
      const done = box.checked;
      box.closest(".task").classList.toggle("done", done);
      try {
        await api("POST", "/api/roadmap/progress", { item_key: box.dataset.key, done });
        r.progress[box.dataset.key] = done;
        const complete = Object.values(r.progress).filter(Boolean).length;
        $("#rm-count").textContent = `${complete} of ${r.total} tasks complete`;
        const percent = Math.round((complete / r.total) * 100);
        $("#rm-pct").textContent = `${percent}%`;
        $("#rm-bar").style.width = `${percent}%`;
      } catch (error) {
        box.checked = !done;
        box.closest(".task").classList.toggle("done", !done);
        toast(error.message, "error");
      }
    }));
    wireDrills(view);
  }

  function passportCard(issued) {
    const p = issued.payload;
    const bars = Object.entries(p.skill_scores).map(([axis, value]) =>
      `<div class="small">${esc(AXIS_SHORT[axis])} <strong>${esc(value)}</strong><div class="bar"><span style="width:${esc(value)}%"></span></div></div>`).join("");
    return `<section class="card passport" aria-label="Verified talent passport" style="position:relative">
      <div class="row between"><span class="tag fixed">Verified</span><span class="small muted">Issued ${esc(p.issued_at)}</span></div>
      <h2 style="margin-top:.6rem">${esc(p.holder)}</h2>
      <p class="muted">${esc(p.track)} · Readiness <strong>${esc(p.readiness_index)}</strong> · ${esc(p.answers_evaluated)} answers evaluated</p>
      <div class="grid grid-3" style="margin:.8rem 0">${bars}</div>
      <p class="small muted">SHA-256 of this passport payload:</p>
      <p class="hash" id="passport-hash">${esc(issued.hash)}</p>
      <div class="row" style="margin-top:.6rem"><button class="btn ghost small-btn" type="button" id="copy-hash">Copy hash</button></div>
    </section>`;
  }

  async function viewPassport(view, alive) {
    const status = await api("GET", "/api/passport");
    if (!alive()) return;
    const e = status.eligibility;
    const reasons = e.reasons.length ? `<ul class="small">${e.reasons.map((r) => `<li>${esc(r)}</li>`).join("")}</ul>` : "";
    const issueBlock = status.issued
      ? passportCard(status.issued)
      : `<section class="card">
           <h2>Verified Talent Passport</h2>
           ${e.eligible
             ? `<p>You meet the Staff bar. Issue your passport to get a tamper-evident hash recruiters can verify.</p>
                <button class="btn" type="button" id="issue-passport">Issue my passport</button>`
             : `<p class="muted">Passports unlock at the Staff bar. Here is what is missing:</p>${reasons}
                <div class="row" style="margin-top:.6rem"><a class="btn ghost" href="#/studio">Go to Interview Studio</a></div>`}
         </section>`;
    view.innerHTML = `
      <div class="page-head"><div><h1>Verified Talent Passport</h1>
        <p class="muted">A SHA-256 proof of your readiness. Any change to the payload breaks verification.</p></div></div>
      <div class="grid grid-2">
        <div>${issueBlock}</div>
        <section class="card">
          <h2>Verify a passport</h2>
          <p class="small muted">Paste a 64-character passport hash to check its integrity.</p>
          <form id="verify-form" class="stack" novalidate>
            <div class="field"><label for="verify-hash">Passport hash</label>
              <input id="verify-hash" class="mono" maxlength="64" autocomplete="off" spellcheck="false"></div>
            <button class="btn ghost" type="submit">Verify</button>
          </form>
          <div id="verify-result" aria-live="polite" style="margin-top:.8rem"></div>
        </section>
      </div>`;
    const issue = $("#issue-passport");
    if (issue) issue.addEventListener("click", async () => {
      issue.disabled = true;
      try {
        await api("POST", "/api/passport/issue");
        toast("Passport issued.", "success");
        viewPassport(view, () => true);
      } catch (error) {
        toast(error.message, "error");
        issue.disabled = false;
      }
    });
    const copy = $("#copy-hash");
    if (copy) copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText($("#passport-hash").textContent);
        toast("Hash copied.", "success");
      } catch (_clipboard) {
        toast("Copy is blocked in this browser. Select the hash manually.", "error");
      }
    });
    $("#verify-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const value = $("#verify-hash").value.trim().toLowerCase();
      const target = $("#verify-result");
      if (!/^[0-9a-f]{64}$/.test(value)) {
        target.innerHTML = `<div class="mistake critical">A passport hash is 64 hexadecimal characters.</div>`;
        return;
      }
      try {
        const r = await api("GET", `/api/passport/${value}`);
        target.innerHTML = r.valid
          ? `<div class="mistake" style="border-left-color:var(--emerald)"><span class="tag fixed">Valid</span> <strong>${esc(r.payload.holder)}</strong> · readiness ${esc(r.payload.readiness_index)} · issued ${esc(r.payload.issued_at)}</div>`
          : `<div class="mistake critical"><span class="tag critical">Tampered</span> The stored payload no longer matches this hash.</div>`;
      } catch (error) {
        target.innerHTML = `<div class="mistake critical">${esc(error.message)}</div>`;
      }
    });
  }

  /* ---------- Boot ---------- */

  window.addEventListener("hashchange", () => render());
  if (!location.hash) history.replaceState(null, "", "#/command");
  render();
})();
