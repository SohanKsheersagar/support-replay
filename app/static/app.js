import {bindVoice} from "./voice-controls.js";

const $ = (id) => document.getElementById(id);
let session = null;
let orders = [];
let busy = false;
let voiceControls;

async function api(url, options = {}) {
  const response = await fetch(url, {headers: {"Content-Type": "application/json"}, ...options});
  const body = await response.json().catch(() => null);
  if (!response.ok) throw new Error(body?.detail || "Something went wrong. Please try again.");
  return body;
}

function addMessage(role, text, tag = "") {
  const area = $("messages");
  area.querySelector(".empty")?.remove();
  const row = document.createElement("div");
  row.className = `message ${role}`;
  const label = document.createElement("small");
  label.textContent = tag || (role === "agent" ? "SUPPORT" : "YOU");
  const content = document.createElement("p");
  content.textContent = text;
  row.append(label, content);
  area.append(row);
  area.scrollTop = area.scrollHeight;
}

function selectedOrder() { return $("order").value; }

function renderOrder() {
  const order = orders.find((item) => item.id === selectedOrder());
  $("tracking").disabled = !order;
  $("missing").disabled = !order;
  if (!order) {
    $("order-detail").textContent = "Select an order for guided actions.";
    return;
  }
  const number = document.createElement("strong");
  const item = document.createElement("span");
  const status = document.createElement("span");
  number.textContent = `Order ${order.id}`;
  item.textContent = order.item;
  status.textContent = order.status;
  status.className = "status";
  $("order-detail").replaceChildren(number, item, status);
}

function setBusy(value) {
  busy = value;
  for (const id of ["start", "switch", "reset", "tracking", "missing", "customer", "order", "chat-text", "chat-send"]) {
    $(id).disabled = value;
  }
  if (!value) renderOrder();
}

async function startSession() {
  setBusy(true);
  try {
    const customer = $("customer").selectedOptions[0];
    session = await api("/api/sessions", {method: "POST", body: JSON.stringify({customer_id: customer.value})});
    localStorage.setItem("supportReplaySession", session.session_id);
    orders = await api(`/api/orders?session_id=${encodeURIComponent(session.session_id)}`);
    $("customer-name").textContent = customer.textContent;
    $("session-label").textContent = `Session ${session.session_id.slice(0, 8)} · Playbook ${session.skill_version}`;
    $("order").replaceChildren(new Option("Choose an order", ""), ...orders.map((order) => new Option(`Order ${order.id} · ${order.item}`, order.id)));
    $("messages").textContent = "";
    $("setup").classList.add("hidden");
    $("support").classList.remove("hidden");
    renderOrder();
    voiceControls.sessionChanged();
  } catch (error) { alert(error.message); }
  finally { setBusy(false); }
}

async function perform(action, text) {
  if (!session || busy) return;
  setBusy(true);
  addMessage("customer", text);
  try {
    const fault = $("fault").value === "tts_unavailable" ? null : $("fault").value || null;
    $("fault").value = "";
    const result = await api("/api/turn", {
      method: "POST",
      body: JSON.stringify({
        session_id: session.session_id, order_id: selectedOrder() || null, text,
        channel: action ? "guided" : "chat", action, fault, use_playbook: $("use-playbook").checked,
      }),
    });
    addMessage("agent", result.answer, result.ticket ? "HUMAN HANDOFF" : "");
  } catch (error) {
    addMessage("agent", error.message, "ACTION FAILED");
  } finally {
    setBusy(false);
  }
}

async function init() {
  const customers = await api("/api/customers");
  $("customer").replaceChildren(...customers.map((customer) => new Option(customer.name, customer.id)));
  $("start").addEventListener("click", startSession);
  voiceControls = bindVoice(() => session, selectedOrder, addMessage);
  $("switch").addEventListener("click", () => {
    voiceControls.end();
    session = null;
    $("support").classList.add("hidden");
    $("setup").classList.remove("hidden");
  });
  $("reset").addEventListener("click", async () => {
    if (!session || !confirm("Clear tickets and event history for this demo workspace?")) return;
    setBusy(true);
    try {
      await api("/api/reset", {method: "POST", body: JSON.stringify({session_id: session.session_id})});
      $("messages").innerHTML = '<div class="empty">Workspace reset. Start a fresh guided scenario.</div>';
    } catch (error) { alert(error.message); }
    finally { setBusy(false); }
  });
  $("order").addEventListener("change", renderOrder);
  $("tracking").addEventListener("click", () => perform("tracking", `Can you check order ${selectedOrder()}?`));
  $("missing").addEventListener("click", () => perform("missing_delivery", `I never received order ${selectedOrder()}.`));
  $("chat").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("chat-text").value.trim();
    if (!text) return;
    $("chat-text").value = "";
    perform(null, text);
  });
}
init().catch((error) => alert(error.message));
