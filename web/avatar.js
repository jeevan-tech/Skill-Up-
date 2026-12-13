/* The interviewer on screen: a photo of a made-up person (generated with an open model, see avatar/README.md)
   brought to life in the browser, like a person on a video call.

   - Speaks with the browser's own voice. Lips follow the words: each word becomes mouth shapes (closed for m, b, p;
     round for o and u; wide for ee; open for a), timed to the voice's word events when the browser sends them and
     to a calibrated estimate when it doesn't.
   - Blinks, breathes, and moves slightly all the time; glances down at notes while thinking; nods while the
     candidate talks and when they pause, the way a listener does.
   - Head movement is a soft warp around the neck, so the head nods and tilts while the room behind stays put.

   Draws with WebGL, falls back to a plain canvas, and still speaks with captions if the photo cannot load.
   Exposes window.SkillUpAvatar.create(container, options). */
(function () {
  "use strict";

  const ASSET = "/avatar/sam.json";
  // Natural male English voices first (Edge, then macOS enhanced, then Chrome), then any English voice.
  const PREFERRED_VOICES = [
    "Microsoft Andrew Online", "Microsoft Brian Online", "Microsoft Guy Online", "Microsoft Christopher Online",
    "Microsoft Eric Online", "Microsoft Ryan Online", "Evan (Enhanced)", "Evan (Premium)", "Nathan (Enhanced)",
    "Aaron", "Tom (Enhanced)", "Reed", "Google UK English Male", "Alex", "Daniel (Enhanced)", "Daniel",
    "Rishi", "Microsoft David", "Microsoft Mark", "Fred",
  ];
  const MOUTH = { rest: 0, small: 1, mid: 2, open: 3, round: 4, wide: 5, smile: 6 };
  const EYES = { open: 0, half: 1, closed: 2, down: 3 };
  const LABELS = { idle: "Ready", speaking: "Speaking", listening: "Listening", thinking: "Thinking" };

  let assetPromise = null;
  function loadAssets() {
    if (assetPromise) return assetPromise;
    const image = (src) => new Promise((resolve, reject) => {
      const img = new Image();
      img.decoding = "async";
      img.onload = () => resolve(img);
      img.onerror = () => reject(new Error("image " + src));
      img.src = src;
    });
    assetPromise = fetch(ASSET, { credentials: "same-origin" })
      .then((r) => { if (!r.ok) throw new Error("avatar metadata"); return r.json(); })
      .then((meta) => Promise.all([image(meta.image), image(meta.mouth.image), image(meta.eyes.image)])
        .then(([base, mouth, eyes]) => ({ meta, base, mouth, eyes })))
      .catch((error) => { assetPromise = null; throw error; });
    return assetPromise;
  }

  function pickVoice() {
    if (!("speechSynthesis" in window)) return null;
    const voices = window.speechSynthesis.getVoices().filter((v) => /^en([-_]|$)/i.test(v.lang));
    for (const name of PREFERRED_VOICES) {
      const match = voices.find((v) => v.name.includes(name));
      if (match) return match;
    }
    return voices.find((v) => /male/i.test(v.name) && !/female/i.test(v.name))
      || voices.find((v) => /en-US/i.test(v.lang)) || voices[0] || null;
  }

  function sentences(text) {
    return String(text).replace(/\s+/g, " ").trim().split(/(?<=[.?!])\s+(?=[A-Z0-9"'“])/).filter(Boolean);
  }

  /** Mouth shapes for one word, in order. */
  function wordShapes(word) {
    // A leading "y" is a consonant ("you", "yes"); "wh" and "qu" round the lips like "w".
    const w = String(word).toLowerCase().replace(/[^a-z]/g, "").replace(/^y/, "j");
    if (!w) return [MOUTH.small];
    const out = [];
    const parts = w.match(/[^aeiouy]*[aeiouy]+|[^aeiouy]+$/g) || [w];
    for (const part of parts) {
      const cons = part.match(/^[^aeiouy]*/)[0];
      const vowels = part.slice(cons.length);
      if (/[mbp]/.test(cons)) out.push(MOUTH.rest);
      else if (cons && out.length) out.push(MOUTH.small);
      if (!vowels) continue;
      if (/^(oo|ou|ow|oa|o|u|w)/.test(vowels) || /w$/.test(cons)) out.push(MOUTH.round);
      else if (/^(ee|ea|ie|ei|i|y)/.test(vowels)) out.push(MOUTH.wide);
      else if (/^a/.test(vowels)) out.push(MOUTH.open);
      else out.push(MOUTH.mid);
    }
    return out.length ? out : [MOUTH.small];
  }

  /** Word timings for a sentence at `msPerChar`: [{start, end, shapes, char}]. */
  function timeline(sentence, msPerChar) {
    const words = [];
    const re = /\S+/g;
    let match;
    let t = 0;
    while ((match = re.exec(sentence))) {
      const token = match[0];
      const letters = token.replace(/[^A-Za-z0-9]/g, "").length || 1;
      const length = Math.max(110, letters * msPerChar);
      words.push({ start: t, end: t + length, shapes: wordShapes(token), char: match.index });
      t += length + msPerChar * 0.8 + (/[,;:]$/.test(token) ? 170 : /[.?!]$/.test(token) ? 260 : 0);
    }
    return { words, total: t };
  }

  // ---------- drawing: WebGL with a soft head warp ----------

  const VERT = "attribute vec2 p;varying vec2 v;void main(){v=vec2(p.x*.5+.5,.5-p.y*.5);gl_Position=vec4(p,0.,1.);}";
  const FRAG = `precision mediump float;
varying vec2 v;
uniform sampler2D uBase,uMouth,uEyes;
uniform vec2 uSize,uPivot;
uniform vec4 uView,uHead,uMouthRect,uEyesRect;
uniform vec3 uMouthSel,uEyesSel;
uniform float uMouthN,uEyesN,uNod,uTilt,uTime;
uniform vec2 uShift;
float rnd(vec2 c){return fract(sin(dot(c,vec2(12.9898,78.233)))*43758.5453);}
vec4 patchAt(sampler2D t,vec4 r,float n,vec3 s,vec2 p){
  vec2 l=(p-r.xy)/r.zw;
  if(l.x<0.||l.y<0.||l.x>1.||l.y>1.)return vec4(0.);
  return mix(texture2D(t,vec2((s.x+l.x)/n,l.y)),texture2D(t,vec2((s.y+l.x)/n,l.y)),s.z);
}
void main(){
  vec2 p=uView.xy+v*uView.zw;
  float w=1.-smoothstep(.85,1.9,length((p-uHead.xy)/uHead.zw));
  float a=-uTilt*w;
  vec2 q=p-uPivot;
  q=vec2(cos(a)*q.x-sin(a)*q.y,sin(a)*q.x+cos(a)*q.y)+uPivot-(vec2(0.,uNod)+uShift)*w;
  vec3 c=texture2D(uBase,q/uSize).rgb;
  vec4 e=patchAt(uEyes,uEyesRect,uEyesN,uEyesSel,q);
  c=c*(1.-e.a)+e.rgb;
  vec4 m=patchAt(uMouth,uMouthRect,uMouthN,uMouthSel,q);
  c=c*(1.-m.a)+m.rgb;
  c+=(rnd(floor(v*uSize)+fract(uTime))-.5)*.022;
  c*=mix(1.,.86,smoothstep(.5,1.05,length(v-.5)*1.3));
  gl_FragColor=vec4(c,1.);
}`;

  function glRenderer(canvas, assets) {
    const gl = canvas.getContext("webgl", { alpha: false, antialias: false, preserveDrawingBuffer: false });
    if (!gl) return null;
    const shader = (type, src) => {
      const s = gl.createShader(type);
      gl.shaderSource(s, src);
      gl.compileShader(s);
      if (!gl.getShaderParameter(s, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(s));
      return s;
    };
    let program;
    try {
      program = gl.createProgram();
      gl.attachShader(program, shader(gl.VERTEX_SHADER, VERT));
      gl.attachShader(program, shader(gl.FRAGMENT_SHADER, FRAG));
      gl.linkProgram(program);
      if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
    } catch (e) { return null; }
    gl.useProgram(program);
    const buffer = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(gl.ARRAY_BUFFER, new Float32Array([-1, -1, 1, -1, -1, 1, 1, 1]), gl.STATIC_DRAW);
    const loc = gl.getAttribLocation(program, "p");
    gl.enableVertexAttribArray(loc);
    gl.vertexAttribPointer(loc, 2, gl.FLOAT, false, 0, 0);
    const texture = (img, unit, premultiply) => {
      const t = gl.createTexture();
      gl.activeTexture(gl.TEXTURE0 + unit);
      gl.bindTexture(gl.TEXTURE_2D, t);
      gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, premultiply);
      gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA, gl.RGBA, gl.UNSIGNED_BYTE, img);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MIN_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_MAG_FILTER, gl.LINEAR);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_S, gl.CLAMP_TO_EDGE);
      gl.texParameteri(gl.TEXTURE_2D, gl.TEXTURE_WRAP_T, gl.CLAMP_TO_EDGE);
      return t;
    };
    texture(assets.base, 0, false);
    texture(assets.mouth, 1, true);
    texture(assets.eyes, 2, true);
    const u = (name) => gl.getUniformLocation(program, name);
    const U = {};
    ["uBase", "uMouth", "uEyes", "uSize", "uPivot", "uView", "uHead", "uMouthRect", "uEyesRect", "uMouthSel",
      "uEyesSel", "uMouthN", "uEyesN", "uNod", "uTilt", "uTime", "uShift"].forEach((n) => { U[n] = u(n); });
    const m = assets.meta;
    gl.uniform1i(U.uBase, 0);
    gl.uniform1i(U.uMouth, 1);
    gl.uniform1i(U.uEyes, 2);
    gl.uniform2f(U.uSize, m.width, m.height);
    gl.uniform2f(U.uPivot, m.pivot.x, m.pivot.y);
    gl.uniform4f(U.uHead, m.head.cx, m.head.cy, m.head.rx, m.head.ry);
    gl.uniform4f(U.uMouthRect, m.mouth.x, m.mouth.y, m.mouth.w, m.mouth.h);
    gl.uniform4f(U.uEyesRect, m.eyes.x, m.eyes.y, m.eyes.w, m.eyes.h);
    gl.uniform1f(U.uMouthN, m.mouth.frames.length);
    gl.uniform1f(U.uEyesN, m.eyes.frames.length);
    return {
      draw(f) {
        gl.viewport(0, 0, canvas.width, canvas.height);
        gl.uniform4f(U.uView, f.view[0], f.view[1], f.view[2], f.view[3]);
        gl.uniform3f(U.uMouthSel, f.mouth[0], f.mouth[1], f.mouth[2]);
        gl.uniform3f(U.uEyesSel, f.eyes[0], f.eyes[1], f.eyes[2]);
        gl.uniform1f(U.uNod, f.nod);
        gl.uniform1f(U.uTilt, f.tilt);
        gl.uniform2f(U.uShift, f.shift[0], f.shift[1]);
        gl.uniform1f(U.uTime, f.time);
        gl.drawArrays(gl.TRIANGLE_STRIP, 0, 4);
      },
      destroy() { const ext = gl.getExtension("WEBGL_lose_context"); if (ext) ext.loseContext(); },
    };
  }

  // A plain canvas when WebGL is unavailable: the same photo and mouth and eye shapes, with whole-frame motion.
  function canvasRenderer(canvas, assets) {
    const ctx = canvas.getContext("2d");
    if (!ctx) return null;
    const m = assets.meta;
    const frame = (img, part, index, alpha) => {
      if (alpha <= 0.01) return;
      ctx.globalAlpha = alpha;
      ctx.drawImage(img, index * part.w, 0, part.w, part.h, part.x, part.y, part.w, part.h);
    };
    return {
      draw(f) {
        const [vx, vy, vw, vh] = f.view;
        ctx.setTransform(canvas.width / vw, 0, 0, canvas.height / vh, -vx * canvas.width / vw, -vy * canvas.height / vh);
        ctx.translate(m.pivot.x, m.pivot.y);
        ctx.rotate(f.tilt * 0.6);
        ctx.translate(-m.pivot.x + f.shift[0] * 0.6, -m.pivot.y + f.nod * 0.6 + f.shift[1] * 0.6);
        ctx.globalAlpha = 1;
        ctx.drawImage(assets.base, 0, 0);
        frame(assets.eyes, m.eyes, f.eyes[0], 1);
        frame(assets.eyes, m.eyes, f.eyes[1], f.eyes[2]);
        frame(assets.mouth, m.mouth, f.mouth[0], 1);
        frame(assets.mouth, m.mouth, f.mouth[1], f.mouth[2]);
        ctx.globalAlpha = 1;
      },
      destroy() {},
    };
  }

  // ---------- the interviewer ----------

  function create(container, options) {
    const opts = Object.assign({ name: "Sam", role: "Interviewer", voice: true }, options || {});
    const root = document.createElement("div");
    root.className = "avatar avatar-photo";
    root.innerHTML = `<canvas class="avatar-canvas" role="img" aria-label="${opts.name}, your interviewer"></canvas>
      <div class="avatar-fallback" aria-hidden="true"><span>${opts.name.slice(0, 1)}</span></div>
      <div class="avatar-tag"><strong></strong><span></span></div>
      <div class="avatar-state"><span class="avatar-dot"></span><span class="avatar-state-text">Ready</span></div>
      <p class="avatar-caption" aria-live="polite"></p>`;
    root.querySelector(".avatar-tag strong").textContent = opts.name;
    root.querySelector(".avatar-tag span").textContent = opts.role;
    container.appendChild(root);
    const canvas = root.querySelector("canvas");
    const caption = root.querySelector(".avatar-caption");
    const stateText = root.querySelector(".avatar-state-text");
    const reduce = window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches;

    let renderer = null;
    let meta = null;
    let alive = true;
    let state = "idle";
    let voiceOn = opts.voice !== false;
    let speakToken = 0;
    let frameId = 0;
    let msPerChar = 64;                 // calibrated from the real voice after every sentence
    let talk = null;                    // {line, startAt, endAt}
    let mouthFrom = MOUTH.rest, mouthTo = MOUTH.rest, mouthChangedAt = 0;
    let smileUntil = 0;
    let blinkAt = performance.now() + 1800, blinkStart = -1;
    let gestures = [];                  // [{type, start, dur, size}]
    let lastNod = 0;
    let heard = { talking: false, since: 0, last: 0 };
    let lookDownUntil = 0;

    function setState(next) {
      state = next;
      root.dataset.state = next;
      stateText.textContent = LABELS[next] || next;
      if (next === "thinking") lookDownUntil = performance.now() + 900 + Math.random() * 700;
      if (next === "listening") smileUntil = performance.now() + 900;
    }

    function gesture(type, size, dur) {
      if (reduce) return;
      gestures.push({ type, start: performance.now(), dur: dur || (type === "nod" ? 520 : 900), size: size || 1 });
    }

    function resize() {
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(1, Math.round(canvas.clientWidth * dpr));
      const h = Math.max(1, Math.round(canvas.clientHeight * dpr));
      if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
    }

    // The part of the photo that shows: fill the tile, keep the face a little above the middle.
    function view(zoom) {
      const aspect = canvas.width / canvas.height;
      let vw = meta.width, vh = meta.width / aspect;
      if (vh > meta.height) { vh = meta.height; vw = vh * aspect; }
      vw /= zoom; vh /= zoom;
      const cx = meta.head.cx, cy = meta.head.cy + meta.head.ry * 0.35;
      const x = Math.max(0, Math.min(meta.width - vw, cx - vw / 2));
      const y = Math.max(0, Math.min(meta.height - vh, cy - vh * 0.48));
      return [x, y, vw, vh];
    }

    function mouthShape(now) {
      if (talk && now < talk.endAt) {
        const t = now - talk.startAt;
        const word = talk.line.words.find((w) => t >= w.start && t < w.end);
        if (word) {
          const i = Math.min(word.shapes.length - 1, Math.floor(((t - word.start) / (word.end - word.start)) * word.shapes.length));
          return word.shapes[i];
        }
        return MOUTH.small;
      }
      if (now < smileUntil) return MOUTH.smile;
      return MOUTH.rest;
    }

    function eyesShape(now) {
      const down = state === "thinking" && now < lookDownUntil;
      if (blinkStart < 0 && now >= blinkAt) blinkStart = now;
      if (blinkStart >= 0) {
        const t = now - blinkStart;
        if (t > 190) {
          blinkStart = -1;
          const double = Math.random() < 0.15;
          blinkAt = now + (double ? 140 : (state === "listening" ? 2200 : 2600) + Math.random() * 3200);
        } else {
          const from = down ? EYES.down : EYES.open;
          if (t < 45) return [from, EYES.half, t / 45];
          if (t < 90) return [EYES.half, EYES.closed, (t - 45) / 45];
          if (t < 140) return [EYES.closed, EYES.half, (t - 90) / 50];
          return [EYES.half, from, (t - 140) / 50];
        }
      }
      return down ? [EYES.down, EYES.down, 0] : [EYES.open, EYES.open, 0];
    }

    function tick(now) {
      if (!alive) return;
      frameId = requestAnimationFrame(tick);
      if (!renderer || !meta) return;
      resize();
      const s = now / 1000;
      // Mouth: short cross-fades between shapes so speech reads as motion, not flicker.
      const target = mouthShape(now);
      if (target !== mouthTo) { mouthFrom = mouthTo; mouthTo = target; mouthChangedAt = now; }
      const mix = Math.min(1, (now - mouthChangedAt) / 70);
      // Head: breathing, a slow drift, livelier while talking, attentive tilt while listening, gestures on top.
      let nod = reduce ? 0 : Math.sin(s * 1.6) * 0.7;
      let tilt = reduce ? 0 : Math.sin(s * 0.37) * 0.010 + Math.sin(s * 0.83 + 1.3) * 0.006;
      let shift = reduce ? [0, 0] : [Math.sin(s * 0.29) * 1.6 + Math.sin(s * 0.71) * 0.6, Math.sin(s * 0.43) * 0.6];
      if (!reduce && state === "speaking" && talk && now < talk.endAt) {
        tilt += Math.sin(s * 2.1) * 0.008;
        nod += Math.sin(s * 3.3) * 0.9;
      }
      if (!reduce && state === "listening") tilt += 0.018;
      if (!reduce && state === "thinking") { tilt -= 0.02; nod += 2.2; }
      gestures = gestures.filter((g) => now - g.start < g.dur);
      for (const g of gestures) {
        const p = (now - g.start) / g.dur;
        if (g.type === "nod") nod += Math.sin(p * Math.PI * 2) * (1 - p) * 7 * g.size;
        if (g.type === "tilt") tilt += Math.sin(p * Math.PI) * 0.035 * g.size;
      }
      const zoom = 1.0 + (reduce ? 0 : Math.sin(s * 0.21) * 0.006) + (state === "listening" ? 0.012 : 0);
      renderer.draw({
        view: view(zoom), mouth: [mouthFrom, mouthTo, mix], eyes: eyesShape(now),
        nod, tilt, shift, time: s,
      });
    }

    // While the candidate talks: an occasional small nod, and a nod when they pause after a real stretch of talk.
    function hear(talking) {
      const now = performance.now();
      if (state !== "listening") return;
      if (talking && !heard.talking) heard.since = now;
      if (!talking && heard.talking) {
        const stretch = now - heard.since;
        if (stretch > 1800 && now - lastNod > 3500 && Math.random() < 0.75) {
          lastNod = now;
          gesture("nod", 0.6 + Math.random() * 0.5);
        }
      }
      if (talking && now - heard.since > 6000 && now - lastNod > 7000 && Math.random() < 0.02) {
        lastNod = now;
        gesture("nod", 0.45);
      }
      heard.talking = talking;
    }

    function sayOne(sentence, token) {
      return new Promise((resolve) => {
        caption.textContent = sentence;
        const line = timeline(sentence, msPerChar);
        const begin = () => {
          talk = { line, startAt: performance.now(), endAt: performance.now() + line.total + 400 };
        };
        if (!voiceOn || !("speechSynthesis" in window)) {
          begin();
          setTimeout(() => { talk = null; resolve(); }, line.total + 250);
          return;
        }
        const utterance = new SpeechSynthesisUtterance(sentence);
        const voice = pickVoice();
        if (voice) utterance.voice = voice;
        utterance.lang = voice ? voice.lang : "en-US";
        utterance.rate = 1.0;
        utterance.pitch = 0.96;
        let started = 0;
        let done = false;
        const finish = () => {
          if (done) return;
          done = true;
          clearTimeout(guard);
          if (started) {
            // Learn this voice's real pace so the lips keep in time on the next sentence.
            const actual = performance.now() - started;
            const chars = sentence.replace(/[^A-Za-z0-9]/g, "").length || 1;
            const measured = actual / (line.total / msPerChar);
            if (measured > 30 && measured < 140 && chars > 12) msPerChar = msPerChar * 0.6 + measured * 0.4;
          }
          talk = null;
          resolve();
        };
        // Some browsers never fire "end"; never let the interview hang on that.
        const guard = setTimeout(finish, line.total * 2.2 + 3000);
        utterance.onstart = () => { started = performance.now(); begin(); };
        utterance.onboundary = (event) => {
          if (event.name && event.name !== "word") return;
          if (!talk) begin();
          const word = line.words.find((w) => w.char >= event.charIndex) || line.words[line.words.length - 1];
          // Re-align the lips to the word the voice has just reached.
          talk.startAt = performance.now() - word.start;
          talk.endAt = talk.startAt + line.total + 400;
        };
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
        if (token !== speakToken || !alive) return false;
        await new Promise((r) => setTimeout(r, 120));
      }
      if (token !== speakToken || !alive) return false;
      setState(after || "idle");
      return true;
    }

    function stop() {
      speakToken += 1;
      talk = null;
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
      cancelAnimationFrame(frameId);
      if (renderer) renderer.destroy();
      root.remove();
    }

    loadAssets().then((assets) => {
      if (!alive) return;
      meta = assets.meta;
      renderer = glRenderer(canvas, assets) || canvasRenderer(canvas, assets);
      root.classList.toggle("avatar-ready", !!renderer);
    }).catch(() => { root.classList.add("avatar-missing"); });

    if ("speechSynthesis" in window) window.speechSynthesis.getVoices();  // starts loading voices early
    setState("idle");
    frameId = requestAnimationFrame(tick);
    return {
      el: root, speak, stop, setState, setVoice, destroy, hear,
      nod: (size) => { lastNod = performance.now(); gesture("nod", size || 1); },
      smile: (ms) => { smileUntil = performance.now() + (ms || 1200); },
      setCaption: (text) => { caption.textContent = text; },
    };
  }

  window.SkillUpAvatar = { create, wordShapes, preload: () => loadAssets().catch(() => null) };
})();
