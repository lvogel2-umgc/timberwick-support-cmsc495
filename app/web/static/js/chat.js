// Author: Luke Vogel
//
// Customer chat: conversation list, the message thread, the composer, answer feedback, the
// "Talk to a person" handoff, live agent replies (polled while a ticket is open), and the
// help center drawer.

import { ApiError, api, newRequestId } from "./api.js";
import {
  SOURCE_LABELS,
  clear,
  clockTime,
  errorMessage,
  h,
  icon,
  modal,
  percent,
  relativeTime,
  shortId,
  toast,
} from "./ui.js";

const SUGGESTIONS = [
  "Where is my order?",
  "How long do refunds take?",
  "What size backpack do I need?",
  "How many rewards points do I have?",
  "Is my broken tent zipper covered by the warranty?",
  "Do you price match?",
];
const POLL_MS = 4000;

export function mountChat(root, user, params) {
  const state = {
    conversations: [],
    current: null, // full ConversationOut
    currentId: params[0] || null,
    sending: false,
    pollTimer: null,
    articles: null,
    destroyed: false,
  };

  const list = h("nav", { class: "conversation-list", "aria-label": "Your conversations" });
  const thread = h("div", { class: "thread", role: "log", "aria-live": "polite", "aria-relevant": "additions" });
  const banner = h("div", { class: "ticket-banner", hidden: true });
  const title = h("h1", { class: "chat-title" }, "New conversation");
  const input = h("textarea", {
    class: "composer-input",
    rows: 1,
    maxlength: 2000,
    placeholder: "Ask about orders, returns, shipping, gear…",
    "aria-label": "Message",
  });
  const sendButton = h("button", { class: "button button-primary send-button", type: "submit", "aria-label": "Send" }, icon("send"));
  const personButton = h(
    "button",
    { class: "button button-ghost", type: "button", onclick: talkToPerson },
    icon("person"),
    "Talk to a person",
  );
  const composer = h(
    "form",
    { class: "composer" },
    h("div", { class: "composer-row" }, input, sendButton),
    h("div", { class: "composer-foot" }, h("small", { class: "muted" }, "Enter to send · Shift+Enter for a new line"), personButton),
  );

  const layout = h(
    "div",
    { class: "chat-layout" },
    h(
      "aside",
      { class: "sidebar" },
      h(
        "button",
        { class: "button button-primary button-block", type: "button", onclick: () => openConversation(null) },
        icon("plus"),
        "New conversation",
      ),
      h("h2", { class: "sidebar-heading" }, "Recent"),
      list,
    ),
    h(
      "section",
      { class: "chat-panel", "aria-labelledby": "chat-title" },
      h(
        "div",
        { class: "chat-header" },
        title,
        h("button", { class: "button button-ghost", type: "button", onclick: openHelpCenter }, icon("book"), "Help center"),
      ),
      banner,
      thread,
      composer,
    ),
  );
  title.id = "chat-title";
  clear(root, layout);

  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });
  input.addEventListener("input", autoSize);
  composer.addEventListener("submit", (event) => {
    event.preventDefault();
    const text = input.value.trim();
    if (text) send(text);
  });

  function autoSize() {
    input.style.height = "auto";
    input.style.height = `${Math.min(input.scrollHeight, 180)}px`;
  }

  // -- Conversation list ---------------------------------------------------------------

  async function loadConversations() {
    try {
      const data = await api.get("/api/v1/conversations");
      state.conversations = data.items;
      renderList();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function renderList() {
    if (!state.conversations.length) {
      clear(list, h("p", { class: "muted small" }, "Your conversations will appear here."));
      return;
    }
    clear(
      list,
      state.conversations.map((item) =>
        h(
          "a",
          {
            class: `conversation-item ${item.id === state.currentId ? "active" : ""}`,
            href: `#/chat/${item.id}`,
            "aria-current": item.id === state.currentId ? "page" : null,
          },
          h(
            "span",
            { class: "conversation-title" },
            item.title || "Conversation",
            item.status === "escalated" ? h("span", { class: "dot dot-amber", title: "With a support agent" }) : null,
          ),
          h("span", { class: "conversation-preview" }, item.last_message || ""),
          h("span", { class: "conversation-time" }, relativeTime(item.updated_at)),
        ),
      ),
    );
  }

  // -- Thread ----------------------------------------------------------------------------

  async function openConversation(id) {
    stopPolling();
    state.currentId = id;
    state.current = null;
    if (id) {
      if (location.hash !== `#/chat/${id}`) history.replaceState(null, "", `#/chat/${id}`);
      await loadConversation(id);
    } else {
      if (location.hash !== "#/chat") history.replaceState(null, "", "#/chat");
      renderThread();
    }
    renderList();
    input.focus();
  }

  async function loadConversation(id, { quiet = false } = {}) {
    try {
      const conversation = await api.get(`/api/v1/conversations/${id}`);
      if (state.destroyed || state.currentId !== id) return;
      const changed =
        !state.current ||
        state.current.messages.length !== conversation.messages.length ||
        state.current.ticket_status !== conversation.ticket_status;
      state.current = conversation;
      if (changed || !quiet) renderThread();
      updatePolling();
    } catch (error) {
      if (error instanceof ApiError && (error.status === 404 || error.status === 403)) {
        toast("That conversation isn't available.", "error");
        openConversation(null);
      } else if (!quiet) {
        toast(errorMessage(error), "error");
      }
    }
  }

  function renderThread() {
    const conversation = state.current;
    title.textContent = conversation ? conversation.title || "Conversation" : "New conversation";
    renderBanner();
    if (!conversation || !conversation.messages.length) {
      clear(thread, emptyState());
      return;
    }
    clear(thread, conversation.messages.map(renderMessage));
    scrollToEnd();
  }

  function emptyState() {
    const firstName = (user.display_name || "").split(" ")[0];
    return h(
      "div",
      { class: "empty-state" },
      h("img", { src: "/static/img/logo.svg", alt: "", width: 56, height: 56 }),
      h("h2", {}, firstName ? `Hi ${firstName}, how can we help?` : "How can we help?"),
      h("p", { class: "muted" }, "Ask a question below or start with one of these."),
      h(
        "div",
        { class: "suggestions" },
        SUGGESTIONS.map((text) => h("button", { class: "chip", type: "button", onclick: () => send(text) }, text)),
      ),
    );
  }

  function renderBanner() {
    const conversation = state.current;
    const status = conversation ? conversation.ticket_status : null;
    // Already waiting for or talking to an agent: no second handoff button.
    personButton.hidden = status === "open" || status === "assigned";
    if (!conversation || !conversation.ticket_id) {
      banner.hidden = true;
      return;
    }
    const text = {
      open: "Waiting for a support agent. They'll reply right here.",
      assigned: "A support agent is helping you.",
      resolved: "This ticket is resolved. You can keep chatting with the assistant.",
    }[status];
    banner.hidden = false;
    banner.className = `ticket-banner ticket-${status}`;
    clear(banner, h("strong", {}, `Ticket ${shortId(conversation.ticket_id)}`), h("span", {}, text));
  }

  function renderMessage(message) {
    if (message.role === "customer") {
      return h(
        "div",
        { class: "msg msg-customer" },
        h("div", { class: "bubble" }, h("p", { class: "msg-text" }, message.text), h("time", { class: "msg-time" }, clockTime(message.timestamp))),
      );
    }
    const isAgent = message.role === "agent";
    const isAnswer = !isAgent && !message.escalated && !["handoff", "system", "rules"].includes(message.generated_by);
    const meta = h("div", { class: "msg-meta" });
    for (const citation of message.citations || []) {
      meta.append(
        h(
          "button",
          { class: "citation", type: "button", onclick: () => showArticle(citation.article_id), title: "Read the full article" },
          icon("book"),
          citation.title,
        ),
      );
    }
    if (isAnswer && message.generated_by) {
      meta.append(h("span", { class: "source" }, SOURCE_LABELS[message.generated_by] || message.generated_by));
    }
    if (isAnswer && message.confidence !== null && message.generated_by !== "crm") {
      meta.append(h("span", { class: "confidence", title: "Calibrated confidence that this answer is correct" }, `Confidence ${percent(message.confidence)}`));
    }
    meta.append(h("time", { class: "msg-time" }, clockTime(message.timestamp)));

    return h(
      "div",
      { class: `msg ${isAgent ? "msg-agent" : "msg-assistant"} ${message.escalated ? "msg-escalated" : ""}` },
      isAgent
        ? h("div", { class: "avatar avatar-agent", "aria-hidden": "true" }, (message.author_name || "A").slice(0, 1))
        : h("img", { class: "avatar", src: "/static/img/logo.svg", alt: "" }),
      h(
        "div",
        { class: "bubble" },
        h("div", { class: "msg-author" }, isAgent ? `${message.author_name || "Support agent"} · Support team` : "Timberwick Assistant"),
        h("p", { class: "msg-text" }, message.text),
        meta,
        isAnswer ? feedbackControls(message) : null,
      ),
    );
  }

  function feedbackControls(message) {
    const wrap = h("div", { class: "feedback", role: "group", "aria-label": "Was this helpful?" }, h("span", { class: "muted small" }, "Helpful?"));
    const buttons = {};
    for (const [rating, iconName, label] of [
      ["helpful", "thumbUp", "Helpful"],
      ["not_helpful", "thumbDown", "Not helpful"],
    ]) {
      const button = h(
        "button",
        {
          class: "icon-button feedback-button",
          type: "button",
          "aria-label": label,
          "aria-pressed": String(message.feedback === rating),
          onclick: () => rate(message, rating, buttons),
        },
        icon(iconName),
      );
      buttons[rating] = button;
      wrap.append(button);
    }
    return wrap;
  }

  async function rate(message, rating, buttons) {
    try {
      await api.put(`/api/v1/messages/${message.message_id}/feedback`, { rating });
      message.feedback = rating;
      for (const [key, button] of Object.entries(buttons)) button.setAttribute("aria-pressed", String(key === rating));
      if (rating === "not_helpful") {
        toast("Thanks. Want a person to help? Use “Talk to a person” below.");
      } else {
        toast("Thanks for the feedback!");
      }
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function scrollToEnd() {
    requestAnimationFrame(() => {
      thread.scrollTop = thread.scrollHeight;
    });
  }

  // -- Sending ---------------------------------------------------------------------------

  async function send(text, requestId = newRequestId(), pendingBubble = null) {
    if (state.sending) return;
    state.sending = true;
    sendButton.disabled = true;
    input.value = "";
    autoSize();

    if (!state.current || !state.current.messages.length) clear(thread);
    const bubble =
      pendingBubble ||
      h("div", { class: "msg msg-customer pending" }, h("div", { class: "bubble" }, h("p", { class: "msg-text" }, text)));
    if (!pendingBubble) thread.append(bubble);
    const typing = h(
      "div",
      { class: "msg msg-assistant typing", "aria-label": "Assistant is typing" },
      h("img", { class: "avatar", src: "/static/img/logo.svg", alt: "" }),
      h("div", { class: "bubble" }, h("span", { class: "typing-dots" }, h("i"), h("i"), h("i"))),
    );
    thread.append(typing);
    scrollToEnd();

    try {
      const result = await api.post("/api/v1/chat/messages", {
        message: text,
        conversation_id: state.currentId || undefined,
        client_request_id: requestId,
      });
      const isNew = state.currentId !== result.conversation_id;
      state.currentId = result.conversation_id;
      if (isNew) history.replaceState(null, "", `#/chat/${result.conversation_id}`);
      await loadConversation(result.conversation_id);
      loadConversations();
    } catch (error) {
      typing.remove();
      bubble.classList.add("failed");
      const retry = h(
        "button",
        {
          class: "link-button",
          type: "button",
          onclick: () => {
            retry.parentElement.remove();
            bubble.classList.remove("failed");
            state.sending = false;
            // Same request ID, so the server never stores the message twice.
            send(text, requestId, bubble);
          },
        },
        "Retry",
      );
      bubble.querySelector(".bubble").append(h("div", { class: "send-error" }, errorMessage(error), " ", retry));
    } finally {
      typing.remove();
      state.sending = false;
      sendButton.disabled = false;
      input.focus();
    }
  }

  async function talkToPerson() {
    if (!state.currentId) {
      send("I'd like to talk to a person, please.");
      return;
    }
    personButton.disabled = true;
    try {
      await api.post(`/api/v1/conversations/${state.currentId}/escalate`, {});
      await loadConversation(state.currentId);
      loadConversations();
    } catch (error) {
      toast(errorMessage(error), "error");
    } finally {
      personButton.disabled = false;
    }
  }

  // -- Live agent replies ---------------------------------------------------------------

  function updatePolling() {
    const active = state.current && ["open", "assigned"].includes(state.current.ticket_status);
    if (active && !state.pollTimer) {
      state.pollTimer = setInterval(() => {
        if (document.hidden || state.sending || !state.currentId) return;
        loadConversation(state.currentId, { quiet: true });
      }, POLL_MS);
    } else if (!active) {
      stopPolling();
    }
  }

  function stopPolling() {
    clearInterval(state.pollTimer);
    state.pollTimer = null;
  }

  // -- Help center -----------------------------------------------------------------------

  async function loadArticles() {
    if (!state.articles) {
      const data = await api.get("/api/v1/help/articles");
      state.articles = data.items;
    }
    return state.articles;
  }

  async function showArticle(articleId) {
    try {
      const article = (await loadArticles()).find((item) => item.article_id === articleId);
      if (!article) {
        toast("That article has been updated or retired.");
        return;
      }
      modal(article.title, h("p", { class: "article-body" }, article.body));
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  async function openHelpCenter() {
    let articles;
    try {
      articles = await loadArticles();
    } catch (error) {
      toast(errorMessage(error), "error");
      return;
    }
    const search = h("input", { class: "input", type: "search", placeholder: "Search help articles", "aria-label": "Search help articles" });
    const results = h("div", { class: "help-results" });
    const render = () => {
      const query = search.value.trim().toLowerCase();
      const matches = articles.filter(
        (a) => !query || a.title.toLowerCase().includes(query) || a.body.toLowerCase().includes(query),
      );
      clear(
        results,
        matches.length
          ? matches.map((a) =>
              h(
                "details",
                { class: "help-article" },
                h("summary", {}, h("span", {}, a.title), h("span", { class: "badge" }, a.category)),
                h("p", {}, a.body),
              ),
            )
          : h("p", { class: "muted" }, "No articles match. Try asking the assistant instead."),
      );
    };
    search.addEventListener("input", render);
    render();
    modal("Help center", h("div", { class: "help-center" }, search, results));
    search.focus();
  }

  // -- Lifecycle -------------------------------------------------------------------------

  loadConversations();
  openConversation(state.currentId);

  const unmount = () => {
    state.destroyed = true;
    stopPolling();
  };
  unmount.handles = (section, nextParams) => {
    if (section !== "chat") return false;
    const id = nextParams[0] || null;
    if (id !== state.currentId) openConversation(id);
    return true;
  };
  return unmount;
}
