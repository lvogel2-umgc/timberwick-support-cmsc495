// Author: Jacob Wills-Brennan
//
// Insights: how much the assistant resolves on its own, why conversations escalate, answer
// feedback, latency, and ticket workload, over a chosen period.

import { api } from "./api.js";
import { QUEUE_LABELS, REASON_LABELS, SOURCE_LABELS, clear, errorMessage, h, icon, percent, toast } from "./ui.js";

const STATUS_LABELS = { open: "Open", assigned: "Assigned", resolved: "Resolved" };

export function mountInsights(root) {
  const state = { days: 30, destroyed: false };
  const period = h(
    "select",
    { class: "input input-sm", "aria-label": "Period" },
    [7, 30, 90, 365].map((d) => h("option", { value: d, selected: d === state.days }, d === 365 ? "Last year" : `Last ${d} days`)),
  );
  const body = h("div", { class: "insights" }, h("p", { class: "muted" }, "Loading…"));

  clear(
    root,
    h(
      "div",
      { class: "page" },
      h(
        "header",
        { class: "page-header" },
        h("div", {}, h("h1", {}, "Insights"), h("p", { class: "muted" }, "How the assistant and the support team are doing.")),
        h(
          "div",
          { class: "inline-row" },
          period,
          h("button", { class: "icon-button", type: "button", "aria-label": "Refresh", title: "Refresh", onclick: () => load() }, icon("refresh")),
        ),
      ),
      body,
    ),
  );
  period.addEventListener("change", () => {
    state.days = Number(period.value);
    load();
  });

  async function load() {
    try {
      const m = await api.get(`/api/v1/agent/metrics?days=${state.days}`);
      if (!state.destroyed) render(m);
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function render(m) {
    const ms = (v) => (v === null || v === undefined ? "–" : `${Math.round(v)} ms`);
    const minutes = (v) => (v === null || v === undefined ? "–" : v < 60 ? `${Math.round(v)} min` : `${(v / 60).toFixed(1)} h`);
    clear(
      body,
      h(
        "div",
        { class: "kpis" },
        kpi("Resolved by the assistant", percent(m.automation_rate), `${m.ai_replies} AI replies to ${m.customer_messages} messages`),
        kpi("Escalation rate", percent(m.escalation_rate), `${m.conversations} conversations`),
        kpi("Rated helpful", percent(m.helpful_rate), `${m.feedback_helpful} helpful · ${m.feedback_not_helpful} not helpful`),
        kpi("Reply latency", ms(m.latency_ms_p50), `p95 ${ms(m.latency_ms_p95)}`),
        kpi("Median time to resolve", minutes(m.median_resolution_minutes), `${m.agent_replies} agent replies`),
        kpi("Average confidence", percent(m.average_confidence), `threshold ${percent(m.confidence_threshold)}`),
      ),
      h(
        "div",
        { class: "chart-grid" },
        bars("Why conversations escalated", m.escalations_by_reason, REASON_LABELS),
        bars("Where answers came from", m.replies_by_source, SOURCE_LABELS),
        bars("Tickets by queue", m.tickets_by_queue, QUEUE_LABELS),
        bars("Tickets by status", m.tickets_by_status, STATUS_LABELS),
      ),
      h(
        "p",
        { class: "muted small" },
        `AI mode: ${m.ai_mode === "claude" ? "Claude, grounded in approved articles" : "extractive (answers quote approved articles)"} · ${m.approved_articles} approved articles · ${m.draft_articles} drafts awaiting review`,
      ),
    );
  }

  function kpi(label, value, note) {
    return h("div", { class: "card kpi" }, h("span", { class: "kpi-label" }, label), h("strong", { class: "kpi-value" }, value), h("span", { class: "muted small" }, note));
  }

  // Horizontal bars: one hue, labels and values in text so the chart reads without color.
  function bars(title, data, labels) {
    const entries = Object.entries(data || {}).sort((a, b) => b[1] - a[1]);
    const max = Math.max(1, ...entries.map(([, v]) => v));
    return h(
      "section",
      { class: "card" },
      h("h2", { class: "card-title" }, title),
      entries.length
        ? h(
            "ul",
            { class: "bars" },
            entries.map(([key, value]) => {
              const fill = h("span", { class: "bar-fill" });
              // Width set through the CSSOM, which the Content Security Policy allows.
              fill.style.width = `${(value / max) * 100}%`;
              return h(
                "li",
                { class: "bar-row" },
                h("span", { class: "bar-label" }, labels[key] || key),
                h("span", { class: "bar-track" }, fill),
                h("span", { class: "bar-value" }, String(value)),
              );
            }),
          )
        : h("p", { class: "muted small" }, "Nothing in this period yet."),
    );
  }

  load();
  const unmount = () => {
    state.destroyed = true;
  };
  unmount.handles = () => true;
  return unmount;
}
