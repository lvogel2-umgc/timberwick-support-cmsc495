// Author: Luke Vogel
//
// Small DOM helpers shared by every view.
//
// h() builds elements and always sets text with textContent, never innerHTML, so text from
// customers, agents, or the AI can never be interpreted as HTML (no cross-site scripting).

export function h(tag, attrs = {}, ...children) {
  const element = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === "class") element.className = value;
    else if (key === "dataset") Object.assign(element.dataset, value);
    else if (key.startsWith("on") && typeof value === "function") {
      element.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (value === true) element.setAttribute(key, "");
    else element.setAttribute(key, String(value));
  }
  append(element, children);
  return element;
}

function append(element, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false) continue;
    element.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
}

export function clear(element, ...children) {
  element.replaceChildren();
  append(element, children);
  return element;
}

// Icons are fixed SVG paths defined here, never built from user data.
const ICONS = {
  send: "M3.4 20.4 21 12 3.4 3.6l-.1 6.5L15 12 3.3 13.9z",
  plus: "M11 5h2v6h6v2h-6v6h-2v-6H5v-2h6z",
  thumbUp:
    "M2 10h4v11H2zm6 11h9.3a2 2 0 0 0 2-1.6l1.5-7A2 2 0 0 0 18.8 10H14l.9-4.3a1.6 1.6 0 0 0-2.8-1.4L8 9.4z",
  thumbDown:
    "M22 14h-4V3h4zm-6-11H6.7a2 2 0 0 0-2 1.6l-1.5 7A2 2 0 0 0 5.2 14H10l-.9 4.3a1.6 1.6 0 0 0 2.8 1.4l4.1-5.1z",
  person: "M12 12a4.5 4.5 0 1 0 0-9 4.5 4.5 0 0 0 0 9zm0 2c-4 0-8 2-8 5v2h16v-2c0-3-4-5-8-5z",
  book: "M5 3h11a3 3 0 0 1 3 3v15H7a2 2 0 0 1-2-2zm2 14v2h10v-2zM8 6v2h8V6z",
  logout: "M10 3H4v18h6v-2H6V5h4zm5.6 4.4L14.2 8.8l2.2 2.2H9v2h7.4l-2.2 2.2 1.4 1.4L20.2 12z",
  close: "M6.4 5 5 6.4 10.6 12 5 17.6 6.4 19l5.6-5.6 5.6 5.6 1.4-1.4-5.6-5.6L19 6.4 17.6 5 12 10.6z",
  refresh: "M17.7 6.3A8 8 0 1 0 20 12h-2a6 6 0 1 1-1.8-4.2L13 11h7V4z",
  leaf: "M20 4c-9 0-15 4-15 11 0 1.6.4 3 1 4l-2 2 1.4 1.4 2-2c1 .6 2.4 1 4 1 7 0 9-7 9-17zM8 17c2-4 5-7 9-9-3 3-5 6-6.5 9.5z",
  tent: "M12 3 2 20h20zm0 4.2L18.6 18H14l-2-4-2 4H5.4z",
};

export function icon(name, label) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("class", "icon");
  if (label) {
    svg.setAttribute("role", "img");
    svg.setAttribute("aria-label", label);
  } else {
    svg.setAttribute("aria-hidden", "true");
  }
  const path = document.createElementNS(ns, "path");
  path.setAttribute("d", ICONS[name]);
  svg.append(path);
  return svg;
}

export function toast(message, kind = "info") {
  const region = document.getElementById("toasts");
  const item = h("div", { class: `toast toast-${kind}`, role: "status" }, message);
  region.append(item);
  setTimeout(() => item.classList.add("leaving"), 4200);
  setTimeout(() => item.remove(), 4700);
}

export function errorMessage(error) {
  if (!error) return "Something went wrong.";
  const ref = error.requestId ? ` (reference ${error.requestId.slice(0, 8)})` : "";
  if (error.code === "rate_limited") return "You're going a little fast. Please wait a moment.";
  if (error.status === 0 || error instanceof TypeError) return "Can't reach the server.";
  return `${error.message || "Something went wrong."}${ref}`;
}

const relativeFormat = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });

export function relativeTime(iso) {
  if (!iso) return "";
  const seconds = (new Date(iso).getTime() - Date.now()) / 1000;
  const steps = [
    [60, "second"],
    [60, "minute"],
    [24, "hour"],
    [7, "day"],
    [4.35, "week"],
    [12, "month"],
  ];
  let value = seconds;
  for (const [size, unit] of steps) {
    if (Math.abs(value) < size) return relativeFormat.format(Math.round(value), unit);
    value /= size;
  }
  return relativeFormat.format(Math.round(value), "year");
}

export function clockTime(iso) {
  return new Date(iso).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function shortId(id) {
  return id ? id.slice(0, 8).toUpperCase() : "";
}

export function percent(value) {
  return value === null || value === undefined ? "–" : `${Math.round(value * 100)}%`;
}

export const REASON_LABELS = {
  customer_requested_agent: "Asked for a person",
  account_change_requires_agent: "Account change",
  no_approved_answer: "No approved answer",
  low_confidence: "Low confidence",
  ai_unavailable: "AI unavailable",
  order_not_found: "Order not found",
  legacy: "Before release 1.0",
};

export const QUEUE_LABELS = {
  general: "General",
  orders: "Orders",
  returns: "Returns",
  products: "Products",
  accounts: "Accounts",
};

export const SOURCE_LABELS = {
  extractive: "Approved article",
  claude: "AI-written from approved articles",
  crm: "From your account",
  rules: "Assistant",
  handoff: "Support handoff",
  system: "System",
  legacy: "Before release 1.0",
};

export function badge(text, kind = "") {
  return h("span", { class: `badge ${kind ? `badge-${kind}` : ""}` }, text);
}

export function modal(title, body, actions = []) {
  const dialog = h("dialog", { class: "modal", "aria-label": title });
  const close = () => {
    dialog.close();
    dialog.remove();
  };
  dialog.append(
    h(
      "div",
      { class: "modal-header" },
      h("h2", {}, title),
      h("button", { class: "icon-button", type: "button", "aria-label": "Close", onclick: close }, icon("close")),
    ),
    h("div", { class: "modal-body" }, body),
    actions.length ? h("div", { class: "modal-actions" }, actions) : null,
  );
  dialog.addEventListener("cancel", close);
  document.body.append(dialog);
  dialog.showModal();
  return { dialog, close };
}
