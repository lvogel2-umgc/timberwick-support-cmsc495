// Author: Jacob Wills-Brennan
//
// Agent console. The Tickets tab lists escalations from the agent's queues and opens one
// ticket at a time: the full conversation, the customer's account summary from the CRM,
// claim / release / transfer / resolve actions, and a reply box. The Knowledge base and
// Insights tabs are separate modules mounted into the same area.

import { api } from "./api.js";
import { mountInsights } from "./insights.js";
import { mountKnowledgeBase } from "./kb.js";
import {
  QUEUE_LABELS,
  REASON_LABELS,
  SOURCE_LABELS,
  badge,
  clear,
  clockTime,
  errorMessage,
  h,
  icon,
  percent,
  relativeTime,
  shortId,
  toast,
} from "./ui.js";

const REFRESH_MS = 5000;
const STATUS_LABELS = { open: "Open", assigned: "Assigned", resolved: "Resolved" };

export function mountAgent(root, user, params) {
  let section = null;
  let child = null;

  function show(nextSection, nextParams) {
    const name = ["tickets", "kb", "insights"].includes(nextSection) ? nextSection : "tickets";
    if (name === section && child && child.handles && child.handles(nextParams)) return;
    if (child) child();
    section = name;
    const mount = { tickets: mountTickets, kb: mountKnowledgeBase, insights: mountInsights }[name];
    child = mount(root, user, nextParams);
  }

  show(params[0], params.slice(1));

  const unmount = () => {
    if (child) child();
    child = null;
  };
  unmount.handles = (routeSection, routeParams) => {
    if (routeSection !== "agent") return false;
    show(routeParams[0], routeParams.slice(1));
    return true;
  };
  return unmount;
}

function mountTickets(root, user, params) {
  const state = {
    tickets: [],
    selectedId: params[0] || null,
    detail: null,
    status: "active",
    queue: "",
    timer: null,
    destroyed: false,
    replying: false,
  };

  const statusFilter = h(
    "select",
    { class: "input input-sm", "aria-label": "Filter by status" },
    h("option", { value: "active" }, "Open and assigned"),
    h("option", { value: "open" }, "Open"),
    h("option", { value: "assigned" }, "Assigned"),
    h("option", { value: "resolved" }, "Resolved"),
    h("option", { value: "" }, "All"),
  );
  const queueFilter = h(
    "select",
    { class: "input input-sm", "aria-label": "Filter by queue" },
    h("option", { value: "" }, "All my queues"),
    (user.queues || []).map((q) => h("option", { value: q }, QUEUE_LABELS[q] || q)),
  );
  const list = h("div", { class: "ticket-list", role: "list" });
  const count = h("span", { class: "muted small" });
  const detail = h("section", { class: "ticket-detail", "aria-live": "polite" });

  clear(
    root,
    h(
      "div",
      { class: "console-layout" },
      h(
        "aside",
        { class: "sidebar ticket-sidebar" },
        h(
          "div",
          { class: "sidebar-title-row" },
          h("h1", { class: "sidebar-heading" }, "Tickets"),
          count,
          h(
            "button",
            { class: "icon-button", type: "button", "aria-label": "Refresh", title: "Refresh", onclick: () => refresh() },
            icon("refresh"),
          ),
        ),
        h("div", { class: "filters" }, statusFilter, queueFilter),
        list,
      ),
      detail,
    ),
  );

  statusFilter.addEventListener("change", () => {
    state.status = statusFilter.value;
    loadTickets();
  });
  queueFilter.addEventListener("change", () => {
    state.queue = queueFilter.value;
    loadTickets();
  });

  // -- List ------------------------------------------------------------------------------

  async function loadTickets() {
    const query = new URLSearchParams({ limit: "100" });
    if (state.status && state.status !== "active") query.set("status", state.status);
    if (state.queue) query.set("queue", state.queue);
    try {
      const data = await api.get(`/api/v1/agent/tickets?${query}`);
      if (state.destroyed) return;
      let items = data.items;
      if (state.status === "active") items = items.filter((t) => t.status !== "resolved");
      state.tickets = items;
      renderList();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function renderList() {
    count.textContent = `${state.tickets.length}`;
    if (!state.tickets.length) {
      clear(list, h("p", { class: "muted small empty-list" }, "No tickets here. Nice work!"));
      return;
    }
    clear(
      list,
      state.tickets.map((ticket) =>
        h(
          "a",
          {
            class: `ticket-item ${ticket.ticket_id === state.selectedId ? "active" : ""} priority-${ticket.priority}`,
            href: `#/agent/tickets/${ticket.ticket_id}`,
            role: "listitem",
            "aria-current": ticket.ticket_id === state.selectedId ? "page" : null,
          },
          h(
            "div",
            { class: "ticket-item-top" },
            h("strong", {}, ticket.customer ? ticket.customer.display_name || ticket.customer.email : "Customer"),
            h("span", { class: "muted small" }, relativeTime(ticket.created_at)),
          ),
          h("p", { class: "ticket-summary" }, ticket.summary),
          h(
            "div",
            { class: "ticket-badges" },
            badge(STATUS_LABELS[ticket.status], ticket.status),
            badge(QUEUE_LABELS[ticket.queue] || ticket.queue),
            ticket.priority === "high" ? badge("High priority", "high") : null,
            h("span", { class: "muted small" }, REASON_LABELS[ticket.reason] || ticket.reason),
          ),
        ),
      ),
    );
  }

  // -- Detail ----------------------------------------------------------------------------

  async function loadDetail({ quiet = false } = {}) {
    const id = state.selectedId;
    if (!id) {
      state.detail = null;
      renderDetail();
      return;
    }
    try {
      const data = await api.get(`/api/v1/agent/tickets/${id}`);
      if (state.destroyed || state.selectedId !== id) return;
      const changed =
        !state.detail ||
        state.detail.ticket.ticket_id !== id ||
        state.detail.ticket.status !== data.ticket.status ||
        state.detail.ticket.queue !== data.ticket.queue ||
        state.detail.conversation.messages.length !== data.conversation.messages.length;
      state.detail = data;
      if (changed || !quiet) renderDetail();
    } catch (error) {
      if (!quiet) {
        toast(errorMessage(error), "error");
        state.selectedId = null;
        state.detail = null;
        renderDetail();
      }
    }
  }

  function renderDetail() {
    const data = state.detail;
    if (!data) {
      clear(
        detail,
        h(
          "div",
          { class: "empty-state" },
          icon("person"),
          h("h2", {}, "Pick a ticket"),
          h("p", { class: "muted" }, "Escalated conversations from your queues show up on the left."),
        ),
      );
      return;
    }
    const { ticket, conversation, customer_profile: profile } = data;
    const transcript = h(
      "div",
      { class: "thread agent-thread", role: "log" },
      conversation.messages.map((m) => transcriptMessage(m)),
    );

    clear(
      detail,
      h(
        "header",
        { class: "detail-header" },
        h(
          "div",
          {},
          h("h1", {}, conversation.title || "Conversation"),
          h(
            "p",
            { class: "muted small" },
            `Ticket ${shortId(ticket.ticket_id)} · opened ${relativeTime(ticket.created_at)} · `,
            REASON_LABELS[ticket.reason] || ticket.reason,
          ),
        ),
        h(
          "div",
          { class: "ticket-badges" },
          badge(STATUS_LABELS[ticket.status], ticket.status),
          ticket.priority === "high" ? badge("High priority", "high") : null,
        ),
      ),
      h(
        "div",
        { class: "detail-grid" },
        h(
          "div",
          { class: "detail-main" },
          transcript,
          ticket.status === "resolved"
            ? h("p", { class: "muted resolved-note" }, `Resolved ${relativeTime(ticket.resolved_at)}.`)
            : replyBox(ticket),
        ),
        h("aside", { class: "detail-side" }, actionsCard(ticket), customerCard(ticket, profile)),
      ),
    );
    requestAnimationFrame(() => {
      transcript.scrollTop = transcript.scrollHeight;
    });
  }

  function transcriptMessage(message) {
    const author =
      message.role === "customer"
        ? "Customer"
        : message.role === "agent"
          ? message.author_name || "Agent"
          : "Assistant";
    const meta = [clockTime(message.timestamp)];
    if (message.role === "assistant" && message.generated_by) {
      meta.push(SOURCE_LABELS[message.generated_by] || message.generated_by);
    }
    if (message.role === "assistant" && message.confidence !== null && message.generated_by === "extractive") {
      meta.push(`confidence ${percent(message.confidence)}`);
    }
    if (message.feedback) meta.push(message.feedback === "helpful" ? "rated helpful" : "rated not helpful");
    return h(
      "div",
      { class: `transcript-msg role-${message.role} ${message.escalated ? "msg-escalated" : ""}` },
      h("div", { class: "transcript-author" }, h("strong", {}, author), h("span", { class: "muted small" }, meta.join(" · "))),
      h("p", { class: "msg-text" }, message.text),
      message.citations && message.citations.length
        ? h("p", { class: "muted small" }, "Cited: ", message.citations.map((c) => c.title).join(", "))
        : null,
    );
  }

  function replyBox(ticket) {
    const text = h("textarea", {
      class: "input reply-input",
      rows: 3,
      maxlength: 4000,
      placeholder: "Write a reply to the customer…",
      "aria-label": "Reply to customer",
    });
    const send = h("button", { class: "button button-primary", type: "submit" }, icon("send"), "Send reply");
    const form = h(
      "form",
      { class: "reply-box" },
      text,
      h(
        "div",
        { class: "reply-actions" },
        h(
          "small",
          { class: "muted" },
          ticket.status === "open" ? "Replying claims this ticket." : "Ctrl+Enter to send",
        ),
        send,
      ),
    );
    text.addEventListener("keydown", (event) => {
      if (event.key === "Enter" && (event.ctrlKey || event.metaKey)) form.requestSubmit();
    });
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const value = text.value.trim();
      if (!value || state.replying) return;
      state.replying = true;
      send.disabled = true;
      try {
        await api.post(`/api/v1/agent/tickets/${ticket.ticket_id}/messages`, { text: value });
        text.value = "";
        await Promise.all([loadDetail(), loadTickets()]);
      } catch (error) {
        toast(errorMessage(error), "error");
      } finally {
        state.replying = false;
        send.disabled = false;
      }
    });
    return form;
  }

  function actionsCard(ticket) {
    const buttons = [];
    if (ticket.status === "open") {
      buttons.push(actionButton("Claim ticket", "button-primary", { status: "assigned" }, ticket));
    }
    if (ticket.status === "assigned") {
      const mine = ticket.assigned_agent_id === user.user_id;
      if (!mine) buttons.push(actionButton("Take over", "", { status: "assigned" }, ticket));
      buttons.push(actionButton("Release to queue", "", { status: "open" }, ticket));
    }
    if (ticket.status !== "resolved") {
      buttons.push(actionButton("Resolve", "button-success", { status: "resolved" }, ticket, "Resolve this ticket? The customer will be told it's resolved."));
    }

    let transfer = null;
    if (ticket.status !== "resolved") {
      const select = h(
        "select",
        { class: "input input-sm", "aria-label": "Move to queue" },
        Object.entries(QUEUE_LABELS).map(([value, label]) =>
          h("option", { value, selected: value === ticket.queue }, label),
        ),
      );
      const move = h("button", { class: "button button-sm", type: "button" }, "Move");
      move.addEventListener("click", () => {
        if (select.value === ticket.queue) return;
        updateTicket(ticket, { status: "open", queue: select.value }, `Moved to ${QUEUE_LABELS[select.value]}.`);
      });
      transfer = h("div", { class: "field transfer" }, h("label", {}, "Move to another queue"), h("div", { class: "inline-row" }, select, move));
    }

    return h(
      "div",
      { class: "card" },
      h("h2", { class: "card-title" }, "Ticket"),
      h(
        "dl",
        { class: "facts" },
        fact("Status", STATUS_LABELS[ticket.status]),
        fact("Queue", QUEUE_LABELS[ticket.queue] || ticket.queue),
        fact("Assigned to", ticket.assigned_agent_name || "Nobody yet"),
        fact("Priority", ticket.priority === "high" ? "High" : "Normal"),
      ),
      transfer,
      h("div", { class: "card-actions" }, buttons),
    );
  }

  function actionButton(label, kind, change, ticket, confirmText) {
    return h(
      "button",
      {
        class: `button button-sm ${kind}`,
        type: "button",
        onclick: () => {
          if (confirmText && !window.confirm(confirmText)) return;
          updateTicket(ticket, change, `${label} done.`);
        },
      },
      label,
    );
  }

  async function updateTicket(ticket, change, message) {
    try {
      await api.patch(`/api/v1/agent/tickets/${ticket.ticket_id}`, change);
      toast(message);
      await Promise.all([loadDetail(), loadTickets()]);
    } catch (error) {
      toast(errorMessage(error), "error");
      loadDetail();
    }
  }

  function customerCard(ticket, profile) {
    const customer = ticket.customer;
    const body = [];
    if (customer) {
      body.push(
        h(
          "dl",
          { class: "facts" },
          fact("Name", customer.display_name || "–"),
          fact("Email", customer.email),
          profile && profile.member_since ? fact("Member since", profile.member_since) : null,
          profile && profile.rewards_tier
            ? fact("Rewards", `${profile.rewards_tier} · ${profile.rewards_points.toLocaleString()} pts`)
            : null,
        ),
      );
    }
    if (profile && profile.orders.length) {
      body.push(
        h("h3", { class: "card-subtitle" }, "Recent orders"),
        h(
          "ul",
          { class: "orders" },
          profile.orders.map((order) =>
            h(
              "li",
              {},
              h("div", { class: "order-top" }, h("strong", {}, order.order_number), badge(order.status, "order")),
              h("span", { class: "muted small" }, `Placed ${order.placed_on} · ${order.items.join(", ")}`),
              order.tracking_number
                ? h("span", { class: "muted small" }, `${order.carrier} ${order.tracking_number}`)
                : null,
              order.estimated_delivery ? h("span", { class: "muted small" }, `ETA ${order.estimated_delivery}`) : null,
            ),
          ),
        ),
      );
    } else if (customer) {
      body.push(h("p", { class: "muted small" }, "No account record in the CRM."));
    }
    return h("div", { class: "card" }, h("h2", { class: "card-title" }, "Customer"), body);
  }

  function fact(label, value) {
    return [h("dt", {}, label), h("dd", {}, value)];
  }

  // -- Refresh loop ----------------------------------------------------------------------

  function refresh() {
    loadTickets();
    loadDetail({ quiet: true });
  }

  state.timer = setInterval(() => {
    if (!document.hidden && !state.replying) refresh();
  }, REFRESH_MS);

  statusFilter.value = state.status;
  loadTickets();
  loadDetail();

  const unmount = () => {
    state.destroyed = true;
    clearInterval(state.timer);
  };
  unmount.handles = (nextParams) => {
    const id = nextParams[0] || null;
    if (id !== state.selectedId) {
      state.selectedId = id;
      state.detail = null;
      renderList();
      loadDetail();
    }
    return true;
  };
  return unmount;
}
