// Author: Luke Vogel
//
// App shell: session start-up, hash routing, the top bar, and the sign-in / sign-up screen.
// Customers land in the chat; agents and admins land in the agent console.

import { api, hasSession, onSessionEnded, refreshSession } from "./api.js";
import { mountChat } from "./chat.js";
import { mountAgent } from "./agent.js";
import { clear, errorMessage, h, icon, toast } from "./ui.js";

const main = document.getElementById("main");
const topbar = document.getElementById("topbar");

const state = { config: null, user: null, unmount: null };

const DEMO_ACCOUNTS = [
  { label: "Customer", name: "Alex Rivera", email: "customer@timberwickexample.com", password: "customer-demo-pass" },
  { label: "Agent", name: "Riley Chen", email: "agent@timberwickexample.com", password: "agent-demo-pass" },
  { label: "Support lead", name: "Jordan Brooks", email: "lead@timberwickexample.com", password: "lead-demo-pass" },
];

function isStaff(user) {
  return user && (user.role === "agent" || user.role === "admin");
}

function parseRoute() {
  const parts = location.hash.replace(/^#\/?/, "").split("/").filter(Boolean);
  return { section: parts[0] || "", params: parts.slice(1) };
}

export function navigate(path) {
  if (location.hash === `#${path}`) route();
  else location.hash = path;
}

function unmountView() {
  if (state.unmount) state.unmount();
  state.unmount = null;
}

function renderTopbar() {
  const user = state.user;
  if (!user) {
    topbar.hidden = true;
    return;
  }
  topbar.hidden = false;
  const roleLabel = { customer: "Customer", agent: "Support agent", admin: "Support lead" }[user.role];
  clear(
    topbar,
    h(
      "a",
      { class: "brand", href: isStaff(user) ? "#/agent" : "#/chat" },
      h("img", { src: "/static/img/logo.svg", alt: "", width: 32, height: 32 }),
      h("span", { class: "brand-text" }, h("strong", {}, "Timberwick"), " Support"),
    ),
    isStaff(user)
      ? h(
          "nav",
          { class: "tabs", "aria-label": "Agent console" },
          navLink("#/agent/tickets", "Tickets"),
          navLink("#/agent/kb", "Knowledge base"),
          navLink("#/agent/insights", "Insights"),
        )
      : h("div", { class: "spacer" }),
    h(
      "div",
      { class: "user-chip" },
      h(
        "span",
        { class: "user-meta" },
        h("span", { class: "user-name" }, user.display_name || user.email),
        h("span", { class: "user-role" }, roleLabel),
      ),
      h(
        "button",
        { class: "icon-button", type: "button", title: "Sign out", "aria-label": "Sign out", onclick: signOut },
        icon("logout"),
      ),
    ),
  );
  highlightTabs();
}

function navLink(href, text) {
  return h("a", { class: "tab", href }, text);
}

function highlightTabs() {
  for (const link of topbar.querySelectorAll(".tab")) {
    const active = location.hash.startsWith(link.getAttribute("href"));
    link.classList.toggle("active", active);
    if (active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

async function signOut() {
  unmountView();
  await api.logout();
  state.user = null;
  renderTopbar();
  navigate("/login");
}

function route() {
  const { section, params } = parseRoute();
  if (!hasSession() || !state.user) {
    unmountView();
    renderLogin();
    return;
  }
  const staff = isStaff(state.user);
  if (staff && section !== "agent") return navigate("/agent/tickets");
  if (!staff && section !== "chat") return navigate("/chat");

  highlightTabs();
  unmountView();
  if (staff) state.unmount = mountAgent(main, state.user, params);
  else state.unmount = mountChat(main, state.user, params);
}

window.addEventListener("hashchange", () => {
  // Inside one view, the view handles its own sub-routes without a full remount.
  const { section, params } = parseRoute();
  if (state.unmount && state.unmount.handles && state.unmount.handles(section, params)) {
    highlightTabs();
    return;
  }
  route();
});

async function startSession() {
  state.user = await api.get("/api/v1/auth/me");
  renderTopbar();
  route();
}

function renderLogin() {
  topbar.hidden = true;
  let mode = "signin";
  const status = h("p", { class: "form-error", role: "alert" });
  const nameField = field("Your name", "display_name", "text", "name");
  const emailField = field("Email", "email", "email", "username");
  const passwordField = field("Password", "password", "password", "current-password");
  const submit = h("button", { class: "button button-primary button-block", type: "submit" }, "Sign in");
  const switchLink = h("button", { class: "link-button", type: "button" });

  const form = h(
    "form",
    { class: "auth-form", novalidate: true },
    h("h2", { id: "auth-title" }, "Sign in"),
    nameField.wrapper,
    emailField.wrapper,
    passwordField.wrapper,
    status,
    submit,
    h("p", { class: "auth-switch" }, switchLink),
  );

  function setMode(next) {
    mode = next;
    const signup = mode === "signup";
    form.querySelector("#auth-title").textContent = signup ? "Create your account" : "Sign in";
    nameField.wrapper.hidden = !signup;
    nameField.input.required = signup;
    passwordField.input.autocomplete = signup ? "new-password" : "current-password";
    passwordField.input.minLength = signup ? 10 : 1;
    passwordField.hint.textContent = signup ? "At least 10 characters." : "";
    submit.textContent = signup ? "Create account" : "Sign in";
    switchLink.textContent = signup ? "Already have an account? Sign in" : "New here? Create an account";
    status.textContent = "";
  }
  switchLink.addEventListener("click", () => setMode(mode === "signin" ? "signup" : "signin"));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    status.textContent = "";
    const email = emailField.input.value.trim();
    const password = passwordField.input.value;
    if (!email || !password || (mode === "signup" && !nameField.input.value.trim())) {
      status.textContent = "Please fill in every field.";
      return;
    }
    submit.disabled = true;
    try {
      if (mode === "signup") await api.register(email, password, nameField.input.value.trim());
      else await api.login(email, password);
      await startSession();
    } catch (error) {
      status.textContent =
        error.code === "invalid_credentials" ? "That email and password don't match." : errorMessage(error);
    } finally {
      submit.disabled = false;
    }
  });
  setMode("signin");

  const demo =
    state.config && state.config.show_demo_accounts
      ? h(
          "section",
          { class: "demo-accounts", "aria-label": "Demo accounts" },
          h("h3", {}, "Demo accounts"),
          h("p", { class: "muted" }, "Pick one to fill in the form."),
          h(
            "div",
            { class: "demo-list" },
            DEMO_ACCOUNTS.map((account) =>
              h(
                "button",
                {
                  class: "demo-account",
                  type: "button",
                  onclick: () => {
                    setMode("signin");
                    emailField.input.value = account.email;
                    passwordField.input.value = account.password;
                    submit.focus();
                  },
                },
                h("strong", {}, account.label),
                h("span", {}, account.name),
              ),
            ),
          ),
        )
      : null;

  clear(
    main,
    h(
      "div",
      { class: "auth-page" },
      h(
        "section",
        { class: "auth-hero" },
        h("img", { src: "/static/img/logo.svg", alt: "", width: 56, height: 56 }),
        h("h1", {}, "Timberwick Outfitters Support"),
        h(
          "p",
          {},
          "Get answers about orders, returns, shipping, and gear in seconds. When a question needs a person, our support team picks it up right in the same chat.",
        ),
        h(
          "ul",
          { class: "hero-points" },
          h("li", {}, icon("leaf"), "Answers come only from approved help articles"),
          h("li", {}, icon("person"), "Real agents step in whenever you need them"),
          h("li", {}, icon("tent"), "Order status and rewards from your own account"),
        ),
      ),
      h("section", { class: "auth-card" }, form, demo),
    ),
  );
}

function field(label, name, type, autocomplete) {
  const id = `field-${name}`;
  const input = h("input", { id, name, type, autocomplete, class: "input" });
  const hint = h("small", { class: "hint" });
  const wrapper = h("div", { class: "field" }, h("label", { for: id }, label), input, hint);
  return { wrapper, input, hint };
}

onSessionEnded(() => {
  state.user = null;
  unmountView();
  renderTopbar();
  toast("Your session ended. Please sign in again.");
  navigate("/login");
});

async function boot() {
  try {
    state.config = await api.get("/api/v1/help/config");
  } catch {
    state.config = { show_demo_accounts: false };
  }
  try {
    const refreshed = await refreshSession();
    if (refreshed) {
      await startSession();
      return;
    }
  } catch {
    // No session yet; show the sign-in screen.
  }
  route();
}

boot();
