// Author: Belqis Wahidi
//
// Knowledge base management. Agents write drafts (new articles or edits to approved ones);
// a support lead approves them. Approval needs a second person: nobody approves their own
// draft. Approving an article updates the assistant's search index right away.

import { api } from "./api.js";
import { badge, clear, errorMessage, h, icon, modal, relativeTime, toast } from "./ui.js";

const CATEGORIES = { general: "General", orders: "Orders", returns: "Returns", products: "Products" };
const STATUS_LABELS = { draft: "Draft", approved: "Approved", archived: "Archived" };

export function mountKnowledgeBase(root, user) {
  const isLead = user.role === "admin";
  const state = { articles: [], status: "approved", category: "", query: "", destroyed: false };

  const statusTabs = h("div", { class: "segmented", role: "tablist", "aria-label": "Article status" });
  const categorySelect = h(
    "select",
    { class: "input input-sm", "aria-label": "Filter by category" },
    h("option", { value: "" }, "All categories"),
    Object.entries(CATEGORIES).map(([value, label]) => h("option", { value }, label)),
  );
  const search = h("input", { class: "input input-sm", type: "search", placeholder: "Search articles", "aria-label": "Search articles" });
  const grid = h("div", { class: "article-grid" });
  const summary = h("p", { class: "muted small" });

  clear(
    root,
    h(
      "div",
      { class: "page" },
      h(
        "header",
        { class: "page-header" },
        h(
          "div",
          {},
          h("h1", {}, "Knowledge base"),
          h(
            "p",
            { class: "muted" },
            isLead
              ? "Review drafts and keep answers accurate. Approved articles are what the assistant answers from."
              : "Suggest new articles or edits. A support lead reviews every draft before the assistant uses it.",
          ),
        ),
        h("button", { class: "button button-primary", type: "button", onclick: () => openEditor(null) }, icon("plus"), "New article"),
      ),
      h("div", { class: "toolbar" }, statusTabs, categorySelect, search),
      summary,
      grid,
    ),
  );

  for (const status of ["approved", "draft", "archived"]) {
    statusTabs.append(
      h(
        "button",
        {
          class: "segment",
          type: "button",
          role: "tab",
          dataset: { status },
          onclick: () => {
            state.status = status;
            load();
          },
        },
        STATUS_LABELS[status],
      ),
    );
  }
  categorySelect.addEventListener("change", () => {
    state.category = categorySelect.value;
    render();
  });
  search.addEventListener("input", () => {
    state.query = search.value.trim().toLowerCase();
    render();
  });

  async function load() {
    for (const tab of statusTabs.children) {
      tab.setAttribute("aria-selected", String(tab.dataset.status === state.status));
    }
    try {
      const data = await api.get(`/api/v1/agent/articles?status=${state.status}`);
      if (state.destroyed) return;
      state.articles = data.items;
      render();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function render() {
    const items = state.articles.filter(
      (a) =>
        (!state.category || a.category === state.category) &&
        (!state.query ||
          a.title.toLowerCase().includes(state.query) ||
          a.body.toLowerCase().includes(state.query) ||
          a.questions.some((q) => q.toLowerCase().includes(state.query))),
    );
    summary.textContent = `${items.length} ${STATUS_LABELS[state.status].toLowerCase()} article${items.length === 1 ? "" : "s"}`;
    if (!items.length) {
      clear(grid, h("p", { class: "muted" }, state.status === "draft" ? "No drafts waiting for review." : "No articles match."));
      return;
    }
    clear(grid, items.map(card));
  }

  function card(article) {
    const ownDraft = article.status === "draft" && article.created_by_name === user.display_name;
    const actions = [];
    if (article.status !== "archived") {
      actions.push(
        h("button", { class: "button button-sm", type: "button", onclick: () => openEditor(article) }, article.status === "approved" ? "Suggest edit" : "Edit"),
      );
    }
    if (isLead && article.status === "draft") {
      actions.push(
        h(
          "button",
          {
            class: "button button-sm button-success",
            type: "button",
            disabled: ownDraft,
            title: ownDraft ? "Another lead must approve your own draft" : null,
            onclick: () => act(article, "approve", "Approved. The assistant now uses this article."),
          },
          "Approve",
        ),
      );
    }
    if (isLead && article.status !== "archived") {
      actions.push(
        h(
          "button",
          {
            class: "button button-sm button-danger",
            type: "button",
            onclick: () => {
              if (window.confirm(`Archive “${article.title}”? The assistant will stop using it.`)) {
                act(article, "archive", "Archived.");
              }
            },
          },
          article.status === "draft" ? "Reject" : "Archive",
        ),
      );
    }

    const byline = [];
    if (article.created_by_name) byline.push(`by ${article.created_by_name}`);
    if (article.approved_by_name) byline.push(`approved by ${article.approved_by_name}`);
    if (article.updated_at) byline.push(`updated ${relativeTime(article.updated_at)}`);

    return h(
      "article",
      { class: "card article-card" },
      h(
        "div",
        { class: "article-card-top" },
        h("h2", { class: "card-title" }, article.title),
        h("div", { class: "ticket-badges" }, badge(CATEGORIES[article.category] || article.category), article.supersedes_id ? badge("Edit of approved article", "assigned") : null),
      ),
      h("p", { class: "article-body clamp" }, article.body),
      article.questions.length
        ? h(
            "details",
            { class: "questions" },
            h("summary", {}, `${article.questions.length} example question${article.questions.length === 1 ? "" : "s"}`),
            h("ul", {}, article.questions.map((q) => h("li", {}, q))),
          )
        : null,
      h("p", { class: "muted small" }, byline.join(" · ")),
      actions.length ? h("div", { class: "card-actions" }, actions) : null,
    );
  }

  async function act(article, action, message) {
    try {
      await api.post(`/api/v1/agent/articles/${article.article_id}/${action}`, {});
      toast(message);
      load();
    } catch (error) {
      toast(errorMessage(error), "error");
    }
  }

  function openEditor(article) {
    const title = h("input", { class: "input", id: "kb-title", maxlength: 200, value: article ? article.title : "" });
    const category = h(
      "select",
      { class: "input", id: "kb-category" },
      Object.entries(CATEGORIES).map(([value, label]) =>
        h("option", { value, selected: article ? article.category === value : value === "general" }, label),
      ),
    );
    const body = h("textarea", { class: "input", id: "kb-body", rows: 7, maxlength: 4000 });
    body.value = article ? article.body : "";
    const questions = h("textarea", { class: "input", id: "kb-questions", rows: 5 });
    questions.value = article ? article.questions.join("\n") : "";
    const error = h("p", { class: "form-error", role: "alert" });
    const save = h("button", { class: "button button-primary", type: "submit" }, article && article.status === "approved" ? "Submit edit for review" : "Save draft");

    const form = h(
      "form",
      { class: "editor" },
      h("div", { class: "field" }, h("label", { for: "kb-title" }, "Title"), title),
      h("div", { class: "field" }, h("label", { for: "kb-category" }, "Category"), category),
      h("div", { class: "field" }, h("label", { for: "kb-body" }, "Answer"), body, h("small", { class: "hint" }, "Write the policy in plain language. The assistant quotes this text.")),
      h(
        "div",
        { class: "field" },
        h("label", { for: "kb-questions" }, "Example questions (one per line)"),
        questions,
        h("small", { class: "hint" }, "Ways customers might ask. These help the assistant find this article."),
      ),
      error,
      h("div", { class: "modal-actions" }, save),
    );
    const dialog = modal(article ? (article.status === "approved" ? "Suggest an edit" : "Edit draft") : "New article", form);

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      error.textContent = "";
      const payload = {
        title: title.value.trim(),
        category: category.value,
        body: body.value.trim(),
        questions: questions.value
          .split("\n")
          .map((q) => q.trim())
          .filter(Boolean)
          .slice(0, 30),
      };
      if (payload.title.length < 3 || payload.body.length < 10) {
        error.textContent = "Add a title (3+ characters) and an answer (10+ characters).";
        return;
      }
      save.disabled = true;
      try {
        if (article) await api.patch(`/api/v1/agent/articles/${article.article_id}`, payload);
        else await api.post("/api/v1/agent/articles", payload);
        dialog.close();
        toast(isLead ? "Draft saved. Another lead must approve it." : "Draft saved. A support lead will review it.");
        state.status = "draft";
        load();
      } catch (err) {
        error.textContent = errorMessage(err);
      } finally {
        save.disabled = false;
      }
    });
    title.focus();
  }

  load();
  const unmount = () => {
    state.destroyed = true;
  };
  unmount.handles = () => true;
  return unmount;
}
