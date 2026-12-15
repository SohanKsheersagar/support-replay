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

function addMessage(role, text, tag = "", reviewOrder = null, conditionPrompt = null) {
  const area = $("messages");
  area.querySelector(".empty")?.remove();
  const row = document.createElement("div");
  row.className = `message ${role}`;
  const label = document.createElement("small");
  label.textContent = tag || (role === "agent" ? "SUPPORT" : "YOU");
  const content = document.createElement("p");
  content.textContent = text;
  row.append(label, content);
  if (reviewOrder) {
    const review = document.createElement("button");
    review.className = "quiet";
    review.textContent = "Report missing delivery";
    review.onclick = () => perform("missing_delivery", `I never received order ${reviewOrder}.`, reviewOrder);
    row.append(review);
  }
  if (conditionPrompt) {
    const choices = document.createElement("div");
    choices.className = "condition-choices";
    choices.setAttribute("role", "group");
    choices.setAttribute("aria-label", "Item condition");
    for (const {value, label: text} of conditionPrompt.options) {
      const choice = document.createElement("button");
      choice.className = "quiet";
      choice.textContent = text;
      choice.onclick = () => perform("return_condition", text, conditionPrompt.order_id, {condition: value});
      choices.append(choice);
    }
    row.append(choices);
  }
  area.append(row);
  area.scrollTop = area.scrollHeight;
}

function selectedOrder() { return $("order").value; }

function renderOrder() {
  const order = orders.find((item) => item.id === selectedOrder());
  $("order-summary").disabled = !order;
  $("return").disabled = !order;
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
  if (order.details) {
    const payment = document.createElement("span");
    payment.textContent = `${order.details.total} paid · ${order.details.payment}`;
    $("order-detail").append(payment);
  }
}

function setBusy(value) {
  busy = value;
  for (const id of ["start", "switch", "reset", "order-summary", "return", "tracking", "missing", "store-policy", "customer", "order", "chat-text", "chat-send"]) {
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

async function perform(action, text, orderId = selectedOrder(), choice = {}) {
  if (!session || busy) return;
  setBusy(true);
  const refundChoices = $("messages").querySelector(".refund-choices");
  addMessage("customer", text);
  try {
    const fault = $("fault").value === "tts_unavailable" ? null : $("fault").value || null;
    $("fault").value = "";
    const result = await api("/api/turn", {
      method: "POST",
      body: JSON.stringify({
        session_id: session.session_id, order_id: orderId || null, text,
        channel: action ? "guided" : "chat", action, ...choice, fault, use_playbook: $("use-playbook").checked,
      }),
    });
    if (!result.conversation_only) {
      refundChoices?.remove();
      $("messages").querySelectorAll(".condition-choices").forEach((choices) => choices.remove());
    }
    addMessage("agent", result.answer, result.ticket ? "HUMAN HANDOFF" : "", result.review_order_id, result.condition_prompt);
    if (result.refund_offer) showRefundChoices(result.refund_offer);
  } catch (error) {
    refundChoices?.remove();
    addMessage("agent", error.message, "ACTION FAILED");
  } finally {
    setBusy(false);
  }
}

function showRefundChoices(offer) {
  const controls = document.createElement("div");
  controls.className = "refund-choices";
  controls.setAttribute("role", "group");
  controls.setAttribute("aria-label", "Demo refund destination");
  for (const [label, destination] of [["Original payment", "original"], ["Store wallet", "wallet"]]) {
    const button = document.createElement("button");
    button.className = "quiet";
    button.textContent = label;
    button.onclick = () => {
      if (busy) return;
      controls.remove();
      perform("refund_destination", label, offer.order_id, {destination});
    };
    controls.append(button);
  }
  const messages = $("messages");
  messages.append(controls);
  messages.scrollTop = messages.scrollHeight;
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
    if (!session || !confirm("Reset tickets, event history, and playbook changes for this demo workspace?")) return;
    setBusy(true);
    voiceControls.end();
    try {
      await api("/api/reset", {method: "POST", body: JSON.stringify({session_id: session.session_id})});
      await startSession();
      addMessage("agent", "Workspace reset. Start a fresh support scenario.");
    } catch (error) { alert(error.message); }
    finally { setBusy(false); }
  });
  $("order").addEventListener("change", renderOrder);
  $("order-summary").addEventListener("click", () => perform("order_details", `Can you show details for order ${selectedOrder()}?`));
  $("return").addEventListener("click", () => perform("return", `Can I return order ${selectedOrder()}?`));
  $("tracking").addEventListener("click", () => perform("tracking", `Can you check order ${selectedOrder()}?`));
  $("missing").addEventListener("click", () => perform("missing_delivery", `I never received order ${selectedOrder()}.`));
  $("store-policy").addEventListener("click", () => perform("policy", "What are the store policies?", null));
  $("chat").addEventListener("submit", (event) => {
    event.preventDefault();
    const text = $("chat-text").value.trim();
    if (!text) return;
    $("chat-text").value = "";
    perform(null, text);
  });
}
init().catch((error) => alert(error.message));
