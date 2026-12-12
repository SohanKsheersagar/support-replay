const sessionInput = document.getElementById("session-id");
const timeline = document.getElementById("timeline");
sessionInput.value = localStorage.getItem("supportReplaySession") || "";

document.getElementById("load-history").addEventListener("click", async () => {
  const sessionId = sessionInput.value.trim();
  if (!sessionId) return;
  let events;
  try {
    const response = await fetch(`/api/history?session_id=${encodeURIComponent(sessionId)}`);
    events = await response.json();
    if (!response.ok) throw new Error(events.detail);
  } catch (error) {
    timeline.textContent = error.message || "Unable to load this session.";
    return;
  }
  timeline.replaceChildren();
  if (!events.length) { timeline.innerHTML = '<div class="empty">No support events yet. Run a status check or report a missing delivery.</div>'; return; }
  events.forEach((event) => {
    const card = document.createElement("article");
    card.className = "event-card";
    const title = document.createElement("strong");
    title.textContent = event.event_type.replaceAll("_", " ");
    const meta = document.createElement("small");
    meta.textContent = `Order ${event.order_id} · ${event.source} · ${new Date(`${event.created_at.replace(" ", "T")}Z`).toLocaleString()}`;
    const detail = document.createElement("p");
    detail.textContent = event.detail;
    card.append(title, meta, detail);
    if (event.ticket_id) {
      const ticket = document.createElement("span");
      ticket.className = "ticket-tag";
      ticket.textContent = `Ticket ${event.ticket_id} · ${event.ticket_status || "persisted"}`;
      card.append(ticket);
    }
    timeline.append(card);
  });
});
