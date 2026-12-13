/* Listening the way a person does: hears when the candidate is talking, writes down what they say, and decides when
   they have finished so the interview moves on by itself.

   Two signals, both from the browser and nothing sent anywhere else by this file:
   - the microphone level (Web Audio), for when the candidate is actually speaking and when they pause;
   - the browser's speech recognition, for the words.

   A pause only ends the answer when it is long enough for what was said: a sentence that trails off on "and" or
   "because" gets longer to continue, "that's it" ends it almost at once, and nothing ends before the candidate has
   said something real. Just before it ends, `onCountdown` reports the progress so the page can show it; speaking
   again cancels it.

   Exposes window.SkillUpListener: create(stream, handlers), holdFor(text, spokenMs), intent(text). */
(function () {
  "use strict";

  const TRAILING = /\b(and|so|but|because|or|um+|uh+|er+|like|the|a|an|to|of|with|which|that|then|if|when|my|our|is|was|were|for|in|on|at|i|we|it's|its|also|plus|where|while)\s*[,.]?\s*$/i;
  const CLOSERS = /\b(that'?s (it|all|about it|my answer|everything)|so yeah|yeah so|i think that covers it|that covers it|i'?m done|that'?s pretty much it|over to you|that would be my answer|that'?s how i would (do|approach) it)\s*[.!]?\s*$/i;
  const REPEAT = /^(sorry[, ]*)?((can|could|would) you (please )?(repeat|say) (that|the question|it)( again)?|(please )?repeat (that|the question)|say that again|pardon|come again)/i;
  const CLARIFY = /^(sorry[, ]*)?(what do you mean|(can|could) you (please )?(clarify|rephrase|explain( that| the question)?)|i('m| am) not sure what you mean)/i;
  const SKIP = /^(i don'?t know|no idea|pass|skip( this)?( one| question)?|next question|let'?s move on|can we move on)[.!]?$/i;

  /** How long a pause ends the answer, in milliseconds, given what has been said so far. */
  function holdFor(text, spokenMs) {
    const clean = String(text || "").trim();
    const words = clean ? clean.split(/\s+/).length : 0;
    if (CLOSERS.test(clean) && words >= 6) return 900;
    if (TRAILING.test(clean)) return 3800;
    if (words < 12 || spokenMs < 5000) return 3000;
    return 2000;
  }

  /** A short request instead of an answer: "repeat", "clarify", "skip", or null. */
  function intent(text) {
    const clean = String(text || "").trim().replace(/\s+/g, " ");
    if (!clean || clean.split(" ").length > 14) return null;
    if (REPEAT.test(clean)) return "repeat";
    if (CLARIFY.test(clean)) return "clarify";
    if (SKIP.test(clean)) return "skip";
    return null;
  }

  function create(stream, handlers) {
    const on = Object.assign({
      onText() {}, onVoice() {}, onEnd() {}, onCountdown() {}, onStatus() {}, onSilence() {},
    }, handlers || {});
    const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
    const state = {
      running: false, paused: true, manual: false, ended: false,
      finalText: "", interim: "", spokenMs: 0, startedAt: 0, lastActivity: 0, lastVoice: 0, voiced: false,
      floor: 0.004, retries: 0, recog: null, asrOk: !!Recognition, timer: 0, countdownShown: false,
    };
    let audio = null;
    let analyser = null;
    let samples = null;

    // ---------- microphone level ----------
    try {
      const track = stream && stream.getAudioTracks && stream.getAudioTracks()[0];
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (track && Ctx) {
        audio = new Ctx();
        const source = audio.createMediaStreamSource(new MediaStream([track]));
        analyser = audio.createAnalyser();
        analyser.fftSize = 1024;
        samples = new Float32Array(analyser.fftSize);
        source.connect(analyser);
      }
    } catch (e) { audio = null; analyser = null; }

    function level() {
      if (!analyser) return 0;
      analyser.getFloatTimeDomainData(samples);
      let sum = 0;
      for (let i = 0; i < samples.length; i++) sum += samples[i] * samples[i];
      return Math.sqrt(sum / samples.length);
    }

    // ---------- speech recognition ----------
    function startRecognition() {
      if (!state.asrOk || state.recog) return;
      const recog = new Recognition();
      recog.continuous = true;
      recog.interimResults = true;
      recog.lang = "en-US";
      recog.onresult = (event) => {
        let interim = "";
        for (let i = event.resultIndex; i < event.results.length; i++) {
          const piece = event.results[i][0].transcript;
          if (event.results[i].isFinal) state.finalText = (state.finalText + " " + piece.trim()).trim();
          else interim += piece;
        }
        state.interim = interim.trim();
        state.lastActivity = performance.now();
        state.retries = 0;
        on.onText(text());
      };
      recog.onerror = (event) => {
        if (event.error === "no-speech" || event.error === "aborted") return;
        if (event.error === "not-allowed" || event.error === "service-not-allowed" || event.error === "language-not-supported") {
          state.asrOk = false;
          on.onStatus(event.error === "not-allowed"
            ? "Sam can't hear you: microphone access is blocked. Allow it in the address bar, or type your answer and press “I'm done”."
            : "Speech-to-text isn't available in this browser. Type your answer, then press “I'm done”.");
          return;
        }
        on.onStatus("Speech-to-text paused (" + event.error + "). Reconnecting…");
      };
      recog.onend = () => {
        state.recog = null;
        if (state.interim) { state.finalText = (state.finalText + " " + state.interim).trim(); state.interim = ""; }
        // Browsers stop recognition after a while or on a network blip; keep listening while the answer is open.
        if (state.running && !state.paused && state.asrOk && state.retries < 8) {
          state.retries += 1;
          setTimeout(() => { if (state.running && !state.paused) startRecognition(); }, Math.min(1500, 150 * state.retries));
        }
      };
      try { recog.start(); state.recog = recog; } catch (e) { state.recog = null; }
    }

    function stopRecognition() {
      const recog = state.recog;
      state.recog = null;
      if (recog) { recog.onend = null; try { recog.stop(); } catch (e) { /* already stopped */ } }
    }

    function text() { return (state.finalText + " " + state.interim).replace(/\s+/g, " ").trim(); }

    // ---------- turn-taking ----------
    function tick() {
      if (!state.running || state.paused) return;
      const now = performance.now();
      const rms = level();
      // The noise floor follows quiet rooms down quickly and loud rooms up slowly.
      state.floor = rms < state.floor ? state.floor * 0.8 + rms * 0.2 : state.floor * 0.997 + rms * 0.003;
      const threshold = Math.max(state.floor * 3.2, 0.011);
      const voiced = analyser ? rms > threshold : false;
      if (voiced) {
        if (!state.voiced) state.voiceStart = now;
        state.lastVoice = now;
        state.lastActivity = now;
        state.spokenMs += 50;
      }
      const speaking = analyser ? now - state.lastVoice < 280 : now - state.lastActivity < 700;
      if (speaking !== state.voiced) { state.voiced = speaking; on.onVoice(speaking, rms); }
      else if (speaking) on.onVoice(true, rms);

      const said = text();
      const words = said ? said.split(/\s+/).length : 0;
      const begun = words >= 3 || (state.asrOk === false && state.spokenMs > 1500);
      if (!begun) { on.onSilence(now - state.startedAt); return; }
      if (state.manual || state.ended) return;
      // Without a level meter, estimate talk time from the words (about 2.6 words a second).
      const hold = holdFor(said, analyser ? state.spokenMs : words * 380);
      const silent = now - state.lastActivity;
      const warnFrom = hold * 0.45;
      if (silent > warnFrom) {
        state.countdownShown = true;
        on.onCountdown(Math.min(1, (silent - warnFrom) / (hold - warnFrom)));
      } else if (state.countdownShown) {
        state.countdownShown = false;
        on.onCountdown(null);
      }
      if (silent >= hold && words >= 3) {
        state.ended = true;
        on.onCountdown(null);
        on.onEnd(said);
      }
    }

    function begin(initialText) {
      state.finalText = String(initialText || "").trim();
      state.interim = "";
      state.spokenMs = 0;
      state.startedAt = performance.now();
      state.lastActivity = state.startedAt;
      state.lastVoice = 0;
      state.ended = false;
      state.manual = false;
      state.countdownShown = false;
      state.retries = 0;
      resume();
    }

    function resume() {
      state.running = true;
      state.paused = false;
      if (audio && audio.state === "suspended") audio.resume().catch(() => {});
      state.lastActivity = performance.now();
      startRecognition();
      if (!state.timer) state.timer = setInterval(tick, 50);
    }

    function pause() {
      state.paused = true;
      stopRecognition();
      if (state.voiced) { state.voiced = false; on.onVoice(false, 0); }
      if (state.countdownShown) { state.countdownShown = false; on.onCountdown(null); }
    }

    function stop() {
      pause();
      state.running = false;
      clearInterval(state.timer);
      state.timer = 0;
    }

    function destroy() {
      stop();
      if (audio) { audio.close().catch(() => {}); audio = null; }
    }

    return {
      begin, pause, resume, stop, destroy, text,
      setManual(on_) { state.manual = !!on_; if (on_ && state.countdownShown) { state.countdownShown = false; on.onCountdown(null); } },
      setText(value) { state.finalText = String(value || "").trim(); state.interim = ""; },
      reopen() { state.ended = false; state.lastActivity = performance.now(); },
      get canTranscribe() { return state.asrOk; },
      get hearsLevel() { return !!analyser; },
    };
  }

  window.SkillUpListener = { create, holdFor, intent };
})();
