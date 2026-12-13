/* Virtual interviewer: an illustrated human face that speaks with the browser's voice, moves its lips while
   speaking, blinks, looks at the candidate, and nods while listening. Everything runs in the browser: no video
   service, no external files. Exposes window.SkillUpAvatar.create(container, options). */
(function () {
  "use strict";

  const SVG_NS = "http://www.w3.org/2000/svg";
  const SKIN = "#d9a07e";
  const SKIN_SHADE = "#c38563";
  const HAIR = "#2b1d16";
  const PREFERRED_VOICES = ["Google US English", "Samantha", "Microsoft Aria", "Microsoft Jenny", "Natural", "Google UK English Female", "Karen", "Daniel"];

  const FACE = `
  <svg class="avatar-svg" viewBox="0 45 400 300" preserveAspectRatio="xMidYMid slice" role="img" aria-label="Your interviewer">
    <defs>
      <radialGradient id="av-bg" cx="50%" cy="38%" r="70%">
        <stop offset="0" stop-color="#1c2a44"/><stop offset="1" stop-color="#070c18"/>
      </radialGradient>
      <linearGradient id="av-suit" x1="0" x2="0" y1="0" y2="1">
        <stop offset="0" stop-color="#22406a"/><stop offset="1" stop-color="#142640"/>
      </linearGradient>
    </defs>
    <rect width="400" height="400" fill="url(#av-bg)"/>
    <rect x="28" y="40" width="110" height="150" rx="6" fill="#38bdf8" opacity=".05"/>
    <rect x="262" y="40" width="110" height="150" rx="6" fill="#a855f7" opacity=".05"/>
    <g id="av-body">
      <path d="M200 268 C150 268 120 274 98 292 C70 314 58 352 54 400 L346 400 C342 352 330 314 302 292 C280 274 250 268 200 268 Z" fill="url(#av-suit)"/>
      <path d="M176 272 L200 330 L224 272 Z" fill="#e6edf5"/>
      <path d="M176 272 L160 286 L192 352 L200 330 Z" fill="#1a3356"/>
      <path d="M224 272 L240 286 L208 352 L200 330 Z" fill="#1a3356"/>
      <path d="M193 300 L200 312 L207 300 L203 296 L197 296 Z" fill="#38bdf8" opacity=".85"/>
      <path d="M182 232 L182 276 Q200 290 218 276 L218 232 Z" fill="${SKIN_SHADE}"/>
    </g>
    <g id="av-head">
      <ellipse cx="133" cy="170" rx="11" ry="19" fill="${SKIN_SHADE}"/>
      <ellipse cx="267" cy="170" rx="11" ry="19" fill="${SKIN_SHADE}"/>
      <ellipse cx="200" cy="162" rx="67" ry="84" fill="${SKIN}"/>
      <path d="M133 158 C126 96 162 68 204 70 C248 72 280 100 268 160 C264 132 252 113 234 105 C214 120 178 122 156 110 C144 122 137 138 133 158 Z" fill="${HAIR}"/>
      <ellipse cx="163" cy="192" rx="13" ry="8" fill="#e4897a" opacity=".16"/>
      <ellipse cx="237" cy="192" rx="13" ry="8" fill="#e4897a" opacity=".16"/>
      <g id="av-brows" stroke="${HAIR}" stroke-width="5" stroke-linecap="round" fill="none">
        <path id="av-brow-l" d="M158 130 Q174 121 190 128"/>
        <path id="av-brow-r" d="M210 128 Q226 121 242 130"/>
      </g>
      <g id="av-eye-l">
        <ellipse cx="174" cy="152" rx="12" ry="7.5" fill="#f8fafc"/>
        <g id="av-iris-l"><circle cx="174" cy="152" r="5.4" fill="#4a3426"/><circle cx="174" cy="152" r="2.5" fill="#0b0b0b"/><circle cx="175.8" cy="150.2" r="1.3" fill="#fff"/></g>
        <path d="M161 150 Q174 141 187 150" stroke="#7a4a36" stroke-width="1.8" fill="none"/>
      </g>
      <g id="av-eye-r">
        <ellipse cx="226" cy="152" rx="12" ry="7.5" fill="#f8fafc"/>
        <g id="av-iris-r"><circle cx="226" cy="152" r="5.4" fill="#4a3426"/><circle cx="226" cy="152" r="2.5" fill="#0b0b0b"/><circle cx="227.8" cy="150.2" r="1.3" fill="#fff"/></g>
        <path d="M213 150 Q226 141 239 150" stroke="#7a4a36" stroke-width="1.8" fill="none"/>
      </g>
      <path d="M200 160 Q193 184 195 191 Q200 196 207 191" stroke="#b07454" stroke-width="2.4" fill="none" stroke-linecap="round"/>
      <path id="av-mouth" fill="#5a1d1d"/>
      <rect id="av-teeth" x="189" y="211" width="22" height="0" rx="2" fill="#f1f5f9"/>
      <path id="av-lips" stroke="#9b4a43" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round"/>
    </g>
  </svg>`;

  function pickVoice() {
    if (!("speechSynthesis" in window)) return null;
    const voices = window.speechSynthesis.getVoices().filter((v) => /^en(-|_|$)/i.test(v.lang));
    for (const name of PREFERRED_VOICES) {
      const match = voices.find((v) => v.name.includes(name));
      if (match) return match;
    }
    return voices.find((v) => /en-US/i.test(v.lang)) || voices[0] || null;
  }

  function sentences(text) {
    return String(text).replace(/\s+/g, " ").trim().split(/(?<=[.?!])\s+(?=[A-Z0-9"'])/).filter(Boolean);
  }

  function create(container, options) {
    const opts = Object.assign({ name: "Sam", role: "Interviewer", voice: true }, options || {});
    const root = document.createElement("div");
    root.className = "avatar";
    root.innerHTML = FACE + `
      <div class="avatar-tag"><strong></strong><span></span></div>
      <div class="avatar-state"><span class="avatar-dot"></span><span class="avatar-state-text">Ready</span></div>
      <p class="avatar-caption" aria-live="polite"></p>`;
    root.querySelector(".avatar-tag strong").textContent = opts.name;
    root.querySelector(".avatar-tag span").textContent = opts.role;
    container.appendChild(root);

    const el = (id) => root.querySelector("#" + id);
    const head = el("av-head");
    const body = el("av-body");
    const eyes = [el("av-eye-l"), el("av-eye-r")];
    const irises = [el("av-iris-l"), el("av-iris-r")];
    const brows = [el("av-brow-l"), el("av-brow-r")];
    const mouth = el("av-mouth");
    const lips = el("av-lips");
    const teeth = el("av-teeth");
    const caption = root.querySelector(".avatar-caption");
    const stateText = root.querySelector(".avatar-state-text");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let state = "idle";
    let voiceOn = opts.voice !== false;
    let open = 0;
    let phase = 0;
    let pulse = 0;
    let gaze = { x: 0, y: 0 };
    let nextBlink = performance.now() + 2500;
    let blinkStart = -1;
    let speakingUntil = 0;  // used when the browser has no voice: lips still move for the estimated time
    let speakToken = 0;
    let last = performance.now();
    let frame = 0;
    let alive = true;

    const LABELS = { idle: "Ready", speaking: "Speaking", listening: "Listening", thinking: "Thinking" };

    function setState(next) {
      state = next;
      root.dataset.state = next;
      stateText.textContent = LABELS[next] || next;
    }

    function drawMouth(o) {
      const y = 212;
      if (o < 0.04) {
        mouth.setAttribute("d", "");
        teeth.setAttribute("height", "0");
        lips.setAttribute("d", `M181 ${y - 1} Q200 ${y + 8} 219 ${y - 1}`);
        return;
      }
      const top = y - 1 - o * 3;
      const bottom = y + 4 + o * 18;
      const shape = `M180 ${y} Q200 ${top} 220 ${y} Q200 ${bottom} 180 ${y} Z`;
      mouth.setAttribute("d", shape);
      lips.setAttribute("d", shape);
      teeth.setAttribute("y", String(y - o * 2));
      teeth.setAttribute("height", o > 0.25 ? String(Math.min(5, o * 7)) : "0");
    }

    function tick(now) {
      if (!alive) return;
      const dt = Math.min(0.05, (now - last) / 1000);
      last = now;
      const t = now / 1000;
      const talking = state === "speaking" && (voiceOn ? true : now < speakingUntil);

      // Lips: a syllable rhythm while talking, nudged by word boundaries from the voice.
      phase += dt * (11 + Math.sin(t * 1.7) * 2);
      pulse = Math.max(0, pulse - dt * 4);
      const amplitude = reduce ? 0.5 : 1;
      const target = talking
        ? (0.18 + 0.55 * Math.abs(Math.sin(phase)) * (0.65 + 0.35 * Math.sin(phase * 0.37)) + pulse * 0.25) * amplitude
        : 0;
      open += (target - open) * Math.min(1, dt * 18);
      drawMouth(open);

      // Blink every few seconds.
      if (blinkStart < 0 && now >= nextBlink) blinkStart = now;
      let lid = 1;
      if (blinkStart >= 0) {
        const p = (now - blinkStart) / 160;
        lid = p >= 1 ? 1 : Math.max(0.08, Math.abs(1 - 2 * p));
        if (p >= 1) { blinkStart = -1; nextBlink = now + 2200 + Math.random() * 3600; }
      }
      eyes.forEach((eye) => eye.setAttribute("transform", `translate(0 152) scale(1 ${lid.toFixed(3)}) translate(0 -152)`));

      // Gaze: at the candidate while talking or listening, away while thinking.
      let gx = 0;
      let gy = 0;
      if (state === "thinking") { gx = -3.2; gy = -2.6; }
      else if (state === "idle" && !reduce) { gx = Math.sin(t * 0.4) * 2.2; gy = Math.sin(t * 0.27) * 1; }
      else if (!reduce) { gx = Math.sin(t * 0.9) * 0.6; gy = 0.4; }
      gaze.x += (gx - gaze.x) * Math.min(1, dt * 6);
      gaze.y += (gy - gaze.y) * Math.min(1, dt * 6);
      irises.forEach((iris) => iris.setAttribute("transform", `translate(${gaze.x.toFixed(2)} ${gaze.y.toFixed(2)})`));

      // Brows: lifted while listening, one raised while thinking, lively while talking.
      const lift = state === "listening" ? -2.5 : state === "speaking" ? -1 - Math.max(0, Math.sin(t * 2.3)) * 1.6 : 0;
      brows[0].setAttribute("transform", `translate(0 ${(state === "thinking" ? -4 : lift).toFixed(2)})`);
      brows[1].setAttribute("transform", `translate(0 ${(state === "thinking" ? -1 : lift).toFixed(2)})`);

      // Head and breathing.
      if (!reduce) {
        let tilt = Math.sin(t * 0.5) * 1.4;
        let dy = Math.sin(t * 1.6) * 0.8;
        if (talking) tilt += Math.sin(t * 3.1) * 1.1;
        if (state === "listening") dy += Math.max(0, Math.sin(t * 1.8)) ** 8 * 4;  // a small nod now and then
        if (state === "thinking") tilt -= 3;
        head.setAttribute("transform", `translate(0 ${dy.toFixed(2)}) rotate(${tilt.toFixed(2)} 200 250)`);
        body.setAttribute("transform", `translate(0 ${(Math.sin(t * 1.6) * 1.2).toFixed(2)})`);
      }
      frame = requestAnimationFrame(tick);
    }

    function sayOne(sentence, token) {
      return new Promise((resolve) => {
        const words = sentence.split(/\s+/).length;
        const estimate = Math.max(900, words * 380);
        caption.textContent = sentence;
        if (!voiceOn || !("speechSynthesis" in window)) {
          speakingUntil = performance.now() + estimate;
          setTimeout(resolve, estimate + 250);
          return;
        }
        const utterance = new SpeechSynthesisUtterance(sentence);
        const voice = pickVoice();
        if (voice) utterance.voice = voice;
        utterance.lang = voice ? voice.lang : "en-US";
        utterance.rate = 0.98;
        let done = false;
        const finish = () => { if (!done) { done = true; clearTimeout(timer); resolve(); } };
        // Some browsers never fire "end"; never let the interview hang on that.
        const timer = setTimeout(finish, estimate * 2 + 2500);
        utterance.onboundary = () => { pulse = 1; };
        utterance.onend = finish;
        utterance.onerror = finish;
        if (token === speakToken) window.speechSynthesis.speak(utterance);
        else finish();
      });
    }

    async function speak(text, after) {
      stop();
      const token = ++speakToken;
      setState("speaking");
      for (const sentence of sentences(text)) {
        if (token !== speakToken || !alive) return false;
        await sayOne(sentence, token);
      }
      if (token !== speakToken || !alive) return false;
      setState(after || "idle");
      return true;
    }

    function stop() {
      speakToken += 1;
      speakingUntil = 0;
      if ("speechSynthesis" in window) window.speechSynthesis.cancel();
      if (state === "speaking") setState("idle");
    }

    function setVoice(on) {
      voiceOn = !!on;
      if (!voiceOn && "speechSynthesis" in window) window.speechSynthesis.cancel();
    }

    function destroy() {
      alive = false;
      stop();
      cancelAnimationFrame(frame);
      root.remove();
    }

    if ("speechSynthesis" in window) window.speechSynthesis.getVoices();  // starts loading voices early
    setState("idle");
    drawMouth(0);
    frame = requestAnimationFrame(tick);
    return { el: root, speak, stop, setState, setVoice, destroy, setCaption: (text) => { caption.textContent = text; } };
  }

  window.SkillUpAvatar = { create };
})();
