const sessionInput = document.getElementById("session-id");
const timeline = document.getElementById("timeline");
const outcomes = document.getElementById("outcomes");


function element(tag, text, className = "") {
  const node = document.createElement(tag);
  node.textContent = text;
  node.className = className;
  return node;
}

async function request(path, body) {
  const response = await fetch(path, body ? {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  } : undefined);
  const data = await response.json();
  if (!response.ok) throw new Error(data.detail || "Could not load this session.");
  return data;
}

function evidenceText(event) {
  const detail = event.detail;
  if (event.kind === "browser_timing") {
    return `${detail.name.replaceAll("_", " ")}: ${detail.ms} ms · ${detail.fixture ? "fixture" : "live"}`;
  }
  if (event.kind === "turn_timing") {
    return ["transcription_ms", "transcription_to_first_token_ms", "gemini_1_first_token_ms",
      "gemini_1_token_to_tool_ms", "tool_execution_ms", "gemini_2_first_token_ms", "gemini_2_token_to_phrase_ms",
      "first_synthesis_started_ms", "kokoro_first_chunk_ms", "reply_ready_ms", "first_tts_ms"]
      .filter((key) => Number.isFinite(detail[key]))
      .map((key) => `${key.replace(/_ms$/, "").replaceAll("_", " ")}: ${detail[key]} ms`).join(" · ");
  }
  if (detail.provider_failure) return `${detail.answer || ""} (${detail.provider_failure})`;
  return detail.answer || detail.text || (detail.previous_channel ? `Follow-up from ${detail.previous_channel}` : "");
}

function showEvidence(events) {
  timeline.replaceChildren();
  if (!events.length) timeline.append(element("p", "No support activity yet.", "empty"));
  for (const event of events) {
    const card = element("article", "", "event-card");
    card.id = `event-${event.id}`;
    const detail = event.detail;
    card.append(
      element("strong", event.kind.replaceAll("_", " ")),
      element("small", `${event.channel} · ${event.actor} · ${event.skill_version} · ${new Date(event.timestamp).toLocaleString()}`),
      element("p", evidenceText(event)),
    );
    const reference = detail.ticket?.id || detail.refund?.id || detail.reference;
    if (reference) card.append(element("span", reference, "ticket-tag"));
    if (detail.tools?.length) {
      const trace = document.createElement("details");
      trace.append(element("summary", "Tool evidence"));
      for (const tool of detail.tools) {
        trace.append(element("pre", JSON.stringify(tool, null, 2)));
      }
      card.append(trace);
    }
    timeline.append(card);
  }
}

function showOutcomes(data, sessionId) {
  outcomes.replaceChildren();
  const metrics = element("dl", "", "metrics");
  for (const [name, count] of Object.entries(data.metrics)) {
    const stat = document.createElement("div");
    stat.append(element("dt", name.replaceAll("_", " ")), element("dd", count));
    metrics.append(stat);
  }
  outcomes.append(metrics);
  for (const [caseId, result] of Object.entries(data.outcomes)) {
    const card = element("article", "", "event-card");
    card.append(element("strong", result.outcome.replaceAll("_", " ")));
    if (result.actor) card.append(element("small", result.actor));
    if (result.evidence_id) {
      const link = element("a", "View evidence");
      link.href = `#event-${result.evidence_id}`;
      card.append(link);
    }
    if (result.replacement_available) {
      const button = element("button", "Confirm replacement dispatch", "quiet");
      button.onclick = async () => {
        button.disabled = true;
        try {
          await request("/api/replacement", {session_id: sessionId, case_id: caseId});
          await load();
        } catch (error) {
          card.append(element("p", error.message));
          button.disabled = false;
        }
      };
      card.append(button);
    }
    outcomes.append(card);
  }
}

async function load() {
  const sessionId = sessionInput.value.trim();
  if (!sessionId) return;
  try {
    const data = await request(`/api/review?session_id=${encodeURIComponent(sessionId)}`);
    showOutcomes(data, sessionId);
    showEvidence(data.events);
    document.dispatchEvent(new CustomEvent("session-reviewed", {detail: sessionId}));
  } catch (error) {
    outcomes.replaceChildren();
    timeline.textContent = error.message;
  }
}

document.getElementById("load-history").addEventListener("click", load);
sessionInput.addEventListener("change", load);
document.addEventListener("DOMContentLoaded", async () => {
  try {
    const sessions = await request("/api/review/sessions");
    if (!sessions.length) return;
    sessionInput.replaceChildren(...sessions.map((session) => new Option(
      `${session.name} · ${session.skill_version} · ${session.id.slice(0, 8)}`, session.id,
    )));
    const last = localStorage.getItem("supportReplaySession");
    if (sessions.some((session) => session.id === last)) sessionInput.value = last;
    await load();
  } catch (error) {
    timeline.textContent = error.message;
  }
});
