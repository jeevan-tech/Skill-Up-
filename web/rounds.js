/* Interview rounds: setup questionnaire, live round with voice and camera, score after every answer,
   results with recordings, and a feedback questionnaire. Loaded before app.js; mounted from Interview Studio. */
(function () {
  "use strict";

  const AXIS_NAMES = {
    problem: "Problem solving", code: "Coding", bigo: "Complexity", system: "System design",
    comms: "Communication", ai: "AI and data",
  };
  const FELT = [["too_easy", "Too easy"], ["right", "Just right"], ["too_hard", "Too hard"]];
  const MAX_RECORDING_SECONDS = 600;

  let deps = null;
  let host = null;
  let stream = null;
  let recorder = null;
  let chunks = [];
  let recognizer = null;
  let current = null;      // the round payload being answered
  let pending = null;      // answer response waiting for "Next question"

  function mount(container, dependencies) {
    deps = dependencies;
    host = container;
    window.addEventListener("hashchange", stopCapture);
    home();
  }

  const esc = (value) => deps.esc(value);
  const toast = (message, kind) => deps.toast(message, kind);
  const api = (method, path, body) => deps.api(method, path, body);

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

  // ---------- voice ----------

  function speak(text) {
    if (!("speechSynthesis" in window)) return;
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(text);
    utterance.rate = 0.95;
    utterance.lang = "en-US";
    window.speechSynthesis.speak(utterance);
  }

  function startListening(textarea, setStatus) {
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!Recognition) {
      setStatus("Speech input works in Chrome. Type your answer here instead.");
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
    };
    recog.onend = () => setStatus("Stopped listening. Edit your answer if needed.");
    recog.onerror = (event) => setStatus("Microphone input stopped: " + (event.error || "unknown error") + ".");
    recog.start();
    setStatus("Listening. Speak your answer, then press Stop listening.");
    return recog;
  }

  // ---------- camera and recording ----------

  async function startCapture(preview) {
    if (!navigator.mediaDevices || !window.MediaRecorder) return false;
    if (stream) return true;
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
    if (!stream) return;
    chunks = [];
    const mime = MediaRecorder.isTypeSupported("video/webm;codecs=vp8,opus") ? "video/webm;codecs=vp8,opus" : "video/webm";
    recorder = new MediaRecorder(stream, { mimeType: mime });
    recorder.ondataavailable = (event) => { if (event.data && event.data.size) chunks.push(event.data); };
    recorder.start(1000);
  }

  function stopRecording() {
    return new Promise((resolve) => {
      if (!recorder || recorder.state === "inactive") { resolve(null); return; }
      recorder.onstop = () => resolve(new Blob(chunks, { type: recorder.mimeType || "video/webm" }));
      recorder.stop();
    });
  }

  function stopCapture() {
    if (recognizer) { try { recognizer.stop(); } catch (e) { /* already stopped */ } recognizer = null; }
    if (recorder && recorder.state !== "inactive") { try { recorder.stop(); } catch (e) { /* ignore */ } }
    recorder = null;
    if (stream) { stream.getTracks().forEach((track) => track.stop()); stream = null; }
    if ("speechSynthesis" in window) window.speechSynthesis.cancel();
  }

  // ---------- views ----------

  async function home() {
    stopCapture();
    current = null;
    pending = null;
    host.innerHTML = `<div class="row between"><div><h2>Interview rounds</h2>
        <p class="small muted">A short interview built from your resume and the job description. You get a score after every answer and a full score at the end.</p></div>
        <button class="btn" type="button" id="rnd-new">Start a new round</button></div>
      <div id="rnd-history" class="small muted" style="margin-top:.8rem">Loading rounds…</div>`;
    $("#rnd-new").addEventListener("click", () => setup());
    try {
      const { rounds, recommended_level } = await api("GET", "/api/rounds");
      if (!rounds.length) {
        $("#rnd-history").textContent = "No rounds yet. Start one to get your first score.";
        return;
      }
      $("#rnd-history").innerHTML = `<div class="table-wrap"><table class="tables"><thead><tr>
          <th>When (UTC)</th><th>Company</th><th>Role</th><th>Level</th><th>Score</th><th>Status</th><th></th></tr></thead><tbody>
          ${rounds.map((r) => `<tr><td>${esc(r.created_at)}</td><td>${esc(r.company)}</td><td>${esc(r.role)}</td>
            <td>${esc(r.level)}</td><td>${r.total_score == null ? "–" : esc(r.total_score)}</td>
            <td>${r.completed_at ? "Finished" : "In progress"}</td>
            <td><button class="btn ghost" type="button" data-open="${esc(r.id)}">Open</button></td></tr>`).join("")}
          </tbody></table></div>
        <p class="small muted">Next round suggestion: <strong>${esc(recommended_level)}</strong>. Recordings stay in this browser. Download any recording to keep it.</p>`;
      host.querySelectorAll("[data-open]").forEach((button) => button.addEventListener("click", () => openRound(button.dataset.open)));
    } catch (error) {
      $("#rnd-history").textContent = error.message;
    }
  }

  function setup() {
    stopCapture();
    host.innerHTML = `<div class="row between"><h2>Set up your round</h2><button class="btn ghost" type="button" id="rnd-back">Back</button></div>
      <form id="rnd-form" class="stack" novalidate>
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
        <p class="small muted" id="rnd-setup-note"></p>
        <div><button class="btn" type="submit" id="rnd-start">Start round</button></div>
      </form>`;
    $("#rnd-back").addEventListener("click", home);
    $("#rnd-confidence").addEventListener("change", (event) => {
      const value = Number(event.target.value);
      if (value) $("#rnd-level").value = value <= 2 ? "easy" : value >= 4 ? "hard" : $("#rnd-level").value;
      $("#rnd-setup-note").textContent = value <= 2
        ? "Your confidence is low, so the round starts easy. You can still change the level."
        : value >= 4 ? "Confident? The round starts hard. Change it if you want to ease in."
        : "";
    });
    $("#rnd-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      const company = $("#rnd-company").value.trim();
      const role = $("#rnd-role").value.trim();
      const jd = $("#rnd-jd").value.trim();
      if (!company || !role || !jd) { toast("Enter the company, the role, and the job description.", "error"); return; }
      const confidence = Number($("#rnd-confidence").value) || null;
      const button = $("#rnd-start");
      button.disabled = true;
      button.textContent = "Preparing round…";
      try {
        const payload = await api("POST", "/api/rounds", {
          company, role, level: $("#rnd-level").value, jd_text: jd,
          resume_text: $("#rnd-resume").value.trim(),
          questionnaire: { confidence, worry: $("#rnd-worry").value.trim() },
        });
        current = payload;
        renderQuestion();
      } catch (error) {
        toast(error.message, "error");
        button.disabled = false;
        button.textContent = "Start round";
      }
    });
  }

  function renderQuestion() {
    const q = current.current;
    if (!q) { renderResults(current); return; }
    host.innerHTML = `<div class="row between"><div><h2>${esc(current.company)} · ${esc(current.role)}</h2>
        <p class="small muted">Question ${esc(q.idx + 1)} of ${esc(q.total)} · ${esc(q.kind)} · ${esc(q.difficulty)}</p></div>
        <div class="row"><button class="btn ghost" type="button" id="rnd-leave">Leave round</button></div></div>
      <div class="card strong" style="margin-top:.8rem"><p class="question" id="rnd-question">${esc(q.question)}</p>
        <div class="row"><button class="btn ghost" type="button" id="rnd-speak">Read aloud</button></div></div>
      <div class="grid grid-2" style="margin-top:1rem">
        <div class="stack">
          <video id="rnd-preview" class="rnd-video" autoplay playsinline muted aria-label="Your camera preview"></video>
          <p class="small muted" id="rnd-cam-status">Starting camera and microphone…</p>
          <div class="row"><button class="btn ghost" type="button" id="rnd-mic">Speak answer</button></div>
          <p class="small muted" id="rnd-mic-status"></p>
        </div>
        <div class="stack">
          <label class="sr-only" for="rnd-answer">Your answer</label>
          <textarea id="rnd-answer" rows="12" maxlength="4000" placeholder="Type or speak your answer. Cover context, what you did, and the result."></textarea>
          <div class="row between"><span class="small muted" id="rnd-count">0 / 4000</span>
            <button class="btn" type="button" id="rnd-submit">Submit and get my score</button></div>
        </div>
      </div>
      <div id="rnd-feedback" aria-live="polite" style="margin-top:1rem"></div>`;

    $("#rnd-leave").addEventListener("click", () => { stopCapture(); home(); });
    $("#rnd-speak").addEventListener("click", () => speak(q.question));
    $("#rnd-answer").addEventListener("input", (event) => { $("#rnd-count").textContent = `${event.target.value.length} / 4000`; });
    $("#rnd-mic").addEventListener("click", () => {
      if (recognizer) { recognizer.stop(); recognizer = null; $("#rnd-mic").textContent = "Speak answer"; return; }
      recognizer = startListening($("#rnd-answer"), (text) => { $("#rnd-mic-status").textContent = text; });
      if (recognizer) $("#rnd-mic").textContent = "Stop listening";
    });
    $("#rnd-submit").addEventListener("click", submitAnswer);

    speak(q.question);
    startCapture($("#rnd-preview")).then((ok) => {
      $("#rnd-cam-status").textContent = ok
        ? "Recording: your camera and microphone are on for this answer."
        : "Camera or microphone is off. Allow access to record your answers. You can still type.";
      if (ok) startRecording();
    });
  }

  async function submitAnswer() {
    const button = $("#rnd-submit");
    const answer = $("#rnd-answer").value;
    if (!answer.trim()) { toast("Write or speak an answer first.", "error"); return; }
    button.disabled = true;
    button.textContent = "Scoring…";
    const idx = current.current.idx;
    try {
      const blob = await stopRecording();
      if (recognizer) { recognizer.stop(); recognizer = null; }
      const payload = await api("POST", `/api/rounds/${encodeURIComponent(current.id)}/answer`, { answer });
      if (blob) {
        saveRecording(`${current.id}:${idx}`, blob).catch(() => toast("Recording could not be saved in this browser.", "error"));
      }
      pending = payload;
      showScore(payload);
    } catch (error) {
      toast(error.message, "error");
      button.disabled = false;
      button.textContent = "Submit and get my score";
    }
  }

  function showScore(payload) {
    const last = payload.last;
    const finished = payload.finished === true;
    const b = last.feedback.breakdown;
    $("#rnd-feedback").innerHTML = `<section class="card" aria-label="Score for this answer">
        <div class="row between"><h3>Score: ${esc(last.score)} / 100</h3><span class="tag">${esc(last.feedback.category)}</span></div>
        <p class="small"><strong>Strength:</strong> ${esc(last.feedback.strength_note)}</p>
        <p class="small"><strong>Next time:</strong> ${esc(last.feedback.improvement_area)}</p>
        <p class="small muted">Concepts ${esc(b.concepts)} · Structure ${esc(b.structure)} · Depth ${esc(b.depth)} · Communication ${esc(b.communication)}</p>
        <div class="row" style="margin-top:.6rem"><button class="btn" type="button" id="rnd-next">${finished ? "See my round score" : "Next question"}</button></div>
      </section>`;
    $("#rnd-next").addEventListener("click", () => {
      if (finished) { renderResults(payload); return; }
      current = payload;
      renderQuestion();
    });
  }

  async function openRound(id) {
    stopCapture();
    try {
      const detail = await api("GET", `/api/rounds/${encodeURIComponent(id)}`);
      renderResults(detail);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function renderResults(round) {
    const summary = round.summary || {};
    const total = round.total_score == null ? 0 : round.total_score;
    const axisRows = Object.entries(summary.axis_scores || {}).map(([axis, score]) => `
      <div class="rnd-axis"><span>${esc(AXIS_NAMES[axis] || axis)}</span>
        <div class="rnd-bar"><div style="width:${Math.max(0, Math.min(100, score))}%"></div></div><strong>${esc(score)}</strong></div>`).join("");
    const actions = (summary.how_to_get_job || []).map((a) => `<li>${esc(a)}</li>`).join("");
    const missed = (summary.unmentioned || []).map((t) => `<span class="chip gap">+ ${esc(t)}</span>`).join("")
      || `<span class="muted small">You covered every requirement in the job description.</span>`;
    const turns = (round.turns || []).filter((t) => t.answer !== null);
    const turnRows = turns.map((t) => `
      <details class="rnd-turn" data-key="${esc(round.id)}:${esc(t.idx)}">
        <summary>Q${esc(t.idx + 1)} · ${esc(t.kind)} · score ${esc(t.score)} · ${esc(t.difficulty)}</summary>
        <p class="small"><strong>Question:</strong> ${esc(t.question)}</p>
        <p class="small"><strong>Your answer:</strong> ${esc(t.answer || "")}</p>
        <p class="small"><strong>Feedback:</strong> ${esc(t.feedback ? t.feedback.strength_note : "")} ${esc(t.feedback ? t.feedback.improvement_area : "")}</p>
        <div class="row" style="gap:.5rem">
          <button class="btn ghost" type="button" data-watch>Watch recording</button>
          <button class="btn ghost" type="button" data-download="${esc(fileSafe(round.company + " " + round.role + " Q" + (t.idx + 1)))}">Download recording</button>
        </div>
        <div class="rnd-player"></div>
      </details>`).join("");
    const feedbackForm = round.completed_at ? `
      <section class="card" style="margin-top:1rem"><h3>How did this round feel?</h3>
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
    const nextButton = round.completed_at
      ? `<button class="btn" type="button" id="rnd-again">Start the next round</button>` : "";

    host.innerHTML = `<div class="row between"><div><h2>${esc(round.company)} · ${esc(round.role)}</h2>
        <p class="small muted">${esc(round.level)} level${round.completed_at ? "" : " · in progress"}</p></div>
        <button class="btn ghost" type="button" id="rnd-home">Back to rounds</button></div>
      <div class="grid grid-2" style="margin-top:1rem">
        <section class="card strong"><div class="row" style="gap:1rem;align-items:center">
          <div class="rnd-total">${esc(total)}</div>
          <div><p class="small muted">Round score</p><p><strong>${esc(summary.band || "Finish the round to see your score.")}</strong></p></div></div>
          <h3 style="margin-top:1rem">Skills</h3>${axisRows || `<p class="small muted">Scores appear after your first answer.</p>`}
        </section>
        <section class="card"><h3>How to get this job</h3>
          <ul class="small">${actions || `<li class="small muted">Finish the round to get your plan.</li>`}</ul>
          <h3 style="margin-top:1rem">Requirements you did not mention</h3>
          <div class="chips">${missed}</div>
          <div style="margin-top:1rem">${nextButton}</div>
        </section>
      </div>
      <section class="card" style="margin-top:1rem"><h3>Your answers and recordings</h3>
        <p class="small muted">Recordings are kept in this browser. Download any recording to keep it safe.</p>
        ${turnRows || `<p class="small muted">No answers yet.</p>`}
      </section>
      ${feedbackForm}`;

    $("#rnd-home").addEventListener("click", home);
    host.querySelectorAll("[data-watch]").forEach((button) => button.addEventListener("click", async (event) => {
      const wrap = event.currentTarget.closest(".rnd-turn");
      const blob = await loadRecording(wrap.dataset.key).catch(() => null);
      const player = wrap.querySelector(".rnd-player");
      if (!blob) { player.innerHTML = `<p class="small muted">No recording in this browser for this answer.</p>`; return; }
      player.innerHTML = `<video class="rnd-video" controls playsinline src="${URL.createObjectURL(blob)}"></video>`;
    }));
    host.querySelectorAll("[data-download]").forEach((button) => button.addEventListener("click", async (event) => {
      const wrap = event.currentTarget.closest(".rnd-turn");
      const fileName = `${event.currentTarget.dataset.download}.webm`;
      const blob = await loadRecording(wrap.dataset.key).catch(() => null);
      if (!blob) { toast("No recording in this browser for this answer.", "error"); return; }
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = fileName;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }));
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
    const again = document.getElementById("rnd-again");
    if (again) again.addEventListener("click", () => setup());
  }

  function $(selector) { return host.querySelector(selector) || document.querySelector(selector); }

  window.SkillUpRounds = { mount };
})();
