"use strict";

const messagesEl = document.getElementById("messages");
const form = document.getElementById("composer");
const input = document.getElementById("message-input");
const sendButton = document.getElementById("send-button");
const suggestionsEl = document.getElementById("suggestions");

const SESSION_KEY = "restaurant-assistant-session";

function newSessionId() {
  return crypto.randomUUID();
}

function loadSessionId() {
  try {
    const saved = sessionStorage.getItem(SESSION_KEY);
    if (saved) return saved;
    const created = newSessionId();
    sessionStorage.setItem(SESSION_KEY, created);
    return created;
  } catch {
    return newSessionId();
  }
}

let sessionId = loadSessionId();

function addMessage(text, who) {
  const bubble = document.createElement("div");
  bubble.className = `message message--${who}`;
  bubble.textContent = text;
  messagesEl.appendChild(bubble);
  messagesEl.scrollTop = messagesEl.scrollHeight;
  return bubble;
}

function renderOrder(order, placed) {
  const linesEl = document.getElementById("order-lines");
  linesEl.innerHTML = "";
  for (const line of order.lines) {
    const li = document.createElement("li");
    const name = document.createElement("span");
    const qty = document.createElement("span");
    qty.className = "qty";
    qty.textContent = `${line.quantity}×`;
    name.append(qty, line.name);
    const subtotal = document.createElement("span");
    subtotal.textContent = line.subtotal;
    li.append(name, subtotal);
    linesEl.appendChild(li);
  }
  document.getElementById("order-empty").hidden = !order.is_empty;
  document.getElementById("order-total").textContent = order.total;

  const placedEl = document.getElementById("order-placed");
  if (placed) {
    placedEl.hidden = false;
    placedEl.textContent =
      `✓ Pedido #${placed.order_id} confirmado para ${placed.customer_name}, ` +
      `retiro a las ${placed.pickup_time}. Total ${placed.total}.`;
  }
}

async function send(text) {
  const message = text.trim();
  if (!message) return;
  addMessage(message, "user");
  input.value = "";
  sendButton.disabled = true;
  const typing = addMessage("Escribiendo…", "bot");
  typing.classList.add("message--typing");

  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ session_id: sessionId, message }),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    typing.remove();
    addMessage(data.reply, "bot");
    renderOrder(data.order, data.placed_order);
  } catch {
    typing.remove();
    addMessage("No pude conectarme. Revisa tu conexión e intenta de nuevo.", "bot");
  } finally {
    sendButton.disabled = false;
    input.focus();
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  send(input.value);
});

suggestionsEl.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-text]");
  if (button) send(button.dataset.text);
});

document.getElementById("reset-button").addEventListener("click", async () => {
  await fetch("/api/reset", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ session_id: sessionId }),
  });
  sessionId = newSessionId();
  try { sessionStorage.setItem(SESSION_KEY, sessionId); } catch { /* storage unavailable */ }
  messagesEl.innerHTML = "";
  document.getElementById("order-placed").hidden = true;
  renderOrder({ lines: [], total: "$0.00", is_empty: true }, null);
  greet();
});

let restaurantName = "nuestro restaurante";

function greet() {
  addMessage(`¡Hola! Soy el asistente de ${restaurantName}. Puedo mostrarte el menú, ` +
    "responder tus dudas y tomar tu pedido para retirar. ¿Qué se te antoja hoy?", "bot");
}

async function init() {
  try {
    const info = await (await fetch("/api/restaurant")).json();
    restaurantName = info.name;
    document.getElementById("restaurant-name").textContent = info.name;
    document.title = `${info.name} · Asistente de pedidos`;
    document.getElementById("mode-label").textContent =
      info.mode === "demo" ? "En línea · modo demo" : "En línea · con IA";
  } catch { /* keep defaults */ }
  greet();
  input.focus();
}

init();
