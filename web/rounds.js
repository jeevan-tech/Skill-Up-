/* Interview rounds: setup questionnaire, a live interview room with a talking virtual interviewer, voice and
   camera, recordings you can watch and download as you go, a results dashboard with charts, and a feedback
   questionnaire. Quick rounds have six questions; full interviews run 45 or 60 minutes in sections.
   Loaded before app.js; mounted from Interview Studio. Uses window.SkillUpAvatar from avatar.js. */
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
  const FELT = [["too_easy", "Too easy"], ["right", "Just right"], ["too_hard", "Too hard"]];
  const ACKS = ["Thank you.", "Okay, thanks.", "Got it, thank you.", "Thanks, that's helpful.", "Alright, thank you."];
  const PASS = 70;
  const MARK = "#0ea5e9";  // chart series color, validated against the dark card surface
  const PREFS_KEY = "skillup-interview-prefs";

  let deps = null;
  let host = null;
  let stream = null;
  let recorder = null;
  let chunks = [];
  let recognizer = null;
  let listenWanted = false;
  let avatar = null;
  let timer = null;
  let current = null;       // the round payload being answered
  let room = null;          // per-interview state while the room is open

  function mount(container, dependencies) {
    deps = dependencies;
    host = container;
    window.addEventListener("hashchange", closeRoom);
    home();
  }

  const esc = (value) => deps.esc(value);
  const toast = (message, kind) => deps.toast(message, kind);
  const api = (method, path, body) => deps.api(method, path, body);
  function $(selector) { return host.querySelector(selector) || document.querySelector(selector); }

  function prefs() {
    try { return Object.assign({ voice: true, autoMic: true }, JSON.parse(localStorage.getItem(PREFS_KEY) || "{}")); }
    catch (e) { return { voice: true, autoMic: true }; }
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

  // ---------- speech input ----------

  function startListening(textarea, setStatus) {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setStatus("Speech input works in Chrome and Edge. Type your answer instead.");
      return null;
    }
    const recog = new Recognition();
    recog.continuous = true;
    recog.interimResults = true;
    recog.lang = "en-US";
    let finalText = textarea.value ? textarea.value.trim() + " " : "";
    recog.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const piece = event.results[i][0].transcript;
        if (event.results[i].isFinal) finalText += piece.trim() + " ";
        else interim += piece;
      }
      textarea.value = (finalText + interim).trimStart();
      textarea.dispatchEvent(new Event("input"));
    };
    recog.onend = () => {
      // Browsers stop after a pause; keep listening until the candidate submits or stops.
      if (listenWanted && recognizer === recog) {
        try { finalText = textarea.value ? textarea.value.trim() + " " : ""; recog.start(); return; } catch (e) { /* fall through */ }
      }
      setStatus("Microphone off. Edit your answer if needed.");
    };
    recog.onerror = (event) => {
      if (event.error === "no-speech") return;
      listenWanted = false;
      setStatus("Microphone input stopped: " + (event.error || "unknown error") + ". You can type instead.");
    };
    listenWanted = true;
    recog.start();
    setStatus("Listening. Speak your answer; it appears as text you can edit.");
    return recog;
  }

  function stopListening() {
    listenWanted = false;
    if (recognizer) { try { recognizer.stop(); } catch (e) { /* already stopped */ } recognizer = null; }
  }

  // ---------- camera and recording ----------

  async function startCapture(preview) {
    if (!navigator.mediaDevices || !window.MediaRecorder) return false;
    if (stream) { preview.srcObject = stream; return true; }
    try {
      stream = await navigator.mediaDevices.getUserMedia({ video: true, audio: true });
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
    if (!stream || (recorder && recorder.state !== "inactive")) return;
    chunks = [];
    const mime = MediaRecorder.isTypeSupported("video/webm;codecs=vp8,opus") ? "video/webm;codecs=vp8,opus" : "video/webm";
    recorder = new MediaRecorder(stream, { mimeType: mime });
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
    stopListening();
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
        <p class="small muted">A live interview with a virtual interviewer, built from your resume and the job description. Choose a 45 or 60 minute full interview or a quick six-question round. You get a rating, a results dashboard with charts, and your recordings.</p></div>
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
          <th>When (UTC)</th><th>Company</th><th>Role</th><th>Type</th><th>Level</th><th>Score</th><th>Status</th><th></th></tr></thead><tbody>
          ${rounds.map((r) => `<tr><td>${esc(r.created_at)}</td><td>${esc(r.company)}</td><td>${esc(r.role)}</td>
            <td>${r.duration_minutes ? `${esc(r.duration_minutes)} min interview` : "Quick round"}</td>
            <td>${esc(r.level)}</td><td>${r.total_score == null ? "–" : esc(r.total_score)}</td>
            <td>${r.completed_at ? "Finished" : "In progress"}</td>
            <td><button class="btn ghost" type="button" data-open="${esc(r.id)}">${r.completed_at ? "Results" : "Continue"}</button></td></tr>`).join("")}
          </tbody></table></div>
        <p class="small muted">Next suggested level: <strong>${esc(recommended_level)}</strong>. Recordings stay in this browser. Download any recording to keep it.</p>`;
      host.querySelectorAll("[data-open]").forEach((button) => button.addEventListener("click", () => openRound(button.dataset.open)));
    } catch (error) {
      $("#rnd-history").textContent = error.message;
    }
  }

  // ---------- setup questionnaire ----------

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
        <div class="grid grid-2">
          <div class="field"><label for="rnd-company">Company</label><input id="rnd-company" maxlength="120" required></div>
          <div class="field"><label for="rnd-role">Role</label><input id="rnd-role" maxlength="120" required></div>
        </div>
        <div class="grid grid-2">
          <div class="field"><label for="rnd-level">Level</label>
            <select id="rnd-level"><option value="easy">Easy: warm-up and fundamentals</option><option value="hard">Hard: design and trade-offs</option></select></div>
          <div class="field"><label for="rnd-confidence">How confident do you feel right now?</label>
            <select id="rnd-confidence"><option value="">Choose</option><option value="1">1: not at all</option><option value="2">2</option><option value="3">3</option><option value="4">4</option><option value="5">5: very</option></select></div>
        </div>
        <div class="field"><label for="rnd-worry">What worries you most about this interview? (optional)</label>
          <input id="rnd-worry" maxlength="300" placeholder="For example: system design, or explaining a gap"></div>
        <div class="field"><label for="rnd-jd">Job description</label>
          <textarea id="rnd-jd" rows="7" maxlength="30000" required placeholder="Paste the full posting"></textarea></div>
        <div class="field"><label for="rnd-resume">Resume text (optional)</label>
          <textarea id="rnd-resume" rows="5" maxlength="60000" placeholder="Leave empty to use your latest resume audit"></textarea></div>
        <fieldset class="field"><legend>During the interview</legend>
          <label class="rnd-radio"><input type="checkbox" id="rnd-voice"${p.voice ? " checked" : ""}> <span>The interviewer speaks out loud</span></label>
          <label class="rnd-radio"><input type="checkbox" id="rnd-automic"${p.autoMic ? " checked" : ""}> <span>Turn on my microphone after each question</span></label>
          <label class="rnd-radio"><input type="checkbox" id="rnd-show"> <span>Show my score after every answer</span></label>
        </fieldset>
        <p class="small muted">Your camera and microphone record each answer. Recordings stay in this browser; you can watch and download them during and after the interview.</p>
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
    $("#rnd-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const company = $("#rnd-company").value.trim();
      const role = $("#rnd-role").value.trim();
      const jd = $("#rnd-jd").value.trim();
      if (!company || !role || !jd) { toast("Enter the company, the role, and the job description.", "error"); return; }
      const duration = Number(host.querySelector("input[name=rnd-type]:checked").value) || null;
      const confidence = Number($("#rnd-confidence").value) || null;
      savePrefs({ voice: $("#rnd-voice").checked, autoMic: $("#rnd-automic").checked });
      const button = $("#rnd-start");
      button.disabled = true;
      button.textContent = "Preparing your interview…";
      try {
        const payload = await api("POST", "/api/rounds", {
          company, role, level: $("#rnd-level").value, jd_text: jd, duration,
          show_scores: $("#rnd-show").checked,
          resume_text: $("#rnd-resume").value.trim(),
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
    if (!current || !current.ends_at) return null;
    return (Date.parse(current.ends_at) - (Date.now() + room.skew)) / 1000;
  }

  function enterRoom(payload, how) {
    closeRoom();
    current = payload;
    const p = prefs();
    room = {
      skew: payload.server_now ? Date.parse(payload.server_now) - Date.now() : 0,
      lastSection: how === "start" ? null : (payload.current || {}).section,
      voice: p.voice, autoMic: p.autoMic, busy: false, warned: false, ending: false,
      startedAt: Date.now(), questionStartedAt: Date.now(), answered: 0,
    };
    const full = payload.mode === "full";
    host.scrollIntoView({ block: "start" });
    host.innerHTML = `<div class="room">
        <div class="room-top">
          <div><h2>${esc(payload.company)} · ${esc(payload.role)}</h2>
            <p class="small muted" id="room-where"></p></div>
          <div class="room-actions">
            <span class="room-clock" id="room-clock" aria-label="${full ? "Time remaining" : "Time elapsed"}">0:00</span>
            <button class="btn ghost" type="button" id="room-voice" aria-pressed="${room.voice}">${room.voice ? "Mute interviewer" : "Unmute interviewer"}</button>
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
          <div class="room-tile room-self">
            <video id="room-preview" autoplay playsinline muted aria-label="Your camera"></video>
            <div class="room-self-tag"><span class="rec-dot" id="room-rec" hidden></span><span>You</span></div>
            <p class="small muted room-cam" id="room-cam">Starting camera and microphone…</p>
          </div>
        </div>
        <section class="card strong room-question" aria-live="polite">
          <p class="small muted" id="room-qmeta"></p>
          <p class="question" id="room-qtext">Your interviewer is getting ready…</p>
          <div class="row"><button class="btn ghost" type="button" id="room-repeat">Repeat the question</button></div>
        </section>
        <section class="room-answer">
          <label class="sr-only" for="room-answer-text">Your answer</label>
          <textarea id="room-answer-text" rows="7" maxlength="4000" placeholder="Speak or type your answer. Cover the context, what you did, and the result." disabled></textarea>
          <div class="row between">
            <div class="row"><button class="btn ghost" type="button" id="room-mic">Speak answer</button>
              <span class="small muted" id="room-mic-status"></span></div>
            <div class="row"><span class="small muted" id="room-count">0 / 4000</span>
              <button class="btn" type="button" id="room-submit" disabled>Submit answer</button></div>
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
      $("#room-voice").textContent = room.voice ? "Mute interviewer" : "Unmute interviewer";
      $("#room-voice").setAttribute("aria-pressed", String(room.voice));
    });
    $("#room-leave").addEventListener("click", () => { closeRoom(); home(); toast("Interview saved. Continue it from Interview rounds.", "success"); });
    $("#room-end").addEventListener("click", () => { $("#room-confirm").hidden = false; $("#room-confirm-yes").focus(); });
    $("#room-confirm-no").addEventListener("click", () => { $("#room-confirm").hidden = true; $("#room-end").focus(); });
    $("#room-confirm-yes").addEventListener("click", () => { $("#room-confirm").hidden = true; endInterview("button"); });
    $("#room-repeat").addEventListener("click", () => {
      if (current && current.current && avatar) avatar.speak(current.current.question, "listening");
    });
    $("#room-answer-text").addEventListener("input", (event) => { $("#room-count").textContent = `${event.target.value.length} / 4000`; });
    $("#room-answer-text").addEventListener("keydown", (event) => {
      if ((event.metaKey || event.ctrlKey) && event.key === "Enter") submitAnswer();
    });
    $("#room-mic").addEventListener("click", () => {
      if (recognizer) { stopListening(); $("#room-mic").textContent = "Speak answer"; return; }
      recognizer = startListening($("#room-answer-text"), (text) => { $("#room-mic-status").textContent = text; });
      if (recognizer) $("#room-mic").textContent = "Stop microphone";
    });
    $("#room-submit").addEventListener("click", submitAnswer);

    startCapture($("#room-preview")).then((ok) => {
      if (!room) return;
      $("#room-cam").textContent = ok ? "" : "Camera or microphone is off. Allow access to record your answers. You can still type.";
      $("#room-cam").hidden = ok;
    });
    timer = setInterval(updateClock, 1000);
    updateClock();

    const sections = payload.sections || [];
    const opening = how === "start"
      ? (full
        ? `Hello, I'm Sam, and I'll be your interviewer today for the ${payload.role} role at ${payload.company}. We have about ${payload.duration_minutes} minutes, in ${sections.length} parts: ${sections.join(", ").toLowerCase()}. Take your time, think out loud, and answer as you would in a real interview. Let's begin.`
        : `Hi, I'm Sam. This is a short practice round for ${payload.role} at ${payload.company}, with six questions. Let's begin.`)
      : "Welcome back. Let's continue where we stopped.";
    if (full && how !== "start" && remainingSeconds() !== null && remainingSeconds() <= 0) { endInterview("time"); return; }
    say(opening).then(() => askCurrent());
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

  async function askCurrent() {
    if (!room || !current) return;
    const q = current.current;
    if (!q) { finishAndShow(current); return; }
    renderProgress();
    const where = current.mode === "full"
      ? `Part ${q.section_index + 1} of ${(current.sections || []).length}: ${q.section} · question ${q.idx + 1} of about ${q.total}`
      : `Question ${q.idx + 1} of ${q.total}`;
    $("#room-where").textContent = where;
    $("#room-qmeta").textContent = `${q.section || q.kind} · ${q.difficulty}${q.kind === "followup" ? " · follow-up" : ""}`;
    $("#room-qtext").textContent = q.question;
    $("#room-feedback").innerHTML = "";
    const answerBox = $("#room-answer-text");
    answerBox.value = "";
    answerBox.disabled = true;
    $("#room-count").textContent = "0 / 4000";
    $("#room-submit").disabled = true;
    let lead = "";
    if (room.lastSection && q.section && q.section !== room.lastSection) lead = `Let's move on to ${q.section.toLowerCase()}. `;
    room.lastSection = q.section;
    const spoken = await say(lead + q.question, "listening");
    if (!room || current.current !== q) return;
    if (spoken === false && avatar) return;  // interrupted, for example by ending the interview
    answerBox.disabled = false;
    $("#room-submit").disabled = false;
    answerBox.focus({ preventScroll: true });
    room.questionStartedAt = Date.now();
    startRecording();
    $("#room-rec").hidden = !recorder;
    if (room.autoMic && !recognizer) {
      recognizer = startListening(answerBox, (text) => { if ($("#room-mic-status")) $("#room-mic-status").textContent = text; });
      if (recognizer) $("#room-mic").textContent = "Stop microphone";
    }
  }

  async function submitAnswer() {
    if (!room || room.busy || !current || !current.current) return;
    const answer = $("#room-answer-text").value;
    if (!answer.trim()) { toast("Speak or type an answer first.", "error"); return; }
    room.busy = true;
    const button = $("#room-submit");
    button.disabled = true;
    button.textContent = "Sending…";
    const q = current.current;
    stopListening();
    $("#room-mic").textContent = "Speak answer";
    if (avatar) avatar.setState("thinking");
    try {
      const blob = await stopRecording();
      $("#room-rec").hidden = true;
      const seconds = Math.min(7200, Math.round((Date.now() - room.questionStartedAt) / 1000));
      const payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/answer`, { answer, seconds });
      room.answered += 1;
      if (blob) {
        saveRecording(`${current.id}:${q.idx}`, blob)
          .then(() => showLastRecording(q, blob))
          .catch(() => toast("Recording could not be saved in this browser.", "error"));
      }
      room.busy = false;
      button.textContent = "Submit answer";
      afterAnswer(payload);
    } catch (error) {
      toast(error.message, "error");
      room.busy = false;
      button.disabled = false;
      button.textContent = "Submit answer";
      if (avatar) avatar.setState("listening");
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
    if (current.show_scores && payload.last) {
      const last = payload.last;
      $("#room-feedback").innerHTML = `<section class="card" aria-label="Score for this answer">
          <div class="row between"><h3>Score: ${esc(last.score)} / 100</h3><span class="tag">${esc(last.feedback.category)}</span></div>
          <p class="small"><strong>Strength:</strong> ${esc(last.feedback.strength_note)}</p>
          <p class="small"><strong>Next time:</strong> ${esc(last.feedback.improvement_area)}</p>
          <div class="row" style="margin-top:.6rem"><button class="btn" type="button" id="room-next">${finished ? "See my results" : "Next question"}</button></div>
        </section>`;
      if (avatar) avatar.setState("idle");
      $("#room-next").addEventListener("click", () => {
        if (finished) { finishAndShow(payload); return; }
        current = payload;
        askCurrent();
      });
      return;
    }
    if (finished) { finishAndShow(payload); return; }
    current = payload;
    let ack = ACKS[room.answered % ACKS.length];
    const remaining = remainingSeconds();
    if (remaining !== null && remaining <= 300 && !room.fiveSaid) { room.fiveSaid = true; ack += " We have about five minutes left."; }
    await say(ack, "thinking");
    askCurrent();
  }

  async function endInterview(reason) {
    if (!room || room.ending) return;
    room.ending = true;
    const typed = $("#room-answer-text") ? $("#room-answer-text").value.trim() : "";
    if (avatar) avatar.stop();
    try {
      let payload = null;
      if (typed && current && current.current) {
        const blob = await stopRecording();
        const q = current.current;
        payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/answer`,
          { answer: typed, seconds: Math.min(7200, Math.round((Date.now() - room.questionStartedAt) / 1000)) });
        if (blob) saveRecording(`${current.id}:${q.idx}`, blob).catch(() => {});
      }
      if (!payload || !payload.finished) {
        payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/finish`, {});
      }
      if (reason === "time") await say("We're out of time. Thank you, that's the end of the interview.");
      finishAndShow(payload, true);
    } catch (error) {
      toast(error.message, "error");
      if (room) room.ending = false;
      if (reason === "time") { closeRoom(); home(); }
    }
  }

  async function finishAndShow(payload, alreadySaid) {
    if (room && !alreadySaid) {
      room.ending = true;
      await say("That brings us to the end of the interview. Thank you for your time. Your results and recordings are ready.");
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
        <summary>Q${esc(t.idx + 1)} · ${esc(t.section || t.kind)}${t.kind === "followup" ? " · follow-up" : ""} · score ${esc(t.score)}${t.feedback && typeof t.feedback.seconds === "number" ? ` · ${esc(clock(t.feedback.seconds))}` : ""}</summary>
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
      <div class="table-wrap"><table class="tables"><thead><tr><th>Question</th><th>Part</th><th>Score</th><th>Time</th></tr></thead><tbody>
      ${answered.map((t) => `<tr><td>Q${esc(t.idx + 1)}${t.kind === "followup" ? " (follow-up)" : ""}</td><td>${esc(t.section || t.kind)}</td><td>${esc(t.score)}</td>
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
        <p class="small muted">${full ? `${esc(round.duration_minutes)}-minute interview` : "Quick round"} · ${esc(round.level)} level · ${esc(answered.length)} answers${elapsed != null ? ` · ${esc(elapsed)} minutes` : ""}${round.completed_at ? "" : " · in progress"}</p></div>
        <div class="row"><button class="btn ghost" type="button" id="rnd-home">Back to interviews</button>
        ${round.completed_at ? `<button class="btn" type="button" id="rnd-again">Start the next interview</button>` : ""}</div></div>

      <section class="card strong dash-hero" style="margin-top:1rem">
        ${scoreRing(total)}
        <div class="stack" style="gap:.35rem">
          <p class="small muted">Overall score</p>
          <p>${stars(rating)}</p>
          <p><span class="pill">${esc(recommendation)}</span> <span class="small">${esc(summary.band || "Finish the interview to see your score.")}</span></p>
          ${strengths ? `<div class="chips"><span class="small muted">Strengths:</span> ${strengths}</div>` : ""}
        </div>
      </section>

      <div class="grid grid-2 dash-grid">
        <section class="card"><h3>Skills</h3><div data-chart="skills"></div></section>
        <section class="card"><h3>Score by question</h3><div data-chart="questions"></div>${table}</section>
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
