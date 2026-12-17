import {Playback} from "./playback.js";

export class VoiceSession {
  constructor({session, fixture, order, state, transcript, fault}) {
    Object.assign(this, {session, fixture, order, state, transcript, fault});
    this.preRoll = [];
    this.frames = 0;
    this.loud = 0;
    this.silence = 0;
    this.speaking = false;
    this.ready = false;
    this.turn = null;
    this.retries = 0;
    this.reconnectTimer = null;
  }

  async open() {
    this.state("Connecting…");
    if (!this.fixture) {
      if (!navigator.mediaDevices?.getUserMedia) throw new Error("Microphone access needs localhost or HTTPS. Continue in chat.");
      this.mic = await navigator.mediaDevices.getUserMedia({audio: {
        channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: false,
      }});
      if (this.closed) {
        for (const track of this.mic.getTracks()) track.stop();
        return;
      }
    }
    this.context = new AudioContext();
    await this.context.resume();
    if (this.closed) return;
    this.playback = new Playback(this.context, (at) => {
      this.state("Speaking");
      if (this.speechEnd !== undefined) this.measure("first_audible", at - this.speechEnd, this.turn);
      if (this.firstChunkAt !== undefined) this.measure("chunk_to_playback", at - this.firstChunkAt, this.turn);
    }, () => this.ready && this.state("Listening"));
    if (!this.fixture) {
      await this.context.audioWorklet.addModule("/static/pcm-worklet.js");
      if (this.closed) return;
      this.capture = new AudioWorkletNode(this.context, "pcm-capture", {numberOfOutputs: 0});
      this.capture.port.onmessage = ({data}) => this.frame(data);
      this.context.createMediaStreamSource(this.mic).connect(this.capture);
    }
    this.connect();
  }

  connect() {
    const url = new URL(`/ws/voice/${encodeURIComponent(this.session)}`, window.location.href);
    url.protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
    if (this.fixture) url.searchParams.set("fixture", "1");
    this.socket = new WebSocket(url);
    this.socket.binaryType = "arraybuffer";
    this.socket.onmessage = ({data}) => this.receive(data);
    this.socket.onclose = () => {
      if (this.closed) return;
      if (this.fixture || this.retries >= 3) {
        this.close("Connection lost. Restart the call or continue in chat.");
        return;
      }
      const base = 350 * (2 ** this.retries);
      const delay = Math.round(base * 0.5 + Math.random() * base * 0.5);
      this.retries += 1;
      this.ready = this.speaking = false;
      this.turn = null;
      this.firstChunkAt = undefined;
      this.toolBacked = false;
      this.loud = this.silence = 0;
      this.preRoll = [];
      this.playback.reset();
      this.state("Reconnecting…");
      this.reconnectTimer = setTimeout(() => {
        this.reconnectTimer = null;
        if (!this.closed) this.connect();
      }, delay);
    };
  }

  send(data) {
    if (this.socket?.readyState !== WebSocket.OPEN) return;
    this.socket.send(data instanceof ArrayBuffer ? data : JSON.stringify(data));
  }

  measure(name, elapsed, turn) {
    this.send({type: "measurement", name, ms: Math.max(elapsed, 0), turn, tool_backed: this.toolBacked});
  }

  start() {
    if (!this.ready || this.speaking) return;
    const detected = performance.now();
    const interrupted = this.playback.playing;
    const previousTurn = this.turn;
    this.playback.reset();
    if (interrupted) this.measure("interruption_stop", performance.now() - detected, previousTurn);
    this.turn = null;
    this.speaking = true;
    this.frames = this.silence = 0;
    this.send({type: "start", order_id: this.order()});
    for (const pcm of this.preRoll) this.push(pcm);
    this.preRoll = [];
  }

  push(pcm) {
    this.frames += 1;
    this.send(pcm);
  }

  commit(fixtureText) {
    if (!this.speaking || (!fixtureText && this.frames < 5)) return;
    this.speaking = false;
    this.loud = 0;
    this.speechEnd = this.manual || fixtureText ? performance.now() : (this.lastSpeech ?? performance.now());
    this.send({type: "commit", fixture_text: fixtureText, fault: this.fixture ? this.fault() : null});
  }

  frame({pcm, rms}) {
    if (!this.ready) return;
    const audible = rms >= (this.playback.playing ? 0.047 : 0.018);
    if (audible) this.lastSpeech = performance.now();
    if (this.speaking) {
      this.push(pcm);
      this.silence = audible ? 0 : this.silence + 1;
      if ((!this.manual && this.silence >= (this.frames >= 15 ? 13 : 20)) || this.frames >= 600) this.commit();
    } else if (!this.manual) {
      this.preRoll = [...this.preRoll.slice(-7), pcm];
      this.loud = audible ? this.loud + 1 : 0;
      if (this.loud >= (this.playback.playing ? 5 : 3)) this.start();
    }
  }

  receive(data) {
    if (data instanceof ArrayBuffer) {
      const turn = new DataView(data).getUint32(0, true);
      if (turn === this.turn) {
        if (this.firstChunkAt === undefined) this.firstChunkAt = performance.now();
        this.playback.append(new Int16Array(data, 4));
      }
      return;
    }
    const event = JSON.parse(data);
    if (event.type === "unavailable") this.close(event.reason);
    if (event.type === "ready") {
      this.ready = true;
      this.retries = 0;
      this.state(`Listening · ${event.mode}`);
    }
    if (event.type === "listening") {
      this.turn = event.turn;
      this.firstChunkAt = undefined;
      this.toolBacked = false;
      this.state("Listening");
    }
    if (event.turn !== this.turn) return;
    if (event.type === "transcribing") {
      this.partial = "";
      this.state("Transcribing…");
    }
    if (event.type === "partial") {
      this.partial = event.replace ? event.text : (this.partial || "") + event.text;
      this.state(`Transcribing… ${this.partial}`);
    }
    if (event.type === "transcript") {
      if (this.speechEnd !== undefined) this.measure("speech_to_transcript", performance.now() - this.speechEnd, this.turn);
      this.transcript("customer", event.text);
      this.state("Preparing reply…");
    }
    if (event.type === "reply") {
      this.toolBacked = event.tool_backed;
      this.browserSpeech = Boolean(event.spoken_text);
      this.transcript("agent", event.text, event.handoff ? "HUMAN HANDOFF" : "", event.review_order_id,
        event.condition_prompt);
      if (event.spoken_text) this.playback.speak(event.spoken_text, () => {
        this.state("Browser audio is unavailable. You can continue with text.");
      });
    }
    if (event.type === "reply_done" && !this.browserSpeech && !this.playback.playing) this.state("Listening");
    if (event.type === "audio_unavailable") this.state(event.reason);
  }

  close(message = "Call ended") {
    if (this.closed) return;
    this.closed = true;
    this.ready = false;
    clearTimeout(this.reconnectTimer);
    this.reconnectTimer = null;
    this.state(message, true);
    this.playback?.reset();
    this.capture?.disconnect();
    for (const track of this.mic?.getTracks() ?? []) track.stop();
    this.send({type: "end"});
    this.socket?.close();
    if (this.context?.state !== "closed") this.context?.close();
  }
}
