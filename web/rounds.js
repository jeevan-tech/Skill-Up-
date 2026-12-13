/* Interview rounds: a set-up that fills itself from the resume audit (or an uploaded resume), a live interview room
   with a photo-real interviewer who speaks, listens, notices when the candidate has finished, and follows up on what
   they said; camera recordings to watch and download as you go; a results dashboard with charts; and a feedback
   questionnaire. Quick rounds have six questions; full interviews run 45 or 60 minutes in sections.
   Loaded before app.js; mounted from Interview Studio. Uses window.SkillUpAvatar (avatar.js) and
   window.SkillUpListener (listen.js). */
(function () {
  "use strict";

  const AXES = ["problem", "code", "bigo", "system", "comms", "ai"];
  const AXIS_NAMES = {
    problem: "Problem solving", code: "Coding", bigo: "Complexity", system: "System design",
    comms: "Communication", ai: "AI and data",
  };
  const QUALITY_NAMES = {
    concepts: "Key concepts covered", structure: "Structure (context, trade-off, numbers, result)",
    depth: "Depth and examples", communication: "Clear delivery",
  };
  const LEVEL_NAMES = { easy: "Easy", medium: "Medium", hard: "Hard", expert: "Expert" };
  const LEVELS = ["easy", "medium", "hard", "expert"];
  const FELT = [["too_easy", "Too easy"], ["right", "Just right"], ["too_hard", "Too hard"]];
  const PASS = 70;
  const MARK = "#0ea5e9";  // chart series color, validated against the dark card surface
  const PREFS_KEY = "skillup-interview-prefs";
  const MAX_UPLOAD = 3 * 1024 * 1024;

  let deps = null;
  let host = null;
  let stream = null;
  let recorder = null;
  let chunks = [];
  let listener = null;
  let avatar = null;
  let timer = null;
  let current = null;       // the round payload being answered
  let room = null;          // per-interview state while the room is open

  function mount(container, dependencies) {
    deps = dependencies;
    host = container;
    window.addEventListener("hashchange", closeRoom);
    if (window.SkillUpAvatar) window.SkillUpAvatar.preload();
    home();
  }

  const esc = (value) => deps.esc(value);
  const toast = (message, kind) => deps.toast(message, kind);
  const api = (method, path, body) => deps.api(method, path, body);
  function $(selector) { return host.querySelector(selector) || document.querySelector(selector); }

  function prefs() {
    const defaults = { voice: true, handsFree: true };
    try { return Object.assign(defaults, JSON.parse(localStorage.getItem(PREFS_KEY) || "{}")); }
    catch (e) { return defaults; }
  }
  function savePrefs(next) {
    try { localStorage.setItem(PREFS_KEY, JSON.stringify(Object.assign(prefs(), next))); } catch (e) { /* private mode */ }
  }

  // ---------- recordings: kept in this browser only (IndexedDB) ----------

  function openDb() {
    return new Promise((resolve, reject) => {
      const request = indexedDB.open("skillup-recordings", 1);
      request.onupgradeneeded = () => request.result.createObjectStore("recordings");
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => reject(request.error);
    });
  }

  async function saveRecording(key, blob) {
    const db = await openDb();
    await new Promise((resolve, reject) => {
      const tx = db.transaction("recordings", "readwrite");
      tx.objectStore("recordings").put(blob, key);
      tx.oncomplete = () => resolve();
      tx.onerror = () => reject(tx.error);
    });
    db.close();
  }

  async function loadRecording(key) {
    const db = await openDb();
    const blob = await new Promise((resolve, reject) => {
      const request = db.transaction("recordings", "readonly").objectStore("recordings").get(key);
      request.onsuccess = () => resolve(request.result || null);
      request.onerror = () => reject(request.error);
    });
    db.close();
    return blob;
  }

  function fileSafe(text) {
    return String(text).replace(/[^A-Za-z0-9 ._-]+/g, "-").replace(/-+/g, "-").replace(/^-|-$/g, "").slice(0, 60) || "round";
  }

  function downloadBlob(blob, name) {
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  // ---------- camera and recording ----------

  async function startCapture(preview) {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) return false;
    if (stream) { preview.srcObject = stream; return true; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        video: { width: { ideal: 1280 }, height: { ideal: 720 } },
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
      preview.srcObject = stream;
      preview.muted = true;
      await preview.play().catch(() => {});
      return true;
    } catch (error) {
      stream = null;
      return false;
    }
  }

  function startRecording() {
    if (!stream || !window.MediaRecorder || (recorder && recorder.state !== "inactive")) return;
    chunks = [];
    const mime = ["video/webm;codecs=vp9,opus", "video/webm;codecs=vp8,opus", "video/webm", "video/mp4"]
      .find((m) => MediaRecorder.isTypeSupported(m)) || "";
    try {
      recorder = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    } catch (e) { recorder = null; return; }
    recorder.ondataavailable = (event) => { if (event.data && event.data.size) chunks.push(event.data); };
    recorder.start(1000);
  }

  function stopRecording() {
    return new Promise((resolve) => {
      if (!recorder || recorder.state === "inactive") { resolve(null); return; }
      const active = recorder;
      active.onstop = () => resolve(chunks.length ? new Blob(chunks, { type: active.mimeType || "video/webm" }) : null);
      active.stop();
    });
  }

  function stopCapture() {
    if (listener) { listener.destroy(); listener = null; }
    if (recorder && recorder.state !== "inactive") { try { recorder.stop(); } catch (e) { /* ignore */ } }
    recorder = null;
    if (stream) { stream.getTracks().forEach((track) => track.stop()); stream = null; }
  }

  function closeRoom() {
    if (chartObserver) { chartObserver.disconnect(); chartObserver = null; }
    if (timer) { clearInterval(timer); timer = null; }
    if (avatar) { avatar.destroy(); avatar = null; }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
    stopCapture();
    room = null;
  }

  // ---------- home ----------

  async function home() {
    closeRoom();
    current = null;
    host.innerHTML = `<div class="row between"><div><h2>Interview rounds</h2>
        <p class="small muted">A live interview with Sam, a virtual interviewer, built from your resume and the job you want. Sam asks, listens, follows up on what you say, and raises the difficulty as you do well. Choose a 45 or 60 minute full interview or a quick six-question round. You get a rating, a results dashboard with charts, and your recordings.</p></div>
        <button class="btn" type="button" id="rnd-new">Start an interview</button></div>
      <div id="rnd-history" class="small muted" style="margin-top:.8rem">Loading rounds…</div>`;
    $("#rnd-new").addEventListener("click", () => setup());
    try {
      const { rounds, recommended_level } = await api("GET", "/api/rounds");
      if (!rounds.length) {
        $("#rnd-history").textContent = "No interviews yet. Start one to get your first rating.";
        return;
      }
      $("#rnd-history").innerHTML = `<div class="table-wrap"><table class="tables"><thead><tr>
          <th>When (UTC)</th><th>Company</th><th>Role</th><th>Type</th><th>Start level</th><th>Score</th><th>Status</th><th></th></tr></thead><tbody>
          ${rounds.map((r) => `<tr><td>${esc(r.created_at)}</td><td>${esc(r.company)}</td><td>${esc(r.role)}</td>
            <td>${r.duration_minutes ? `${esc(r.duration_minutes)} min interview` : "Quick round"}</td>
            <td>${esc(LEVEL_NAMES[r.level] || r.level)}</td><td>${r.total_score == null ? "–" : esc(r.total_score)}</td>
            <td>${r.completed_at ? "Finished" : "In progress"}</td>
            <td><button class="btn ghost" type="button" data-open="${esc(r.id)}">${r.completed_at ? "Results" : "Continue"}</button></td></tr>`).join("")}
          </tbody></table></div>
        <p class="small muted">Next suggested start level: <strong>${esc(LEVEL_NAMES[recommended_level] || recommended_level)}</strong>. Recordings stay in this browser. Download any recording to keep it.</p>`;
      host.querySelectorAll("[data-open]").forEach((button) => button.addEventListener("click", () => openRound(button.dataset.open)));
    } catch (error) {
      $("#rnd-history").textContent = error.message;
    }
  }

  // ---------- set-up: filled from the resume audit, or from an uploaded resume ----------

  function readAsBase64(file) {
    return new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(String(reader.result).split(",")[1] || "");
      reader.onerror = () => reject(new Error("The file could not be read."));
      reader.readAsDataURL(file);
    });
  }

  function words(text) { return String(text || "").trim() ? String(text).trim().split(/\s+/).length : 0; }

  function setup() {
    closeRoom();
    const p = prefs();
    host.innerHTML = `<div class="row between"><h2>Set up your interview</h2><button class="btn ghost" type="button" id="rnd-back">Back</button></div>
      <form id="rnd-form" class="stack" novalidate>
        <fieldset class="field"><legend>Interview type</legend>
          <label class="rnd-radio"><input type="radio" name="rnd-type" value="45" checked> <span>Full interview · 45 minutes</span></label>
          <label class="rnd-radio"><input type="radio" name="rnd-type" value="60"> <span>Full interview · 60 minutes</span></label>
          <label class="rnd-radio"><input type="radio" name="rnd-type" value="0"> <span>Quick round · 6 questions</span></label>
        </fieldset>
        <div class="field" id="rnd-source-wrap" hidden><label for="rnd-source">Job and resume</label>
          <select id="rnd-source"></select>
          <p class="small muted" id="rnd-source-note"></p></div>
        <div class="grid grid-2">
          <div class="field"><label for="rnd-company">Company</label><input id="rnd-company" maxlength="120" required></div>
          <div class="field"><label for="rnd-role">Role</label><input id="rnd-role" maxlength="120" required></div>
        </div>
        <div class="grid grid-2">
          <div class="field"><label for="rnd-level">Start level</label>
            <select id="rnd-level"><option value="easy">Easy: warm-up and fundamentals</option><option value="hard">Hard: design and trade-offs</option></select>
            <p class="small muted">Sam moves up a level after strong answers, up to Expert, and eases off after weak ones.</p></div>
          <div class="field"><label for="rnd-confidence">How confident do you feel right now?</label>
            <select id="rnd-confidence"><option value="">Choose</option><option value="1">1: not at all</option><option value="2">2</option><option value="3">3</option><option value="4">4</option><option value="5">5: very</option></select></div>
        </div>
        <div class="field"><label for="rnd-worry">What worries you most about this interview? (optional)</label>
          <input id="rnd-worry" maxlength="300" placeholder="For example: system design, or explaining a gap"></div>
        <div class="field"><label for="rnd-jd">Job description</label>
          <textarea id="rnd-jd" rows="7" maxlength="30000" required placeholder="Paste the full posting"></textarea></div>
        <div class="field"><span class="label-like" id="rnd-resume-label">Resume</span>
          <div class="row rnd-upload">
            <label class="btn ghost" for="rnd-file">Upload resume</label>
            <input type="file" id="rnd-file" class="sr-only" accept=".pdf,.docx,.txt,.md,application/pdf,application/vnd.openxmlformats-officedocument.wordprocessingml.document,text/plain">
            <span class="small muted" id="rnd-file-note">PDF, Word (.docx) or text, up to 3 MB. Or paste it below.</span>
          </div>
          <textarea id="rnd-resume" rows="5" maxlength="60000" aria-labelledby="rnd-resume-label" placeholder="Your resume text appears here. Leave it empty to use your latest resume audit."></textarea></div>
        <fieldset class="field"><legend>During the interview</legend>
          <label class="rnd-radio"><input type="checkbox" id="rnd-voice"${p.voice ? " checked" : ""}> <span>Sam speaks out loud</span></label>
          <label class="rnd-radio"><input type="checkbox" id="rnd-handsfree"${p.handsFree ? " checked" : ""}> <span>Answer by voice: Sam listens and moves on when you finish</span></label>
          <label class="rnd-radio"><input type="checkbox" id="rnd-show"> <span>Show my score after every answer</span></label>
        </fieldset>
        <p class="small muted">Use Chrome or Edge with headphones for the best voice experience. Your camera and microphone record each answer. Recordings stay in this browser; you can watch and download them during and after the interview.</p>
        <p class="small muted" id="rnd-setup-note"></p>
        <div><button class="btn" type="submit" id="rnd-start">Start interview</button></div>
      </form>`;
    $("#rnd-back").addEventListener("click", home);
    host.querySelectorAll("input[name=rnd-type]").forEach((radio) => radio.addEventListener("change", () => {
      $("#rnd-show").checked = radio.value === "0" && radio.checked ? true : $("#rnd-show").checked;
    }));
    $("#rnd-confidence").addEventListener("change", (event) => {
      const value = Number(event.target.value);
      if (value) $("#rnd-level").value = value <= 2 ? "easy" : value >= 4 ? "hard" : $("#rnd-level").value;
      $("#rnd-setup-note").textContent = value <= 2
        ? "Your confidence is low, so the interview starts easy. You can still change the level."
        : value >= 4 ? "Confident? The interview starts hard. Change it if you want to ease in."
        : "";
    });

    const fill = (src, note) => {
      if (!src) return;
      if (src.company) $("#rnd-company").value = src.company;
      if (src.role) $("#rnd-role").value = src.role;
      if (src.jd_text) $("#rnd-jd").value = src.jd_text;
      if (src.resume_text) {
        $("#rnd-resume").value = src.resume_text;
        $("#rnd-file-note").textContent = `Using the resume from your audit (${words(src.resume_text)} words). Upload a different file to replace it.`;
      }
      $("#rnd-source-note").textContent = note || "";
    };
    api("GET", "/api/rounds/sources").then((sources) => {
      if (!sources) return;
      if (!sources.audits.length) {
        if (sources.previous) {
          fill(sources.previous, "");
          $("#rnd-setup-note").textContent = "Filled in from your last interview. Change anything you like, or run a resume audit to tailor it.";
          if (sources.previous.resume_text) $("#rnd-file-note").textContent = `Using the resume from your last interview (${words(sources.previous.resume_text)} words). Upload a different file to replace it.`;
        }
        return;
      }
      $("#rnd-source-wrap").hidden = false;
      $("#rnd-source").innerHTML = sources.audits.map((a) =>
        `<option value="${esc(a.id)}">${esc(a.company)} · ${esc(a.role)} · audited ${esc(String(a.created_at).slice(0, 10))}${a.has_jd ? "" : " (no job description)"}</option>`).join("")
        + `<option value="">Another job: I'll enter it myself</option>`;
      if (sources.latest) {
        $("#rnd-source").value = sources.latest.id;
        fill(sources.latest, "Filled in from your resume audit. Change anything you like.");
      }
    }).catch(() => { /* the form still works without it */ });
    $("#rnd-source").addEventListener("change", async (event) => {
      const id = event.target.value;
      if (!id) {
        ["#rnd-company", "#rnd-role", "#rnd-jd", "#rnd-resume"].forEach((s) => { $(s).value = ""; });
        $("#rnd-source-note").textContent = "Enter the job and your resume below.";
        $("#rnd-file-note").textContent = "PDF, Word (.docx) or text, up to 3 MB. Or paste it below.";
        return;
      }
      try { fill(await api("GET", `/api/rounds/sources/${encodeURIComponent(id)}`), "Filled in from this resume audit."); }
      catch (error) { toast(error.message, "error"); }
    });
    $("#rnd-file").addEventListener("change", async (event) => {
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      const note = $("#rnd-file-note");
      if (file.size > MAX_UPLOAD) { note.textContent = "That file is larger than 3 MB."; return; }
      note.textContent = `Reading ${file.name}…`;
      try {
        const extracted = await api("POST", "/api/resume/extract", { filename: file.name, file_base64: await readAsBase64(file) });
        $("#rnd-resume").value = extracted.text;
        note.textContent = `✓ ${file.name}: ${extracted.words} words read. Check the text below.`;
      } catch (error) {
        note.textContent = error.message;
      }
      event.target.value = "";
    });

    $("#rnd-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const company = $("#rnd-company").value.trim();
      const role = $("#rnd-role").value.trim();
      const jd = $("#rnd-jd").value.trim();
      if (!company || !role || !jd) { toast("Enter the company, the role, and the job description.", "error"); return; }
      const duration = Number(host.querySelector("input[name=rnd-type]:checked").value) || null;
      const confidence = Number($("#rnd-confidence").value) || null;
      savePrefs({ voice: $("#rnd-voice").checked, handsFree: $("#rnd-handsfree").checked });
      const button = $("#rnd-start");
      button.disabled = true;
      button.textContent = "Preparing your interview…";
      try {
        const payload = await api("POST", "/api/rounds", {
          company, role, level: $("#rnd-level").value, jd_text: jd, duration,
          show_scores: $("#rnd-show").checked,
          resume_text: $("#rnd-resume").value.trim(),
          audit_id: $("#rnd-source").value || undefined,
          questionnaire: { confidence, worry: $("#rnd-worry").value.trim() },
        });
        enterRoom(payload, "start");
      } catch (error) {
        toast(error.message, "error");
        button.disabled = false;
        button.textContent = "Start interview";
      }
    });
  }

  // ---------- the interview room ----------

  function clock(seconds) {
    const s = Math.max(0, Math.round(seconds));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const sec = String(s % 60).padStart(2, "0");
    return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
  }

  function remainingSeconds() {
    if (!current || !current.ends_at || !room) return null;
    return (Date.parse(current.ends_at) - (Date.now() + room.skew)) / 1000;
  }

  function enterRoom(payload, how) {
    closeRoom();
    current = payload;
    const p = prefs();
    room = {
      skew: payload.server_now ? Date.parse(payload.server_now) - Date.now() : 0,
      lastSection: how === "start" ? null : (payload.current || {}).section,
      voice: p.voice, handsFree: p.handsFree, busy: false, warned: false, ending: false,
      startedAt: Date.now(), questionStartedAt: Date.now(), answered: 0, phase: "speaking",
      typed: false, prompts: 0, heardLevel: 0,
    };
    const full = payload.mode === "full";
    host.scrollIntoView({ block: "start" });
    host.innerHTML = `<div class="room">
        <div class="room-top">
          <div><h2>${esc(payload.company)} · ${esc(payload.role)}</h2>
            <p class="small muted" id="room-where"></p></div>
          <div class="room-actions">
            <span class="room-level" id="room-level" title="Question level"></span>
            <span class="room-clock" id="room-clock" aria-label="${full ? "Time remaining" : "Time elapsed"}">0:00</span>
            <button class="btn ghost" type="button" id="room-voice" aria-pressed="${room.voice}">${room.voice ? "Mute Sam" : "Unmute Sam"}</button>
            <button class="btn ghost" type="button" id="room-end">End interview</button>
            <button class="btn ghost" type="button" id="room-leave">Leave and continue later</button>
          </div>
        </div>
        <div class="room-confirm card" id="room-confirm" hidden role="alertdialog" aria-labelledby="room-confirm-text">
          <p id="room-confirm-text">End the interview now? You get results for the questions you answered, and anything in the answer box is submitted.</p>
          <div class="row"><button class="btn danger" type="button" id="room-confirm-yes">End now</button>
            <button class="btn ghost" type="button" id="room-confirm-no">Keep going</button></div>
        </div>
        <div class="room-progress" id="room-progress" aria-label="Interview sections"></div>
        <div class="room-stage">
          <div class="room-tile room-interviewer" id="room-avatar"></div>
          <div class="room-tile room-self" id="room-self">
            <video id="room-preview" autoplay playsinline muted aria-label="Your camera"></video>
            <div class="room-self-tag"><span class="rec-dot" id="room-rec" hidden></span><span>You</span></div>
            <p class="small muted room-cam" id="room-cam">Starting camera and microphone…</p>
          </div>
        </div>
        <section class="card strong room-question" aria-live="polite">
          <p class="small muted" id="room-qmeta"></p>
          <p class="question" id="room-qtext">Sam is getting ready…</p>
        </section>
        <section class="room-answer">
          <div class="room-listen" id="room-listen" data-phase="speaking">
            <span class="listen-meter" aria-hidden="true"><i></i><i></i><i></i><i></i><i></i></span>
            <span class="small" id="room-listen-text">Sam is speaking…</span>
            <span class="listen-wrap" id="room-wrap" hidden><span class="listen-wrap-bar" id="room-wrap-bar"></span></span>
          </div>
          <label class="sr-only" for="room-answer-text">Your answer</label>
          <textarea id="room-answer-text" rows="6" maxlength="4000" placeholder="Speak your answer, or type it here. Cover the context, what you did, and the result." disabled></textarea>
          <div class="row between">
            <div class="row"><button class="btn ghost" type="button" id="room-mic" hidden>Pause listening</button>
              <button class="btn ghost" type="button" id="room-repeat">Repeat the question</button></div>
            <div class="row"><span class="small muted" id="room-count">0 / 4000</span>
              <button class="btn" type="button" id="room-submit" disabled>I'm done</button></div>
          </div>
        </section>
        <div id="room-feedback" aria-live="polite"></div>
        <section class="card room-last" id="room-last" hidden></section>
      </div>`;

    avatar = window.SkillUpAvatar
      ? window.SkillUpAvatar.create($("#room-avatar"), { name: "Sam", role: "Interviewer", voice: room.voice })
      : null;
    renderProgress();
    $("#room-voice").addEventListener("click", () => {
      room.voice = !room.voice;
      savePrefs({ voice: room.voice });
      if (avatar) avatar.setVoice(room.voice);
      $("#room-voice").textContent = room.voice ? "Mute Sam" : "Unmute Sam";
      $("#room-voice").setAttribute("aria-pressed", String(room.voice));
    });
    $("#room-leave").addEventListener("click", () => { closeRoom(); home(); toast("Interview saved. Continue it from Interview rounds.", "success"); });
    $("#room-end").addEventListener("click", () => { $("#room-confirm").hidden = false; $("#room-confirm-yes").focus(); });
    $("#room-confirm-no").addEventListener("click", () => { $("#room-confirm").hidden = true; $("#room-end").focus(); });
    $("#room-confirm-yes").addEventListener("click", () => { $("#room-confirm").hidden = true; endInterview("button"); });
    $("#room-repeat").addEventListener("click", () => repeatQuestion(false));
    const box = $("#room-answer-text");
    box.addEventListener("input", () => {
      // The candidate is typing: Sam stops deciding when the answer ends, and waits for "I'm done".
      updateCount();
      if (!room.typed && room.phase === "listening") {
        room.typed = true;
        if (listener) listener.setManual(true);
        listenStatus("typing", "You're typing. Press “I'm done” or Ctrl+Enter when you've finished.");
      }
    });
    box.addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") submitAnswer();
    });
    $("#room-mic").addEventListener("click", () => {
      if (!listener || room.phase !== "listening") return;
      if (room.micPaused) {
        room.micPaused = false;
        listener.resume();
        listener.setManual(room.typed);
        $("#room-mic").textContent = "Pause listening";
        listenStatus("listening", "Listening again.");
      } else {
        room.micPaused = true;
        listener.pause();
        $("#room-mic").textContent = "Resume listening";
        listenStatus("paused", "Listening is paused. Type, or resume when you're ready.");
      }
    });
    $("#room-submit").addEventListener("click", () => submitAnswer());

    startCapture($("#room-preview")).then((ok) => {
      if (!room) return;
      $("#room-cam").textContent = ok ? "" : "Camera or microphone is off. Allow access to record your answers. You can still type.";
      $("#room-cam").hidden = ok;
      if (room.handsFree && window.SkillUpListener) {
        listener = window.SkillUpListener.create(ok ? stream : null, {
          onText: (text) => { if (!room || room.typed) return; box.value = text; updateCount(); },
          onVoice: (talking, level) => {
            if (!room) return;
            $("#room-listen").classList.toggle("hearing", talking);
            if (talking) $("#room-listen").style.setProperty("--level", String(Math.min(1, level * 14)));
            if (avatar) avatar.hear(talking);
          },
          onCountdown: (fraction) => {
            if (!room) return;
            $("#room-wrap").hidden = fraction === null;
            if (fraction !== null) {
              $("#room-wrap-bar").style.width = `${Math.round(fraction * 100)}%`;
              listenStatus("wrapping", "Sounds like you've finished. Keep talking to add more.");
            } else if (room.phase === "listening" && !room.typed && !room.micPaused) {
              listenStatus("listening", "Listening…");
            }
          },
          onEnd: (text) => endOfAnswer(text),
          onSilence: (ms) => silenceNudge(ms),
          onStatus: (message) => {
            if (!room) return;
            listenStatus(room.phase, message);
            $("#room-mic").hidden = !listener || !listener.canTranscribe;
          },
        });
        if (!listener.canTranscribe) {
          listenStatus(room.phase, "Speech-to-text needs Chrome or Edge. Type your answers and press “I'm done”.");
        }
        // Camera permission can take longer than Sam's first question: start listening now if the answer is open.
        if (room.phase === "listening" && !room.typed) {
          listener.begin(box.value);
          if (!listener.canTranscribe) listener.setManual(true);
          else listenStatus("listening", "Listening… take your time.");
        }
      }
      $("#room-mic").hidden = !listener || !listener.canTranscribe;
    });
    timer = setInterval(updateClock, 1000);
    updateClock();

    const sections = payload.sections || [];
    const opening = how === "start"
      ? (full
        ? `Hi, I'm Sam. Thanks for making the time today. I'll be interviewing you for the ${payload.role} role at ${payload.company}. We have about ${payload.duration_minutes} minutes, in ${sections.length} parts: ${sections.join(", ").toLowerCase()}. Just talk to me as you would in a real interview, and take a moment to think whenever you need one. ${room.handsFree ? "When you've finished an answer, just pause, and I'll pick it up from there." : ""} Let's start.`
        : `Hi, I'm Sam. This is a short practice round for ${payload.role} at ${payload.company}, with six questions. ${room.handsFree ? "Answer out loud, and pause when you've finished." : ""} Let's begin.`)
      : "Welcome back. Let's pick up where we left off.";
    if (full && how !== "start" && remainingSeconds() !== null && remainingSeconds() <= 0) { endInterview("time"); return; }
    if (avatar) avatar.smile(1600);
    askCurrent(opening);
  }

  function updateCount() {
    const box = $("#room-answer-text");
    if (box) $("#room-count").textContent = `${box.value.length} / 4000`;
  }

  function listenStatus(phase, text) {
    const el = $("#room-listen");
    if (!el) return;
    el.dataset.phase = phase;
    $("#room-listen-text").textContent = text;
  }

  function say(text, after) {
    if (!avatar) return Promise.resolve(true);
    return avatar.speak(text, after);
  }

  function renderProgress() {
    if (!current) return;
    const sections = current.sections || [];
    const active = current.current ? current.current.section : null;
    const activeIndex = sections.indexOf(active);
    $("#room-progress").innerHTML = sections.map((s, i) =>
      `<span class="room-step${i < activeIndex ? " done" : i === activeIndex ? " active" : ""}">${i < activeIndex ? "✓ " : ""}${esc(s)}</span>`).join("");
  }

  function updateClock() {
    if (!room || !current) return;
    const el = $("#room-clock");
    if (!el) return;
    const remaining = remainingSeconds();
    if (remaining === null) { el.textContent = clock((Date.now() - room.startedAt) / 1000); return; }
    el.textContent = `${clock(remaining)} left`;
    el.classList.toggle("low", remaining <= 300);
    if (remaining <= 300 && !room.warned) { room.warned = true; toast("About five minutes left in the interview.", "info"); }
    if (remaining <= 0 && !room.ending) endInterview("time");
  }

  function showLevel(q, change) {
    const el = $("#room-level");
    if (!el || !q) return;
    const index = LEVELS.indexOf(q.difficulty);
    el.innerHTML = `<span class="level-dots" aria-hidden="true">${LEVELS.map((_, i) => `<i class="${i <= index ? "on" : ""}"></i>`).join("")}</span>
      Level: ${esc(LEVEL_NAMES[q.difficulty] || q.difficulty)}${change === "up" ? " ▲" : change === "down" ? " ▼" : ""}`;
    el.classList.toggle("up", change === "up");
    el.setAttribute("aria-label", `Question level ${LEVEL_NAMES[q.difficulty] || q.difficulty}${change === "up" ? ", raised" : change === "down" ? ", lowered" : ""}`);
  }

  async function askCurrent(lead, change) {
    if (!room || !current) return;
    const q = current.current;
    if (!q) { finishAndShow(current); return; }
    room.phase = "speaking";
    room.typed = false;
    room.prompts = 0;
    room.micPaused = false;
    if (listener) listener.pause();
    renderProgress();
    showLevel(q, change);
    const where = current.mode === "full"
      ? `Part ${q.section_index + 1} of ${(current.sections || []).length}: ${q.section} · question ${q.idx + 1} of about ${q.total}`
      : `Question ${q.idx + 1} of ${q.total}`;
    $("#room-where").textContent = where;
    $("#room-qmeta").textContent = `${q.section || q.kind} · ${LEVEL_NAMES[q.difficulty] || q.difficulty}${q.kind === "followup" ? ` · follow-up${q.focus ? ` on “${q.focus}”` : ""}` : ""}`;
    $("#room-qtext").textContent = q.question;
    const answerBox = $("#room-answer-text");
    answerBox.value = "";
    answerBox.disabled = true;
    updateCount();
    $("#room-submit").disabled = true;
    $("#room-mic").textContent = "Pause listening";
    listenStatus("speaking", "Sam is speaking…");
    let transition = "";
    if (room.lastSection && q.section && q.section !== room.lastSection) transition = `Let's move on to ${q.section.toLowerCase()}. `;
    room.lastSection = q.section;
    const spoken = await say([lead, transition + q.question].filter(Boolean).join(" "), "listening");
    if (!room || current.current !== q) return;
    if (spoken === false && avatar) return;  // interrupted, for example by ending the interview
    openAnswer();
  }

  function openAnswer() {
    if (!room) return;
    room.phase = "listening";
    const answerBox = $("#room-answer-text");
    answerBox.disabled = false;
    $("#room-submit").disabled = false;
    room.questionStartedAt = Date.now();
    startRecording();
    $("#room-rec").hidden = !recorder;
    if (avatar) avatar.setState("listening");
    if (listener && !room.micPaused) {
      listener.begin(answerBox.value);
      listenStatus("listening", listener.canTranscribe ? "Listening… take your time." : "Type your answer and press “I'm done”.");
      if (!listener.canTranscribe) listener.setManual(true);
    } else {
      answerBox.focus({ preventScroll: true });
      listenStatus("typing", "Type your answer, then press “I'm done” or Ctrl+Enter.");
    }
  }

  // Quiet for a long time before answering: Sam checks in, once gently and once with an offer to repeat.
  async function silenceNudge(ms) {
    if (!room || room.phase !== "listening" || room.typed || room.busy || room.micPaused) return;
    if (!listener || !listener.canTranscribe) return;
    const text = room.prompts === 0 && ms > 30000 ? "Take your time. It's fine to think out loud."
      : room.prompts === 1 && ms > 80000 ? "Would you like me to repeat the question? Just say “repeat the question”, or start whenever you're ready."
      : "";
    if (!text) return;
    room.prompts += 1;
    room.phase = "speaking";
    listener.pause();
    const spoken = await say(text, "listening");
    if (!room || (spoken === false && avatar) || room.phase !== "speaking") return;
    room.phase = "listening";
    listener.begin($("#room-answer-text").value);
  }

  async function repeatQuestion(spokenRequest, clarify) {
    if (!room || !current || !current.current || room.busy) return;
    const answerOpen = !$("#room-answer-text").disabled;
    room.phase = "speaking";
    if (listener) listener.pause();
    listenStatus("speaking", "Sam is speaking…");
    const intro = clarify ? "Sure, let me say it another way. Here's what I'm asking:" : spokenRequest ? "Of course." : "";
    const spoken = await say([intro, current.current.question].filter(Boolean).join(" "), "listening");
    if (!room || (spoken === false && avatar)) return;
    if (spokenRequest) $("#room-answer-text").value = "";
    // Asked again before the answer had opened (Sam was still talking): open it now.
    if (!answerOpen) { openAnswer(); return; }
    room.phase = "listening";
    if (listener && !room.micPaused) {
      listener.begin($("#room-answer-text").value);
      listener.setManual(room.typed || !listener.canTranscribe);
      listenStatus("listening", "Listening… take your time.");
    }
  }

  // The listener decided the candidate has finished speaking.
  function endOfAnswer(text) {
    if (!room || room.phase !== "listening" || room.busy) return;
    const ask = window.SkillUpListener.intent(text);
    if (ask === "repeat" || ask === "clarify") { repeatQuestion(true, ask === "clarify"); return; }
    if (!room.typed) $("#room-answer-text").value = text;
    submitAnswer("voice");
  }

  async function submitAnswer(how) {
    if (!room || room.busy || !current || !current.current || room.phase !== "listening") return;
    const answer = $("#room-answer-text").value.trim();
    if (!answer) { toast("Speak or type an answer first.", "error"); return; }
    room.busy = true;
    room.phase = "processing";
    const button = $("#room-submit");
    button.disabled = true;
    $("#room-answer-text").disabled = true;
    const q = current.current;
    if (listener) listener.pause();
    listenStatus("processing", "Sam is thinking about your answer…");
    if (avatar) { avatar.setState("thinking"); if (how === "voice") avatar.nod(0.7); }
    try {
      const blob = await stopRecording();
      $("#room-rec").hidden = true;
      const seconds = Math.min(7200, Math.round((Date.now() - room.questionStartedAt) / 1000));
      const payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/answer`, { answer, seconds });
      if (!room) return;
      room.answered += 1;
      if (blob) {
        saveRecording(`${current.id}:${q.idx}`, blob)
          .then(() => showLastRecording(q, blob))
          .catch(() => toast("Recording could not be saved in this browser.", "error"));
      }
      room.busy = false;
      afterAnswer(payload);
    } catch (error) {
      toast(error.message, "error");
      if (!room) return;
      room.busy = false;
      room.phase = "listening";
      button.disabled = false;
      $("#room-answer-text").disabled = false;
      if (avatar) avatar.setState("listening");
      // Don't send again by itself: the candidate decides when to retry.
      if (listener && !room.micPaused) { listener.reopen(); listener.setManual(true); listener.resume(); }
      listenStatus("typing", "That didn't send. Press “I'm done” to try again.");
    }
  }

  function showLastRecording(q, blob) {
    const panel = $("#room-last");
    if (!panel || !current) return;
    const name = `${fileSafe(current.company + " " + current.role + " Q" + (q.idx + 1))}.webm`;
    panel.hidden = false;
    panel.innerHTML = `<div class="row between"><p class="small"><strong>Answer ${esc(q.idx + 1)} recorded.</strong> Watch or download it now; all recordings are also on your results page.</p>
      <div class="row"><button class="btn ghost" type="button" id="room-last-watch">Watch</button>
      <button class="btn ghost" type="button" id="room-last-dl">Download</button></div></div><div id="room-last-player"></div>`;
    $("#room-last-watch").addEventListener("click", () => {
      $("#room-last-player").innerHTML = `<video class="rnd-video" controls playsinline src="${URL.createObjectURL(blob)}"></video>`;
    });
    $("#room-last-dl").addEventListener("click", () => downloadBlob(blob, name));
  }

  async function afterAnswer(payload) {
    const finished = payload.finished === true;
    const last = payload.last || {};
    if (current.show_scores && last.feedback) {
      $("#room-feedback").innerHTML = `<section class="card room-score" aria-label="Score for your last answer">
          <div class="row between"><h3>Last answer: ${esc(last.score)} / 100</h3><span class="tag">${esc(last.feedback.category)}</span></div>
          <p class="small"><strong>Strength:</strong> ${esc(last.feedback.strength_note)}</p>
          <p class="small"><strong>Next time:</strong> ${esc(last.feedback.improvement_area)}</p>
        </section>`;
    }
    const ack = last.ack || "Thank you.";
    if (finished) { finishAndShow(payload, ack); return; }
    current = payload;
    let lead = ack;
    const remaining = remainingSeconds();
    if (remaining !== null && remaining <= 300 && !room.fiveSaid) { room.fiveSaid = true; lead += " We have about five minutes left."; }
    askCurrent(lead, last.level_change);
  }

  async function endInterview(reason) {
    if (!room || room.ending) return;
    room.ending = true;
    const typed = $("#room-answer-text") ? $("#room-answer-text").value.trim() : "";
    if (avatar) avatar.stop();
    if (listener) listener.pause();
    try {
      let payload = null;
      if (typed && current && current.current && room.phase === "listening") {
        const blob = await stopRecording();
        const q = current.current;
        payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/answer`,
          { answer: typed, seconds: Math.min(7200, Math.round((Date.now() - room.questionStartedAt) / 1000)) });
        if (blob) saveRecording(`${current.id}:${q.idx}`, blob).catch(() => {});
      }
      if (!payload || !payload.finished) {
        payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/finish`, {});
      }
      if (reason === "time") await say("We're out of time, so let's stop there. Thank you, that's the end of the interview.");
      finishAndShow(payload, null, true);
    } catch (error) {
      toast(error.message, "error");
      if (room) room.ending = false;
      if (reason === "time") { closeRoom(); home(); }
    }
  }

  async function finishAndShow(payload, ack, alreadySaid) {
    if (room && !alreadySaid) {
      room.ending = true;
      if (listener) listener.pause();
      listenStatus("speaking", "Sam is wrapping up…");
      await say(`${ack ? ack + " " : ""}That brings us to the end of the interview. Thank you for your time today. Your results and recordings are ready.`);
    }
    closeRoom();
    renderResults(payload);
  }

  async function openRound(id) {
    closeRoom();
    try {
      const detail = await api("GET", `/api/rounds/${encodeURIComponent(id)}`);
      if (!detail.completed_at && detail.current) enterRoom(detail, "resume");
      else renderResults(detail);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  // ---------- charts (inline SVG and HTML, one series color, text in text colors) ----------

  function barPath(x, top, w, h) {
    const r = Math.min(4, w / 2, h);
    const base = top + h;
    return `M${x} ${base} L${x} ${top + r} Q${x} ${top} ${x + r} ${top} L${x + w - r} ${top} Q${x + w} ${top} ${x + w} ${top + r} L${x + w} ${base} Z`;
  }

  function tipAttrs(value, label) {
    return `data-tip-value="${esc(value)}" data-tip-label="${esc(label)}" tabindex="0"`;
  }

  function niceMax(max) {
    const raw = Math.max(1, max) / 4;
    const step = [1, 2, 5, 10, 20, 25, 50].find((n) => n >= raw) || Math.ceil(raw / 50) * 50;
    return { step, top: step * Math.ceil(Math.max(1, max) / step) };
  }

  // Charts draw at the width of their container (1 SVG unit = 1 CSS pixel), so text never shrinks.
  function columnChart(items, { max = 100, unit = "", pass = null, label }, W) {
    if (!items.length) return `<p class="small muted">No data yet.</p>`;
    const H = 220, L = 34, R = pass === null ? 12 : 62, T = 18, B = 26;
    const pw = Math.max(60, W - L - R), ph = H - T - B;
    const scale = max === 100 ? { step: 25, top: 100 } : niceMax(max);
    const top = scale.top;
    const band = pw / items.length;
    const bw = Math.min(24, Math.max(4, band - 6));
    const y = (v) => T + ph - (Math.max(0, Math.min(top, v)) / top) * ph;
    const ticks = [];
    for (let t = 0; t <= top + 1e-9; t += scale.step) ticks.push(Math.round(t * 100) / 100);
    const grid = ticks.map((t) => `<line x1="${L}" x2="${L + pw}" y1="${y(t)}" y2="${y(t)}" class="viz-grid"/>
      <text x="${L - 6}" y="${y(t) + 4}" text-anchor="end" class="viz-tick">${t}</text>`).join("");
    const values = items.map((i) => i.value);
    const hiAt = values.indexOf(Math.max(...values)), loAt = values.indexOf(Math.min(...values));
    const every = Math.max(1, Math.ceil(items.length / Math.max(1, Math.floor(pw / 34))));
    const bars = items.map((item, i) => {
      const x = L + band * i + (band - bw) / 2;
      const yTop = y(item.value);
      const h = T + ph - yTop;
      const labelIt = i === hiAt || i === loAt;  // label the highest and the lowest once; the rest are in the tooltip and table
      return `<g class="viz-col" ${tipAttrs(item.display || `${item.value}${unit}`, item.tip)}>
          <rect x="${L + band * i}" y="${T}" width="${band}" height="${ph}" fill="transparent"/>
          ${h > 0.5 ? `<path d="${barPath(x, yTop, bw, h)}" fill="${MARK}"/>` : ""}
          ${labelIt ? `<text x="${x + bw / 2}" y="${yTop - 6}" text-anchor="middle" class="viz-label">${esc(item.display || item.value)}</text>` : ""}
          ${i % every === 0 ? `<text x="${x + bw / 2}" y="${H - 8}" text-anchor="middle" class="viz-tick">${esc(item.short)}</text>` : ""}</g>`;
    }).join("");
    const ref = pass === null ? "" : `<line x1="${L}" x2="${L + pw}" y1="${y(pass)}" y2="${y(pass)}" class="viz-ref"/>
      <text x="${L + pw + 6}" y="${y(pass) + 4}" class="viz-ref-label">Pass ${pass}</text>`;
    return `<svg class="viz" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(label)}">${grid}${bars}${ref}</svg>`;
  }

  function barList(rows, { pass = PASS } = {}) {
    if (!rows.length) return `<p class="small muted">No data yet.</p>`;
    return `<div class="viz-bars">${rows.map((r) => `
      <div class="viz-row" ${tipAttrs(`${r.value}`, r.label)}>
        <span class="viz-row-label">${esc(r.label)}</span>
        <span class="viz-track">${pass === null ? "" : `<span class="viz-pass" style="left:${pass}%"></span>`}<span class="viz-fill" style="width:${Math.max(0, Math.min(100, r.value))}%"></span></span>
        <span class="viz-row-value">${esc(r.value)}</span></div>`).join("")}
      ${pass === null ? "" : `<p class="small muted viz-note">Dashed line: pass mark ${pass}.</p>`}</div>`;
  }

  function skillsChart(axisScores, width) {
    const asked = AXES.filter((a) => axisScores[a] != null);
    const notAsked = AXES.filter((a) => axisScores[a] == null).map((a) => AXIS_NAMES[a]);
    const note = notAsked.length ? `<p class="small muted viz-note">Not part of this interview: ${esc(notAsked.join(", "))}.</p>` : "";
    if (asked.length < 3) {
      // A radar needs at least three skills to have a shape; fewer read better as bars.
      return barList(asked.map((a) => ({ label: AXIS_NAMES[a], value: axisScores[a] }))) + note;
    }
    const W = Math.min(width, 480);
    const cx = W / 2;
    const R = Math.max(56, Math.min(120, W / 2 - 92));
    const cy = R + 30;
    const H = 2 * R + 64;
    const point = (i, v) => {
      const a = -Math.PI / 2 + (i * 2 * Math.PI) / AXES.length;
      return [cx + Math.cos(a) * (R * v) / 100, cy + Math.sin(a) * (R * v) / 100];
    };
    const poly = (vals) => vals.map(([i, v]) => point(i, v).map((n) => n.toFixed(1)).join(",")).join(" ");
    const all = (v) => AXES.map((_, i) => [i, v]);
    const rings = [25, 50, 75, 100].map((v) => `<polygon points="${poly(all(v))}" class="viz-grid" fill="none"/>`).join("");
    const spokes = AXES.map((_, i) => { const [x, y] = point(i, 100); return `<line x1="${cx}" y1="${cy}" x2="${x.toFixed(1)}" y2="${y.toFixed(1)}" class="viz-grid"/>`; }).join("");
    const shape = AXES.map((a, i) => [i, axisScores[a]]).filter(([, v]) => v != null);
    const dots = shape.map(([i, v]) => {
      const [x, y] = point(i, v);
      return `<g ${tipAttrs(v, AXIS_NAMES[AXES[i]])}><circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="12" fill="transparent"/>
        <circle cx="${x.toFixed(1)}" cy="${y.toFixed(1)}" r="4.5" fill="${MARK}" stroke="#0a1222" stroke-width="2"/></g>`;
    }).join("");
    const labels = AXES.map((a, i) => {
      const [x, y] = point(i, 100);
      const dx = x - cx, dy = y - cy;
      const anchor = dx < -6 ? "end" : dx > 6 ? "start" : "middle";
      const lx = x + (anchor === "end" ? -8 : anchor === "start" ? 8 : 0);
      const ly = y + (dy < -6 ? -20 : dy > 6 ? 16 : -2);
      const v = axisScores[a] == null ? "not asked" : axisScores[a];
      return `<text x="${lx.toFixed(1)}" y="${ly.toFixed(1)}" text-anchor="${anchor}" class="viz-tick">${esc(AXIS_NAMES[a])}
        <tspan x="${lx.toFixed(1)}" dy="13" class="${axisScores[a] == null ? "viz-tick" : "viz-label"}">${esc(v)}</tspan></text>`;
    }).join("");
    return `<svg class="viz viz-radar" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Skill scores for this interview">
      ${rings}${spokes}
      <polygon points="${poly(all(PASS))}" fill="none" class="viz-ref"/>
      <polygon points="${poly(shape)}" fill="${MARK}" fill-opacity=".12" stroke="${MARK}" stroke-width="2" stroke-linejoin="round"/>
      ${dots}${labels}</svg>
      <p class="small muted viz-note">Dashed ring: pass mark ${PASS}.</p>${note}`;
  }

  function trendChart(points, currentId, W) {
    if (points.length < 2) return `<p class="small muted">Finish another interview to see your progress over time.</p>`;
    const H = 200, L = 34, R = 62, T = 18, B = 26;
    const pw = Math.max(60, W - L - R), ph = H - T - B;
    const x = (i) => L + (pw * i) / (points.length - 1);
    const y = (v) => T + ph - (v / 100) * ph;
    const grid = [0, 25, 50, 75, 100].map((t) => `<line x1="${L}" x2="${L + pw}" y1="${y(t)}" y2="${y(t)}" class="viz-grid"/>
      <text x="${L - 6}" y="${y(t) + 4}" text-anchor="end" class="viz-tick">${t}</text>`).join("");
    const line = points.map((p, i) => `${x(i).toFixed(1)},${y(p.total_score).toFixed(1)}`).join(" ");
    const marks = points.map((p, i) => {
      const mine = p.id === currentId;
      return `<g ${tipAttrs(p.total_score, `${p.created_at.slice(0, 10)} · ${p.company}${mine ? " · this interview" : ""}`)}>
        <circle cx="${x(i).toFixed(1)}" cy="${y(p.total_score).toFixed(1)}" r="12" fill="transparent"/>
        <circle cx="${x(i).toFixed(1)}" cy="${y(p.total_score).toFixed(1)}" r="${mine ? 5.5 : 4}" fill="${MARK}" stroke="#0a1222" stroke-width="2"/></g>`;
    }).join("");
    const first = points[0], lastP = points[points.length - 1];
    return `<svg class="viz" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Interview scores over time">${grid}
      <line x1="${L}" x2="${L + pw}" y1="${y(PASS)}" y2="${y(PASS)}" class="viz-ref"/>
      <text x="${L + pw + 6}" y="${y(PASS) + 4}" class="viz-ref-label">Pass ${PASS}</text>
      <polyline points="${line}" fill="none" stroke="${MARK}" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"/>
      ${marks}
      <text x="${x(points.length - 1)}" y="${y(lastP.total_score) - 10}" text-anchor="end" class="viz-label">${esc(lastP.total_score)}</text>
      <text x="${L}" y="${H - 8}" class="viz-tick">${esc(first.created_at.slice(0, 10))}</text>
      <text x="${L + pw}" y="${H - 8}" text-anchor="end" class="viz-tick">${esc(lastP.created_at.slice(0, 10))}</text></svg>`;
  }

  // The level of each question through the interview: a step line, because the level changes one step at a time.
  function levelChart(items, W) {
    if (items.length < 2) return `<p class="small muted">Answer more questions to see how the level moved.</p>`;
    const H = 190, L = 66, R = 18, T = 16, B = 26;
    const pw = Math.max(60, W - L - R), ph = H - T - B;
    const x = (i) => L + (pw * i) / (items.length - 1);
    const y = (lv) => T + ph - (lv / (LEVELS.length - 1)) * ph;
    const grid = LEVELS.map((name, i) => `<line x1="${L}" x2="${L + pw}" y1="${y(i)}" y2="${y(i)}" class="viz-grid"/>
      <text x="${L - 8}" y="${y(i) + 4}" text-anchor="end" class="viz-tick">${LEVEL_NAMES[name]}</text>`).join("");
    let path = `M${x(0).toFixed(1)} ${y(items[0].level).toFixed(1)}`;
    for (let i = 1; i < items.length; i++) path += ` H${x(i).toFixed(1)} V${y(items[i].level).toFixed(1)}`;
    const top = Math.max(...items.map((i) => i.level));
    const topAt = items.findIndex((i) => i.level === top);
    const every = Math.max(1, Math.ceil(items.length / Math.max(1, Math.floor(pw / 34))));
    const dots = items.map((item, i) => `<g ${tipAttrs(`${LEVEL_NAMES[LEVELS[item.level]]} · score ${item.score}`, item.tip)}>
        <circle cx="${x(i).toFixed(1)}" cy="${y(item.level).toFixed(1)}" r="12" fill="transparent"/>
        <circle cx="${x(i).toFixed(1)}" cy="${y(item.level).toFixed(1)}" r="4" fill="${MARK}" stroke="#0a1222" stroke-width="2"/>
        ${i % every === 0 ? `<text x="${x(i).toFixed(1)}" y="${H - 8}" text-anchor="middle" class="viz-tick">${esc(item.short)}</text>` : ""}</g>`).join("");
    const label = `<text x="${x(topAt).toFixed(1)}" y="${(y(top) - 10).toFixed(1)}" text-anchor="${topAt > items.length / 2 ? "end" : "start"}" class="viz-label">Highest: ${esc(LEVEL_NAMES[LEVELS[top]])}</text>`;
    return `<svg class="viz" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img" aria-label="Question level through the interview">${grid}
      <path d="${path}" fill="none" stroke="${MARK}" stroke-width="2" stroke-linejoin="round"/>${dots}${label}</svg>`;
  }

  let chartObserver = null;
  function drawCharts(scope, charts) {
    const draw = (el) => {
      const make = charts[el.dataset.chart];
      const width = Math.floor(el.clientWidth);
      if (!make || width < 40 || Number(el.dataset.width) === width) return;
      el.dataset.width = String(width);
      el.innerHTML = make(width);
      bindTips(el);
    };
    const hosts = [...scope.querySelectorAll("[data-chart]")];
    hosts.forEach(draw);
    if (!chartObserver && window.ResizeObserver) chartObserver = new ResizeObserver((entries) => entries.forEach((e) => draw(e.target)));
    if (chartObserver) hosts.forEach((el) => chartObserver.observe(el));
    return (el) => { delete el.dataset.width; draw(el); };
  }

  function scoreRing(value) {
    const v = Math.max(0, Math.min(100, Number(value) || 0));
    const r = 52, c = 2 * Math.PI * r;
    return `<svg class="viz-ring" viewBox="0 0 132 132" role="img" aria-label="Overall score ${v} out of 100">
      <circle cx="66" cy="66" r="${r}" fill="none" stroke="rgba(148,163,184,.16)" stroke-width="10"/>
      <circle cx="66" cy="66" r="${r}" fill="none" stroke="${MARK}" stroke-width="10" stroke-linecap="round"
        stroke-dasharray="${(c * v / 100).toFixed(1)} ${c.toFixed(1)}" transform="rotate(-90 66 66)"/>
      <text x="66" y="72" text-anchor="middle" class="viz-ring-value">${v}</text></svg>`;
  }

  function stars(rating) {
    const r = Math.max(0, Math.min(5, Number(rating) || 0));
    return `<span class="stars" role="img" aria-label="Rating ${r} out of 5"><span class="stars-base">★★★★★</span>
      <span class="stars-fill" style="width:${(r / 5) * 100}%">★★★★★</span></span> <strong>${r.toFixed(1)} / 5</strong>`;
  }

  function bindTips(scope) {
    let tip = document.getElementById("viz-tip");
    if (!tip) {
      tip = document.createElement("div");
      tip.id = "viz-tip";
      tip.className = "viz-tip";
      tip.setAttribute("role", "status");
      tip.innerHTML = `<strong></strong><span></span>`;
      tip.hidden = true;
      document.body.appendChild(tip);
    }
    const show = (target, x, y) => {
      tip.querySelector("strong").textContent = target.dataset.tipValue;
      tip.querySelector("span").textContent = target.dataset.tipLabel;
      tip.hidden = false;
      tip.style.left = `${Math.min(window.innerWidth - 260, x + 14)}px`;
      tip.style.top = `${y + 14}px`;
      target.classList.add("viz-hover");
    };
    const hide = (target) => { tip.hidden = true; target.classList.remove("viz-hover"); };
    scope.querySelectorAll("[data-tip-value]").forEach((el) => {
      if (el.dataset.tipBound) return;
      el.dataset.tipBound = "1";
      el.addEventListener("pointermove", (e) => show(el, e.clientX, e.clientY));
      el.addEventListener("pointerleave", () => hide(el));
      el.addEventListener("focus", () => { const b = el.getBoundingClientRect(); show(el, b.left + b.width / 2, b.top); });
      el.addEventListener("blur", () => hide(el));
    });
  }

  // ---------- results dashboard ----------

  function avg(values) { return values.length ? Math.round(values.reduce((a, b) => a + b, 0) / values.length) : 0; }

  function renderResults(round) {
    const summary = round.summary || {};
    const total = round.total_score == null ? 0 : round.total_score;
    const answered = (round.turns || []).filter((t) => t.answer !== null && t.score !== null);
    const rating = summary.rating != null ? summary.rating : Math.round(total / 2) / 10;
    const recommendation = summary.recommendation || (total >= 80 ? "Strong hire" : total >= 70 ? "Hire" : total >= 55 ? "Borderline" : "Not yet");
    const full = round.mode === "full";

    // Chart data comes from the answers themselves, so older rounds get the same dashboard.
    const perQuestion = answered.map((t) => ({
      value: t.score, short: `Q${t.idx + 1}`, tip: `Q${t.idx + 1} · ${t.section || t.kind}${t.kind === "followup" ? " (follow-up)" : ""}`,
    }));
    const sectionOrder = round.sections && round.sections.length ? round.sections : [...new Set(answered.map((t) => t.section || t.kind))];
    const sectionRows = sectionOrder.map((s) => {
      const scores = answered.filter((t) => (t.section || t.kind) === s).map((t) => t.score);
      return scores.length ? { label: s, value: avg(scores) } : null;
    }).filter(Boolean);
    const maxima = { concepts: 50, structure: 20, depth: 15, communication: 15 };
    const breakdowns = answered.map((t) => t.feedback && t.feedback.breakdown).filter(Boolean);
    const qualityRows = Object.keys(maxima).map((k) => ({
      label: QUALITY_NAMES[k], value: avg(breakdowns.map((b) => (100 * (b[k] || 0)) / maxima[k])),
    }));
    const timed = answered.filter((t) => t.feedback && typeof t.feedback.seconds === "number");
    const timeItems = timed.map((t) => ({
      value: Math.round(t.feedback.seconds / 6) / 10, display: `${clock(t.feedback.seconds)}`,
      short: `Q${t.idx + 1}`, tip: `Q${t.idx + 1} · time spent answering`,
    }));
    const levelItems = answered.filter((t) => LEVELS.includes(t.difficulty)).map((t) => ({
      level: LEVELS.indexOf(t.difficulty), score: t.score, short: `Q${t.idx + 1}`,
      tip: `Q${t.idx + 1} · ${t.section || t.kind}${t.kind === "followup" ? " (follow-up)" : ""}`,
    }));
    const reached = summary.level_reached || (levelItems.length
      ? LEVELS[Math.max(...levelItems.map((i) => i.level))] : null);
    const axisScores = summary.axis_scores || {};
    const elapsed = summary.elapsed_minutes;
    const areas = (summary.improvement_areas || []).map((a) => `
      <div class="area">
        <div class="row between"><strong>${esc(a.label)}</strong><span class="small">${esc(a.score)} / 100</span></div>
        <div class="viz-track"><span class="viz-pass" style="left:${PASS}%"></span><span class="viz-fill" style="width:${Math.max(0, Math.min(100, a.score))}%"></span></div>
        <p class="small">${esc(a.tip)}</p>
        ${a.questions && a.questions.length ? `<p class="small muted">Review: ${a.questions.map((i) => `<a href="#" data-review="${esc(i)}">Q${esc(i + 1)}</a>`).join(", ")}</p>` : ""}
      </div>`).join("");
    const strengths = (summary.strengths || []).map((s) => `<span class="chip">✓ ${esc(s)}</span>`).join("");
    const actions = (summary.how_to_get_job || []).map((a) => `<li>${esc(a)}</li>`).join("");
    const missed = (summary.unmentioned || []).map((t) => `<span class="chip gap">+ ${esc(t)}</span>`).join("")
      || `<span class="muted small">You covered every requirement in the job description.</span>`;
    const turnRows = (round.turns || []).filter((t) => t.answer !== null).map((t) => `
      <details class="rnd-turn" data-key="${esc(round.id)}:${esc(t.idx)}" data-idx="${esc(t.idx)}">
        <summary>Q${esc(t.idx + 1)} · ${esc(t.section || t.kind)}${t.kind === "followup" ? ` · follow-up${t.focus ? ` on “${esc(t.focus)}”` : ""}` : ""} · ${esc(LEVEL_NAMES[t.difficulty] || t.difficulty)} · score ${esc(t.score)}${t.feedback && typeof t.feedback.seconds === "number" ? ` · ${esc(clock(t.feedback.seconds))}` : ""}</summary>
        <p class="small"><strong>Question:</strong> ${esc(t.question)}</p>
        <p class="small"><strong>Your answer:</strong> ${esc(t.answer || "")}</p>
        <p class="small"><strong>Feedback:</strong> ${esc(t.feedback ? t.feedback.strength_note : "")} ${esc(t.feedback ? t.feedback.improvement_area : "")}</p>
        <div class="row" style="gap:.5rem">
          <button class="btn ghost" type="button" data-watch>Watch recording</button>
          <button class="btn ghost" type="button" data-download="${esc(fileSafe(round.company + " " + round.role + " Q" + (t.idx + 1)))}">Download recording</button>
        </div>
        <div class="rnd-player"></div>
      </details>`).join("");
    const table = `<details class="viz-table"><summary class="small">Show scores as a table</summary>
      <div class="table-wrap"><table class="tables"><thead><tr><th>Question</th><th>Part</th><th>Level</th><th>Score</th><th>Time</th></tr></thead><tbody>
      ${answered.map((t) => `<tr><td>Q${esc(t.idx + 1)}${t.kind === "followup" ? " (follow-up)" : ""}</td><td>${esc(t.section || t.kind)}</td><td>${esc(LEVEL_NAMES[t.difficulty] || t.difficulty)}</td><td>${esc(t.score)}</td>
        <td>${t.feedback && typeof t.feedback.seconds === "number" ? esc(clock(t.feedback.seconds)) : "–"}</td></tr>`).join("")}
      </tbody></table></div></details>`;
    const feedbackForm = round.completed_at ? `
      <section class="card" style="margin-top:1rem"><h3>Questionnaire: how did this interview feel?</h3>
        ${round.feedback ? `<p class="small muted">Saved. Next suggested level: ${esc(round.feedback.difficulty_felt === "too_easy" ? "hard" : round.feedback.difficulty_felt === "too_hard" ? "easy" : round.level)}.</p>` : `
        <form id="rnd-feedback-form" class="stack">
          <div class="grid grid-2">
            <div class="field"><label for="rnd-fb-confidence">Confidence (1 to 5)</label>
              <select id="rnd-fb-confidence">${[1, 2, 3, 4, 5].map((n) => `<option value="${n}">${n}</option>`).join("")}</select></div>
            <div class="field"><label for="rnd-fb-clarity">Clarity of your answers (1 to 5)</label>
              <select id="rnd-fb-clarity">${[1, 2, 3, 4, 5].map((n) => `<option value="${n}">${n}</option>`).join("")}</select></div>
          </div>
          <fieldset class="field"><legend>The level felt</legend>
            ${FELT.map(([value, label]) => `<label class="rnd-radio"><input type="radio" name="rnd-fb-felt" value="${value}"${value === "right" ? " checked" : ""}> <span>${esc(label)}</span></label>`).join("")}
          </fieldset>
          <div class="field"><label for="rnd-fb-notes">Anything else? (optional)</label>
            <textarea id="rnd-fb-notes" rows="3" maxlength="500"></textarea></div>
          <div><button class="btn" type="submit">Save feedback</button></div>
        </form>`}
      </section>` : "";

    host.innerHTML = `<div class="row between"><div><h2>${esc(round.company)} · ${esc(round.role)}</h2>
        <p class="small muted">${full ? `${esc(round.duration_minutes)}-minute interview` : "Quick round"} · started at ${esc(LEVEL_NAMES[round.level] || round.level)} · ${esc(answered.length)} answers${elapsed != null ? ` · ${esc(elapsed)} minutes` : ""}${round.completed_at ? "" : " · in progress"}</p></div>
        <div class="row"><button class="btn ghost" type="button" id="rnd-home">Back to interviews</button>
        ${round.completed_at ? `<button class="btn" type="button" id="rnd-again">Start the next interview</button>` : ""}</div></div>

      <section class="card strong dash-hero" style="margin-top:1rem">
        ${scoreRing(total)}
        <div class="stack" style="gap:.35rem">
          <p class="small muted">Overall score</p>
          <p>${stars(rating)}</p>
          <p><span class="pill">${esc(recommendation)}</span> <span class="small">${esc(summary.band || "Finish the interview to see your score.")}</span></p>
          ${reached ? `<p class="small">Highest question level reached: <strong>${esc(LEVEL_NAMES[reached] || reached)}</strong>${summary.followups ? ` · ${esc(summary.followups)} follow-up question${summary.followups === 1 ? "" : "s"} on what you said` : ""}</p>` : ""}
          ${strengths ? `<div class="chips"><span class="small muted">Strengths:</span> ${strengths}</div>` : ""}
        </div>
      </section>

      <div class="grid grid-2 dash-grid">
        <section class="card"><h3>Skills</h3><div data-chart="skills"></div></section>
        <section class="card"><h3>Score by question</h3><div data-chart="questions"></div>${table}</section>
        <section class="card"><h3>Question level through the interview</h3><div data-chart="levels"></div>
          <p class="small muted viz-note">Strong answers move the next question up a level; weak ones move it down.</p></section>
        <section class="card"><h3>Score by part of the interview</h3>${barList(sectionRows)}</section>
        <section class="card"><h3>How your answers were built</h3>${barList(qualityRows, { pass: null })}
          <p class="small muted viz-note">Share of the most each part of the rubric can earn, averaged over your answers.</p></section>
        ${timeItems.length ? `<section class="card"><h3>Time per answer (minutes)</h3><div data-chart="time"></div></section>` : ""}
        <section class="card"><h3>Your progress across interviews</h3><div data-chart="trend" id="dash-trend"><p class="small muted">Loading…</p></div></section>
      </div>

      <div class="grid grid-2" style="margin-top:1rem">
        <section class="card"><h3>Areas to improve</h3>${areas || `<p class="small muted">${answered.length ? "No weak areas in this interview. Try the next level." : "Answer questions to see where to improve."}</p>`}</section>
        <section class="card"><h3>How to get this job</h3>
          <ul class="small">${actions || `<li class="small muted">Finish the interview to get your plan.</li>`}</ul>
          <h3 style="margin-top:1rem">Requirements you did not mention</h3>
          <div class="chips">${missed}</div>
        </section>
      </div>

      <section class="card" style="margin-top:1rem"><div class="row between"><h3>Your answers and recordings</h3>
          <button class="btn ghost" type="button" id="rnd-dl-all">Download all recordings</button></div>
        <p class="small muted">Recordings are kept in this browser. Download them to keep them safe.</p>
        ${turnRows || `<p class="small muted">No answers yet.</p>`}
      </section>
      ${feedbackForm}`;

    const charts = {
      skills: (w) => skillsChart(axisScores, w),
      levels: (w) => levelChart(levelItems, w),
      questions: (w) => columnChart(perQuestion, { pass: PASS, label: "Score for each question" }, w),
      time: (w) => columnChart(timeItems, { max: Math.max(...timeItems.map((i) => i.value), 1), label: "Minutes spent on each answer" }, w),
      trend: null,
    };
    const redraw = drawCharts(host, charts);
    bindTips(host);
    $("#rnd-home").addEventListener("click", home);
    const again = document.getElementById("rnd-again");
    if (again) again.addEventListener("click", () => setup());
    host.querySelectorAll("[data-review]").forEach((link) => link.addEventListener("click", (event) => {
      event.preventDefault();
      const target = host.querySelector(`.rnd-turn[data-idx="${link.dataset.review}"]`);
      if (target) { target.open = true; target.scrollIntoView({ behavior: "smooth", block: "center" }); }
    }));
    host.querySelectorAll("[data-watch]").forEach((button) => button.addEventListener("click", async (event) => {
      const wrap = event.currentTarget.closest(".rnd-turn");
      const blob = await loadRecording(wrap.dataset.key).catch(() => null);
      const player = wrap.querySelector(".rnd-player");
      if (!blob) { player.innerHTML = `<p class="small muted">No recording in this browser for this answer.</p>`; return; }
      player.innerHTML = `<video class="rnd-video" controls playsinline src="${URL.createObjectURL(blob)}"></video>`;
    }));
    host.querySelectorAll("[data-download]").forEach((button) => button.addEventListener("click", async (event) => {
      const wrap = event.currentTarget.closest(".rnd-turn");
      const name = `${event.currentTarget.dataset.download}.webm`;
      const blob = await loadRecording(wrap.dataset.key).catch(() => null);
      if (!blob) { toast("No recording in this browser for this answer.", "error"); return; }
      downloadBlob(blob, name);
    }));
    $("#rnd-dl-all").addEventListener("click", async () => {
      let count = 0;
      for (const wrap of host.querySelectorAll(".rnd-turn")) {
        const blob = await loadRecording(wrap.dataset.key).catch(() => null);
        if (!blob) continue;
        downloadBlob(blob, `${fileSafe(round.company + " " + round.role + " Q" + (Number(wrap.dataset.idx) + 1))}.webm`);
        count += 1;
        await new Promise((r) => setTimeout(r, 400));
      }
      toast(count ? `Downloading ${count} recording${count === 1 ? "" : "s"}.` : "No recordings in this browser for this interview.", count ? "success" : "error");
    });
    const feedbackFormEl = document.getElementById("rnd-feedback-form");
    if (feedbackFormEl) {
      feedbackFormEl.addEventListener("submit", async (event) => {
        event.preventDefault();
        const felt = feedbackFormEl.querySelector("input[name=rnd-fb-felt]:checked").value;
        try {
          const saved = await api("POST", `/api/rounds/${encodeURIComponent(round.id)}/feedback`, {
            confidence: Number($("#rnd-fb-confidence").value),
            clarity: Number($("#rnd-fb-clarity").value),
            difficulty_felt: felt,
            notes: $("#rnd-fb-notes").value.trim(),
          });
          toast(`Feedback saved. Next suggested level: ${saved.next_level}.`, "success");
          openRound(round.id);
        } catch (error) {
          toast(error.message, "error");
        }
      });
    }
    api("GET", "/api/rounds").then(({ rounds }) => {
      const el = document.getElementById("dash-trend");
      if (!el) return;
      const points = rounds.filter((r) => r.completed_at && r.total_score != null).reverse().slice(-12);
      charts.trend = (w) => trendChart(points, round.id, w);
      redraw(el);
    }).catch(() => {
      const el = document.getElementById("dash-trend");
      if (el) el.innerHTML = `<p class="small muted">Could not load earlier interviews.</p>`;
    });
  }

  window.SkillUpRounds = { mount };
})();
