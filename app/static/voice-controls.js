import {VoiceSession} from "./voice.js";

export function bindVoice(session, order, transcript) {
  const get = (id) => document.getElementById(id);
  const start = get("voice-start");
  const end = get("voice-end");
  const status = get("voice-state");
  const ptt = get("ptt");
  const manual = get("use-ptt");
  const fixtureButton = get("fixture-voice");
  let call;

  function state(message, ended = false) {
    status.textContent = message;
    if (ended) call = null;
    start.disabled = Boolean(call);
    end.disabled = !call;
    ptt.disabled = !call?.ready || !manual.checked || call.fixture;
    fixtureButton.disabled = Boolean(call && (!call.ready || !call.fixture));
    fixtureButton.textContent = call?.fixture ? "Send chat text as fixture speech" : "Start scripted call";
    ptt.textContent = call?.speaking && manual.checked ? "Finish speaking" : "Start speaking";
  }

  function stop() {
    call?.close();
  }

  async function open(fixture) {
    const current = session();
    if (!current || call) return;
    if (!fixture && !current.voice_available) {
      state("Live voice needs a configured speech provider. Use typed chat or the order actions.");
      get("chat-text").focus();
      return;
    }
    call = new VoiceSession({session: current.session_id, fixture, order, state, transcript, fault: () => get("fault").value});
    call.manual = manual.checked;
    try {
      await call.open();
    } catch (error) {
      call?.close(error.name === "NotAllowedError"
        ? "Microphone access was denied. Allow it in your browser’s site settings and retry, or use chat."
        : "Could not start voice. Retry the call or use chat.");
    }
  }

  start.onclick = () => open(false);
  end.onclick = stop;
  manual.onchange = () => {
    if (call) {
      call.manual = manual.checked;
      state(status.textContent);
    }
  };
  ptt.onclick = () => {
    if (call.speaking) call.commit();
    else call.start();
    state(status.textContent);
  };
  fixtureButton.onclick = async () => {
    if (!call) return open(true);
    const text = get("chat-text").value.trim();
    if (!text) {
      get("chat-text").focus();
      return;
    }
    get("chat-text").value = "";
    call.start();
    call.commit(text);
    get("fault").value = "";
  };

  return {
    end: stop,
    sessionChanged: () => {
      fixtureButton.classList.toggle("hidden", !session().voice_fixtures);
      state(session().mode);
      fixtureButton.disabled = false;
    },
  };
}
