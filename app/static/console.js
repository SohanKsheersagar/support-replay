const sessionInput = document.getElementById("session-id");
const timeline = document.getElementById("timeline");
const outcomes = document.getElementById("outcomes");
sessionInput.value = localStorage.getItem("supportReplaySession") || "";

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
      element("p", detail.answer || detail.text || (detail.previous_channel ? `Follow-up from ${detail.previous_channel}` : "")),
    );
    if (detail.ticket || detail.reference) card.append(element("span", detail.ticket?.id || detail.reference, "ticket-tag"));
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
document.addEventListener("DOMContentLoaded", load);
